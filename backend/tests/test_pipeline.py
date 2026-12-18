from __future__ import annotations

import json
import shutil
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import patch

from backend.hub.config import Config
from backend.hub.http import Handler, HubServer


class PipelineTest(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.mkdtemp()
        self.root = Path(self.td)
        self.cfg = Config(data=self.root / "data", legacy_roots=[],
                          host="127.0.0.1", port=0)
        self.srv = HubServer(("127.0.0.1", 0), Handler, self.cfg)
        self.base = f"http://127.0.0.1:{self.srv.server_address[1]}"
        self.thread = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        shutil.rmtree(self.td, ignore_errors=True)

    def post(self, path, obj=None, raw=None, headers=None):
        data = raw if raw is not None else json.dumps(obj or {}).encode()
        h = {"Content-Type": "application/json"} if raw is None else {}
        h.update(headers or {})
        req = urllib.request.Request(self.base + path, data=data, headers=h)
        with urllib.request.urlopen(req, timeout=30) as response:
            return response.status, json.loads(response.read())

    def get(self, path):
        with urllib.request.urlopen(self.base + path, timeout=20) as response:
            return response.status, json.loads(response.read())

    def upload(self, name, data):
        return self.post(
            "/api/v1/upload", raw=data,
            headers={"X-File-Name": name})[1]

    def make_series(self, count=1):
        files = []
        for index in range(count):
            lrc = (
                "[00:00.00]So remember with adjectives | 所以记住形容词\n"
                "[00:02.00]like tired, expensive and difficult | 比如疲惫、昂贵和困难\n"
                "[00:04.00]you can use very or extremely. | 你可以用 very 或 extremely。\n"
            ).encode()
            audio = self.upload(f"lesson{index + 1}.mp3", b"ID3fake-audio")
            sub = self.upload(f"lesson{index + 1}.lrc", lrc)
            files.extend([audio["fileId"], sub["fileId"]])
        _, series = self.post("/api/v1/series", {
            "title": "流水线测试", "files": files})
        return series["id"]

    def wait_job(self, job_id):
        payload = {}
        for _ in range(120):
            _, payload = self.get(f"/api/v1/jobs/{job_id}")
            if payload["status"] in ("done", "failed", "cancelled"):
                return payload
            time.sleep(0.05)
        self.fail(f"任务未结束：{payload}")

    def test_pipeline_runs_in_order_and_preserves_asr_origin(self):
        from backend.hub import store
        from lrcstudio.engine import ai as ai_mod

        sid = self.make_series()
        before = store.load_unit(self.cfg, sid, "u001")["audio"][0]["subtitles"][0]
        order = []

        def fake_align(path, opts, *, on_progress=None, cancel=None):
            order.append("asr")
            return {"sentences": [
                {"start": 0.0, "end": 1.8, "en": "So remember with adjectives", "zh": "所以记住形容词"},
                {"start": 2.0, "end": 3.8, "en": "like tired, expensive and difficult", "zh": "比如疲惫、昂贵和困难"},
                {"start": 4.0, "end": 6.0, "en": "you can use very or extremely.", "zh": "你可以用 very 或 extremely。"},
            ]}

        def fake_fix(rows, cfg, mode="fix", on_progress=None, cancel=None, allow_drop=True):
            order.append("fix")
            return {"sentences": [row.to_dict() for row in rows], "dropped": 0}

        def fake_merge(rows, cfg, **kwargs):
            order.append("merge")
            return {
                "groups": [[0, 1, 2]],
                "sentences": [{"start": rows[0].start, "end": rows[-1].end,
                               "en": "So remember with adjectives like tired, expensive and difficult you can use very or extremely.",
                               "zh": "所以记住形容词比如疲惫、昂贵和困难你可以用 very 或 extremely。"}],
            }

        def fake_chapters(rows, cfg, **kwargs):
            order.append("chapters")
            return {"chapters": [{"label": "全章", "start": 0, "end": 1}], "targetMinutes": 5}

        def fake_enrich(cfg, sid, uid, pid="main", **kwargs):
            order.append("enrich")
            return {"counts": {"words": 2}, "pack": None, "warnings": []}

        with patch.object(self.srv.studio, "align", side_effect=fake_align), \
                patch.object(ai_mod, "process", side_effect=fake_fix), \
                patch.object(ai_mod, "merge_sentences", side_effect=fake_merge), \
                patch.object(ai_mod, "chapter_sentences", side_effect=fake_chapters), \
                patch("backend.hub.ai_ops.enrich_unit", side_effect=fake_enrich):
            _, job = self.post(f"/api/v1/series/{sid}/batch", {
                "op": "pipeline",
                "stages": ["summary", "chapters", "merge", "fix", "asr", "words"],
                "model": "small.en", "lang": "en", "beamSize": 1, "cpuThreads": 8,
            })
            payload = self.wait_job(job["jobId"])

        self.assertEqual("done", payload["status"], payload)
        self.assertEqual(["asr", "fix", "merge", "chapters", "enrich"], order)
        unit = store.load_unit(self.cfg, sid, "u001")
        pack = unit["audio"][0]["subtitles"][0]
        self.assertEqual(1, unit["sentenceCount"])
        self.assertEqual("ai-merge", pack["source"])
        self.assertEqual(before["file"], pack["asrOriginal"]["file"])
        self.assertTrue((store.series_dir(self.cfg, sid) / before["file"]).is_file())
        self.assertEqual([[0, 1, 2]], pack["merge"]["groups"])
        self.assertEqual({"chapters": [{"label": "全章", "start": 0, "end": 1}],
                          "chapterMinutes": 5}, pack["segmentation"])

    def test_pipeline_forwards_asr_model_separately_from_ai_model(self):
        from backend.hub import store
        from lrcstudio.engine import ai as ai_mod

        sid = self.make_series()
        asr_calls = []
        ai_calls = []

        def fake_align(path, opts, *, on_progress=None, cancel=None):
            asr_calls.append(opts)
            return {"sentences": [
                {"start": 0.0, "end": 1.0, "en": "Hello.", "zh": ""},
                {"start": 2.0, "end": 3.0, "en": "Bye.", "zh": ""},
            ]}

        def fake_process(rows, cfg, mode="fix", on_progress=None, cancel=None, allow_drop=True):
            ai_calls.append(cfg)
            return {"sentences": [row.to_dict() for row in rows], "dropped": 0}

        with patch.object(self.srv.studio, "align", side_effect=fake_align), \
                patch.object(ai_mod, "process", side_effect=fake_process):
            _, job = self.post(f"/api/v1/series/{sid}/batch", {
                "op": "pipeline", "stages": ["asr", "fix"],
                "model": "test-ai-model", "asrModel": "large-v3",
            })
            payload = self.wait_job(job["jobId"])

        self.assertEqual("done", payload["status"], payload)
        self.assertEqual("large-v3", asr_calls[0]["model"])
        self.assertEqual("test-ai-model", ai_calls[0]["model"])
        pack = store.load_unit(self.cfg, sid, "u001")["audio"][0]["subtitles"][0]
        self.assertIn("Whisper large-v3", pack["note"])

    def test_pipeline_chapter_only_keeps_lrc_and_sentences(self):
        from backend.hub import store
        from lrcstudio.engine import ai as ai_mod

        sid = self.make_series()
        before = store.load_unit(self.cfg, sid, "u001")["audio"][0]["subtitles"][0]
        rows_before = [row.to_dict() for row in store.get_subtitle(self.cfg, sid, "u001")[3]]
        with patch.object(ai_mod, "chapter_sentences", return_value={
            "chapters": [{"label": "全章", "start": 0, "end": 3}], "targetMinutes": 5
        }):
            _, job = self.post(f"/api/v1/series/{sid}/batch", {
                "op": "pipeline", "stages": ["chapters"]})
            payload = self.wait_job(job["jobId"])

        self.assertEqual("done", payload["status"], payload)
        after = store.load_unit(self.cfg, sid, "u001")["audio"][0]["subtitles"][0]
        self.assertEqual(before["file"], after["file"])
        self.assertEqual(before["version"] + 1, after["version"])
        self.assertEqual(rows_before, [row.to_dict() for row in store.get_subtitle(self.cfg, sid, "u001")[3]])

    def test_pipeline_merge_failure_does_not_write_partial_result(self):
        from backend.hub import store
        from lrcstudio.engine import ai as ai_mod

        sid = self.make_series()
        before = store.load_unit(self.cfg, sid, "u001")["audio"][0]["subtitles"][0]
        with patch.object(ai_mod, "merge_sentences", side_effect=RuntimeError("分组不完整")):
            _, job = self.post(f"/api/v1/series/{sid}/batch", {
                "op": "pipeline", "stages": ["merge"]})
            payload = self.wait_job(job["jobId"])

        self.assertEqual("done", payload["status"], payload)
        self.assertEqual(1, payload["result"]["failed"])
        after = store.load_unit(self.cfg, sid, "u001")["audio"][0]["subtitles"][0]
        self.assertEqual(before["file"], after["file"])
        self.assertEqual(before["version"], after["version"])

    def test_pipeline_rejects_unknown_stage(self):
        sid = self.make_series()
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self.post(f"/api/v1/series/{sid}/batch", {
                "op": "pipeline", "stages": ["merge", "unknown"]})
        self.assertEqual(400, ctx.exception.code)

    def test_pipeline_fix_failure_reports_stage_and_keeps_subtitles(self):
        from backend.hub import store
        from lrcstudio.engine import ai as ai_mod

        sid = self.make_series()
        before = [row.to_dict() for row in store.get_subtitle(self.cfg, sid, "u001")[3]]

        def fake_fix(rows, cfg, mode="fix", on_progress=None, cancel=None, allow_drop=True):
            return {"sentences": [row.to_dict() for row in rows[:-1]], "dropped": 1}

        with patch.object(ai_mod, "process", side_effect=fake_fix):
            _, job = self.post(f"/api/v1/series/{sid}/batch", {
                "op": "pipeline", "stages": ["fix"]})
            payload = self.wait_job(job["jobId"])

        self.assertEqual("done", payload["status"], payload)
        result = payload["result"]
        self.assertEqual(0, result["ok"])
        self.assertEqual(1, result["failed"])
        error = result["errors"][0]
        self.assertEqual("fix", error["stage"])
        self.assertEqual("语义纠错", error["stageLabel"])
        self.assertIn("3 → 2 句", error["error"])
        self.assertIn("已拒绝写入", error["error"])
        self.assertEqual(before, [row.to_dict() for row in store.get_subtitle(self.cfg, sid, "u001")[3]])

    def test_pipeline_reports_warning_summary_and_word_stats(self):
        from backend.hub import ai_ops, pipeline

        sid = self.make_series()
        fake_enrich = {
            "counts": {"words": 1},
            "stats": {"words": {"generated": 2, "kept": 1,
                                "droppedByReason": {"word_not_in_source": 1}}},
            "warnings": ["丢弃词条（原文没有）：banana"],
        }
        with patch.object(ai_ops, "enrich_unit", return_value=fake_enrich):
            result = pipeline.pipeline_series(self.cfg, sid, None, ["words"])

        self.assertEqual(1, result["ok"])
        self.assertEqual([{"code": "word_not_in_source", "label": "词条词形不匹配", "count": 1}],
                         result["warningSummary"])
        unit = result["units"][0]
        self.assertEqual(1, unit["stats"]["words"]["kept"])
        self.assertEqual("word_not_in_source", unit["warningDetails"][0]["code"])

    def test_pipeline_skips_failed_stage_and_continues_by_default(self):
        from backend.hub import pipeline
        from lrcstudio.engine import ai as ai_mod

        sid = self.make_series()

        def fake_fix(rows, cfg, mode="fix", on_progress=None, cancel=None, allow_drop=True):
            return {"sentences": [row.to_dict() for row in rows[:-1]], "dropped": 1}

        with patch.object(ai_mod, "process", side_effect=fake_fix), \
                patch.object(ai_mod, "chapter_sentences", return_value={
                    "chapters": [{"label": "全章", "start": 0, "end": 2}],
                    "targetMinutes": 5
                }):
            result = pipeline.pipeline_series(
                self.cfg, sid, None, ["fix", "chapters"])

        self.assertEqual(0, result["failed"])
        self.assertEqual(1, result["ok"])
        self.assertEqual(1, result["skipped"])
        self.assertEqual([], result["errors"])
        unit = result["units"][0]
        self.assertTrue(unit["recovered"])
        self.assertEqual("fix", unit["skippedStage"])
        self.assertTrue(any("已跳过失败阶段" in w for w in unit["warnings"]))

    def test_pipeline_strict_mode_keeps_failure(self):
        from backend.hub import pipeline
        from lrcstudio.engine import ai as ai_mod

        sid = self.make_series()

        def fake_fix(rows, cfg, mode="fix", on_progress=None, cancel=None, allow_drop=True):
            return {"sentences": [row.to_dict() for row in rows[:-1]], "dropped": 1}

        with patch.object(ai_mod, "process", side_effect=fake_fix):
            result = pipeline.pipeline_series(
                self.cfg, sid, None, ["fix", "chapters"], strict=True)

        self.assertEqual(1, result["failed"])
        self.assertEqual(0, result["ok"])
        self.assertEqual(0, result["skipped"])
        self.assertEqual("fix", result["errors"][0]["stage"])

    def test_pipeline_continues_after_unit_failure(self):
        from backend.hub import store
        from lrcstudio.engine import ai as ai_mod

        sid = self.make_series(2)
        calls = []

        def fake_merge(rows, cfg, **kwargs):
            calls.append(1)
            if len(calls) == 1:
                raise RuntimeError("分组不完整")
            return {"groups": [[0], [1], [2]], "sentences": [row.to_dict() for row in rows]}

        with patch.object(ai_mod, "merge_sentences", side_effect=fake_merge):
            _, job = self.post(f"/api/v1/series/{sid}/batch", {
                "op": "pipeline", "stages": ["merge"]})
            payload = self.wait_job(job["jobId"])

        self.assertEqual("done", payload["status"], payload)
        self.assertEqual(1, payload["result"]["ok"])
        self.assertEqual(1, payload["result"]["failed"])
        self.assertEqual(2, len(calls))
        self.assertEqual(1, store.load_unit(self.cfg, sid, "u002")["audio"][0]["subtitles"][0]["version"])

    def test_pipeline_honors_selected_units(self):
        from backend.hub import store
        from lrcstudio.engine import ai as ai_mod

        sid = self.make_series(2)
        first_before = store.load_unit(self.cfg, sid, "u001")["audio"][0]["subtitles"][0]
        with patch.object(ai_mod, "chapter_sentences", return_value={
            "chapters": [{"label": "全章", "start": 0, "end": 3}], "targetMinutes": 5
        }):
            _, job = self.post(f"/api/v1/series/{sid}/batch", {
                "op": "pipeline", "stages": ["chapters"], "units": ["u002"]})
            payload = self.wait_job(job["jobId"])

        self.assertEqual("done", payload["status"], payload)
        self.assertEqual(1, payload["result"]["total"])
        self.assertEqual(["u002"], [x["unitId"] for x in payload["result"]["units"]])
        self.assertEqual(first_before["version"],
                         store.load_unit(self.cfg, sid, "u001")["audio"][0]["subtitles"][0]["version"])

    def test_pipeline_cancel_stops_before_next_unit(self):
        from backend.hub import pipeline
        from lrcstudio.engine import ai as ai_mod

        sid = self.make_series(2)
        cancel = threading.Event()
        calls = []

        def fake_merge(rows, cfg, **kwargs):
            calls.append(1)
            cancel.set()
            return {"groups": [[0], [1], [2]], "sentences": [row.to_dict() for row in rows]}

        with patch.object(ai_mod, "merge_sentences", side_effect=fake_merge):
            result = pipeline.pipeline_series(
                self.cfg, sid, None, ["merge"], cancel=cancel)

        self.assertEqual(1, len(calls))
        self.assertEqual("已取消", result["aborted"])

    def test_pipeline_cancel_is_not_counted_as_failure(self):
        from backend.hub import pipeline
        from lrcstudio.engine import ai as ai_mod

        sid = self.make_series()
        cancel = threading.Event()

        def fake_merge(rows, cfg, **kwargs):
            cancel.set()
            raise RuntimeError("已取消")

        with patch.object(ai_mod, "merge_sentences", side_effect=fake_merge):
            result = pipeline.pipeline_series(
                self.cfg, sid, None, ["merge"], cancel=cancel)

        self.assertEqual(0, result["failed"])
        self.assertEqual("已取消", result["aborted"])

    def test_pipeline_rerun_asr_clears_previous_merge_metadata(self):
        from backend.hub import store

        sid = self.make_series()
        rows = store.get_subtitle(self.cfg, sid, "u001")[3]
        store.save_subtitle_rows(
            self.cfg, sid, "u001", rows, pid="main", source="ai-merge",
            metadata={"merge": {"groups": [[0, 1, 2]]}})
        merged = store.load_unit(self.cfg, sid, "u001")["audio"][0]["subtitles"][0]

        def fake_align(path, opts, *, on_progress=None, cancel=None):
            return {"sentences": [row.to_dict() for row in rows]}

        with patch.object(self.srv.studio, "align", side_effect=fake_align):
            _, job = self.post(f"/api/v1/series/{sid}/batch", {
                "op": "pipeline", "stages": ["asr"], "model": "small.en"})
            payload = self.wait_job(job["jobId"])

        self.assertEqual("done", payload["status"], payload)
        pack = store.load_unit(self.cfg, sid, "u001")["audio"][0]["subtitles"][0]
        self.assertEqual("whisper-asr", pack["source"])
        self.assertEqual(merged["file"], pack["asrOriginal"]["file"])
        self.assertNotIn("merge", pack)


if __name__ == "__main__":
    unittest.main()
