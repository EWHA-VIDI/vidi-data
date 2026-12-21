"""샤드별 탐색 결과를 모아 수집기 입력 JSON을 발행한다."""

import argparse
import json
import os
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from .baseline import fetch_baseline
from .merge import build_master
from .search import SHARD_PLANS, hits_from_log, run_search
from .youtube import QuotaExceeded, YouTube


def save(path, data):
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    temp.replace(path)


def discover(api, shard, root):
    directory = root / f"shard_{shard:02d}"
    directory.mkdir(parents=True, exist_ok=True)
    output = directory / "source.json"
    if output.exists():
        raise FileExistsError(output)
    if shard == 3:
        result = fetch_baseline(api)
        if result["missing_channels"]:
            raise ValueError("기준선 채널 목록이 불완전합니다")
        videos, hits = result["videos"], []
    else:
        log = directory / "search.jsonl"
        if not run_search(api, SHARD_PLANS[shard], log)["finished"]:
            raise QuotaExceeded("검색 중단. 할당량 초기화 후 같은 명령으로 재개하세요")
        hits = hits_from_log(log)
        videos = api.videos(list(dict.fromkeys(h["video_id"] for h in hits)))
    save(output, {"videos": videos, "hits": hits})


def publish(root):
    videos, hits = {}, []
    for shard in (1, 2, 3):
        source = json.loads(
            (root / f"shard_{shard:02d}/source.json").read_text(encoding="utf-8")
        )
        videos.update({v["id"]: v for v in source["videos"]})
        hits.extend(source["hits"])
    result = build_master(videos, hits, datetime.now(UTC).isoformat())
    target = root / "candidates"
    if target.exists():
        raise FileExistsError(target)
    with TemporaryDirectory(dir=root) as stage:
        folder = Path(stage)
        for shard in (1, 2, 3):
            rows = [
                {
                    k: v
                    for k, v in row.items()
                    if k not in {"channel_id", "channel_title", "title"}
                }
                for row in result["master"]
                if row["shard"] == shard
            ]
            rows.sort(key=lambda r: (r["defer"], r["video_id"]))
            save(folder / f"shard_{shard:02d}.json", rows)
        save(folder / "summary.json", result["summary"])
        folder.rename(target)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("step", choices=["1", "2", "3", "publish"])
    parser.add_argument("--root", type=Path, required=True)
    args = parser.parse_args()
    os.umask(0o077)
    if args.step == "publish":
        publish(args.root)
    else:
        key = os.getenv("YOUTUBE_API_KEY")
        if not key:
            parser.error("YOUTUBE_API_KEY가 필요합니다")
        try:
            discover(YouTube(key), int(args.step), args.root)
        except QuotaExceeded:
            parser.exit(2, "할당량 초기화 후 같은 명령으로 재개하세요.\n")
