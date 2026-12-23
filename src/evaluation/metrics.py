"""합성 데이터 정답(labels)으로 탐지 결과 평가하기.

찾았다의 기준 (임시값)
- 탐지 군집 댓글의 절반 이상이 심은 댓글이고 (순도),
- 심은 군집 하나의 댓글 절반 이상을 담고 있으면 (포함률) 그 심은 군집을 찾은 것으로 본다.
  같은 제품에 심은 군집 두 개가 한 군집으로 합쳐져 잡혀도 둘 다 찾은 것으로 센다.
오탐 함정(decoy): 탐지 군집 댓글의 절반 이상이 decoy 댓글이면 함정에 걸린 것으로 본다.

순위 지표 (점수가 바이럴 군집을 위로 올리는지)
- precision_at_k: 상위 k개 중 순도 50% 이상인(심은 댓글 위주) 군집 비율
- average_precision: 심은 군집 하나마다, 그 군집을 처음 찾은 순위에서의 정밀도(그 순위까지 심은 댓글 위주 군집 비율)를 구해
  심은 군집 전체 수로 평균낸다. 놓친 군집은 0으로 들어가므로, 모두 찾고 바이럴 군집이 모두 위에 있어야 1
  (같은 심은 군집이 여러 조각으로 잡혀도 한 번만 센다)
- recall_at_k: 상위 k개 안에서 찾은 심은 군집 비율
- k 기본값: 탐지된 군집 중 심은 댓글 위주인 군집 수 (R-precision). 함정이 바이럴보다 위에 있으면 상위 k에 들어온다
"""

from __future__ import annotations

from collections import Counter

import pandas as pd

PURITY = 0.5
COVERAGE = 0.5


def evaluate(result: pd.DataFrame, clusters: list[dict], decoys: list[dict], k: int | None = None) -> dict:
    """result: detect() 결과(점수 순). k: 상위 몇 개를 볼지 (기본: 바이럴 군집으로 잡힌 수)."""
    # 수집 시각 이후 댓글이 빠지면서 비어 버린 정답 군집은 평가에서 뺀다
    clusters = [c for c in clusters if c["comment_ids"]]
    truth = [set(c["comment_ids"]) for c in clusters]
    levels = [c["difficulty"] for c in clusters]
    planted = set().union(*truth) if truth else set()
    decoy = {i for d in decoys for i in d["comment_ids"]}
    decoy_kind = {i: d.get("kind", "text") for d in decoys for i in d["comment_ids"]}

    found_rank: dict[int, int] = {}
    decoy_ranks: list[int] = []
    decoy_hits: dict[str, list[int]] = {}
    relevant_ranks: list[int] = []
    for _, r in result.iterrows():
        s = set(r["comment_ids"])
        if not s:
            continue
        if len(s & decoy) / len(s) >= PURITY:
            decoy_ranks.append(int(r["rank"]))
            kind = Counter(decoy_kind[i] for i in s & decoy).most_common(1)[0][0]
            decoy_hits.setdefault(kind, []).append(int(r["rank"]))
        if len(s & planted) / len(s) < PURITY:
            continue
        relevant_ranks.append(int(r["rank"]))
        for i, t in enumerate(truth):
            if len(s & t) / len(t) >= COVERAGE:
                found_rank.setdefault(i, int(r["rank"]))

    # k 기본값: 잡힌 바이럴 군집 수 (R-precision). 점수가 완벽하면 상위 k가 모두 바이럴이고 함정은 0개
    k = k or max(1, len(relevant_ranks))
    total = Counter(levels)
    out = {"k": k, "n_planted": len(truth), "n_detected": len(result)}
    for lv in ("easy", "medium", "hard"):
        n = total.get(lv, 0)
        out[f"recall_{lv}"] = sum(1 for i, rk in found_rank.items() if levels[i] == lv and rk <= k) / n if n else float("nan")
    out["recall_at_k"] = sum(1 for rk in found_rank.values() if rk <= k) / len(truth) if truth else float("nan")
    out["recall_any"] = len(found_rank) / len(truth) if truth else float("nan")
    out["precision_at_k"] = sum(1 for rk in relevant_ranks if rk <= k) / k if k else float("nan")
    rel = sorted(relevant_ranks)
    terms = [sum(1 for r in rel if r <= rk) / rk for rk in found_rank.values()]
    out["average_precision"] = sum(terms) / len(truth) if truth else float("nan")
    out["decoys_in_top_k"] = sum(1 for rk in decoy_ranks if rk <= k)
    for kind in ("text", "account", "time"):
        out[f"decoys_{kind}_in_top_k"] = sum(1 for rk in decoy_hits.get(kind, []) if rk <= k)
    out["best_decoy_rank"] = min(decoy_ranks) if decoy_ranks else None
    return out
