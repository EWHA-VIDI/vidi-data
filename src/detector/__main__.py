"""규격 v1 데이터 폴더에서 바이럴 의심 군집 찾기.

    python -m src.detector --data data/synthetic/run01 --out data/detect/run01

결과: clusters.csv (군집별 신호 점수·충족 여부·근거, 점수 순)
"""

from __future__ import annotations

import argparse
from pathlib import Path

import pandas as pd

from .detect import Params, detect
from .products import ProductMatcher


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="python -m src.detector")
    ap.add_argument("--data", required=True, help="videos.parquet, comments.parquet이 있는 폴더")
    ap.add_argument("--out", required=True)
    ap.add_argument("--products", default="resources/product_dict.json")
    args = ap.parse_args(argv)

    data = Path(args.data)
    videos = pd.read_parquet(data / "videos.parquet")
    comments = pd.read_parquet(data / "comments.parquet")
    res = detect(videos, comments, ProductMatcher(args.products), Params())
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    res.assign(comment_ids=res["comment_ids"].map("|".join), account_ids=res["account_ids"].map("|".join)).to_csv(
        out / "clusters.csv", index=False, encoding="utf-8-sig"
    )
    cols = ["cluster_id", "product", "awareness_tier", "n_comments", "n_accounts", "n_videos", "suspicion_score", "signals_met"]
    print(res[cols].head(15).to_string(index=False))
    print(f"군집 {len(res)}개 -> {out / 'clusters.csv'}")


if __name__ == "__main__":
    main()
