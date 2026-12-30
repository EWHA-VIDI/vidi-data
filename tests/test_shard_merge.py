import json
import tempfile
import unittest
from pathlib import Path

import pyarrow.parquet as pq

from src.collection.merge import merge, SHARDS
from src.collection.schema import utc
from src.collection.storage import write_collection
from tests.test_collection_schema import rows, tables


class MergeTest(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root = Path(root.name)

    def write_shards(self, *, tied=False):
        for n, shard in enumerate(SHARDS):
            data = rows()
            minute = 20 if tied else 20 + n
            for group in data.values():
                for row in group:
                    row["collected_at"] = utc(f"2026-11-18T03:{minute}:00Z")
            data["comments"][0]["text"] = shard
            write_collection(tables(data), self.root / shard, run_id="run_20261118T030000Z",
                             shard_id=shard, pseudonym_key_version="v1", source_kind="synthetic",
                             started_at="2026-11-18T03:00:00Z", finished_at="2026-11-18T03:30:00Z")

    def run_merge(self):
        return merge(self.root, self.root / "merged", now=utc("2026-11-19T00:00:00Z"))

    def test_latest_and_overlap(self):
        self.write_shards()
        output = self.run_merge()
        manifest = json.loads((output / "manifest.json").read_text())
        self.assertEqual(manifest["row_counts"], {"videos": 1, "comments": 2, "channels": 2})
        self.assertEqual(manifest["video_overlaps"]["video000001"]["excluded"], list(SHARDS[:-1]))
        self.assertIn("shard_03", pq.read_table(output / "comments.parquet")["text"].to_pylist())
        first = json.loads((self.root / SHARDS[0] / "manifest.json").read_text())
        self.assertEqual(manifest["expires_at"], first["expires_at"])
        with self.assertRaises(FileExistsError):
            self.run_merge()

    def test_equal_timestamp_keeps_first_shard(self):
        self.write_shards(tied=True)
        output = self.run_merge()
        manifest = json.loads((output / "manifest.json").read_text())
        self.assertEqual(manifest["video_overlaps"]["video000001"]["selected"], SHARDS[0])
        self.assertIn(SHARDS[0], pq.read_table(output / "comments.parquet")["text"].to_pylist())

    def test_reject_corrupt_input(self):
        self.write_shards()
        with (self.root / SHARDS[2] / "comments.parquet").open("ab") as stream:
            stream.write(b"x")
        with self.assertRaisesRegex(ValueError, "체크섬"):
            self.run_merge()
        self.assertFalse((self.root / "merged").exists())
