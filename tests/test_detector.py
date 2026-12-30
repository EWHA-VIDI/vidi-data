import contextlib
import io
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
import pytest

from src.detector import ProductMatcher, detect
from src.detector.products import normalize
from src.detector.text import has_structure, mask
from src.evaluation import evaluate
from src.synthetic import Config, generate, load_products

FIXTURE = Path(__file__).parent / "fixtures" / "product_dict_small.json"


@pytest.fixture(scope="module")
def matcher():
    return ProductMatcher(FIXTURE)


def test_정규화():
    assert normalize("어성초 77 수딩-토너") == "어성초77수딩토너"
    assert normalize("10% + 징크") == "10%+징크"


def test_소수점은_남기고_마침표는_지운다():
    assert normalize("레티놀 0.1%") == "레티놀0.1%" != normalize("레티놀 01%")
    assert normalize("Dr.G 좋아요... 5.5 토너.") == "drg좋아요5.5토너"
    assert mask("0.1% 써요", []) != mask("01% 써요", [])


def test_제품_찾기와_브랜드_조건(matcher):
    pid, info = next(iter(matcher.products.items()))
    assert matcher.primary(matcher.find(f"요즘 {info.name} 쓰는데 좋아요")) == pid
    assert matcher.find("아무 제품도 없는 댓글") == []
    # needs_brand 표기는 브랜드가 같이 있어야 인정
    nb = [pt for pt in matcher.patterns if pt.needs_brand]
    if nb:
        pt = nb[0]
        brand = matcher.products[pt.product_id].brand
        assert matcher.find(pt.text) == [] or matcher.primary(matcher.find(pt.text)) != pt.product_id
        assert matcher.primary(matcher.find(f"{brand} {pt.text}")) == pt.product_id


def test_틀_가리기와_구조(matcher):
    info = next(iter(matcher.products.values()))
    text = f"저도 여드름 때문에 고생했는데 {info.name} 쓰고 좋아졌어요"
    m = mask(text, matcher.find(text))
    assert "P" in m and "C" in m and "E" in m and has_structure(m)
    assert not has_structure(mask(f"{info.name} 가격이 아쉬워요", matcher.find(f"{info.name} 가격이 아쉬워요")))


@pytest.mark.parametrize("text", ["하나도 안 좋아졌어요", "전혀 개선 안 됐어요", "별로 달라진 게 없어요", "효과 못 봤고 좋아지지 않았어요"])
def test_부정된_효과_표현은_E가_아니다(text):
    assert "E" not in mask(text, [])


def test_효과_표현은_E(matcher):
    assert mask("트러블이 확 가라앉았어요", []).count("E") == 1
    assert mask("모공이 많이 개선됐어요", []).count("E") == 1


def test_자리표시자는_영문_소문자와_섞이지_않는다(matcher):
    from sklearn.feature_extraction.text import TfidfVectorizer

    vec = TfidfVectorizer(analyzer="char", ngram_range=(2, 4), lowercase=False).fit(["CPE", "cpe"])
    assert "CP" in vec.vocabulary_ and "cp" in vec.vocabulary_


@pytest.fixture(scope="module")
def run_small(matcher):
    products = load_products(FIXTURE)
    data = generate(products, Config(seed=3, n_videos=20, n_organic_accounts=1500, n_campaigns=6, balanced=True))
    return data, detect(data.videos, data.comments, matcher)


def test_탐지_결과_형식(run_small):
    _, res = run_small
    assert len(res) > 0
    for col in ("cluster_id", "suspicion_score", "account_score", "text_score", "time_score",
                "account_met", "text_met", "time_met", "account_evidence", "text_evidence", "time_evidence"):
        assert col in res.columns
    assert res["suspicion_score"].is_monotonic_decreasing
    assert res["suspicion_score"].between(0, 1).all()


def test_쉬운_군집은_상위에서_찾는다(run_small):
    data, res = run_small
    m = evaluate(res, data.clusters, data.decoys)
    assert m["recall_easy"] >= 0.5
    # AP는 놓친 군집(주로 hard)도 0으로 들어가므로 전체 탐지율을 넘을 수 없다
    assert 0.4 <= m["average_precision"] <= m["recall_any"]


def test_평가_AP는_놓친_군집과_조각을_반영한다():
    clusters = [dict(comment_ids=["a", "b", "c", "d"], difficulty="easy"), dict(comment_ids=["e", "f", "g", "h"], difficulty="hard")]
    res = pd.DataFrame([
        dict(rank=1, comment_ids=["a", "b", "c"]),  # 첫 번째 군집 찾음
        dict(rank=2, comment_ids=["a", "b", "d"]),  # 같은 군집의 조각: 한 번만 센다
    ])
    m = evaluate(res, clusters, [], k=2)
    assert m["average_precision"] == 0.5  # 두 번째 군집을 놓쳤으므로 1이 아니다


def test_빈_정답_군집은_평가에서_뺀다():
    clusters = [dict(comment_ids=["a", "b", "c"], difficulty="easy"), dict(comment_ids=[], difficulty="hard")]
    m = evaluate(pd.DataFrame([dict(rank=1, comment_ids=["a", "b", "c"])]), clusters, [])
    assert m["n_planted"] == 1 and m["average_precision"] == 1.0


def test_평가_기준():
    clusters = [dict(comment_ids=["a", "b", "c", "d"], difficulty="easy")]
    decoys = [dict(comment_ids=["x", "y", "z"])]
    res = pd.DataFrame([
        dict(rank=1, comment_ids=["x", "y", "z", "q"]),  # 함정
        dict(rank=2, comment_ids=["a", "b", "c", "n"]),  # 순도 75%, 포함률 75% → 찾음
    ])
    m = evaluate(res, clusters, decoys, k=2)
    assert m["recall_easy"] == 1.0 and m["decoys_in_top_k"] == 1
    assert m["precision_at_k"] == 0.5 and m["average_precision"] == 0.5


def test_제품명_가리기(matcher):
    pid, info = next(iter(matcher.products.items()))
    out = matcher.redact(f"{info.brand} {info.name} 좋아요")
    assert "[제품]" in out and info.name not in out and out.endswith("좋아요")


def test_브랜드명만_언급해도_가린다(matcher):
    info = next(iter(matcher.products.values()))
    out = matcher.redact(f"{info.brand} 제품은 다 순해요")
    assert out == "[브랜드] 제품은 다 순해요"
    assert matcher.redact("여드름 때문에 고민이에요") == "여드름 때문에 고민이에요"


def test_소문자로_바꿀_때_길이가_달라져도_가린다(matcher):
    info = next(iter(matcher.products.values()))
    out = matcher.redact(f"İ {info.brand} {info.name} 좋아요 İ")
    assert info.brand not in out and info.name not in out
    assert out.startswith("İ ") and out.endswith("좋아요 İ") and "[제품]" in out


def test_조사관용_내보내기(run_small, matcher, tmp_path):
    from src.export import export, render

    data, res = run_small
    info = export(res, data.videos, data.comments, matcher, tmp_path, channels=data.channels, top=5)
    assert info["n_clusters"] == min(5, len(res))
    cand = json.loads((tmp_path / "candidates.json").read_text(encoding="utf-8"))
    assert [c["rank"] for c in cand] == sorted(c["rank"] for c in cand)
    assert not list(tmp_path.glob("*.csv"))  # 댓글 원문 CSV는 만들지 않는다
    card = json.loads((tmp_path / "clusters" / f"{res.iloc[0]['cluster_id']}.json").read_text(encoding="utf-8"))
    assert {"graph", "timeline", "similar_pairs", "signals", "comments"} <= set(card)
    assert len(card["comments"]) == card["summary"]["n_comments"]
    assert all(e["source"].startswith("계정") for e in card["graph"]["edges"])
    videos = [n for n in card["graph"]["nodes"] if n["type"] == "video"]
    assert all(v["url"].startswith("https://www.youtube.com/watch?v=") for v in videos)
    assert card["early_hours"] == 6
    assert render(card, tmp_path / "p.png").endswith("p.png")


class IncompleteCommentTests(unittest.TestCase):
    """작성자가 없거나 제품명만 적힌 댓글. unittest discover(data-ci)에서도 돌도록 TestCase로 둔다."""

    def setUp(self):
        self.matcher = ProductMatcher(FIXTURE)
        self.name = next(iter(self.matcher.products.values())).name
        self.start = datetime(2026, 1, 1, tzinfo=timezone.utc)
        self.videos = pd.DataFrame([dict(video_id="v1", title="영상", published_at=self.start)])

    def comments(self, texts, authors):
        return pd.DataFrame([
            dict(comment_id=f"c{i}", video_id="v1", author_channel_id=a, parent_comment_id=None, text=t,
                 like_count=0, published_at=self.start + timedelta(minutes=i + 1))
            for i, (t, a) in enumerate(zip(texts, authors))
        ])

    def test_작성자를_모르는_댓글은_군집에서_뺀다(self):
        from src.export import export

        text = f"여드름 때문에 고생했는데 {self.name} 쓰고 좋아졌어요"
        for missing in (None, pd.NA, float("nan")):
            with self.subTest(missing=missing), tempfile.TemporaryDirectory() as out:
                comments = self.comments([text] * 8, [f"ch_{i}" for i in range(6)] + [missing] * 2)
                comments.loc[0, "parent_comment_id"] = "c7"  # 작성자를 모르는 댓글에 단 답글
                res = detect(self.videos, comments, self.matcher)
                self.assertEqual(len(res), 1)
                self.assertEqual(res.iloc[0]["comment_ids"], [f"c{i}" for i in range(6)])
                self.assertEqual(res.iloc[0]["n_accounts"], 6)
                self.assertIn("표현을 쓴 계정 6개", res.iloc[0]["text_evidence"])
                self.assertEqual(export(res, self.videos, comments, self.matcher, out)["n_clusters"], 1)

    def test_작성자를_모르는_댓글로_최소_댓글_수를_채우지_않는다(self):
        text = f"여드름 때문에 고생했는데 {self.name} 쓰고 좋아졌어요"
        self.assertTrue(detect(self.videos, self.comments([text] * 6, ["ch_1", "ch_2", "ch_3", "ch_4", None, None]), self.matcher).empty)

    def test_제품명만_적힌_댓글뿐인_제품은_건너뛴다(self):
        other = list(self.matcher.products.values())[1].name
        texts = [self.name] * 5 + [f"여드름 때문에 고생했는데 {other} 쓰고 좋아졌어요"] * 5
        res = detect(self.videos, self.comments(texts, [f"ch_{i}" for i in range(10)]), self.matcher)
        self.assertEqual(res["comment_ids"].to_list(), [[f"c{i}" for i in range(5, 10)]])  # 다른 제품은 그대로 찾는다

    def test_행_번호가_겹쳐도_탐지한다(self):
        text = f"여드름 때문에 고생했는데 {self.name} 쓰고 좋아졌어요"
        comments = self.comments([text] * 5, [f"ch_{i}" for i in range(5)])
        comments.index = [0] * 5  # pd.concat을 ignore_index 없이 한 경우
        self.assertEqual(detect(self.videos, comments, self.matcher).iloc[0]["n_comments"], 5)

    def test_업로드_전_댓글은_시간_신호에서_세지_않는다(self):
        from src.export import export

        text = f"여드름 때문에 고생했는데 {self.name} 쓰고 좋아졌어요"
        comments = self.comments([text] * 5 + ["영상 잘 봤어요"] * 5, [f"ch_{i}" for i in range(10)])
        comments.loc[:4, "published_at"] -= timedelta(hours=2)
        comments.loc[5:, "published_at"] += timedelta(days=2)
        res = detect(self.videos, comments, self.matcher)
        self.assertEqual(res.iloc[0]["time_score"], 0)
        self.assertFalse(res.iloc[0]["time_met"])
        with tempfile.TemporaryDirectory() as out:
            export(res, self.videos, comments, self.matcher, out)
            card = json.loads((Path(out) / "clusters" / "C001.json").read_text(encoding="utf-8"))
        self.assertEqual(card["timeline"][0]["video_early_share"], 0)

    def test_계정_근거는_집중_기준을_그대로_적는다(self):
        text = f"여드름 때문에 고생했는데 {self.name} 쓰고 좋아졌어요"
        res = detect(self.videos, self.comments([text] * 5, [f"ch_{i}" for i in range(5)]), self.matcher)
        self.assertIn("제품 언급의 50% 이상이 이 제품인 계정", res.iloc[0]["account_evidence"])

    def test_안으로_끝나는_말은_부정이_아니다(self):
        for text in ("2주 동안 좋아졌어요", "그동안 많이 줄었어요", "불안 줄었어요"):
            self.assertIn("E", mask(text, []), text)
        self.assertNotIn("E", mask("피부가 안 좋아졌어요", []))

    def test_조사나_부사가_끼어도_부정은_효과가_아니다(self):
        for text in ("가라앉지는 않았어요", "가라앉지도 않아요", "개선이 되지 않았어요", "개선되지는 않았어요", "개선이 전혀 없어요",
                     "개선이 하나도 안 됐어요", "개선 효과가 없어요", "개선된 게 없어요", "개선된 느낌이 없어요",
                     "진정되는 느낌이 없어요", "달라지는 게 없어요", "달라지는 거 없어요", "가라앉는 느낌이 전혀 없어요"):
            self.assertNotIn("E", mask(text, []), text)
        for text in ("개선돼서 트러블이 없어요", "좋아졌는데 안 비싸요", "가라앉지만 촉촉해요", "개선이 안정적이에요", "사라졌고 부작용도 없어요",
                     "진정되는 느낌이에요", "달라지는 게 보여요"):
            self.assertIn("E", mask(text, []), text)

    def test_댓글에_달러_기호가_있어도_미리보기를_만든다(self):
        from src.export import export, render

        text = f"여드름 때문에 고생했는데 {self.name} 쓰고 좋아졌어요 $\\notacommand$"
        comments = self.comments([text] * 5, [f"ch_{i}" for i in range(5)])
        with tempfile.TemporaryDirectory() as out:
            export(detect(self.videos, comments, self.matcher), self.videos, comments, self.matcher, out)
            render(Path(out) / "clusters" / "C001.json", Path(out) / "p.png")

    def test_함정_칭찬은_모두_효과_표현으로_잡힌다(self):
        from src.synthetic.text import EFFECT_PRAISE

        for template in EFFECT_PRAISE:
            self.assertIn("E", mask(template.format(p="", c="여드름"), []), template)


class CommandTests(unittest.TestCase):
    """명령으로 실행할 때의 결과 파일."""

    def test_내보낸_후보만_미리보기를_만들고_옛_결과는_지운다(self):
        from src.detector.__main__ import main

        products = load_products(FIXTURE)
        names = [p.name for p in products[:2]]
        start = datetime(2026, 1, 1, tzinfo=timezone.utc)
        videos = pd.DataFrame([dict(video_id="v1", title="영상", published_at=start)])
        comments = pd.DataFrame([
            dict(comment_id=f"c{i}", video_id="v1", author_channel_id=f"ch_{i}", parent_comment_id=None,
                 text=f"여드름 때문에 고생했는데 {names[i // 5]} 쓰고 좋아졌어요", like_count=0,
                 published_at=start + timedelta(minutes=i + 1))
            for i in range(10)
        ])
        with tempfile.TemporaryDirectory() as tmp:
            data, out = Path(tmp) / "data", Path(tmp) / "out"
            data.mkdir()
            videos.to_parquet(data / "videos.parquet")
            args = ["--data", str(data), "--out", str(out), "--products", str(FIXTURE)]
            files = lambda: sorted(p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file())  # noqa: E731

            comments.to_parquet(data / "comments.parquet")
            main([*args, "--preview", "0"])
            self.assertIn("report/clusters/C002.json", files())
            (out / "memo.txt").write_text("남겨 둘 파일", encoding="utf-8")
            main([*args, "--top", "1"])
            self.assertEqual(files(), ["clusters.parquet", "memo.txt", "report/candidates.json",
                                       "report/clusters/C001.json", "report/preview/C001.png"])
            comments.head(2).to_parquet(data / "comments.parquet")
            main(args)
            self.assertEqual(files(), ["memo.txt"])

    def test_시드_수가_1보다_작으면_결과_파일을_건드리지_않는다(self):
        from src.evaluation.__main__ import main

        with tempfile.TemporaryDirectory() as tmp:
            for seeds in ("0", "-1"):
                with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
                    main(["--out", str(Path(tmp) / "out"), "--seeds", seeds])
            self.assertFalse((Path(tmp) / "out").exists())

    def test_찾은_군집이_없어도_평가를_끝낸다(self):
        from src.detector import Params
        from src.evaluation.run import ABLATIONS, run, summarize

        cfg = Config(n_videos=3, n_organic_accounts=3, n_campaigns=2, n_decoys=3)  # 함정 계정 수보다 계정이 적다
        df, example = run([1], str(FIXTURE), cfg, Params(min_comments=10_000))
        self.assertEqual(len(df), len(ABLATIONS) + 2)
        self.assertEqual(df["recall_any"].max(), 0)
        self.assertEqual(example, {})
        self.assertEqual(len(summarize(df)), len(df))

    def test_예시는_full_설정의_1위이고_내부_행렬을_담지_않는다(self):
        from src.detector import Params
        from src.evaluation.run import example_cluster, run

        cfg = Config(n_videos=20, n_organic_accounts=1500, n_campaigns=6, balanced=True)
        weights = {"account": 0, "text": 0, "time": 1}
        _, example = run([3], str(FIXTURE), cfg, Params(weights=weights))
        row = example["result"].iloc[0]
        expected = 0.4 * row["account_score"] + 0.35 * row["text_score"] + 0.25 * row["time_score"]
        self.assertAlmostEqual(row["suspicion_score"], expected)
        self.assertNotIn("sim", example_cluster(example))


class BackgroundTests(unittest.TestCase):
    """평가에 쓰는 일반 댓글과 함정이 설정대로 만들어지는지."""

    def test_시간_함정_계정은_한_번씩만_나온다(self):
        for seed in range(5):
            data = generate(load_products(FIXTURE), Config(seed=seed, n_videos=4, n_organic_accounts=30, n_decoys=6))
            author = data.comments.set_index("comment_id")["author_channel_id"]
            for decoy in data.decoys:
                if decoy["kind"] == "time":
                    self.assertTrue(author.loc[decoy["comment_ids"]].is_unique)

    def test_팬은_loyal_favorite가_1이면_한_제품만_언급한다(self):
        cfg = Config(seed=1, n_videos=10, n_organic_accounts=50, n_decoys=0, n_campaigns=0, loyal_ratio=1, loyal_favorite=1)
        data = generate(load_products(FIXTURE), cfg)
        matcher = ProductMatcher(FIXTURE)
        product = data.comments["text"].map(lambda t: matcher.primary(matcher.find(t)))
        self.assertEqual(product.groupby(data.comments["author_channel_id"]).nunique().max(), 1)
