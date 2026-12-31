"""VIDI 합성 군집 생성기.

실제 수집 데이터와 같은 모양(공통 규격 v1)의 videos / channels / comments 표를 만들고,
그 안에 "조직적 바이럴" 군집을 정답(labels)과 함께 심는다.

- generate(): 배경(일반 댓글)부터 전부 합성으로 만든다. 승인 전에도 쓸 수 있다.
- inject():  이미 있는 표(실제 수집 데이터 등)에 군집만 심는다.

정답은 labels.json에만 남기고 데이터 파일에는 넣지 않는다.
탐지 파이프라인은 데이터 파일만 읽고, 평가할 때만 labels.json과 맞춰 본다.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import random
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from itertools import islice
from pathlib import Path

import numpy as np
import pandas as pd

from . import text as T
from .products import Product

SCHEMA_VERSION = "v1"

# 공통 규격 v1 컬럼 (VIDI-45)
VIDEO_COLS = [
    "video_id",
    "channel_id",
    "title",
    "description",
    "published_at",
    "duration_seconds",
    "view_count",
    "like_count",
    "comment_count",
    "collected_at",
]
CHANNEL_COLS = ["channel_id", "published_at", "subscriber_count", "video_count", "view_count", "collected_at"]
COMMENT_COLS = [
    "comment_id",
    "video_id",
    "author_channel_id",
    "parent_comment_id",
    "text",
    "published_at",
    "updated_at",
    "like_count",
    "reply_count",
    "collected_at",
]
TIME_COLS = {
    "videos": ["published_at", "collected_at"],
    "channels": ["published_at", "collected_at"],
    "comments": ["published_at", "updated_at", "collected_at"],
}
INT_COLS = {
    "videos": ["duration_seconds", "view_count", "like_count", "comment_count"],
    "channels": ["subscriber_count", "video_count", "view_count"],
    "comments": ["like_count", "reply_count"],
}

# 난이도별 군집 특성
#   accounts: 계정 수, videos: 영상 수, hours: 업로드 후 몇 시간 안에 다는지,
#   fresh_ratio: 최근 생성 계정 비율, variation: 문장 변형 정도, reply_ratio: 서로 맞장구 답글 비율
DIFFICULTY = {
    "easy": dict(accounts=(8, 15), videos=(4, 8), hours=(0.2, 3), fresh_ratio=0.9, variation=0.2, reply_ratio=0.3),
    "medium": dict(accounts=(5, 10), videos=(3, 6), hours=(0.5, 12), fresh_ratio=0.6, variation=0.5, reply_ratio=0.15),
    "hard": dict(accounts=(3, 6), videos=(2, 4), hours=(1, 48), fresh_ratio=0.3, variation=0.8, reply_ratio=0.05),
}

# 키가 없을 때 쓰는 합성 전용 키. 실제 데이터에는 절대 쓰지 않는다.
SYNTHETIC_KEY = "vidi-synthetic-only"


@dataclass
class Config:
    seed: int = 42
    start: datetime = datetime(2026, 10, 1, tzinfo=timezone.utc)
    collected_at: datetime | None = None  # 없으면 마지막 업로드 + 14일
    # 배경 데이터 (generate에서만 사용)
    n_videos: int = 40
    upload_span_days: int = 14
    n_organic_accounts: int = 3000
    organic_comments_per_video: tuple[int, int] = (80, 300)
    mention_ratio: float = 0.35  # 일반 댓글 중 제품을 언급하는 비율
    genuine_review_ratio: float = 0.25  # 제품 언급 일반 댓글 중 자연스러운 후기 비율 (오탐 배경)
    # 진짜 팬 계정: 좋아하는 제품 하나를 여러 영상에서 계속 언급하는 일반 계정 (계정 신호의 오탐 배경)
    loyal_ratio: float = 0.03  # 일반 계정 중 팬 계정 비율
    loyal_pick: float = 0.12  # 일반 댓글 작성자가 팬 계정일 확률
    loyal_favorite: float = 0.7  # 팬 계정이 제품을 언급할 때 좋아하는 제품일 확률
    organic_reply_ratio: float = 0.15
    organic_fresh_ratio: float = 0.1  # 일반 계정 중 최근(3~60일) 생성 계정 비율
    edited_ratio: float = 0.03  # 수정된 댓글 비율 (updated_at)
    # 오탐 함정: 유명 제품을 자연스럽게 칭찬하는 댓글 묶음 (labels.decoys)
    n_decoys: int = 4
    # 심을 군집
    n_campaigns: int = 12
    difficulty_mix: dict[str, float] = field(default_factory=lambda: {"easy": 0.4, "medium": 0.4, "hard": 0.2})
    balanced: bool = False  # True면 difficulty_mix 대신 easy/medium/hard를 같은 수로 나눔 (평가용)
    planted_tiers: tuple[str, ...] = ("중간", "저언급")
    # 저장 옵션
    pseudonym_key: str | None = None  # 없으면 SYNTHETIC_KEY
    pseudonym_key_version: str = "synthetic"
    run_id: str | None = None  # 없으면 collected_at 기준 run_YYYYMMDDTHHMMSSZ
    write_csv: bool = False  # 검수용 CSV도 함께 저장


@dataclass
class SyntheticData:
    videos: pd.DataFrame
    channels: pd.DataFrame
    comments: pd.DataFrame
    clusters: list[dict]
    decoys: list[dict]


class _Builder:
    def __init__(self, cfg: Config, products: list[Product]):
        self.cfg = cfg
        self.products = products
        self.rng = random.Random(cfg.seed)
        self.nrng = np.random.default_rng(cfg.seed)
        self.channels: list[dict] = []
        self.comments: list[dict] = []
        self.clusters: list[dict] = []
        self.decoys: list[dict] = []
        self._ids: set[str] = set()
        self.collected_at: datetime | None = cfg.collected_at

    # -- 기본 재료 ---------------------------------------------------------
    def new_id(self, prefix: str, n: int) -> str:
        chars = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_-"
        while True:
            value = prefix + "".join(self.rng.choice(chars) for _ in range(n))
            if value not in self._ids:
                self._ids.add(value)
                return value

    def add_channel(self, published_at: datetime, subscribers: int | None, videos: int | None = None) -> str:
        cid = self.new_id("UC", 22)
        self.channels.append(
            dict(
                channel_id=cid,
                published_at=published_at,
                subscriber_count=subscribers,
                video_count=videos if videos is not None else int(self.nrng.integers(0, 3)),
                view_count=int(self.nrng.integers(0, 500)),
            )
        )
        return cid

    def add_comment(self, video_id, author, text, published_at, likes, parent=None) -> str:
        cid = self.new_id("Ug", 24)
        if parent:
            cid = f"{parent}.{self.new_id('', 22)}"  # YouTube 답글 ID 형식: 부모ID.접미사
        edited = self.rng.random() < self.cfg.edited_ratio
        self.comments.append(
            dict(
                comment_id=cid,
                video_id=video_id,
                author_channel_id=author,
                parent_comment_id=parent,
                text=text,
                published_at=published_at,
                updated_at=published_at + timedelta(hours=self.rng.uniform(0.1, 48)) if edited else None,
                like_count=int(likes),
            )
        )
        return cid

    def organic_created_at(self, ref: datetime) -> datetime:
        """일반 계정 생성일. 일부는 최근 계정이라 '신규 계정 = 바이럴'이 그대로 성립하지 않게 한다."""
        if self.rng.random() < self.cfg.organic_fresh_ratio:
            return ref - timedelta(days=self.rng.randint(3, 60))
        return ref - timedelta(days=int(self.nrng.integers(200, 3000)))

    def commenter_subscribers(self) -> int | None:
        """댓글 작성자 구독자 수. 일반·군집 계정이 같은 분포를 쓴다 (비공개는 null)."""
        return None if self.rng.random() < 0.3 else int(self.nrng.integers(0, 50))

    def pick_product(self, pool: list[Product]) -> Product:
        weights = np.array([p.weight for p in pool])
        return pool[int(self.nrng.choice(len(pool), p=weights / weights.sum()))]

    # -- 배경 --------------------------------------------------------------
    def background(self) -> list[dict]:
        cfg, rng, nrng = self.cfg, self.rng, self.nrng
        videos = []
        for _ in range(cfg.n_videos):
            uploader = self.add_channel(
                cfg.start - timedelta(days=int(nrng.integers(400, 3000))),
                int(nrng.integers(10_000, 2_000_000)),
                videos=int(nrng.integers(50, 800)),
            )
            videos.append(
                dict(
                    video_id=self.new_id("", 11),
                    channel_id=uploader,
                    title="[합성] 스킨케어 리뷰",
                    description=None,
                    published_at=cfg.start + timedelta(hours=rng.uniform(0, 24 * cfg.upload_span_days)),
                    duration_seconds=int(nrng.integers(180, 1500)),
                    view_count=int(nrng.integers(5_000, 500_000)),
                    like_count=int(nrng.integers(100, 10_000)),
                )
            )
        if self.collected_at is None:
            self.collected_at = max(v["published_at"] for v in videos) + timedelta(days=14)

        accounts = [
            self.add_channel(self.organic_created_at(cfg.start), self.commenter_subscribers())
            for _ in range(cfg.n_organic_accounts)
        ]
        n_loyal = int(len(accounts) * cfg.loyal_ratio)
        loyal = {a: self.pick_product(self.products) for a in rng.sample(accounts, n_loyal)} if n_loyal else {}
        loyal_ids = list(loyal)
        for v in videos:
            lo, hi = cfg.organic_comments_per_video
            for _ in range(int(nrng.integers(lo, hi))):
                author = rng.choice(loyal_ids) if loyal_ids and rng.random() < cfg.loyal_pick else rng.choice(accounts)
                fan = author in loyal
                # 제품을 언급할지 먼저 정하고(팬은 한 번 더 기회를 준다) 어떤 제품인지 고른다
                product = None
                if (fan and rng.random() < cfg.mention_ratio * 2) or rng.random() < cfg.mention_ratio:
                    favorite = fan and rng.random() < cfg.loyal_favorite
                    product = loyal[author] if favorite else self.pick_product(self.products)
                at = v["published_at"] + timedelta(hours=float(nrng.exponential(48)))
                if product is not None and (fan or rng.random() < cfg.genuine_review_ratio):
                    body = T.genuine_review(rng, product)
                else:
                    body = T.organic_text(rng, product)
                cid = self.add_comment(v["video_id"], author, body, at, nrng.poisson(2))
                if rng.random() < cfg.organic_reply_ratio:
                    for _ in range(rng.randint(1, 2)):
                        self.add_comment(
                            v["video_id"], rng.choice(accounts), T.organic_reply(rng),
                            at + timedelta(hours=float(nrng.exponential(12))), nrng.poisson(0.5), parent=cid,
                        )
        self._decoys(videos, accounts)
        return videos

    def _decoys(self, videos: list[dict], accounts: list[str]) -> None:
        """오탐 함정: 신호 하나만 바이럴처럼 보이는 자연 댓글 묶음 (종류를 돌아가며 만든다).

        - text: 유명 제품 칭찬. 문장은 비슷하지만 서로 다른 오래된 계정이 시간 차를 두고 단다.
        - account: 단골 팬 몇 명이 여러 영상에 같은 제품 칭찬을 반복한다. 시간은 느슨하다.
        - time: 새 영상 하나에 업로드 직후 여러 계정이 몰린다. 계정은 한 번씩만 나온다.
        """
        famous = [p for p in self.products if p.tier == "유명"] or self.products
        pool = [p for p in self.products if p.tier in self.cfg.planted_tiers] or self.products
        rng, nrng = self.rng, self.nrng
        kinds = ("text", "account", "time")
        for i in range(self.cfg.n_decoys):
            kind = kinds[i % 3]
            ids = []
            templates = rng.sample(T.EFFECT_PRAISE, k=min(3, len(T.EFFECT_PRAISE)))
            if kind == "text":
                product = rng.choice(famous)
                for v in rng.sample(videos, k=min(len(videos), rng.randint(4, 10))):
                    for _ in range(rng.randint(1, 3)):
                        at = v["published_at"] + timedelta(hours=float(nrng.exponential(72)))
                        ids.append(self.add_comment(v["video_id"], rng.choice(accounts), T.decoy_text(rng, product, templates), at, nrng.poisson(3)))
            elif kind == "account":
                product = rng.choice(pool)
                fans = rng.sample(accounts, k=min(len(accounts), rng.randint(4, 6)))
                targets = rng.sample(videos, k=min(len(videos), rng.randint(5, 9)))
                for acc in fans:
                    for v in rng.sample(targets, k=min(len(targets), rng.randint(2, 4))):
                        at = v["published_at"] + timedelta(hours=float(nrng.exponential(96)))
                        ids.append(self.add_comment(v["video_id"], acc, T.decoy_text(rng, product, templates), at, nrng.poisson(2)))
            else:
                product = rng.choice(pool)
                targets = rng.sample(videos, k=min(len(videos), rng.randint(1, 2)))
                sizes = [rng.randint(6, 10) for _ in targets]
                crowd = iter(rng.sample(accounts, k=min(len(accounts), sum(sizes))))  # 영상이 둘이어도 계정은 겹치지 않는다
                for v, size in zip(targets, sizes):
                    for acc in islice(crowd, size):
                        at = v["published_at"] + timedelta(minutes=rng.uniform(1, 50))
                        ids.append(self.add_comment(v["video_id"], acc, T.decoy_text(rng, product, templates), at, nrng.poisson(3)))
            self.decoys.append(dict(decoy_id=f"D{i + 1:02d}", kind=kind, product_id=product.product_id, product=product.name, comment_ids=ids))

    # -- 군집 심기 ---------------------------------------------------------
    def plant(self, videos: list[dict]) -> None:
        cfg, rng, nrng = self.cfg, self.rng, self.nrng
        pool = [p for p in self.products if p.tier in cfg.planted_tiers]
        if not pool:
            raise ValueError(f"군집을 심을 제품이 없습니다 (planted_tiers={cfg.planted_tiers})")
        levels, probs = zip(*cfg.difficulty_mix.items())
        probs = np.array(probs, dtype=float) / sum(probs)
        offset = len(self.clusters)
        for i in range(cfg.n_campaigns):
            level = ("easy", "medium", "hard")[i % 3] if cfg.balanced else str(nrng.choice(levels, p=probs))
            d = DIFFICULTY[level]
            product = rng.choice(pool)
            targets = sorted(
                rng.sample(videos, k=min(len(videos), rng.randint(*d["videos"]))), key=lambda v: v["published_at"]
            )
            accounts = []
            for _ in range(rng.randint(*d["accounts"])):
                fresh = rng.random() < d["fresh_ratio"]
                age = rng.randint(3, 60) if fresh else rng.randint(200, 2000)
                accounts.append(self.add_channel(targets[0]["published_at"] - timedelta(days=age), self.commenter_subscribers()))

            members: list[str] = []
            tops: list[tuple[str, dict, str, datetime]] = []
            for acc in accounts:
                # 계정마다 영상 1~3개에 댓글 → 같은 계정이 여러 영상에 반복 등장
                for v in rng.sample(targets, k=min(len(targets), rng.randint(1, 3))):
                    at = v["published_at"] + timedelta(hours=rng.uniform(*d["hours"]))
                    cid = self.add_comment(v["video_id"], acc, T.campaign_text(rng, product, d["variation"]), at, nrng.poisson(5))
                    members.append(cid)
                    tops.append((cid, v, acc, at))
            # 같은 군집 계정끼리 맞장구 답글
            for cid, v, author, at in tops:
                others = [a for a in accounts if a != author]
                if others and rng.random() < d["reply_ratio"]:
                    members.append(
                        self.add_comment(
                            v["video_id"], rng.choice(others), T.support_reply(rng, product, d["variation"]),
                            at + timedelta(minutes=rng.uniform(5, 180)), nrng.poisson(2), parent=cid,
                        )
                    )
            self.clusters.append(
                dict(
                    synthetic_cluster_id=f"S{offset + i + 1:02d}",
                    product_id=product.product_id,
                    product=product.name,
                    awareness_tier=product.tier,
                    difficulty=level,
                    account_ids=accounts,
                    video_ids=[v["video_id"] for v in targets],
                    comment_ids=members,
                )
            )

    def drop_after_collection(self) -> None:
        """수집 시각보다 늦은 댓글은 실제로 수집될 수 없으므로 뺀다.

        - 작성 시각이 수집 시각보다 늦은 댓글과 그 답글을 표와 정답(labels)에서 모두 뺀다.
        - 수정 시각만 늦은 댓글은 수집 시점에 아직 수정 전이므로 updated_at을 비운다.
        """
        cut = self.collected_at
        late = {c["comment_id"] for c in self.comments if c["published_at"] > cut}
        late |= {c["comment_id"] for c in self.comments if c["parent_comment_id"] in late}
        if late:
            self.comments = [c for c in self.comments if c["comment_id"] not in late]
            for group in (self.clusters, self.decoys):
                for g in group:
                    g["comment_ids"] = [i for i in g["comment_ids"] if i not in late]
            # 댓글이 모두 빠진 군집·함정은 정답에서도 뺀다
            self.clusters = [g for g in self.clusters if g["comment_ids"]]
            self.decoys = [g for g in self.decoys if g["comment_ids"]]
        for c in self.comments:
            if c["updated_at"] is not None and c["updated_at"] > cut:
                c["updated_at"] = None

    def result(self, videos: pd.DataFrame, channels: pd.DataFrame | None = None, comments: pd.DataFrame | None = None) -> SyntheticData:
        new_ch = pd.DataFrame(self.channels, columns=CHANNEL_COLS)
        new_cm = pd.DataFrame(self.comments, columns=COMMENT_COLS)
        new_ch["collected_at"] = self.collected_at
        new_cm["collected_at"] = self.collected_at
        ch = new_ch if channels is None else pd.concat([channels, new_ch], ignore_index=True)
        cm = new_cm if comments is None else pd.concat([comments, new_cm], ignore_index=True)
        cm = _fill_reply_counts(cm)
        cm = cm.sample(frac=1, random_state=self.cfg.seed).reset_index(drop=True)
        return SyntheticData(videos=videos, channels=ch, comments=cm, clusters=self.clusters, decoys=self.decoys)


def _fill_reply_counts(cm: pd.DataFrame) -> pd.DataFrame:
    """최상위 댓글: 답글 수, 답글 행: null (규격 v1 3.3)."""
    counts = cm["parent_comment_id"].dropna().value_counts()
    top = cm["parent_comment_id"].isna()
    cm["reply_count"] = pd.array([pd.NA] * len(cm), dtype="Int64")
    cm.loc[top, "reply_count"] = cm.loc[top, "comment_id"].map(counts).fillna(0).astype("Int64")
    return cm


# ---------------------------------------------------------------------------
# 공개 함수
# ---------------------------------------------------------------------------


def generate(products: list[Product], cfg: Config | None = None) -> SyntheticData:
    """배경 데이터부터 전부 합성으로 만들고 군집을 심는다."""
    cfg = cfg or Config()
    b = _Builder(cfg, products)
    videos = b.background()
    b.plant(videos)
    b.drop_after_collection()
    vdf = pd.DataFrame(videos)
    vdf["comment_count"] = vdf["video_id"].map(pd.Series([c["video_id"] for c in b.comments]).value_counts()).fillna(0).astype(int)
    vdf["collected_at"] = b.collected_at
    return b.result(vdf[VIDEO_COLS])


def inject(
    videos: pd.DataFrame,
    channels: pd.DataFrame,
    comments: pd.DataFrame,
    products: list[Product],
    cfg: Config | None = None,
) -> SyntheticData:
    """이미 있는 규격 v1 표에 군집만 심는다.

    이미 가명화된 ID(ch_, cm_)는 저장할 때 다시 바꾸지 않는다.
    주의: 실제 YouTube 데이터에 심은 결과는 내부 평가용으로만 쓰고 공개 자료에는 쓰지 않는다.
    """
    cfg = cfg or Config()
    missing = [c for c in ("video_id", "published_at") if c not in videos.columns]
    if missing:
        raise ValueError(f"videos에 필요한 컬럼이 없습니다: {missing}")
    b = _Builder(cfg, products)
    if "comment_id" in comments:
        b._ids.update(comments["comment_id"].astype(str))
    if "channel_id" in channels:
        b._ids.update(channels["channel_id"].astype(str))
    if b.collected_at is None and "collected_at" in comments and len(comments):
        b.collected_at = pd.to_datetime(comments["collected_at"], utc=True).max().to_pydatetime()
    vids = videos.copy()
    vids["published_at"] = pd.to_datetime(vids["published_at"], utc=True)
    if b.collected_at is None:
        b.collected_at = vids["published_at"].max().to_pydatetime() + timedelta(days=14)
    b.plant(vids.to_dict("records"))
    b.drop_after_collection()
    return b.result(videos, channels, comments)


# ---------------------------------------------------------------------------
# 저장
# ---------------------------------------------------------------------------


def pseudonymize(value, kind: str, key: bytes):
    """규격 v1 4장: ch_/cm_ + HMAC-SHA256(키, 'channel:'/'comment:' + 원본 ID) 소문자 hex 64자."""
    prefix = {"channel": "ch_", "comment": "cm_"}[kind]
    if value is None or (isinstance(value, float) and np.isnan(value)) or value is pd.NA:
        return None
    value = str(value)
    if value.startswith(prefix):  # 이미 가명화된 값 (inject한 실제 데이터)
        return value
    return prefix + hmac.new(key, f"{kind}:{value}".encode("utf-8"), hashlib.sha256).hexdigest()


def _apply_pseudonyms(data: SyntheticData, key: bytes) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, list[dict], list[dict]]:
    ch_ = lambda v: pseudonymize(v, "channel", key)  # noqa: E731
    cm_ = lambda v: pseudonymize(v, "comment", key)  # noqa: E731
    videos, channels, comments = data.videos.copy(), data.channels.copy(), data.comments.copy()
    videos["channel_id"] = videos["channel_id"].map(ch_)
    channels["channel_id"] = channels["channel_id"].map(ch_)
    comments["author_channel_id"] = comments["author_channel_id"].map(ch_)
    comments["comment_id"] = comments["comment_id"].map(cm_)
    comments["parent_comment_id"] = comments["parent_comment_id"].map(cm_)
    clusters = [
        {**c, "account_ids": [ch_(a) for a in c["account_ids"]], "comment_ids": [cm_(i) for i in c["comment_ids"]]}
        for c in data.clusters
    ]
    decoys = [{**d, "comment_ids": [cm_(i) for i in d["comment_ids"]]} for d in data.decoys]
    return videos, channels, comments, clusters, decoys


def _typed(df: pd.DataFrame, name: str, cols: list[str]) -> pd.DataFrame:
    df = df.reindex(columns=cols)
    for c in TIME_COLS[name]:
        df[c] = pd.to_datetime(df[c], utc=True).astype("datetime64[us, UTC]")
    for c in INT_COLS[name]:
        df[c] = pd.to_numeric(df[c]).astype("Int64")
    for c in df.columns:
        if c not in TIME_COLS[name] and c not in INT_COLS[name]:
            df[c] = df[c].astype("string")
    return df


def save(data: SyntheticData, out_dir: str | Path, cfg: Config) -> Path:
    """규격 v1 형식으로 저장: videos/channels/comments.parquet(zstd) + manifest.json + labels.json."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    key = (cfg.pseudonym_key or SYNTHETIC_KEY).encode("utf-8")
    videos, channels, comments, clusters, decoys = _apply_pseudonyms(data, key)

    tables = {
        "videos": _typed(videos, "videos", VIDEO_COLS),
        "channels": _typed(channels.drop_duplicates("channel_id"), "channels", CHANNEL_COLS),
        "comments": _typed(comments, "comments", COMMENT_COLS),
    }
    for name, df in tables.items():
        df.to_parquet(out / f"{name}.parquet", compression="zstd", index=False)
        if cfg.write_csv:
            csv = df.copy()
            for c in TIME_COLS[name]:
                csv[c] = csv[c].dt.strftime("%Y-%m-%dT%H:%M:%SZ")
            csv.to_csv(out / f"{name}.csv", index=False, encoding="utf-8")

    collected = pd.Timestamp(tables["comments"]["collected_at"].max())
    run_id = cfg.run_id or f"run_{collected:%Y%m%dT%H%M%SZ}"
    manifest = {
        "schema_version": SCHEMA_VERSION,
        "run_id": run_id,
        "synthetic": True,
        "pseudonym_key_version": cfg.pseudonym_key_version if cfg.pseudonym_key else "synthetic",
        "collected_at": f"{collected:%Y-%m-%dT%H:%M:%SZ}",
        "row_counts": {name: len(df) for name, df in tables.items()},
    }
    (out / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

    meta = asdict(cfg)
    for k in ("start", "collected_at"):
        meta[k] = meta[k].isoformat() if meta[k] else None
    meta["pseudonym_key"] = bool(cfg.pseudonym_key)  # 키 자체는 저장하지 않는다
    (out / "labels.json").write_text(
        json.dumps({"config": meta, "clusters": clusters, "decoys": decoys}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return out
