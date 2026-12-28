import json

import pytest

from src.master_list.baseline import BASELINE_CHANNELS
from src.master_list.candidates import discover, publish


class API:
    def uploads_playlists(self, channels):
        return {c: c for c in channels}

    def recent_video_ids(self, *args):
        return ["abcdefghijk"]

    def search_page(self, keyword, *args):
        vid = "12345678901" if "비립종" in keyword else "abcdefghij2"
        return {
            "items": [
                {"id": {"videoId": v}} for v in [vid, "abcdefghijk", "abcdefghij3"]
            ]
        }

    def videos(self, ids):
        return [
            {
                "id": v,
                "snippet": {
                    "title": "여드름 비립종 크림 리뷰"
                    if v != "abcdefghij2"
                    else "여드름 크림",
                    "channelId": next(iter(BASELINE_CHANNELS))
                    if v == "abcdefghijk"
                    else "other",
                    "publishedAt": "2026-02-02T00:00:00Z",
                },
                "statistics": {"commentCount": "0" if v == "abcdefghij3" else "50"},
                "contentDetails": {"duration": "PT3M"},
            }
            for v in set(ids)
        ]


def test_three_shards(tmp_path):
    for shard in (1, 2, 3):
        discover(API(), shard, tmp_path)
    publish(tmp_path)
    for n, expected in enumerate(["abcdefghij2", "12345678901", "abcdefghijk"], 1):
        rows = json.loads((tmp_path / f"candidates/shard_{n:02d}.json").read_text())
        assert [r["video_id"] for r in rows] == [expected]
        assert rows[0]["short_like"]
        assert "channel_id" not in rows[0]
    with pytest.raises(FileExistsError):
        publish(tmp_path)


def test_incomplete(tmp_path):
    discover(API(), 1, tmp_path)
    with pytest.raises(FileNotFoundError):
        publish(tmp_path)
    assert not (tmp_path / "candidates").exists()


def test_latest_metadata_and_earliest_expiry(tmp_path):
    for n in (1, 2, 3):
        discover(API(), n, tmp_path)
        path = tmp_path / f"shard_{n:02d}/source.json"
        source = json.loads(path.read_text())
        assert source["videos_fetched_at"].endswith("+00:00")
        source["videos_fetched_at"] = f"2026-11-0{4 - n}T01:00:00Z"
        for hit in source["hits"]:
            hit["searched_at"] = "2026-11-01T08:30:00+09:00"
        for video in source["videos"]:
            if video["id"] == "abcdefghijk":
                video["statistics"]["commentCount"] = "121" if n == 1 else "0"
        path.write_text(json.dumps(source))
    publish(tmp_path)
    folder = tmp_path / "candidates"
    row = json.loads((folder / "shard_03.json").read_text())[0]
    assert row["commentCount"] == 121
    assert row["fetched_at"] == "2026-11-03T01:00:00+00:00"
    summary = json.loads((folder / "summary.json").read_text())
    assert summary["collected_at_min"] == "2026-10-31T23:30:00+00:00"
    assert summary["expires_at"] == "2026-11-30T23:30:00+00:00"
    assert summary["summary"]


def test_unknown_age_cannot_be_replaced_by_publish_time(tmp_path):
    discover(API(), 1, tmp_path)
    path = tmp_path / "shard_01/source.json"
    source = json.loads(path.read_text())
    del source["videos_fetched_at"]
    path.write_text(json.dumps(source))
    with pytest.raises(ValueError, match="다시 수집"):
        publish(tmp_path)
    assert not (tmp_path / "candidates").exists()
