"""합성 데이터 평가.

    python -m src.evaluation --out data/eval/run01               # 기본: seed 3개, 영상 280개, 군집 60개
    python -m src.evaluation --out data/eval/quick --seeds 1 --videos 40 --campaigns 12

결과
    results.csv    seed × 설정별 지표
    summary.csv    설정별 평균 ± 표준편차
    chart_*.png    난이도별 탐지율, 어블레이션 그래프 (발표용)
    example.json   1위 군집의 신호·근거 (발표 예시용)
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

from src.synthetic import Config

from .run import charts, example_cluster, run, summarize


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="python -m src.evaluation")
    ap.add_argument("--out", default="data/eval/run01")
    ap.add_argument("--products", default="resources/product_dict.json")
    ap.add_argument("--seeds", type=int, default=3)
    ap.add_argument("--videos", type=int, default=280)
    ap.add_argument("--campaigns", type=int, default=60)
    ap.add_argument("--decoys", type=int, default=15, help="오탐 함정 수 (text/account/time을 돌아가며)")
    args = ap.parse_args(argv)
    if args.seeds < 1:
        ap.error("--seeds는 1 이상이어야 합니다")

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    cfg = Config(n_videos=args.videos, n_organic_accounts=args.videos * 75, n_campaigns=args.campaigns, n_decoys=args.decoys, balanced=True)
    t = time.time()
    df, example = run(list(range(1, args.seeds + 1)), args.products, cfg)
    df.to_csv(out / "results.csv", index=False, encoding="utf-8-sig")
    summary = summarize(df)
    summary.to_csv(out / "summary.csv", index=False, encoding="utf-8-sig")
    charts(df, out)
    (out / "example.json").unlink(missing_ok=True)
    if example:
        (out / "example.json").write_text(json.dumps(example_cluster(example), ensure_ascii=False, indent=2, default=str),
                                          encoding="utf-8")
    print(summary.to_string(index=False))
    print(f"{time.time() - t:.0f}초 -> {out}")


if __name__ == "__main__":
    main()
