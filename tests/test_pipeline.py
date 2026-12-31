import contextlib
import hashlib
import io
import json
import os
import subprocess
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest import mock

import pandas as pd
import pyarrow.parquet as pq

from src.collection.schema import SCHEMAS, table_from_rows
from src.collection.storage import write_collection
from src.detector import ProductMatcher, detect
from src.pipeline import STAGES, PipelineConfig, PipelineRun
from src.pipeline.evidence import _validator, account_label, common_expressions, find_expression

REPO = Path(__file__).resolve().parents[1]
RUN_ID = "run_20261229T000000Z"
PRODUCTS = str(REPO / "tests/fixtures/product_dict_small.json")
SMALL = {"seed": 3, "n_videos": 20, "n_organic_accounts": 1500, "n_campaigns": 6, "balanced": True}


def make_run(root, run_id=RUN_ID, **config):
    config = {"source": "synthetic", "synthetic": SMALL, "products": PRODUCTS, **config}
    return PipelineRun(run_id, PipelineConfig(**config), root=root)


def quiet(function, *args):
    with contextlib.redirect_stdout(io.StringIO()) as printed:
        function(*args)
    return printed.getvalue()


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


class SyntheticRunTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temporary = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temporary.cleanup)
        cls.run_ = make_run(temporary.name)
        quiet(cls.run_.run)
        cls.output = cls.run_.path("output")
        cls.candidates = load(cls.output / "candidates.json")["candidates"]
        cls.evidence = [load(cls.output / c["evidenceFile"]) for c in cls.candidates]

    def test_단계를_나눠도_탐지기를_한번에_돌린_결과와_같다(self):
        tables = self.run_.path("pseudonymize")
        expected = detect(
            pd.read_parquet(tables / "videos.parquet"), pd.read_parquet(tables / "comments.parquet"), ProductMatcher(PRODUCTS)
        )
        actual = pd.read_parquet(self.run_.path("score") / "candidates.parquet")
        self.assertGreater(len(actual), 0)
        for column in ("cluster_id", "product_id", "suspicion_score", "rank"):
            self.assertEqual(actual[column].to_list(), expected[column].to_list())
        self.assertEqual([list(i) for i in actual["comment_ids"]], expected["comment_ids"].to_list())

    def test_출력은_문서화한_스키마와_같다(self):
        for name in ("candidates", "rows"):
            _validator(name).validate(load(self.output / f"{name}.json"))
        for evidence in self.evidence:
            _validator("evidence").validate(evidence)
        extra = {**self.evidence[0], "channelId": "x"}
        self.assertFalse(_validator("evidence").is_valid(extra))

    def test_화면용_파일에는_채널_ID가_없다(self):
        for path in [self.output / "candidates.json", *(self.output / "evidence").glob("*.json")]:
            self.assertNotRegex(path.read_text(encoding="utf-8"), r"ch_[0-9a-f]|UC[\w-]{22}")

    def test_증거_안의_개수와_라벨이_서로_맞는다(self):
        for candidate, evidence in zip(self.candidates, self.evidence):
            comments = evidence["comments"]
            self.assertEqual({c["commentId"] for c in comments}, set(candidate["commentIds"]))
            self.assertEqual(len(evidence["accounts"]), candidate["accountCount"])
            self.assertEqual(len(evidence["graph"]["videos"]), candidate["videoCount"])
            self.assertEqual({c["accountLabel"] for c in comments}, {a["accountLabel"] for a in evidence["accounts"]})
            for counts in (evidence["accounts"], evidence["graph"]["edges"], evidence["timeline"]["buckets"]):
                self.assertEqual(sum(c["commentCount"] for c in counts), candidate["commentCount"])
            contributions = sum(s["contribution"] for s in evidence["signals"].values())
            self.assertAlmostEqual(contributions, candidate["suspicionScore"], places=3)

    def test_적재용_행은_후보_댓글과_참조하는_영상_채널을_모두_담는다(self):
        rows = load(self.output / "rows.json")
        self.assertEqual({c["commentId"] for c in rows["comments"]}, {i for c in self.candidates for i in c["commentIds"]})
        videos, channels = {v["videoId"] for v in rows["videos"]}, {c["channelId"] for c in rows["channels"]}
        self.assertTrue(all(c["videoId"] in videos and c["authorChannelId"] in channels for c in rows["comments"]))
        self.assertTrue(all(v["uploaderChannelId"] in channels for v in rows["videos"]))

    def test_run_manifest_json은_만들지_않는다(self):
        self.assertEqual(list(self.run_.dir.rglob("run-manifest.json")), [])


class ResumeTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = temporary.name

    def test_중간에_끊기면_끝난_단계는_건너뛰고_끊긴_단계부터_다시_한다(self):
        run = make_run(self.root)
        folder, original = STAGES["score"]

        def interrupted(run, out):
            (out / "candidates.parquet").write_bytes(b"half")
            raise KeyboardInterrupt

        with mock.patch.dict(STAGES, {"score": (folder, interrupted)}), self.assertRaises(KeyboardInterrupt):
            quiet(run.run)
        self.assertFalse(run.is_done("score"))
        before = {p: p.stat().st_mtime_ns for p in run.dir.rglob("*") if p.is_file() and ".partial" not in str(p)}

        calls = []
        spies = {
            name: (sub, lambda r, o, name=name, f=function: calls.append(name) or f(r, o)) for name, (sub, function) in STAGES.items()
        }
        with mock.patch.dict(STAGES, spies):
            printed = quiet(make_run(self.root).run)
        self.assertEqual(calls, ["score", "output"])
        self.assertEqual(printed.count("[건너뜀]"), 4)
        self.assertEqual(before, {p: p.stat().st_mtime_ns for p in before})
        self.assertEqual(list(run.dir.glob(".partial-*")), [])

    def test_설정이_바뀌거나_산출물이_달라지면_이어서_하지_않는다(self):
        run = make_run(self.root)
        quiet(run.stage, "collect")
        with self.assertRaisesRegex(ValueError, "top"):
            make_run(self.root, top=5)
        (run.path("collect") / "videos.parquet").write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "videos.parquet"):
            quiet(run.stage, "collect")

    def test_같은_객체로_이어가도_바뀐_설정과_앞_단계_파일을_알아낸다(self):
        laws = Path(self.root) / "laws.json"
        laws.write_bytes((REPO / "resources/related_laws.json").read_bytes())
        run = make_run(self.root, laws=str(laws))
        for name in list(STAGES)[:5]:
            quiet(run.stage, name)
        original = laws.read_text(encoding="utf-8")
        laws.write_text(original + "\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "laws"):
            quiet(run.stage, "output")
        laws.write_text(original, encoding="utf-8")
        (run.path("preprocess") / "comments.parquet").write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "comments.parquet"):
            quiet(run.stage, "output")

    def test_가명_키는_설정_기록에_남기지_않는다(self):
        run = make_run(self.root, synthetic={**SMALL, "pseudonym_key": "secret-key-value"})
        self.assertNotIn("secret-key-value", (run.dir / "run.json").read_text(encoding="utf-8"))
        with self.assertRaisesRegex(ValueError, "synthetic"):
            make_run(self.root)
        self.assertEqual(run.config.synthetic["pseudonym_key"], "secret-key-value")

    def test_앞_단계가_없으면_실행하지_않는다(self):
        with self.assertRaisesRegex(RuntimeError, "collect"):
            make_run(self.root).stage("score")


class CollectedDataTest(unittest.TestCase):
    """수집기가 만드는 형식의 작은 표로, 실제 데이터에서만 나오는 경우를 확인한다."""

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.now = datetime.now(UTC).replace(microsecond=0)

    def write(self, target, comments, collected_at=None, status="complete", run_id=RUN_ID, uploaded_ago=timedelta(days=2)):
        """comments: (작성자 또는 None, 본문)"""
        at = collected_at or self.now
        channel = lambda v: "ch_" + hashlib.sha256(v.encode()).hexdigest()  # noqa: E731
        authors = {a for a, _ in comments if a} | {"uploader"}
        rows = {
            "videos": [
                dict(video_id="abcdefghijk", channel_id=channel("uploader"), title="t", description=None, published_at=at - uploaded_ago,
                     duration_seconds=None, view_count=None, like_count=None, comment_count=None, collected_at=at)
            ],
            "channels": [
                dict(channel_id=channel(a), published_at=None, subscriber_count=None, video_count=None, view_count=None, collected_at=at)
                for a in sorted(authors)
            ],
            "comments": [
                dict(comment_id="cm_" + hashlib.sha256(str(i).encode()).hexdigest(), video_id="abcdefghijk",
                     author_channel_id=channel(a) if a else None, parent_comment_id=None, text=text,
                     published_at=at - timedelta(days=1), updated_at=None, like_count=None, reply_count=0, collected_at=at)
                for i, (a, text) in enumerate(comments)
            ],
        }  # fmt: skip
        write_collection(
            {name: table_from_rows(name, rows[name]) for name in SCHEMAS}, target, run_id=run_id, shard_id="shard_01",
            pseudonym_key_version="v1", started_at=at, finished_at=at, collection_status=status,
        )  # fmt: skip

    def test_작성자를_모르는_댓글과_제품명만_있는_댓글이_있어도_끝까지_돈다(self):
        info = list(ProductMatcher(PRODUCTS).products.values())
        same = f"여드름 때문에 고생했는데 {info[0].brand} {info[0].name} 쓰고 좋아졌어요"
        # 한 제품은 제품명만 적은 댓글뿐이다
        comments = [(f"user{i}", same) for i in range(5)] + [(None, same)] + [(f"fan{i}", f"{info[1].name}") for i in range(6)]
        self.write(self.root / "in", comments)
        run = make_run(self.root / "runs", source="collected", input_dir=str(self.root / "in"))
        quiet(run.run)
        result = load(run.path("output") / "candidates.json")
        self.assertEqual(result["sourceKind"], "youtube")
        self.assertEqual([c["commentCount"] for c in result["candidates"]], [5])
        evidence = load(run.path("output") / "evidence/C001.json")
        self.assertIsNone(evidence["accounts"][0]["accountAgeDays"])
        self.assertEqual(evidence["timeline"]["baselineEarlyShare"], 0.0)  # 작성자를 모르는 같은 제품 댓글 1개

    def test_게시_전_댓글은_집중_구간_비율에_세지_않는다(self):
        info = list(ProductMatcher(PRODUCTS).products.values())[0]
        same = f"여드름 때문에 고생했는데 {info.brand} {info.name} 쓰고 좋아졌어요"
        comments = [(f"user{i}", same) for i in range(5)] + [("other", f"{info.name} 어디서 사요")]
        self.write(self.root / "in", comments, uploaded_ago=timedelta(hours=23))  # 댓글이 게시 1시간 전에 달렸다
        run = make_run(self.root / "runs", source="collected", input_dir=str(self.root / "in"))
        quiet(run.run)
        evidence = load(run.path("output") / "evidence/C001.json")
        self.assertEqual({c["minutesAfterUpload"] for c in evidence["comments"]}, {0})
        self.assertEqual(evidence["timeline"]["earlyShare"], 0.0)
        self.assertEqual(evidence["timeline"]["baselineEarlyShare"], 0.0)
        self.assertIn("안 비율 0%", evidence["signals"]["time"]["evidences"][0])

    def test_실행_폴더는_소유자만_읽을_수_있다(self):
        old = os.umask(0o022)
        try:
            run = make_run(self.root / "runs")
        finally:
            os.umask(old)
        self.assertEqual(run.dir.stat().st_mode & 0o777, 0o700)

    def test_후보가_없어도_빈_목록으로_끝난다(self):
        for name, comments in {"one": [("a", "안녕하세요")], "none": []}.items():
            with self.subTest(name):
                self.write(self.root / name, comments)
                run = make_run(self.root / f"runs-{name}", source="collected", input_dir=str(self.root / name))
                quiet(run.run)
                self.assertEqual(load(run.path("output") / "candidates.json")["candidates"], [])

    def test_기한이_지났거나_원본_ID가_있거나_체크섬이_다르면_멈춘다(self):
        self.write(self.root / "old", [("a", "안녕")], collected_at=self.now - timedelta(days=31))
        with self.assertRaisesRegex(ValueError, "보관 기한"):
            quiet(make_run(self.root / "r1", source="collected", input_dir=str(self.root / "old")).run)

        self.write(self.root / "raw", [("a", "안녕")])
        path = self.root / "raw/comments.parquet"
        frame = pd.read_parquet(path).assign(author_channel_id="UC" + "a" * 22)
        frame.to_parquet(path, index=False)
        with self.assertRaisesRegex(ValueError, "체크섬"):
            quiet(make_run(self.root / "r2", source="collected", input_dir=str(self.root / "raw")).run)
        manifest = load(self.root / "raw/manifest.json")
        del manifest["files"]
        (self.root / "raw/manifest.json").write_text(json.dumps(manifest))
        with self.assertRaisesRegex(ValueError, "가명 ID"):
            quiet(make_run(self.root / "r3", source="collected", input_dir=str(self.root / "raw")).run)

    def test_수집이_일부만_끝나면_체크포인트를_남기고_다시_실행하면_이어진다(self):
        master = self.root / "master.json"
        master.write_text("[]")
        run = make_run(self.root / "runs", source="youtube", master=str(master), shard="shard_01")
        works = []

        def collector(command, **_):
            options = dict(zip(command[3::2], command[4::2]))
            works.append(options["--work"])
            Path(options["--work"]).mkdir(parents=True, exist_ok=True)
            partial = len(works) == 1
            self.write(Path(options["--out"]), [("a", "안녕")], status="partial" if partial else "complete")
            return subprocess.CompletedProcess(command, 2 if partial else 0, "", "")

        with mock.patch("src.pipeline.stages.subprocess.run", collector):
            with self.assertRaisesRegex(RuntimeError, "이어서 수집"):
                quiet(run.stage, "collect")
            self.assertFalse(run.is_done("collect"))
            quiet(run.stage, "collect")
        self.assertEqual(works[0], works[1])
        self.assertTrue(Path(works[0]).exists())
        self.assertEqual(pq.read_metadata(run.path("collect") / "comments.parquet").num_rows, 1)


    def test_수집이_끝난_뒤_단계가_끊기면_다시_수집하지_않는다(self):
        master = self.root / "master.json"
        master.write_text("[]")
        run = make_run(self.root / "runs", source="youtube", master=str(master), shard="shard_01")
        calls = []

        def collector(command, **_):
            calls.append(command)
            self.write(Path(dict(zip(command[3::2], command[4::2]))["--out"]), [("a", "안녕")])
            return subprocess.CompletedProcess(command, 1 if len(calls) == 1 else 0, "", "")

        with mock.patch("src.pipeline.stages.subprocess.run", collector):
            with self.assertRaisesRegex(RuntimeError, "중단"):  # 결과는 만들었지만 S3에 올리다 실패
                quiet(run.stage, "collect")
            with mock.patch("src.pipeline.stages.shutil.copyfile", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
                quiet(run.stage, "collect")
            quiet(run.stage, "collect")
        self.assertEqual(len(calls), 2)
        self.assertTrue(run.is_done("collect"))


class EvidenceRuleTest(unittest.TestCase):
    """vidi-backend 증거 상세 API와 같은 결과가 나와야 하는 규칙."""

    def test_계정_라벨(self):
        self.assertEqual([account_label(i) for i in (0, 25, 26, 27, 702)], ["계정 A", "계정 Z", "계정 AA", "계정 AB", "계정 AAA"])

    def test_공통_표현_위치는_다른_계정과_겹친_두_단어_이상이고_UTF16_기준이다(self):
        texts = {"1": "😊 정말 순해요, 추천해요", "2": "정말 순해요 추천해요!", "3": "정말 달라요"}
        found = common_expressions(texts, {"1": "a", "2": "b", "3": "b"})
        self.assertEqual(found["1"], [{"start": 3, "end": 15}])
        self.assertEqual(found["2"], [{"start": 0, "end": 11}])
        self.assertEqual(found["3"], [])
        self.assertEqual(common_expressions({"1": "정말 순해요", "2": "정말 순해요"}, {"1": "a", "2": "a"}), {"1": [], "2": []})

    def test_관련_표현은_BE_테스트와_같은_결과다(self):
        rules = {r["type"]: r for r in load(REPO / "resources/related_laws.json")["rules"]}
        cases = {
            "의약품 오인 표현": {
                "여드름이 없어졌어요": "여드름이 없어졌어요",
                "이거 쓰고 좁쌀 싹 사라졌음ㅋㅋ": "좁쌀 싹 사라졌음",
                "피부과 치료 중이에요. 근데 이걸로 트러블 사라졌어요": "트러블 사라졌어요",
                "안 없어지던 여드름이 없어졌어요": "여드름이 없어졌어요",
                "피부과에서 여드름이 치료됐어요": None,
                "여드름 치료 받고 없어졌어요": None,
                "트러블이 안 없어져요": None,
                "트러블이 없어졌으면 좋겠어요": None,
                "여드름 없어졌나요": None,
                "여드름 없어졌어요?": None,
                "여드름이 고민이에요. 건조함은 사라졌어요": None,
                "트러블이 진정됐어요": None,
            },
            "직접 구매 주장": {
                "내돈내산이에요": "내돈내산이에요",
                "내 돈 내 산 후기": "내 돈 내 산",
                "제 돈 주고 샀어요": "제 돈 주고 샀어요",
                "내돈내산 아니에요": None,
                "내돈내산이 아니라 협찬이래요": None,
                "내돈내산인가요": None,
                "내돈내산이에요?": None,
            },
        }
        for name, texts in cases.items():
            for text, expected in texts.items():
                with self.subTest(text):
                    self.assertEqual(find_expression(rules[name], text), expected)


class NotebookTest(unittest.TestCase):
    def test_노트북은_출력_없이_저장하고_모든_단계를_실행한다(self):
        notebook = load(REPO / "notebooks/analysis_pipeline.ipynb")
        cells = [c for c in notebook["cells"] if c["cell_type"] == "code"]
        self.assertTrue(all(c["outputs"] == [] and c["execution_count"] is None for c in cells))
        code = ["".join(c["source"]) for c in cells]
        self.assertEqual([c.split('"')[1] for c in code if c.startswith("run.stage(")], list(STAGES))

        self.addCleanup(os.chdir, os.getcwd())
        with tempfile.TemporaryDirectory() as root, mock.patch("subprocess.run"):  # pip 설치는 건너뛴다
            scope = {}
            for source in code:
                source = source.replace('ROOT = "data/runs"', f"ROOT = {root!r}")
                quiet(exec, compile(source, "analysis_pipeline.ipynb", "exec"), scope)
            self.assertTrue(scope["run"].is_done("output"))


if __name__ == "__main__":
    unittest.main()
