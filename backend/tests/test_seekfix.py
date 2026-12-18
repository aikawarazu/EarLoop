from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from backend.hub import seekfix


class ApplyExactAudioTest(unittest.TestCase):
    """副本存在才换 URL；没副本保持原样，交给后台转换。"""

    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.sd = Path(self.td.name) / "cbe"
        (self.sd / "media").mkdir(parents=True)
        self.src = self.sd / "media" / "t-audio.abcd1234.mp3"
        self.src.write_bytes(b"ID3" + b"\0" * 4096)

    def tearDown(self):
        self.td.cleanup()

    def unit(self, url="media/t-audio.abcd1234.mp3", kind="audio"):
        return {"audio": [{"id": "t-audio", "kind": kind, "url": url,
                           "mime": "audio/mpeg", "size": 4099}]}

    def test_keeps_mp3_when_copy_missing(self):
        unit = self.unit()
        seekfix.apply(unit, self.sd, queue_missing=False)
        track = unit["audio"][0]
        self.assertEqual(track["url"], "media/t-audio.abcd1234.mp3")
        self.assertEqual(track["mime"], "audio/mpeg")
        self.assertEqual(track["size"], 4099)

    def test_swaps_when_copy_ready(self):
        seekfix.exact_path(self.src).write_bytes(b"\0" * 8192)
        unit = self.unit()
        seekfix.apply(unit, self.sd, queue_missing=False)
        track = unit["audio"][0]
        self.assertEqual(track["url"], "media/t-audio.abcd1234.exact.m4a")
        self.assertEqual(track["mime"], "audio/mp4")
        self.assertEqual(track["size"], 8192)

    def test_ignores_tiny_partial_copy(self):
        seekfix.exact_path(self.src).write_bytes(b"\0" * 16)
        unit = self.unit()
        seekfix.apply(unit, self.sd, queue_missing=False)
        self.assertEqual(unit["audio"][0]["url"], "media/t-audio.abcd1234.mp3")

    def test_leaves_video_remote_and_escaping_urls_alone(self):
        seekfix.exact_path(self.src).write_bytes(b"\0" * 8192)
        for unit in (self.unit(kind="video"),
                     self.unit(url="https://example.com/a.mp3"),
                     self.unit(url="../../a.mp3")):
            seekfix.apply(unit, self.sd, queue_missing=False)
            self.assertNotIn("exact", unit["audio"][0]["url"])
            self.assertEqual(unit["audio"][0]["mime"], "audio/mpeg")


class IngestRuleTest(unittest.TestCase):
    """新落地的音轨必须自动排队生成精确副本。"""

    def test_ingest_enqueues_conversion(self):
        from unittest import mock

        from backend.hub import store

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            sd = root / "cbe"
            (sd / "media").mkdir(parents=True)
            src = root / "a.mp3"
            src.write_bytes(b"ID3" + b"\0" * 128)
            with mock.patch.object(seekfix, "enqueue") as enq:
                dst, rel = store.ingest_media(sd, src, "t-audio")
        enq.assert_called_once_with(dst)
        self.assertEqual(rel, f"media/{dst.name}")


if __name__ == "__main__":
    unittest.main()
