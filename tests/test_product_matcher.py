import json
import tempfile
import unittest
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

from src.product_matcher import Matcher, convert, normalize


class Matching(unittest.TestCase):
    def setUp(self):
        self.matcher = Matcher(
            json.loads(Path("resources/product_dict.json").read_text())
        )

    def ids(self, text):
        return {p for _, p, _ in self.matcher.match(text) if p}

    def test_symbols_and_repeated_product(self):
        self.assertEqual(normalize("ABC- D· 10% +"), "abcd10%+")
        self.assertEqual(
            self.matcher.match("1025 독도-토너 1025독도토너"), [("B001", "P0001", None)]
        )

    def test_brand_and_context(self):
        self.assertFalse(self.ids("마데카 크림"))
        self.assertTrue(
            self.ids("동국제약 마데카 크림") or self.ids("센텔리안24 마데카 크림")
        )
        self.assertEqual(self.matcher.match("VT"), [])
        self.assertTrue(self.matcher.match("VT 리들샷"))
        self.assertEqual(self.matcher.match("토리든")[0][1], None)
        self.assertEqual(self.matcher.match("다이브인")[0][2], "다이브인")

    def test_renewal_and_multiple_products(self):
        self.assertEqual(
            self.ids("1025 독도토너와 어성초 77 히알루론산 수분 진정 토너"),
            {"P0001", "P0002"},
        )

    def test_overlap_status_and_alias(self):
        p = json.loads(Path("resources/product_dict.json").read_text())[0]
        self.matcher = Matcher(
            [
                dict(
                    p,
                    product_name=name,
                    product_id=name,
                    status=status,
                    aliases=[],
                    renewal_names=[],
                )
                for name, status in [
                    ("가나", "unknown"),
                    ("가나다", "discontinued"),
                    ("라마", "retired"),
                ]
            ]
        )
        self.assertEqual(self.ids("가나다 라마"), {"가나다"})
        self.assertEqual(self.ids("가나"), {"가나"})
        self.matcher = Matcher(
            [dict(p, aliases=[{"text": "물방울", "needs_brand": True}])]
        )
        self.assertFalse(self.ids("물방울"))
        self.assertEqual(self.ids("Round Lab 물방울"), {"P0001"})

    def test_parquet(self):
        with tempfile.TemporaryDirectory() as tmp:
            src, out = Path(tmp) / "comments.parquet", Path(tmp) / "out.parquet"
            pq.write_table(
                pa.table(
                    {"comment_id": ["a", "b"], "text": ["1025 독도 토너", "없음"]}
                ),
                src,
            )
            convert(src, out, self.matcher)
            table = pq.read_table(out)
            self.assertNotIn("text", table.column_names)
            self.assertEqual(table["product_id"].to_pylist(), ["P0001", None])

    def test_common_lines_need_brand(self):
        for text, brand, line in [
            ("영상 3번 봤어요", "넘버즈인", "3번"),
            ("피부과에서 레이저 받았어요", "셀퓨전씨", "레이저"),
            ("녹차 마시면서 보는 중", "시드물", "녹차"),
        ]:
            with self.subTest(text=text):
                self.assertEqual(self.matcher.match(text), [])
                self.assertEqual(self.matcher.match(brand + " " + line)[0][2], line)
        self.assertTrue(self.matcher.match("리들샷"))

    def test_failed_second_batch_is_not_published(self):
        with tempfile.TemporaryDirectory() as tmp:
            src, out = Path(tmp) / "in.parquet", Path(tmp) / "out.parquet"
            ids = [str(i) for i in range(4097)]
            pq.write_table(
                pa.table({"comment_id": ids, "text": [""] * 4096 + [None]}), src
            )
            with self.assertRaises((AttributeError, TypeError)):
                convert(src, out, self.matcher)
            self.assertFalse(out.exists())
            self.assertEqual(list(Path(tmp).iterdir()), [src])
            pq.write_table(pa.table({"comment_id": ids, "text": [""] * 4097}), src)
            convert(src, out, self.matcher)
            with self.assertRaises(FileExistsError):
                convert(src, out, self.matcher)
            self.assertEqual(pq.read_metadata(out).num_rows, 4097)
