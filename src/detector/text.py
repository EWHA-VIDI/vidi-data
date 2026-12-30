"""문장 구조 비교 (멘토링 피드백: 의미 유사도만으로는 같은 틀을 못 잡는다).

댓글의 제품명·고민·효과 표현을 자리표시자로 바꾸고(P, C, E), 남은 '틀'을 글자 n-그램으로 비교한다.
    "저도 여드름 때문에 고생했는데 A앰플 쓰고 좋아졌어요" → "저도C때문에고생했는데P쓰고E어요"
"""

from __future__ import annotations

import re

from .products import Match, normalize

# 고민 표현 (02 문서 고민 표시 + 일반 피부 고민)
CONCERN_WORDS = [
    "화농성여드름", "좁쌀여드름", "여드름", "트러블", "뾰루지", "좁쌀", "비립종", "홍조", "속건조", "건조",
    "모공", "피지", "각질", "민감", "뒤집어", "흉터", "자국", "기미", "잡티", "오돌토돌",
]
# 효과 표현 (개선을 말하는 어간)
EFFECT_WORDS = [
    "좋아졌", "좋아짐", "나아졌", "나아짐", "가라앉", "진정됐", "진정되", "줄었", "줄더", "줄어들",
    "사라졌", "없어졌", "편해졌", "편해짐", "편안해졌", "달라졌", "달라지", "개선", "효과봤", "효과를봤",
]
_CONCERN = re.compile("|".join(sorted(map(re.escape, CONCERN_WORDS), key=len, reverse=True)))
_EFFECT = re.compile("|".join(sorted(map(re.escape, EFFECT_WORDS), key=len, reverse=True)))
_EMOJI = re.compile(r"[^\w%+.가-힣]")  # 정규화 뒤 남은 마침표는 소수점뿐이다
# 효과 표현 바로 앞뒤의 부정 표현 ("하나도 안 좋아졌어요", "개선 안 됐어요"). 공백을 지운 문장 기준
# "2주 동안 좋아졌어요", "불안 줄었어요"의 '안'은 부정이 아니다
_NEG_BEFORE = re.compile(r"((?<![동불])안|못|전혀|하나도|별로)$")
# 뒤쪽은 조사·부사·명사가 끼어도 부정 서술어가 실제로 이어질 때만 부정이다
# ("가라앉지는 않았어요", "개선이 하나도 안 됐어요", "개선 효과가 없어요", "개선된 게 없어요", "진정되는 느낌이 없어요")
_NEG_AFTER = re.compile(
    r"^(?:된|되는|는)?(?:효과|느낌|게|건|거|것|점)?(?:이|가|은|는|도|을|를)?(?:전혀|하나도|별로|아예|딱히|거의|잘)*"
    r"(?:안(?!정|내)|못|없|(?:되|하)?지(?:는|도|를)?(?:않|못))"
)


def _effect(m: re.Match) -> str:
    s = m.string
    before, after = s[max(0, m.start() - 3):m.start()], s[m.end():m.end() + 16]
    if _NEG_BEFORE.search(before) or _NEG_AFTER.match(after):
        return m.group(0)  # 부정된 효과 표현은 E로 바꾸지 않는다
    return "E"


def mask(text: str, matches: list[Match]) -> str:
    """정규화한 문장에서 제품 → P, 고민 → C, 효과 → E."""
    norm = normalize(text)
    out, last = [], 0
    for m in matches:
        out.append(norm[last:m.start])
        out.append("P")
        last = m.end
    out.append(norm[last:])
    s = "".join(out)
    s = _CONCERN.sub("C", s)
    s = _EFFECT.sub(_effect, s)
    return _EMOJI.sub("", s)


def has_structure(masked: str) -> bool:
    """'고민 → 제품 → 개선' 순서가 있는지 (03 문서 S1)."""
    c = masked.find("C")
    if c == -1:
        return False
    p = masked.find("P", c + 1)
    return p != -1 and masked.find("E", p + 1) != -1
