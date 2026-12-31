import contextlib
import hashlib
import io
import json
import re
import tempfile
import unittest
from unittest import mock

from botocore.exceptions import ClientError
from jsonschema import Draft202012Validator

from src.pipeline import publish
from src.pipeline.publish import MANIFEST_NAME, SCHEMA_PATH, build_manifest
from tests.test_pipeline import RUN_ID, load, make_run, quiet

BUCKET = "test-bucket"
MANIFEST_KEY = f"runs/{RUN_ID}/{MANIFEST_NAME}"


class FakeS3:
    """IfNoneMatch 조건만 흉내 낸 S3. fail_at번째 put에서 연결이 끊긴다."""

    def __init__(self, fail_at=None):
        self.objects, self.order, self.fail_at, self.puts = {}, [], fail_at, 0

    def put_object(self, *, Bucket, Key, Body, IfNoneMatch, **_):
        assert Bucket == BUCKET and IfNoneMatch == "*"
        self.puts += 1
        if self.puts == self.fail_at:
            raise ConnectionError
        if Key in self.objects:
            raise ClientError({"Error": {"Code": "PreconditionFailed"}}, "PutObject")
        self.objects[Key] = Body
        self.order.append(Key)

    def get_object(self, *, Bucket, Key):
        return {"Body": io.BytesIO(self.objects[Key])}


def upload(run, s3, topic_id=1):
    with contextlib.redirect_stdout(io.StringIO()):
        return publish(run, s3, BUCKET, topic_id)


class PublishTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temporary = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temporary.cleanup)
        cls.run_ = make_run(temporary.name)
        quiet(cls.run_.run)

    def test_결과_파일을_모두_올린_뒤_manifest를_마지막에_올린다(self):
        s3 = FakeS3()
        self.assertEqual(upload(self.run_, s3), MANIFEST_KEY)
        self.assertEqual(s3.order[-1], MANIFEST_KEY)
        manifest = json.loads(s3.objects[MANIFEST_KEY])
        self.assertEqual((manifest["runId"], manifest["topicId"], manifest["kind"]), (RUN_ID, 1, "analysis"))
        listed = {f"runs/{RUN_ID}/{f['path']}": f for f in manifest["files"]}
        self.assertEqual(set(listed), set(s3.order[:-1]))
        for key, file in listed.items():
            self.assertEqual(file["sha256"], hashlib.sha256(s3.objects[key]).hexdigest())
            self.assertEqual(file["size"], len(s3.objects[key]))

    def test_manifest는_후보가_가리키는_증거_파일을_모두_담는다(self):
        s3 = FakeS3()
        upload(self.run_, s3)
        paths = {f["path"] for f in json.loads(s3.objects[MANIFEST_KEY])["files"]}
        candidates = load(self.run_.path("output") / "candidates.json")["candidates"]
        expected = {"candidates.json", "rows.json", *(c["evidenceFile"] for c in candidates)}
        self.assertEqual(paths, {f"analysis/schema_v1/{name}" for name in expected})

    def test_업로드가_끊기면_manifest가_없고_다시_실행하면_이어_올린다(self):
        s3 = FakeS3(fail_at=3)
        with self.assertRaises(ConnectionError):
            upload(self.run_, s3)
        self.assertNotIn(MANIFEST_KEY, s3.objects)
        first = list(s3.order)
        upload(self.run_, s3)
        self.assertEqual(s3.order[: len(first)], first)
        self.assertEqual(s3.order[-1], MANIFEST_KEY)
        self.assertEqual(len(s3.order), len(set(s3.order)))

    def test_다_올린_뒤_다시_실행해도_새로_쓰지_않는다(self):
        s3 = FakeS3()
        upload(self.run_, s3)
        before = list(s3.order)
        upload(self.run_, s3)
        self.assertEqual(s3.order, before)

    def test_같은_실행에_다른_내용이_있으면_덮어쓰지_않고_멈춘다(self):
        s3 = FakeS3()
        upload(self.run_, s3, topic_id=1)
        original = s3.objects[MANIFEST_KEY]
        with self.assertRaises(FileExistsError):
            upload(self.run_, s3, topic_id=2)
        self.assertEqual(s3.objects[MANIFEST_KEY], original)

    def test_권한_오류는_이미_있는_파일로_보지_않는다(self):
        s3 = FakeS3()
        denied = ClientError({"Error": {"Code": "AccessDenied"}}, "PutObject")
        with mock.patch.object(s3, "put_object", side_effect=denied), self.assertRaises(ClientError):
            upload(self.run_, s3)

    def test_동시_요청과_겹치면_다시_올린다(self):
        s3, put = FakeS3(), FakeS3.put_object
        conflict = ClientError({"Error": {"Code": "ConditionalRequestConflict"}}, "PutObject")
        replies = iter([conflict, conflict])

        def flaky(**kwargs):
            if error := next(replies, None):
                raise error
            put(s3, **kwargs)

        with mock.patch.object(s3, "put_object", side_effect=flaky), mock.patch("src.pipeline.publish.time.sleep") as sleep:
            upload(self.run_, s3)
        self.assertEqual(sleep.call_count, 2)
        self.assertEqual(s3.order[-1], MANIFEST_KEY)

    def test_계속_겹치면_세_번만_시도하고_멈춘다(self):
        s3 = FakeS3()
        conflict = ClientError({"Error": {"Code": "ConditionalRequestConflict"}}, "PutObject")
        with (
            mock.patch.object(s3, "put_object", side_effect=conflict) as put,
            mock.patch("src.pipeline.publish.time.sleep"),
            self.assertRaisesRegex(ClientError, "ConditionalRequestConflict"),
        ):
            upload(self.run_, s3)
        self.assertEqual(put.call_count, 3)

    def test_보관_기한이_지난_수집_데이터는_올리지_않는다(self):
        s3 = FakeS3()
        # 합성 데이터의 기한은 이미 지났으므로 출처만 수집 데이터로 바꿔 본다
        read = lambda path: {**load(path), "sourceKind": "youtube"} if path.name == "candidates.json" else load(path)  # noqa: E731
        with mock.patch("src.pipeline.publish.read_json", side_effect=read), self.assertRaisesRegex(ValueError, "보관 기한"):
            upload(self.run_, s3)
        self.assertEqual(s3.objects, {})

    def test_업로드_중에_파일이_바뀌면_manifest를_올리지_않는다(self):
        s3 = FakeS3()
        manifest = build_manifest(self.run_, 1)
        manifest["files"][-1]["sha256"] = "0" * 64
        with mock.patch("src.pipeline.publish.build_manifest", return_value=manifest), self.assertRaisesRegex(ValueError, "바뀌었습니다"):
            upload(self.run_, s3)
        self.assertNotIn(MANIFEST_KEY, s3.objects)

    def test_스키마는_후보_목록과_행_파일이_하나씩_있어야_통과한다(self):
        validator = Draft202012Validator(load(SCHEMA_PATH))
        manifest = build_manifest(self.run_, 1)
        self.assertTrue(validator.is_valid(manifest))
        for name in ("candidates.json", "rows.json"):
            core = [f for f in manifest["files"] if f["path"].endswith(f"/{name}")]
            without = [f for f in manifest["files"] if f not in core]
            self.assertFalse(validator.is_valid({**manifest, "files": without}))
            self.assertFalse(validator.is_valid({**manifest, "files": manifest["files"] + core}))

    def test_다른_실행의_결과면_올리지_않는다(self):
        s3 = FakeS3()
        other = {**load(self.run_.path("output") / "candidates.json"), "runId": "run_20261230T000000Z"}
        with mock.patch("src.pipeline.publish.read_json", return_value=other), self.assertRaisesRegex(ValueError, "다른 실행"):
            upload(self.run_, s3)
        self.assertEqual(s3.objects, {})

    def test_출력_단계가_끝나지_않았으면_올리지_않는다(self):
        with tempfile.TemporaryDirectory() as root:
            with self.assertRaises(RuntimeError):
                upload(make_run(root), FakeS3())

    def test_스키마의_경로_규칙은_상위_폴더를_허용하지_않는다(self):
        pattern = load(SCHEMA_PATH)["properties"]["files"]["items"]["properties"]["path"]["pattern"]
        self.assertIsNone(re.search(pattern, "analysis/schema_v1/../rows.json"))


if __name__ == "__main__":
    unittest.main()
