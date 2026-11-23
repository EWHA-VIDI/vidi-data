"""합성 데이터 만들기.

    python -m src.synthetic --out data/synthetic/run01
    python -m src.synthetic --out data/synthetic/run02 --seed 7 --campaigns 20 --videos 60 --csv
    python -m src.synthetic --inject-dir data/collected/schema_v1/<run>/shard_03 --out data/synthetic/inject01

실제 데이터에 심을 때는 수집과 같은 키를 환경 변수 DATA_PSEUDONYM_KEY로 준다 (키는 커밋하지 않는다).
키가 없으면 합성 전용 키로 가명화한다.
"""

from __future__ import annotations

import argparse
import os

import pandas as pd

from .generator import Config, generate, inject, save
from .products import load_products


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="python -m src.synthetic")
    ap.add_argument("--products", default="resources/product_dict.json")
    ap.add_argument("--out", required=True)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--videos", type=int, default=40)
    ap.add_argument("--accounts", type=int, default=3000)
    ap.add_argument("--campaigns", type=int, default=12)
    ap.add_argument("--decoys", type=int, default=4)
    ap.add_argument("--csv", action="store_true", help="검수용 CSV도 함께 저장")
    ap.add_argument("--balanced", action="store_true", help="난이도 easy/medium/hard를 같은 수로 (평가용)")
    ap.add_argument("--key-version", default="v1", help="DATA_PSEUDONYM_KEY를 쓸 때 manifest에 남길 키 버전")
    ap.add_argument("--inject-dir", help="videos/channels/comments.parquet이 있는 폴더. 주면 군집만 심는다.")
    args = ap.parse_args(argv)

    key = os.environ.get("DATA_PSEUDONYM_KEY") or None
    cfg = Config(
        seed=args.seed,
        n_videos=args.videos,
        n_organic_accounts=args.accounts,
        n_campaigns=args.campaigns,
        n_decoys=args.decoys,
        pseudonym_key=key,
        pseudonym_key_version=args.key_version if key else "synthetic",
        write_csv=args.csv,
        balanced=args.balanced,
    )
    products = load_products(args.products)

    if args.inject_dir:
        read = lambda n: pd.read_parquet(os.path.join(args.inject_dir, f"{n}.parquet"))  # noqa: E731
        data = inject(read("videos"), read("channels"), read("comments"), products, cfg)
    else:
        data = generate(products, cfg)
    out = save(data, args.out, cfg)

    n_planted = sum(len(c["comment_ids"]) for c in data.clusters)
    print(
        f"videos={len(data.videos)} channels={len(data.channels)} comments={len(data.comments)} "
        f"planted={n_planted} clusters={len(data.clusters)} decoys={len(data.decoys)} -> {out}"
    )


if __name__ == "__main__":
    main()
