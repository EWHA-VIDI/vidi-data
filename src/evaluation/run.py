"""평가 실행: seed 여러 개로 합성 데이터 생성 → 탐지 → 어블레이션·단순 방법 비교.

설정 (멘토링 피드백 반영)
- full: 계정 + 문장 + 시간
- 신호 하나 빼기 / 신호 하나만: 가중치를 0으로 두고 같은 군집을 다시 순위 매김
- 단순 방법: 군집 크기(댓글 수) 순, 제품 언급량 순
"""

from __future__ import annotations

from dataclasses import replace

import numpy as np
import pandas as pd

from src.detector import Params, ProductMatcher, detect, score
from src.synthetic import Config, generate, load_products

from .metrics import evaluate

SIGNALS = ("account", "text", "time")
ABLATIONS: dict[str, dict[str, float]] = {
    "full": {"account": 0.4, "text": 0.35, "time": 0.25},
    "-account": {"account": 0, "text": 0.35, "time": 0.25},
    "-text": {"account": 0.4, "text": 0, "time": 0.25},
    "-time": {"account": 0.4, "text": 0.35, "time": 0},
    "account only": {"account": 1, "text": 0, "time": 0},
    "text only": {"account": 0, "text": 1, "time": 0},
    "time only": {"account": 0, "text": 0, "time": 1},
}


def rerank(df: pd.DataFrame, key: str, ascending: bool = False) -> pd.DataFrame:
    df = df.sort_values([key, "n_comments"], ascending=[ascending, False]).reset_index(drop=True)
    df["rank"] = range(1, len(df) + 1)
    return df


def run(seeds: list[int], products_path: str, cfg: Config, params: Params | None = None) -> tuple[pd.DataFrame, dict]:
    params = params or Params()
    products = load_products(products_path)
    matcher = ProductMatcher(products_path)
    rows, example = [], {}
    for seed in seeds:
        data = generate(products, replace(cfg, seed=seed))
        base = detect(data.videos, data.comments, matcher, params)
        if base.empty:  # 찾은 군집이 없으면 순위를 매길 것이 없다. 모두 놓친 것으로 기록한다
            for name in (*ABLATIONS, "baseline: cluster size", "baseline: product mentions"):
                rows.append(dict(seed=seed, setting=name, **evaluate(base, data.clusters, data.decoys)))
            continue
        for name, w in ABLATIONS.items():
            res = score(base.drop(columns=["cluster_id", "rank", "suspicion_score", "signals_met"]), w)
            rows.append(dict(seed=seed, setting=name, **evaluate(res, data.clusters, data.decoys)))
            if name == "full" and not example:
                example = dict(seed=seed, result=res, clusters=data.clusters)
        # 단순 방법 1: 군집이 클수록 의심
        rows.append(dict(seed=seed, setting="baseline: cluster size", **evaluate(rerank(base, "n_comments"), data.clusters, data.decoys)))
        # 단순 방법 2: 제품 언급이 많을수록 의심 (군집의 제품 전체 언급 수)
        mention = data.comments.assign(pid=[matcher.primary(matcher.find(t)) for t in data.comments["text"]])["pid"].value_counts()
        rows.append(dict(seed=seed, setting="baseline: product mentions",
                         **evaluate(rerank(base.assign(m=base["product_id"].map(mention)), "m"), data.clusters, data.decoys)))
    return pd.DataFrame(rows), example


def summarize(df: pd.DataFrame) -> pd.DataFrame:
    cols = ["recall_easy", "recall_medium", "recall_hard", "recall_at_k", "average_precision", "precision_at_k", "decoys_in_top_k",
            "decoys_text_in_top_k", "decoys_account_in_top_k", "decoys_time_in_top_k"]
    g = df.groupby("setting", sort=False)[cols]
    mean, std = g.mean(), g.std().fillna(0)
    out = mean.round(3).astype(str) + " ± " + std.round(3).astype(str)
    out.insert(0, "seeds", g.size())
    return out.reset_index()


def charts(df: pd.DataFrame, out_dir) -> list[str]:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib import font_manager

    for name in ("Malgun Gothic", "AppleGothic", "NanumGothic", "Noto Sans CJK KR", "Noto Sans KR"):
        if any(name in f.name for f in font_manager.fontManager.ttflist):
            plt.rcParams["font.family"] = name
            break
    plt.rcParams["axes.unicode_minus"] = False
    paths = []
    g = df.groupby("setting", sort=False)

    # 1) 난이도별 탐지율 (full)
    full = df[df["setting"] == "full"]
    lv = ["recall_easy", "recall_medium", "recall_hard"]
    fig, ax = plt.subplots(figsize=(5, 3.6), dpi=200)
    ax.bar(["easy", "medium", "hard"], full[lv].mean(), yerr=full[lv].std().fillna(0), color="#1F06AC", capsize=4)
    ax.set_ylim(0, 1)
    ax.set_ylabel("탐지율 (상위 K 안)")
    ax.set_title("난이도별 탐지율")
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    fig.tight_layout()
    p = f"{out_dir}/chart_recall_by_difficulty.png"
    fig.savefig(p)
    plt.close(fig)
    paths.append(p)

    # 2) 어블레이션 + 단순 방법
    order = list(g.groups)
    m, s = g["average_precision"].mean().reindex(order), g["average_precision"].std().fillna(0).reindex(order)
    colors = ["#1F06AC" if o == "full" else "#9AA7E8" if not o.startswith("baseline") else "#C9CCD6" for o in order]
    fig, ax = plt.subplots(figsize=(7, 3.8), dpi=200)
    ax.barh(order[::-1], m[::-1], xerr=s[::-1], color=colors[::-1], capsize=3)
    ax.set_xlim(0, 1)
    ax.set_xlabel("평균 정밀도 (바이럴 군집을 위로 올리는 정도)")
    ax.set_title("신호별 기여 (어블레이션)와 단순 방법 비교")
    for sp in ("top", "right"):
        ax.spines[sp].set_visible(False)
    fig.tight_layout()
    p = f"{out_dir}/chart_ablation.png"
    fig.savefig(p)
    plt.close(fig)
    paths.append(p)

    # 3) 신호 하나만 쓸 때 걸리는 함정 (상위 K 안 오탐 함정 수, 종류별)
    sets = ["full", "account only", "text only", "time only"]
    kinds = [("decoys_account_in_top_k", "충성 고객 (계정만 비슷)", "#9AA7E8"),
             ("decoys_text_in_top_k", "유명 제품 칭찬 (문장만 비슷)", "#C9CCD6"),
             ("decoys_time_in_top_k", "업로드 직후 몰림 (시간만 비슷)", "#E8A79A")]
    means = g[[k for k, _, _ in kinds]].mean().reindex(sets)
    fig, ax = plt.subplots(figsize=(6.4, 3.6), dpi=200)
    x = np.arange(len(sets))
    w = 0.26
    for j, (col, label, color) in enumerate(kinds):
        ax.bar(x + (j - 1) * w, means[col], w, label=label, color=color)
    ax.set_xticks(x, sets)
    ax.set_ylabel("상위 K 안 오탐 함정 수 (평균)")
    ax.set_title("신호 하나만 쓰면 걸리는 함정")
    ax.legend(frameon=False, fontsize=8)
    for sp in ("top", "right"):
        ax.spines[sp].set_visible(False)
    fig.tight_layout()
    p = f"{out_dir}/chart_decoys.png"
    fig.savefig(p)
    plt.close(fig)
    paths.append(p)
    return paths


def example_cluster(example: dict) -> dict:
    """발표용 예시: full 기준 1위 군집의 근거."""
    r = example["result"].iloc[0]
    return {k: (v if not isinstance(v, (np.floating, np.integer, np.bool_)) else v.item())
            for k, v in r.drop(labels=["comment_ids", "account_ids", "sim"]).to_dict().items()}
