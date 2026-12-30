"""댓글 문장 재료.

조직적 바이럴 댓글은 "고민 → 제품 → 개선 → 권유" 구조가 반복된다.
일반 댓글은 구조가 제각각이고 제품 언급이 없거나 중립적이다.
"""

from __future__ import annotations

import random

from .products import Product

# 제품 사전 concerns 코드 → 댓글에서 쓰는 표현
CONCERN_WORDS = {
    "acne": ["여드름", "트러블", "뾰루지", "화농성 여드름"],
    "milia": ["좁쌀", "좁쌀 여드름", "오돌토돌한 거"],
}
GENERIC_CONCERNS = ["피부 뒤집어진 거", "홍조", "속건조", "피부 예민한 거", "모공"]

# 제품 종류별 사용 표현
USE_VERBS = {
    "cream": ["{p} 바르고 나서", "{p} 듬뿍 발랐더니", "자기 전에 {p} 바르니까"],
    "serum": ["{p} 쓰고 나서", "{p} 몇 방울씩 썼더니", "{p} 꾸준히 바르니까"],
    "toner": ["{p}로 닦아냈더니", "{p} 아침저녁으로 쓰니까", "{p} 바꾸고 나서"],
    "sun": ["{p} 바꾸고 나서", "{p} 매일 발랐더니", "선크림을 {p}로 바꾸니까"],
}
DEFAULT_USES = ["{p} 쓰고 나서", "{p} 알게 되고", "{p} 꾸준히 썼더니"]

OPENERS = [
    "저도 {c} 때문에 고생했는데",
    "{c} 때문에 진짜 힘들었는데",
    "저도 {c} 심했었는데",
    "{c}로 고민 많았는데",
    "몇 년째 {c} 달고 살았는데",
    "피부과 다녀도 {c} 안 잡혔는데",
]
RESULTS = [
    "진짜 좋아졌어요",
    "확실히 가라앉았어요",
    "피부가 많이 편해졌어요",
    "눈에 띄게 줄었어요",
    "2주 만에 달라졌어요",
    "요즘 화장이 잘 먹어요",
]
TAILS = ["", " 강추합니다", " 다들 써보세요", " 인생템이에요", " 고민이신 분들 한번 써보세요", " 재구매 각"]

# 캠페인 계정끼리 서로 다는 맞장구 답글
SUPPORT_REPLIES = [
    "저도 {p} 쓰는데 진짜 좋아요",
    "헐 저도 이거 쓰고 효과 봤어요",
    "{p} 인정이요",
    "저도 써볼게요!",
    "이거 진짜예요 저도 좋아졌어요",
]

# 일반 댓글 (제품 언급 없음 / 중립·부정 언급)
ORGANIC_PLAIN = [
    "영상 잘 봤어요",
    "설명 너무 꼼꼼하시네요",
    "구독하고 갑니다",
    "목소리 좋으세요",
    "다음엔 {c} 관리 영상도 해주세요",
    "저는 {c} 때문에 피부과 다녀요",
    "피부 진짜 좋으시다",
    "편집 너무 깔끔해요",
    "오늘도 잘 보고 가요",
]
# 일반 댓글의 제품 언급: 속성 × 의견 × 문장 틀을 조합해 계정마다 표현이 흩어지게 한다
ORGANIC_ATTRS = ["향", "제형", "가격", "용량", "흡수력", "끈적임", "보습력", "자극", "발림성", "패키지", "유통기한", "펌프"]
ORGANIC_OPINIONS = ["괜찮았어요", "별로였어요", "무난해요", "좀 아쉬워요", "생각보다 별로", "기대 이하였음", "딱 좋아요",
                    "호불호 갈릴 듯", "저한텐 안 맞았어요", "나쁘지 않아요"]
ORGANIC_FRAMES = [
    "{p} {a}은 {o}",
    "{a} 생각하면 {p}는 {o}",
    "{p} 써봤는데 {a}이 {o}",
    "{p} {a} 어떤가요?",
    "저는 {p} {a} 때문에 손이 잘 안 가요",
    "{p} 이랑 같이 써도 되나요?",
    "{p} 요즘 세일하던데 살까 말까",
    "{p} 올리브영에 있나요?",
    "엄마가 {p} 쓰시는데 {a}은 {o}",
    "{p} 쓰다가 {a} 때문에 바꿨어요",
]
ORGANIC_OPENERS = ["", "", "", "저는 ", "솔직히 ", "음 ", "아 ", "근데 ", "그나저나 "]
# 유명 제품에 대한 자연스러운 칭찬. 개선 표현이 들어 있어 바이럴처럼 보이지만,
# 오래된 일반 계정이 시간 차를 두고 달고 표현도 제각각이다 (오탐 함정)
ORGANIC_PRAISE = [
    "{p}는 진짜 스테디셀러죠 {c} 올라올 때마다 꺼내요",
    "{p} 몇 통째인지 모르겠어요 {c} 확실히 덜해졌어요",
    "{c} 있을 때 {p} 바르면 좀 가라앉더라구요",
    "역시 {p} 순하고 무난해요",
    "{p} 오래 썼는데 {c}는 좋아졌는데 건조한 건 아쉬워요",
    "저도 {p} 정착템이에요 {c} 진정에 좋아요",
]
ORGANIC_REPLIES = ["저도요", "ㅋㅋㅋ 공감", "오 정보 감사해요", "저는 별로였어요", "그거 어디서 사요?", "맞아요"]

EMOJI = ["😊", "👍", "🥹", "✨", "💯", "ㅠㅠ", "ㅎㅎ", "ㅋㅋ", "!!"]


def concern_word(rng: random.Random, product: Product | None = None) -> str:
    if product and product.concerns and rng.random() < 0.8:
        code = rng.choice(product.concerns)
        if code in CONCERN_WORDS:
            return rng.choice(CONCERN_WORDS[code])
    pool = [w for ws in CONCERN_WORDS.values() for w in ws] + GENERIC_CONCERNS
    return rng.choice(pool)


def add_noise(rng: random.Random, text: str, strength: float) -> str:
    """띄어쓰기 빠뜨림, 이모지, 반복 문자 같은 실제 댓글 잡음을 넣는다."""
    if rng.random() < strength * 0.4:
        words = text.split(" ")
        if len(words) > 2:
            i = rng.randrange(len(words) - 1)
            words[i : i + 2] = [words[i] + words[i + 1]]
            text = " ".join(words)
    if rng.random() < strength * 0.5:
        text += " " + rng.choice(EMOJI)
    if rng.random() < strength * 0.2:
        text = text.replace("요", "용", 1)
    return text


# 구어체·어미 변형 (멘토링 피드백: 어미·구어체·단어를 바꾼 변형도 만들 것)
ENDING_SWAPS = [
    ("좋아졌어요", ["좋아졌음", "좋아짐", "좋아졌어여", "좋아졌네요"]),
    ("가라앉았어요", ["가라앉음", "가라앉았어용", "진정됐어요"]),
    ("편해졌어요", ["편해짐", "편해졌음", "편안해졌어요"]),
    ("줄었어요", ["줄었음", "확 줄었어요", "줄더라구요"]),
    ("달라졌어요", ["달라짐", "달라지더라고요"]),
    ("먹어요", ["먹음", "먹더라구요"]),
    ("했는데", ["했었는데", "했던 사람인데"]),
    ("심했었는데", ["심했는데", "엄청 심했는데"]),
]
WORD_SWAPS = [
    ("진짜", ["정말", "완전", "찐으로", "레알"]),
    ("확실히", ["눈에 띄게", "확"]),
    ("고생했는데", ["힘들었는데", "스트레스였는데"]),
    ("강추합니다", ["추천해요", "강추", "추천드려요"]),
    ("써보세요", ["써봐요", "한번 써보시길"]),
]


def colloquialize(rng: random.Random, text: str, strength: float) -> str:
    """어미와 단어를 바꿔 같은 틀의 문장을 다르게 보이게 한다. strength가 클수록 많이 바꾼다."""
    for src, alts in ENDING_SWAPS + WORD_SWAPS:
        if src in text and rng.random() < strength:
            text = text.replace(src, rng.choice(alts), 1)
    return text


# 실제 구매자의 자연스러운 후기 (구조가 제각각이고 제품을 가리지 않음). 오탐을 재기 위한 배경
GENUINE_REVIEWS = [
    "{p} 쓴 지 한 달 정도 됐는데 {c}는 좀 덜한 것 같아요 대신 좀 건조해요",
    "{c} 때문에 이것저것 써봤는데 {p}는 저랑은 안 맞았어요",
    "{p} 괜찮긴 한데 가격 생각하면 재구매는 고민돼요",
    "저는 {p} 쓰고 {c} 조금 나아졌어요 근데 사람마다 다를 듯",
    "{p} 바르고 바로 화장하면 밀려서 저는 밤에만 써요",
    "언니가 줘서 {p} 써봤는데 무난했어요",
    "{p} 두 통째인데 드라마틱한 건 없고 그냥 순해요",
    "{c} 심할 땐 피부과가 답이더라고요 {p}는 보조로만 써요",
]


def genuine_review(rng: random.Random, product: Product) -> str:
    text = rng.choice(GENUINE_REVIEWS).format(p=product.mention(rng, 0.6), c=concern_word(rng, product))
    return add_noise(rng, colloquialize(rng, text, 0.5), strength=0.6)


def campaign_text(rng: random.Random, product: Product, variation: float) -> str:
    """같은 구조, 다른 표현. variation이 클수록 고르는 재료 범위가 넓어진다."""

    def pick(pool: list[str]) -> str:
        k = max(1, round(len(pool) * variation))
        return rng.choice(pool[:k])

    name = product.mention(rng, variation)
    opener = pick(OPENERS).format(c=concern_word(rng, product))
    use = pick(USE_VERBS.get(product.category, DEFAULT_USES)).format(p=name)
    result = pick(RESULTS)
    tail = pick(TAILS) if rng.random() < 0.3 + variation / 2 else ""
    text = colloquialize(rng, f"{opener} {use} {result}{tail}", strength=variation)
    return add_noise(rng, text, strength=variation)


def support_reply(rng: random.Random, product: Product, variation: float) -> str:
    return add_noise(rng, rng.choice(SUPPORT_REPLIES).format(p=product.mention(rng, variation)), variation)


def organic_text(rng: random.Random, product: Product | None) -> str:
    if product is None:
        text = rng.choice(ORGANIC_PLAIN).format(c=concern_word(rng))
    else:
        frame = rng.choice(ORGANIC_FRAMES)
        text = rng.choice(ORGANIC_OPENERS) + frame.format(
            p=product.mention(rng, 0.6), a=rng.choice(ORGANIC_ATTRS), o=rng.choice(ORGANIC_OPINIONS)
        )
    return add_noise(rng, colloquialize(rng, text, 0.5), strength=0.6)


def praise_text(rng: random.Random, product: Product) -> str:
    return add_noise(rng, rng.choice(ORGANIC_PRAISE).format(p=product.mention(rng, 0.6), c=concern_word(rng, product)), 0.6)


# 효과 표현이 들어간 칭찬 틀 (홍보 필터는 통과하지만 고민→제품→개선 순서는 아닌 자연 댓글)
EFFECT_PRAISE = [
    "{p} 바르면 {c} 좀 가라앉더라구요",
    "{p} 쓰고 {c} 확실히 진정됐어요 오래 쓰는 중",
    "{p} 몇 년째 쓰는데 {c} 올라올 때 진정 효과 봤어요",
    "{p} 쓰면 {c} 심한 날도 다음날 좀 나아졌어요",
    "{p}는 {c} 날 때 쓰면 금방 가라앉아서 계속 사요",
    "저는 {p} 쓰고 {c}가 많이 줄었어요",
]


def decoy_text(rng: random.Random, product: Product, templates: list[str]) -> str:
    """오탐 함정용 칭찬. 함정 하나는 칭찬 틀 두세 개를 돌려 쓴다 (팬들이 자주 쓰는 말투)."""
    text = rng.choice(templates).format(p=product.mention(rng, 0.6), c=concern_word(rng, product))
    return add_noise(rng, colloquialize(rng, text, 0.3), strength=0.3)


def organic_reply(rng: random.Random) -> str:
    return add_noise(rng, rng.choice(ORGANIC_REPLIES), strength=0.6)
