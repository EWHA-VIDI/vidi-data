"""탐지기 v0: 군집 만들기 → 계정·문장·시간 신호 → 의심 점수.

입력은 공통 규격 v1 표(videos, comments). 합성 데이터와 실제 수집 데이터를 같은 코드로 돌린다.
각 신호는 군집별 점수(0~1)와 충족 여부, 근거 문장을 따로 낸다.
점수는 마지막에 가중합으로만 합치므로, 신호 하나를 빼는 실험(어블레이션)은 가중치를 0으로 두면 된다.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd
from sklearn.feature_extraction.text import TfidfVectorizer

from .products import ProductMatcher
from .text import has_structure, mask


@dataclass
class Params:
    # 군집 만들기
    sim_threshold: float = 0.4  # 틀 유사도(코사인) 이 이상이면 같은 군집 후보로 연결
    ngram_range: tuple[int, int] = (2, 4)
    min_comments: int = 5  # 03 문서 P1 (임시값)
    min_accounts: int = 3  # 03 문서 P2 (임시값)
    # 계정 신호 (03 문서 4.2)
    repeat_min_videos: int = 2
    concentration: float = 0.5
    repeat_accounts_needed: int = 2
    # 문장 신호 (03 문서 4.3)
    structure_share: float = 0.5
    near_dup_sim: float = 0.8
    near_dup_accounts: int = 3
    # 띄우는 군집만 본다 (03 문서 3장 순서 3: 깎아내리거나 무관한 군집은 범위 밖)
    min_promo_share: float = 0.5  # 군집 댓글 중 개선 표현(E)이 있는 비율
    # 시간 신호 (03 문서 4.4)
    window_min: int = 60
    window_count: int = 3
    window_lift: float = 2.0
    early_hours: float = 6.0
    # 점수
    weights: dict[str, float] = field(default_factory=lambda: {"account": 0.4, "text": 0.35, "time": 0.25})


def prepare(comments: pd.DataFrame, matcher: ProductMatcher) -> pd.DataFrame:
    """댓글마다 대표 제품, 가려진 문장(틀), 구조 여부를 붙인다."""
    c = comments.reset_index(drop=True)  # 군집은 행 번호로 댓글을 찾으므로 번호가 겹치면 안 된다
    found = [matcher.find(t) for t in c["text"].astype(str)]
    c["product_id"] = [matcher.primary(m) for m in found]
    c["masked"] = [mask(t, m) for t, m in zip(c["text"].astype(str), found)]
    c["structure"] = c["masked"].map(has_structure)
    c["published_at"] = pd.to_datetime(c["published_at"], utc=True)
    return c


def _components(n: int, edges: np.ndarray) -> list[list[int]]:
    parent = list(range(n))

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for a, b in edges:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[ra] = rb
    groups: dict[int, list[int]] = {}
    for i in range(n):
        groups.setdefault(find(i), []).append(i)
    return list(groups.values())


def build_clusters(c: pd.DataFrame, p: Params) -> list[dict]:
    """같은 제품을 언급한 댓글끼리 틀 유사도로 연결해 군집을 만든다."""
    clusters = []
    # 작성자를 모르는 댓글은 계정을 비교할 수 없어 뺀다. 군집에 들어가지 않으므로 계정·문장 신호에서도 빠진다
    known = c[c["product_id"].notna() & c["author_channel_id"].notna()]
    for pid, g in known.groupby("product_id"):
        if len(g) < p.min_comments:
            continue
        # 제품명만 적힌 댓글(틀이 "P" 한 글자)뿐이면 비교할 글자 조각이 없어 벡터를 만들 수 없다
        if g["masked"].str.len().max() < p.ngram_range[0]:
            continue
        # lowercase=False: 자리표시자 P/C/E(대문자)가 영문 표기의 p/c/e와 섞이지 않게 한다 (normalize에서 이미 소문자로 바꿈)
        vec = TfidfVectorizer(analyzer="char", ngram_range=p.ngram_range, lowercase=False)
        X = vec.fit_transform(g["masked"])
        sim = (X @ X.T).toarray()
        np.fill_diagonal(sim, 0)
        authors = g["author_channel_id"].to_numpy()
        ii, jj = np.where(np.triu(sim >= p.sim_threshold))
        keep = authors[ii] != authors[jj]
        for comp in _components(len(g), np.stack([ii[keep], jj[keep]], axis=1)):
            if len(comp) < p.min_comments:
                continue
            rows = g.iloc[comp]
            if rows["author_channel_id"].nunique() < p.min_accounts:
                continue
            sub = sim[np.ix_(comp, comp)]
            clusters.append(dict(product_id=pid, index=rows.index.to_list(), sim=sub))
    return clusters


def account_signal(rows: pd.DataFrame, c: pd.DataFrame, pid: str, p: Params) -> dict:
    """반복 집중 계정: 이 제품을 서로 다른 영상 2개 이상에서 언급(A1) + 제품 언급 중 이 제품 비율 50% 이상(A2)."""
    accounts = rows["author_channel_id"].unique()
    mine = c[c["author_channel_id"].isin(accounts) & c["product_id"].notna()]
    repeat = 0
    for acc, g in mine.groupby("author_channel_id"):
        this = g[g["product_id"] == pid]
        if this["video_id"].nunique() >= p.repeat_min_videos and len(this) / len(g) >= p.concentration:
            repeat += 1
    n = len(accounts)
    return dict(
        account_score=repeat / n if n else 0.0,
        account_met=repeat >= p.repeat_accounts_needed,
        account_evidence=f"여러 영상에 반복 등장하고 제품 언급의 {p.concentration:.0%} 이상이 이 제품인 계정 {repeat}개 / {n}개",
    )


def text_signal(rows: pd.DataFrame, sim: np.ndarray, tier: str, p: Params) -> dict:
    """구조 유사(S1)와 거의 같은 표현(S2). 유명 제품은 S1을 인정하지 않는다(R6)."""
    n = len(rows)
    pairs = sim[np.triu_indices(n, 1)]
    mean_sim = float(pairs.mean()) if len(pairs) else 0.0
    structure = float(rows["structure"].mean())
    authors = rows["author_channel_id"].to_numpy()
    ii, jj = np.where(np.triu(sim >= p.near_dup_sim, 1))
    other = authors[ii] != authors[jj]  # 한 계정이 비슷한 댓글을 여러 번 단 경우는 세지 않는다
    ii, jj = ii[other], jj[other]
    dup_accounts = len(set(authors[ii]) | set(authors[jj]))
    s1 = structure >= p.structure_share and tier != "유명"
    s2 = dup_accounts >= p.near_dup_accounts
    # 군집은 이미 틀 유사도로 묶였으므로 유사도 평균은 구분력이 약하다.
    # 대신 '고민→제품→개선' 구조 비율을 점수로 쓰고, 유명 제품은 거의 같은 표현 비율만 쓴다(R6).
    near_dup_share = float((pairs >= p.near_dup_sim).mean()) if len(pairs) else 0.0
    score = structure if tier != "유명" else near_dup_share
    return dict(
        text_score=score,
        text_met=s1 or s2,
        text_evidence=f"틀 유사도 평균 {mean_sim:.2f}, 고민→제품→개선 구조 {structure:.0%}, 거의 같은 표현을 쓴 계정 {dup_accounts}개"
        + (" (유명 제품이라 구조 유사는 인정 안 함)" if tier == "유명" else ""),
    )


def time_signal(rows: pd.DataFrame, c: pd.DataFrame, upload: pd.Series, pid: str, p: Params) -> dict:
    """업로드 후 짧은 창 안에 제품 언급이 몰렸는지(T1)와 영상 전체 비율 대비 배수(T1-비교)."""
    met, best = False, (0, None)
    early_in, early_all_share = [], []
    for vid, g in rows.groupby("video_id"):
        up = upload.get(vid)
        if up is None:
            continue
        allv = c[c["video_id"] == vid]
        rate_video = (allv["product_id"] == pid).mean()
        t = np.sort(((g["published_at"] - up).dt.total_seconds() / 60).to_numpy())
        tall = ((allv["published_at"] - up).dt.total_seconds() / 60).to_numpy()
        # 최초 공개 영상은 업로드 전에도 댓글이 달린다. "업로드 후" 신호이므로 음수 시차는 세지 않는다
        for start in t[t >= 0]:
            cnt = int(((t >= start) & (t < start + p.window_min)).sum())
            if cnt > best[0]:
                best = (cnt, start)
            if cnt >= p.window_count:
                total = int(((tall >= start) & (tall < start + p.window_min)).sum())
                if total and cnt / total >= p.window_lift * rate_video:
                    met = True
        early_in.extend((t >= 0) & (t <= p.early_hours * 60))
        early_all_share.append(((tall >= 0) & (tall <= p.early_hours * 60)).mean())
    share = float(np.mean(early_in)) if early_in else 0.0
    base = float(np.mean(early_all_share)) if early_all_share else 0.0
    lift = share / base if base else 0.0
    score = float(np.clip((lift - 1) / 4, 0, 1))  # 업로드 후 6시간 비율이 영상 평균의 5배면 1
    cnt, start = best
    ev = f"업로드 후 {p.early_hours:.0f}시간 안 비율 {share:.0%} (영상 평균 {base:.0%})"
    if start is not None:
        ev += f", 최대 {p.window_min}분 창 안 언급 {cnt}건 (업로드 후 {start / 60:.1f}시간)"
    return dict(time_score=score, time_met=met, time_evidence=ev)


def detect(videos: pd.DataFrame, comments: pd.DataFrame, matcher: ProductMatcher, p: Params | None = None) -> pd.DataFrame:
    """군집별 신호·점수 표. 점수 높은 순."""
    p = p or Params()
    c = prepare(comments, matcher)
    return score_clusters(build_clusters(c, p), c, videos, matcher, p)


def score_clusters(clusters: list[dict], c: pd.DataFrame, videos: pd.DataFrame, matcher: ProductMatcher, p: Params) -> pd.DataFrame:
    """build_clusters() 결과에 신호·점수를 붙인다. c는 prepare() 결과다."""
    upload = pd.to_datetime(videos.set_index("video_id")["published_at"], utc=True)
    out = []
    for k in clusters:
        rows = c.loc[k["index"]]
        promo = float(rows["masked"].str.contains("E").mean())
        if promo < p.min_promo_share:
            continue
        pid = k["product_id"]
        info = matcher.products[pid]
        rec = dict(
            product_id=pid,
            product=info.name,
            awareness_tier=info.tier,
            n_comments=len(rows),
            n_accounts=rows["author_channel_id"].nunique(),
            n_videos=rows["video_id"].nunique(),
            promo_share=promo,
            comment_ids=rows["comment_id"].to_list(),
            account_ids=rows["author_channel_id"].unique().tolist(),
            sim=k["sim"],  # comment_ids 순서의 틀 유사도 행렬. 근거 카드가 같은 값을 쓰도록 넘긴다
        )
        rec.update(account_signal(rows, c, pid, p))
        rec.update(text_signal(rows, k["sim"], info.tier, p))
        rec.update(time_signal(rows, c, upload, pid, p))
        out.append(rec)
    df = pd.DataFrame(out)
    if df.empty:
        return df
    return score(df, p.weights)


def score(df: pd.DataFrame, weights: dict[str, float]) -> pd.DataFrame:
    """신호 점수 가중합. 가중치 합으로 나눠 0~1로 맞춘다."""
    df = df.copy()
    total = sum(weights.values()) or 1.0
    df["suspicion_score"] = sum(df[f"{s}_score"] * w for s, w in weights.items()) / total
    df["signals_met"] = df[["account_met", "text_met", "time_met"]].sum(axis=1)
    df = df.sort_values(["suspicion_score", "n_comments"], ascending=False).reset_index(drop=True)
    df.insert(0, "cluster_id", [f"C{i + 1:03d}" for i in range(len(df))])
    df["rank"] = range(1, len(df) + 1)
    return df
