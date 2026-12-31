"""출력 단계 결과를 S3에 올리고 run-manifest.json을 마지막에 쓴다. 형식은 docs/data/run-manifest-v1.md.

run-manifest.json이 생기면 S3 알림으로 BE 적재(VIDI-114)가 시작되므로, 다른 파일을 모두 올린 뒤에만 쓴다.
"""

from __future__ import annotations

import base64
import hashlib
import json
import time
from datetime import UTC, datetime
from pathlib import Path

from botocore.exceptions import ClientError
from jsonschema import Draft202012Validator

from .run import PipelineRun, read_json

MANIFEST_NAME = "run-manifest.json"
RESULT_DIR = "analysis/schema_v1"
SCHEMA_PATH = Path(__file__).resolve().parents[2] / "resources/run-manifest-v1.schema.json"
ALREADY_EXISTS = {"PreconditionFailed", "412"}
CONFLICT = {"ConditionalRequestConflict", "409"}  # 동시에 들어온 요청과 겹침. 객체가 아직 없을 수 있어 다시 올려야 한다
MAX_ATTEMPTS = 3


def build_manifest(run: PipelineRun, topic_id: int) -> dict:
    """같은 결과로 다시 만들면 내용이 같다. 끊긴 업로드를 이어 올릴 때 비교할 수 있어야 해서 올린 시각은 넣지 않는다."""
    output = run.path("output")
    candidates = read_json(output / "candidates.json")
    if candidates["runId"] != run.run_id:
        raise ValueError(f"다른 실행의 결과입니다: {candidates['runId']}")
    done = run.verify("output")  # 저장할 때 남긴 파일 목록만 올린다
    manifest = {
        "schemaVersion": "v1",
        "kind": "analysis",
        "runId": run.run_id,
        "topicId": topic_id,
        "generatedAt": candidates["generatedAt"],
        "expiresAt": candidates["expiresAt"],
        "files": [
            {
                "path": f"{RESULT_DIR}/{Path(name).as_posix()}",
                "size": (output / name).stat().st_size,
                "sha256": digest,
            }
            for name, digest in sorted(done["files"].items())
        ],
    }
    Draft202012Validator(read_json(SCHEMA_PATH)).validate(manifest)
    return manifest


def _put_once(client, bucket: str, key: str, body: bytes) -> bool:
    """없을 때만 올린다. 같은 내용이 이미 있으면 False, 다른 내용이 있으면 멈춘다."""
    checksum = base64.b64encode(hashlib.sha256(body).digest()).decode()
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            client.put_object(Bucket=bucket, Key=key, Body=body, ContentType="application/json", ChecksumSHA256=checksum, IfNoneMatch="*")
            return True
        except ClientError as exc:
            code = exc.response["Error"]["Code"]
            if code in ALREADY_EXISTS:
                break
            if code not in CONFLICT or attempt == MAX_ATTEMPTS:
                raise
        time.sleep(attempt)
    if client.get_object(Bucket=bucket, Key=key)["Body"].read() != body:
        raise FileExistsError(f"{key}에 다른 내용이 이미 있습니다. 새 run_id로 다시 실행하세요")
    return False


def publish(run: PipelineRun, client, bucket: str, topic_id: int) -> str:
    """결과 파일을 모두 올린 뒤 manifest를 올리고 manifest의 키를 돌려준다. 끊겼으면 다시 실행해 이어 올린다."""
    if not run.is_done("output"):
        raise RuntimeError("output 단계를 먼저 실행하세요")
    manifest = build_manifest(run, topic_id)
    prefix = f"runs/{run.run_id}"
    output = run.path("output")
    synthetic = read_json(output / "candidates.json")["sourceKind"] == "synthetic"

    def check_expiry() -> None:
        if not synthetic and datetime.fromisoformat(manifest["expiresAt"]) <= datetime.now(UTC):
            raise ValueError("보관 기한이 지난 결과는 올릴 수 없습니다. 다시 수집해 새 run_id로 실행하세요")

    uploaded = 0
    for file in manifest["files"]:
        body = (output / Path(file["path"]).relative_to(RESULT_DIR)).read_bytes()
        if hashlib.sha256(body).hexdigest() != file["sha256"]:
            raise ValueError(f"{file['path']}이 업로드 중에 바뀌었습니다. 새 run_id로 다시 실행하세요")
        check_expiry()  # 업로드가 오래 걸려 그사이 기한이 지날 수 있다
        uploaded += _put_once(client, bucket, f"{prefix}/{file['path']}", body)

    check_expiry()
    key = f"{prefix}/{MANIFEST_NAME}"
    body = (json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode()
    created = _put_once(client, bucket, key, body)
    print(f"[업로드] 파일 {uploaded}/{len(manifest['files'])}개, manifest {'생성' if created else '이미 있음'}")
    return key
