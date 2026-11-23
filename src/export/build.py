"""탐지 결과를 조사관 화면(의심 후보 목록 + 근거 카드)에 넣을 형태로 바꾼다.

화면 구성(Figma)과 파일 대응
- 의심 후보 목록 (스코어 순)          → candidates.csv, candidates.json
- 근거 카드
  - 관계 그래프 (계정-댓글-영상)       → clusters/<id>.json 의 graph
  - 시간 동시성 타임라인               → clusters/<id>.json 의 timeline
  - 문장 유사도 비교                   → clusters/<id>.json 의 similar_pairs
  - 신호별 점수                        → clusters/<id>.json 의 signals
  - CSV 내보내기 (댓글 원문 목록)      → comments.csv

계정 ID는 가명(ch_…) 그대로 두고, 화면에는 군집 안 번호(계정 1, 계정 2…)로 보여준다.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.feature_extraction.text import TfidfVectorizer

from src.detector.detect import Params, prepare
from src.detector.products import ProductMatcher

SIGNALS = {"account": "계정", "text": "문장", "time": "시간"}


def _iso(t) -> str | None:
    return None if pd.isna(t) else pd.Timestamp(t).tz_convert("UTC").isoformat()


def _video_url(video_id: str) -> str:
    return f"https://www.youtube.com/watch?v={video_id}"


def cluster_card(r: pd.Series, c: pd.DataFrame, videos: pd.DataFrame, channels: pd.DataFrame | None, p: Params,
                 matcher: ProductMatcher | None = None) -> dict:
    """군집 하나의 근거 카드 데이터."""
    rows = c[c["comment_id"].isin(r["comment_ids"])].sort_values("published_at")
    acc_label = {a: f"계정 {i + 1}" for i, a in enumerate(dict.fromkeys(rows["author_channel_id"]))}
    vid_order = list(dict.fromkeys(rows["video_id"]))
    vid_label = {v: f"영상 {chr(97 + i) if i < 26 else i + 1}" for i, v in enumerate(vid_order)}
    vinfo = videos.set_index("video_id")
    upload = pd.to_datetime(vinfo["published_at"], utc=True)
    created = (
        pd.to_datetime(channels.set_index("channel_id")["published_at"], utc=True) if channels is not None else pd.Series(dtype="datetime64[ns, UTC]")
    )
    parent_author = c.set_index("comment_id")["author_channel_id"]
    redact = matcher.redact if matcher else (lambda t: t)

    comments = []
    for _, x in rows.iterrows():
        up = upload.get(x["video_id"])
        comments.append(
            dict(
                comment_id=x["comment_id"],
                account=acc_label[x["author_channel_id"]],
                video=vid_label[x["video_id"]],
                published_at=_iso(x["published_at"]),
                hours_after_upload=None if up is None else round((x["published_at"] - up).total_seconds() / 3600, 2),
                text=x["text"],
                text_redacted=redact(x["text"]),
                masked=x["masked"],
                structure=bool(x["structure"]),
                is_reply=pd.notna(x.get("parent_comment_id")),
                like_count=None if pd.isna(x.get("like_count")) else int(x["like_count"]),
            )
        )

    # 관계 그래프: 계정 노드, 영상 노드, 계정→영상(댓글 수), 계정→계정(답글)
    acc_videos = rows.groupby("author_channel_id")["video_id"].nunique()
    pid = r["product_id"]
    mine = c[c["author_channel_id"].isin(acc_label) & c["product_id"].notna()]
    repeat = {}
    for a, g in mine.groupby("author_channel_id"):  # 계정 신호와 같은 기준 (전체 데이터에서 이 제품 반복 + 집중)
        this = g[g["product_id"] == pid]
        repeat[a] = bool(this["video_id"].nunique() >= p.repeat_min_videos and len(this) / len(g) >= p.concentration)
    nodes = []
    for a, lab in acc_label.items():
        age = None
        if a in created.index and pd.notna(created[a]):
            age = int((rows.loc[rows["author_channel_id"] == a, "published_at"].min() - created[a]).days)
        nodes.append(dict(id=lab, type="account", n_videos_in_cluster=int(acc_videos[a]), repeat_focused=repeat.get(a, False),
                          account_age_days=age))
    for v in vid_order:
        nodes.append(
            dict(
                id=vid_label[v],
                type="video",
                video_id=v,
                title=str(vinfo.at[v, "title"]) if v in vinfo.index and "title" in vinfo else None,
                url=_video_url(v),
                uploaded_at=_iso(upload.get(v)),
            )
        )
    edges = [
        dict(source=acc_label[a], target=vid_label[v], type="comment", count=int(n))
        for (a, v), n in rows.groupby(["author_channel_id", "video_id"]).size().items()
    ]
    for _, x in rows[rows["parent_comment_id"].notna()].iterrows():
        pa = parent_author.get(x["parent_comment_id"])
        if pa in acc_label and pa != x["author_channel_id"]:
            edges.append(dict(source=acc_label[x["author_channel_id"]], target=acc_label[pa], type="reply", count=1))

    # 시간 타임라인: 영상별로 업로드 후 몇 시간에 달렸는지 + 그 영상 전체 댓글의 기준선
    timeline = []
    for v in vid_order:
        up = upload.get(v)
        g = rows[rows["video_id"] == v]
        allv = c[c["video_id"] == v]
        base = None
        if up is not None and len(allv):
            base = float(((allv["published_at"] - up).dt.total_seconds() <= p.early_hours * 3600).mean())
        timeline.append(
            dict(
                video=vid_label[v],
                uploaded_at=_iso(up),
                video_early_share=base,
                points=[
                    dict(account=acc_label[x["author_channel_id"]], hours_after_upload=None if up is None else round((x["published_at"] - up).total_seconds() / 3600, 2))
                    for _, x in g.iterrows()
                ],
            )
        )

    # 문장 유사도 비교: 서로 다른 계정끼리 가장 비슷한 쌍
    pairs = []
    if len(rows) >= 2:
        X = TfidfVectorizer(analyzer="char", ngram_range=p.ngram_range).fit_transform(rows["masked"])
        sim = (X @ X.T).toarray()
        authors = rows["author_channel_id"].to_numpy()
        ii, jj = np.triu_indices(len(rows), 1)
        keep = authors[ii] != authors[jj]
        order = np.argsort(-sim[ii[keep], jj[keep]])[:5]
        texts, masked = rows["text"].to_numpy(), rows["masked"].to_numpy()
        for o in order:
            i, j = ii[keep][o], jj[keep][o]
            pairs.append(
                dict(
                    similarity=round(float(sim[i, j]), 3),
                    a=dict(account=acc_label[authors[i]], text=texts[i], text_redacted=redact(texts[i]), masked=masked[i]),
                    b=dict(account=acc_label[authors[j]], text=texts[j], text_redacted=redact(texts[j]), masked=masked[j]),
                )
            )

    return dict(
        cluster_id=r["cluster_id"],
        rank=int(r["rank"]),
        product_id=r["product_id"],
        product=r["product"],
        awareness_tier=r["awareness_tier"],
        suspicion_score=round(float(r["suspicion_score"]), 3),
        signals_met=int(r["signals_met"]),
        summary=dict(
            n_comments=int(r["n_comments"]),
            n_accounts=int(r["n_accounts"]),
            n_videos=int(r["n_videos"]),
            first_at=_iso(rows["published_at"].min()),
            last_at=_iso(rows["published_at"].max()),
        ),
        signals={
            s: dict(label=lab, score=round(float(r[f"{s}_score"]), 3), met=bool(r[f"{s}_met"]), evidence=r[f"{s}_evidence"])
            for s, lab in SIGNALS.items()
        },
        graph=dict(nodes=nodes, edges=edges),
        timeline=timeline,
        similar_pairs=pairs,
        comments=comments,
    )


def export(
    result: pd.DataFrame,
    videos: pd.DataFrame,
    comments: pd.DataFrame,
    matcher: ProductMatcher,
    out: str | Path,
    channels: pd.DataFrame | None = None,
    top: int | None = None,
    params: Params | None = None,
) -> dict:
    """result: detect() 결과(점수 순). top: 상위 몇 개 군집만 내보낼지 (기본 전체)."""
    p = params or Params()
    out = Path(out)
    (out / "clusters").mkdir(parents=True, exist_ok=True)
    res = result if top is None else result.head(top)
    c = prepare(comments, matcher)

    cards = [cluster_card(r, c, videos, channels, p, matcher) for _, r in res.iterrows()]
    for card in cards:
        (out / "clusters" / f"{card['cluster_id']}.json").write_text(json.dumps(card, ensure_ascii=False, indent=2), encoding="utf-8")

    cand = pd.DataFrame(
        [
            dict(
                rank=k["rank"],
                cluster_id=k["cluster_id"],
                product=k["product"],
                awareness_tier=k["awareness_tier"],
                suspicion_score=k["suspicion_score"],
                signals_met=k["signals_met"],
                n_comments=k["summary"]["n_comments"],
                n_accounts=k["summary"]["n_accounts"],
                n_videos=k["summary"]["n_videos"],
                first_at=k["summary"]["first_at"],
                last_at=k["summary"]["last_at"],
                **{f"{s}_score": v["score"] for s, v in k["signals"].items()},
                **{f"{s}_evidence": v["evidence"] for s, v in k["signals"].items()},
            )
            for k in cards
        ]
    )
    cand.to_csv(out / "candidates.csv", index=False, encoding="utf-8-sig")
    (out / "candidates.json").write_text(cand.to_json(orient="records", force_ascii=False, indent=2), encoding="utf-8")

    vinfo = videos.set_index("video_id")
    rows = []
    for k in cards:
        vids = {n["id"]: n for n in k["graph"]["nodes"] if n["type"] == "video"}
        for m in k["comments"]:
            v = vids[m["video"]]
            rows.append(
                dict(
                    rank=k["rank"],
                    cluster_id=k["cluster_id"],
                    product=k["product"],
                    account=m["account"],
                    video_title=v["title"],
                    video_url=v["url"],
                    published_at=m["published_at"],
                    hours_after_upload=m["hours_after_upload"],
                    is_reply=m["is_reply"],
                    like_count=m["like_count"],
                    text=m["text"],
                )
            )
    pd.DataFrame(rows).to_csv(out / "comments.csv", index=False, encoding="utf-8-sig")
    return dict(n_clusters=len(cards), out=str(out))
