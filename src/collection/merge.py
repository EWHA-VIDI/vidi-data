"""같은 실행의 승인된 세 샤드를 하나의 규격 v1 데이터셋으로 병합한다."""

import argparse
import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path

import pyarrow.parquet as pq

from .schema import PRIMARY_KEYS, SCHEMA_VERSION, table_from_rows, utc, validate_tables
from .storage import write_collection

SHARDS = ("shard_01", "shard_02", "shard_03")


def read_shard(root, shard, now):
    folder = root / shard
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    expected = {
        "kind": "collection", "schema_version": SCHEMA_VERSION,
        "shard_id": shard, "collection_status": "complete", "failed_video_ids": [],
    }
    if any(manifest.get(key) != value for key, value in expected.items()):
        raise ValueError(f"{shard}: 완료된 규격 v1 샤드가 필요합니다")
    if utc(manifest["expires_at"]) <= now:
        raise ValueError(f"{shard}: 입력 보관 기한이 지났습니다")
    tables = {}
    for name in PRIMARY_KEYS:
        path = folder / f"{name}.parquet"
        with path.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
            if digest != manifest["files"][path.name]["sha256"]:
                raise ValueError(f"{shard}/{path.name}: 체크섬 불일치")
            stream.seek(0)
            tables[name] = pq.read_table(stream)
        if tables[name].num_rows != manifest["row_counts"][name]:
            raise ValueError(f"{shard}/{name}: 행 수 불일치")
    validate_tables(tables)
    return manifest, tables


def merge(root, destination, *, now=None):
    clock = now or datetime.now(UTC)
    manifests = []
    chosen = {name: {} for name in PRIMARY_KEYS}
    video_shards = {}
    disabled = set()
    for shard in SHARDS:
        manifest, tables = read_shard(Path(root), shard, clock)
        if manifests and any(manifest[key] != manifests[0][key] for key in
                             ("run_id", "source_kind", "pseudonym_key_version")):
            raise ValueError("실행 ID, 출처, 가명 키 버전이 같아야 합니다")
        manifests.append(manifest)
        disabled.update(manifest["disabled_video_ids"])
        for name, key in PRIMARY_KEYS.items():
            for row in tables[name].to_pylist():
                identifier = row[key]
                if name == "videos":
                    video_shards.setdefault(identifier, []).append(shard)
                current = chosen[name].get(identifier)
                if current is None or row["collected_at"] > current[0]["collected_at"]:
                    chosen[name][identifier] = (row, shard)

    tables = {name: table_from_rows(name, (row for row, _ in entries.values()))
              for name, entries in chosen.items()}
    overlaps = {video: {"selected": chosen["videos"][video][1],
                         "excluded": [s for s in shards if s != chosen["videos"][video][1]]}
                for video, shards in video_shards.items() if len(shards) > 1}
    first = manifests[0]
    return write_collection(
        tables, destination, run_id=first["run_id"], shard_id="merged",
        pseudonym_key_version=first["pseudonym_key_version"], source_kind=first["source_kind"],
        started_at=min(utc(m["started_at"]) for m in manifests),
        finished_at=max(utc(m["finished_at"]) for m in manifests),
        disabled_video_ids=sorted(disabled), video_overlaps=overlaps,
        expires_no_later_than=min(utc(m["expires_at"]) for m in manifests),
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path, help="shard_01~03이 있는 실행 디렉터리")
    parser.add_argument("destination", type=Path, help="새 병합 디렉터리")
    args = parser.parse_args()
    merge(args.root, args.destination)
