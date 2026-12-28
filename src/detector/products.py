"""댓글에서 제품 찾기 (02 문서 3장 규칙의 단순 구현).

- 정규화: 공백·하이픈·가운뎃점을 지우고 영문은 소문자. %, + 와 숫자 사이 소수점(0.1%)은 남긴다
- 매칭 대상: 제품명 + aliases. active·unknown·discontinued는 매칭, retired는 제외
- 가장 긴 일치: 겹치면 가장 긴 표기를 쓴다
- needs_brand 표기(제품명 포함)는 같은 댓글에 그 브랜드명·브랜드 별칭이 있을 때만 인정
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

_DROP = re.compile(r"[\s\-·•ㆍ_,!?~'\"()\[\]]|(?<!\d)\.|\.(?!\d)")  # 소수점이 아닌 마침표만 지운다


REDACTED_ALL = "[가림]"  # 가릴 위치를 계산할 수 없는 댓글의 공개용 문구


def normalize(text: str) -> str:
    return _DROP.sub("", str(text)).lower()


@dataclass(frozen=True)
class Pattern:
    text: str  # 정규화된 표기
    product_id: str
    needs_brand: bool


@dataclass(frozen=True)
class ProductInfo:
    product_id: str
    name: str
    brand: str
    tier: str
    category: str


@dataclass(frozen=True)
class Match:
    product_id: str
    start: int  # 정규화 문자열 기준
    end: int


class ProductMatcher:
    def __init__(self, path: str | Path):
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
        self.products: dict[str, ProductInfo] = {}
        self.brands: dict[str, list[str]] = {}
        patterns = []
        for p in raw:
            if p.get("status") == "retired":
                continue
            pid = p["product_id"]
            self.products[pid] = ProductInfo(pid, p["product_name"], p["brand"], p.get("awareness_tier") or "중간",
                                             p.get("category") or "etc")
            self.brands[pid] = [normalize(b) for b in [p["brand"], *[a["text"] for a in p.get("brand_aliases") or []]] if b]
            patterns.append(Pattern(normalize(p["product_name"]), pid, bool(p.get("name_needs_brand"))))
            for a in p.get("aliases") or []:
                patterns.append(Pattern(normalize(a["text"]), pid, bool(a.get("needs_brand"))))
        # 공개용 가리기에 쓰는 전체 브랜드 표기 (제품이 안 잡혀도 브랜드명만 나오면 가린다)
        self.all_brands = sorted({b for bs in self.brands.values() for b in bs if len(b) >= 2}, key=len, reverse=True)
        # 긴 표기부터 확인해야 가장 긴 일치가 먼저 잡힌다
        self.patterns = sorted({pt for pt in patterns if len(pt.text) >= 2}, key=lambda pt: -len(pt.text))

    def find(self, text: str) -> list[Match]:
        norm = normalize(text)
        taken = [False] * len(norm)
        found: list[Match] = []
        for pt in self.patterns:
            start = norm.find(pt.text)
            while start != -1:
                end = start + len(pt.text)
                if not any(taken[start:end]):
                    if not pt.needs_brand or any(b and b in norm for b in self.brands[pt.product_id]):
                        found.append(Match(pt.product_id, start, end))
                        for i in range(start, end):
                            taken[i] = True
                start = norm.find(pt.text, start + 1)
        return sorted(found, key=lambda m: m.start)

    def redact(self, text: str, product: str = "[제품]", brand: str = "[브랜드]") -> str:
        """발표·공개용: 원문에서 찾은 제품명과 사전의 모든 브랜드명을 가린다 (띄어쓰기 등 원문 모양은 유지).

        브랜드는 제품 매칭 여부와 관계없이 가린다. 브랜드명만 언급한 댓글도 공개 자료에 브랜드가 드러나지 않게 하기 위해서다.
        """
        text = str(text)
        dropped = {m.start() for m in _DROP.finditer(text)}
        # 정규화 문자 → 원문 위치. 'İ'처럼 소문자로 바꾸면 길이가 늘어나는 글자는 같은 위치를 여러 번 넣는다
        keep = [i for i, ch in enumerate(text) if i not in dropped for _ in ch.lower()]
        norm = normalize(text)
        if len(norm) != len(keep):  # 위치를 계산할 수 없으면 원문이 새지 않게 전체를 가린다
            return REDACTED_ALL
        spans = []
        found = self.find(text)
        for m in found:
            spans.append((keep[m.start], keep[m.end - 1] + 1, product))
        for b in self.all_brands:
            start = norm.find(b)
            while start != -1:
                a, z = keep[start], keep[start + len(b) - 1] + 1
                if not any(a < e and z > s0 for s0, e, _ in spans):
                    spans.append((a, z, brand))
                start = norm.find(b, start + 1)
        for a, z, lab in sorted(spans, reverse=True):
            text = text[:a] + lab + text[z:]
        return text

    def primary(self, matches: list[Match]) -> str | None:
        """댓글 하나의 대표 제품: 가장 많이 나온 제품, 같으면 먼저 나온 제품."""
        if not matches:
            return None
        counts: dict[str, int] = {}
        for m in matches:
            counts[m.product_id] = counts.get(m.product_id, 0) + 1
        best = max(counts.values())
        return next(m.product_id for m in matches if counts[m.product_id] == best)
