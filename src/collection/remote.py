"""샤드당 한 세션에서 사용한다. manifest가 있는 객체 묶음만 복구한다."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory

from botocore.exceptions import ClientError

from .schema import SCHEMAS
from .youtube import atomic_json

FILES = [f"{name}.parquet" for name in SCHEMAS] + ["manifest.json"]


class RemoteShard:
    def __init__(self, client, bucket, run, shard, budget):
        self.client = client
        self.bucket = bucket
        self.control = f"runs/{run}/control/schema_v1/{shard}"
        self.raw = f"runs/{run}/raw/schema_v1/{shard}"
        self.budget = Path(budget)

    def read(self, key):
        try:
            return self.client.get_object(Bucket=self.bucket, Key=key)["Body"].read()
        except ClientError as exc:
            if exc.response["Error"]["Code"] == "NoSuchKey":
                return None
            raise

    def put(self, key, path, exclusive=False):
        options = {"IfNoneMatch": "*"} if exclusive else {}
        self.client.put_object(
            Bucket=self.bucket, Key=key, Body=path.read_bytes(), **options
        )

    def restore(self, state):
        if self.read(f"{self.raw}/manifest.json") is not None:
            raise FileExistsError(self.raw)
        data = self.read(f"{self.control}/state.json")
        if data is not None:
            atomic_json(state, json.loads(data))
        saved = self.read(f"{self.control}/budget.json")
        if saved is not None:
            remote = json.loads(saved)
            local = json.loads(self.budget.read_text()) if self.budget.exists() else {}
            if (remote["date"], remote["used"]) > (
                local.get("date", ""),
                local.get("used", 0),
            ):
                atomic_json(self.budget, remote)

    def save(self, state):
        if self.budget.exists():
            self.put(f"{self.control}/budget.json", self.budget)
        self.put(f"{self.control}/state.json", state)

    def restore_video(self, path):
        prefix = f"{self.control}/videos/{path.name}"
        manifest = self.read(f"{prefix}/manifest.json")
        if manifest is None:
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=path.parent) as folder:
            stage = Path(folder)
            for name in FILES[:-1]:
                data = self.read(f"{prefix}/{name}")
                if data is None:
                    raise ValueError("체크포인트 파일 누락")
                (stage / name).write_bytes(data)
            (stage / "manifest.json").write_bytes(manifest)
            stage.rename(path)

    def publish(self, path, final=False):
        prefix = self.raw if final else f"{self.control}/videos/{path.name}"
        for name in FILES:
            key = f"{prefix}/{name}"
            # 중단된 최종 업로드는 이미 올린 파일이 동일한 경우에만 이어간다.
            if final:
                previous = self.read(key)
                if previous is not None:
                    if (
                        name == "manifest.json"
                        or previous != (path / name).read_bytes()
                    ):
                        raise FileExistsError(key)
                    continue
            self.put(key, path / name, exclusive=final)
