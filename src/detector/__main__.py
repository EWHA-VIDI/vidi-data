"""규격 v1 데이터 폴더에서 바이럴 의심 군집 찾기.

    python -m src.detector --data data/synthetic/run01 --out data/detect/run01

결과
- clusters.parquet: 군집별 신호 점수·충족 여부·근거 (점수 순, 분석용)
- report/: 조사관 화면용 (candidates.json, clusters/<id>.json, preview/<id>.png)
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
    ap.add_argument("--top", type=int, default=30, help="조사관용으로 내보낼 상위 군집 수")
    ap.add_argument("--preview", type=int, default=3, help="미리보기 이미지를 만들 상위 군집 수 (0이면 안 만듦)")
    args = ap.parse_args(argv)

    data = Path(args.data)
    videos = pd.read_parquet(data / "videos.parquet")
    comments = pd.read_parquet(data / "comments.parquet")
    ch_path = data / "channels.parquet"
    channels = pd.read_parquet(ch_path) if ch_path.exists() else None
    matcher = ProductMatcher(args.products)
    res = detect(videos, comments, matcher, Params())
    from src.export import clear_report, export, render

    out = Path(args.out)
    rep = out / "report"
    clear_report(rep)
    (out / "clusters.parquet").unlink(missing_ok=True)
    if res.empty:
        print("의심 군집이 없습니다.")
        return
    out.mkdir(parents=True, exist_ok=True)
    res.drop(columns=["sim"]).to_parquet(out / "clusters.parquet", index=False)
    cols = ["cluster_id", "product", "awareness_tier", "n_comments", "n_accounts", "n_videos", "suspicion_score", "signals_met"]
    print(res[cols].head(15).to_string(index=False))
    print(f"군집 {len(res)}개 -> {out / 'clusters.parquet'}")

    info = export(res, videos, comments, matcher, rep, channels=channels, top=args.top)
    if args.preview:
        (rep / "preview").mkdir(exist_ok=True)
        for cid in res["cluster_id"].head(min(args.preview, info["n_clusters"])):
            render(rep / "clusters" / f"{cid}.json", rep / "preview" / f"{cid}.png")
    print(f"조사관용 상위 {info['n_clusters']}개 -> {rep}")


if __name__ == "__main__":
    main()
