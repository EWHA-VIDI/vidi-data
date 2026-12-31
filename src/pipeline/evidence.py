"""점수 결과를 웹 화면용 증거 JSON으로 바꾼다. 형식은 docs/data/evidence-v1.md와 resources/evidence-v1.schema.json.

라벨·공통 표현·시간대·법령 매칭 규칙은 vidi-backend의 증거 상세 API(VIDI-117, 118)와 같게 맞춘다.
candidates.json과 evidence/에는 채널 ID를 넣지 않는다. 가명 채널 ID는 DB 적재용 rows.json에만 있다.
"""

from __future__ import annotations

import json
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pandas as pd
import regex
from jsonschema import Draft202012Validator

from src.detector import Params

SCHEMA_VERSION = "v1"
SCHEMA_PATH = Path(__file__).resolve().parents[2] / "resources/evidence-v1.schema.json"
BUCKET_HOURS = 1
MAX_EXPRESSIONS = 5
# JSON의 신호 이름: (탐지기 신호 이름, BE cluster_signal.signal_type)
SIGNALS = {"account": ("account", "CROSS_VIDEO"), "sentence": ("text", "TEXT_SIMILARITY"), "time": ("time", "TIME_SYNC")}

# BE와 같은 파일을 읽으므로 Java 정규식 문법(길이가 정해지지 않은 후방 탐색)을 지원하는 regex를 쓴다
WORD = regex.compile(r"[\p{L}\p{N}]+")
SENTENCE = regex.compile(r"[^.!?\n]+[.!?]*")


def _validator(name: str) -> Draft202012Validator:
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    return Draft202012Validator({**schema, "$ref": f"#/$defs/{name}"})


def _write(path: Path, value: dict, validator: Draft202012Validator) -> None:
    error = next(validator.iter_errors(value), None)
    if error:
        # 메시지에는 댓글 원문이 들어갈 수 있어 위치만 남긴다
        raise ValueError(f"{path.name}이 증거 JSON 스키마와 다릅니다: {error.json_path} ({error.validator})")
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def _iso(value) -> str | None:
    if pd.isna(value):
        return None
    return pd.Timestamp(value).tz_convert("UTC").strftime("%Y-%m-%dT%H:%M:%SZ")


def _int(value) -> int | None:
    return None if pd.isna(value) else int(value)


def _text(value) -> str | None:
    return None if pd.isna(value) else str(value)


def _share(early: pd.Series) -> float | None:
    return round(float(early.mean()), 2) if len(early) else None


def account_label(index: int) -> str:
    """0부터 계정 A, …, 계정 Z, 계정 AA 순서."""
    letters = ""
    while index >= 0:
        letters = chr(ord("A") + index % 26) + letters
        index = index // 26 - 1
    return f"계정 {letters}"


def common_expressions(texts: dict[str, str], authors: dict[str, str]) -> dict[str, list[dict]]:
    """댓글 ID별 공통 표현 위치. 다른 계정 댓글에도 똑같이 나온, 연속한 두 단어 이상. 위치는 UTF-16 기준이다."""
    phrases, users = {}, defaultdict(set)
    for cid, text in texts.items():
        words = list(WORD.finditer(text))
        phrases[cid] = [((a.group().lower(), b.group().lower()), a.start(), b.end()) for a, b in zip(words, words[1:])]
        for key, _, _ in phrases[cid]:
            users[key].add(authors[cid])
    result = {}
    for cid, found in phrases.items():
        merged: list[list[int]] = []
        for key, start, end in found:
            if users[key] == {authors[cid]}:
                continue
            if merged and start < merged[-1][1]:
                merged[-1][1] = end
            else:
                merged.append([start, end])
        utf16 = lambda i: len(texts[cid][:i].encode("utf-16-le")) // 2  # noqa: B023, E731
        result[cid] = [{"start": utf16(a), "end": utf16(b)} for a, b in merged]
    return result


def find_expression(rule: dict, text: str) -> str | None:
    """댓글에서 처음 일치한 표현. 제외 규칙에 걸린 문장은 건너뛴다."""
    for sentence in SENTENCE.findall(text):
        if rule["exclusion"] and regex.search(rule["exclusion"], sentence):
            continue
        if match := regex.search(rule["pattern"], sentence):
            return match.group()
    return None


def related_laws(rows: pd.DataFrame, laws: dict) -> dict:
    """관련 표현과 참고 조항. rows는 작성 시각순이다. 위법 여부를 판정하지 않고 점수에도 쓰지 않는다."""
    matches = []
    for rule in laws["rules"]:
        found = [(find_expression(rule, t), cid) for t, cid in zip(rows["text"], rows["comment_id"])]
        found = [(text, cid) for text, cid in found if text]
        if not found:
            continue
        first: dict[str, str] = {}
        for text, cid in found:
            first.setdefault(text, cid)
        expressions = [{"text": t, "commentId": c} for t, c in list(first.items())[:MAX_EXPRESSIONS]]
        matches.append({"type": rule["type"], "count": len(found), "law": rule["law"], "expressions": expressions})
    matches.sort(key=lambda m: -m["count"])
    return {"matches": matches, "commonLaws": laws["commonLaws"]}


def _signals(candidate: pd.Series, params: Params) -> dict:
    total = sum(params.weights.values()) or 1.0
    result = {}
    for name, (key, signal_type) in SIGNALS.items():
        value = float(candidate[f"{key}_score"])
        result[name] = {
            "signalType": signal_type,
            "value": round(value, 4),
            "contribution": round(value * params.weights.get(key, 0) / total, 4),
            "met": bool(candidate[f"{key}_met"]),
            "evidences": [candidate[f"{key}_evidence"]],
        }
    return result


def _comment_similarity(ids: list[str], authors: dict[str, str], sim: np.ndarray) -> dict[str, float | None]:
    """댓글마다 군집 안 다른 계정 댓글과의 가장 높은 틀 유사도."""
    who = np.array([authors[i] for i in ids])
    other = np.where(who[:, None] != who[None, :], sim, -1.0).max(axis=1)
    return {cid: round(min(float(v), 1.0), 2) if v >= 0 else None for cid, v in zip(ids, other)}


def build_evidence(
    run_id: str, candidate: pd.Series, sim: np.ndarray, comments: pd.DataFrame, clustered: set[str], created: pd.Series, laws: dict, params: Params
) -> dict:
    """후보 하나의 증거. comments에는 uploaded_at, title, since_upload(업로드 후 경과, 게시 전이면 음수),
    elapsed(화면에 보일 경과, 0 이상)가 붙어 있다."""
    ids = list(candidate["comment_ids"])
    rows = comments[comments["comment_id"].isin(ids)].sort_values(["published_at", "comment_id"])
    authors = dict(zip(rows["comment_id"], rows["author_channel_id"]))
    label = {a: account_label(i) for i, a in enumerate(dict.fromkeys(rows["author_channel_id"]))}

    per_video = rows.groupby("video_id")["author_channel_id"].nunique()
    videos = sorted(per_video.items(), key=lambda v: (-v[1], v[0]))
    video_label = {vid: f"V{i + 1}" for i, (vid, _) in enumerate(videos)}
    titles = dict(zip(rows["video_id"], rows["title"]))
    edges = rows.groupby(["author_channel_id", "video_id"]).size()

    similarity = _comment_similarity(ids, authors, sim)
    expressions = common_expressions(dict(zip(rows["comment_id"], rows["text"])), authors)

    # 탐지기의 시간 신호처럼 게시 전 댓글은 집중 구간 비율에 세지 않는다
    zero, early = pd.Timedelta(0), pd.Timedelta(hours=params.early_hours)
    buckets = (rows["elapsed"] // pd.Timedelta(hours=BUCKET_HOURS) * BUCKET_HOURS).value_counts().sort_index()
    ordinary = comments[(comments["product_id"] == candidate["product_id"]) & ~comments["comment_id"].isin(clustered)]

    accounts = []
    for channel, name in label.items():
        mine = rows[rows["author_channel_id"] == channel]
        since = created.get(channel)
        accounts.append(
            {
                "accountLabel": name,
                "accountAgeDays": None if pd.isna(since) else max((mine["published_at"].min() - since).days, 0),
                "commentCount": len(mine),
                "videoCount": int(mine["video_id"].nunique()),
            }
        )
    accounts.sort(key=lambda a: -a["commentCount"])

    return {
        "schemaVersion": SCHEMA_VERSION,
        "runId": run_id,
        "candidateKey": candidate["cluster_id"],
        "productId": candidate["product_id"],
        "productName": candidate["product"],
        "signals": _signals(candidate, params),
        "graph": {
            "videos": [{"label": video_label[v], "videoId": v, "title": titles[v], "accountCount": int(n)} for v, n in videos],
            "edges": [
                {"accountLabel": a, "videoLabel": v, "commentCount": n}
                for a, v, n in sorted(
                    ((label[c], video_label[v], int(n)) for (c, v), n in edges.items()),
                    key=lambda e: (len(e[0]), e[0], len(e[1]), e[1]),
                )
            ],
        },
        "comments": [
            {
                "commentId": x.comment_id,
                "accountLabel": label[x.author_channel_id],
                "videoLabel": video_label[x.video_id],
                "minutesAfterUpload": int(x.elapsed.total_seconds() // 60),
                "similarity": similarity[x.comment_id],
                "text": x.text,
                "commonExpressions": expressions[x.comment_id],
            }
            for x in rows.sort_values(["elapsed", "comment_id"]).itertuples()
        ],
        "timeline": {
            "bucketHours": BUCKET_HOURS,
            "buckets": [{"fromHour": int(h), "commentCount": int(n)} for h, n in buckets.items()],
            "earlyWindowHours": params.early_hours,
            "earlyShare": _share(rows["since_upload"].between(zero, early)),
            "baselineEarlyShare": _share(ordinary["since_upload"].between(zero, early)),
        },
        "accounts": accounts,
        "laws": related_laws(rows, laws),
    }


def _load_rows(run_id: str, comments: pd.DataFrame, videos: pd.DataFrame, channels: pd.DataFrame, clustered: set[str]) -> dict:
    """BE의 video, channel_account, comment 표에 넣을 행. 후보 군집에 든 댓글과 그 영상·채널만 담는다."""
    rows = comments[comments["comment_id"].isin(clustered)].sort_values("comment_id")
    used = videos[videos["video_id"].isin(rows["video_id"])].sort_values("video_id")
    ids = set(rows["author_channel_id"]) | set(used["channel_id"])
    return {
        "schemaVersion": SCHEMA_VERSION,
        "runId": run_id,
        "videos": [
            {
                "videoId": v.video_id,
                "uploaderChannelId": v.channel_id,
                "title": v.title,
                "publishedAt": _iso(v.published_at),
                "commentCount": _int(v.comment_count),
                "collectedAt": _iso(v.collected_at),
            }
            for v in used.itertuples()
        ],
        "channels": [
            {
                "channelId": c.channel_id,
                "publishedAt": _iso(c.published_at),
                "subscriberCount": _int(c.subscriber_count),
                "collectedAt": _iso(c.collected_at),
            }
            for c in channels[channels["channel_id"].isin(ids)].sort_values("channel_id").itertuples()
        ],
        "comments": [
            {
                "commentId": c.comment_id,
                "videoId": c.video_id,
                "authorChannelId": c.author_channel_id,
                "parentCommentId": _text(c.parent_comment_id),
                "text": c.text,
                "likeCount": _int(c.like_count),
                "publishedAt": _iso(c.published_at),
                "collectedAt": _iso(c.collected_at),
            }
            for c in rows.itertuples()
        ],
    }


def build_output(
    out: Path,
    *,
    run_id: str,
    source: dict,
    candidates: pd.DataFrame,
    similarity: dict[str, np.ndarray],
    comments: pd.DataFrame,
    videos: pd.DataFrame,
    channels: pd.DataFrame,
    laws: dict,
    params: Params,
) -> dict:
    """candidates.json, evidence/<candidateKey>.json, rows.json을 쓴다. 스키마와 다르면 멈춘다."""
    comments = comments.merge(
        videos[["video_id", "title", "published_at"]].rename(columns={"published_at": "uploaded_at"}), on="video_id", validate="many_to_one"
    )
    comments["since_upload"] = comments["published_at"] - comments["uploaded_at"]
    # 최초 공개 영상은 게시 전에 댓글이 달릴 수 있어 화면에는 0으로 보인다
    comments["elapsed"] = comments["since_upload"].clip(lower=pd.Timedelta(0))
    created = channels.set_index("channel_id")["published_at"]
    clustered = {cid for ids in candidates.get("comment_ids", []) for cid in ids}

    (out / "evidence").mkdir()
    validator, summaries = _validator("evidence"), []
    for _, candidate in candidates.iterrows():
        key = candidate["cluster_id"]
        evidence = build_evidence(run_id, candidate, similarity[key], comments, clustered, created, laws, params)
        _write(out / "evidence" / f"{key}.json", evidence, validator)
        summaries.append(
            {
                "candidateKey": key,
                "rank": int(candidate["rank"]),
                "productId": candidate["product_id"],
                "productName": candidate["product"],
                "suspicionScore": round(float(candidate["suspicion_score"]), 4),
                "accountCount": int(candidate["n_accounts"]),
                "commentCount": int(candidate["n_comments"]),
                "videoCount": int(candidate["n_videos"]),
                "commentIds": list(candidate["comment_ids"]),
                "evidenceFile": f"evidence/{key}.json",
            }
        )
    _write(
        out / "candidates.json",
        {
            "schemaVersion": SCHEMA_VERSION,
            "runId": run_id,
            "sourceKind": source["source_kind"],
            "generatedAt": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "expiresAt": source["expires_at"],
            "targetVideoCount": len(videos),
            "targetCommentCount": len(comments),
            "candidates": summaries,
        },
        _validator("candidates"),
    )
    _write(out / "rows.json", _load_rows(run_id, comments, videos, channels, clustered), _validator("rows"))
    return {"candidates": len(summaries), "comments": len(clustered)}
