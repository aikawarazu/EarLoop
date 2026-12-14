from __future__ import annotations

import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from backend.hub import ai_ops, store  # 导入时注册 lrc-studio 到 sys.path
from backend.hub.config import Config
from backend.hub.http import Handler, HubServer
from lrcstudio.engine.lrc import Sentence
from lrcstudio.engine.pack import empty_content


class AiSafetyTest(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.root = Path(self.td.name)
        self.cfg = Config(data=self.root / "data", legacy_roots=[])
        self.sid = store.create_series(self.cfg, "AI 安全测试")["id"]
        audio = self.root / "a.mp3"
        audio.write_bytes(b"ID3fake")
        lrc = self.root / "a.lrc"
        lrc.write_text("[00:00.00]hello | 你好\n[00:01.00]bye | 再见\n", encoding="utf-8")
        store.add_units_from_files(self.cfg, self.sid, [audio, lrc])

    def tearDown(self):
        self.td.cleanup()

    def _fake_enrich(self, *args, **kwargs):
        content = empty_content("u001", "test")
        return {
            "content": content,
            "sentences": [Sentence(0.0, 1.0, "hello", "改过的译文").to_dict(),
                          Sentence(1.0, 2.0, "bye", "再见").to_dict()],
            "counts": {"words": 1, "phrases": 0, "grammar": 0,
                       "questions": 0, "quiz": 0},
            "warnings": [], "model": "fake", "chunks": 1, "succeeded": 1,
        }

    def test_estimate_counts_batches_without_ai(self):
        with patch("backend.hub.ai_ops.ai_mod.chat", side_effect=AssertionError("不应调用 AI")):
            est = ai_ops.estimate_calls(self.cfg, self.sid, op="fix", mode="ai")
        self.assertEqual(est["units"], 1)
        self.assertEqual(est["sentences"], 2)
        self.assertEqual(est["calls"], 1)

    def test_estimate_enrich_includes_fix_calls(self):
        with patch("backend.hub.ai_ops.ai_mod.chat",
                   side_effect=AssertionError("不应调用 AI")):
            with_fix = ai_ops.estimate_calls(self.cfg, self.sid,
                                             op="enrich", fix=True)
            without = ai_ops.estimate_calls(self.cfg, self.sid,
                                            op="enrich", fix=False)
        self.assertTrue(with_fix["fix"])
        self.assertFalse(without["fix"])
        self.assertEqual(with_fix["calls"], without["calls"] + 1)

    def test_content_estimate_matches_global_plan_batches(self):
        rows = [Sentence(float(i), float(i) + 1, f"Sentence {i}", "") for i in range(25)]
        cfg = {"orchestrator": True, "genStrategy": "global_plan", "genBatchPages": 4}
        # 25 句 → 每页 8 句 → 4 页 → 1 批；加规划与复核共 3 次
        self.assertEqual(ai_ops._content_calls(rows, cfg), 3)

        rows = [Sentence(float(i), float(i) + 1, f"Sentence {i}", "") for i in range(100)]
        self.assertEqual(ai_ops._content_calls(rows, dict(cfg, genBatchPages=8)), 4)
        self.assertEqual(ai_ops._content_calls(rows, dict(cfg, genStrategy="legacy")), 5)

    def test_estimate_enrich_uses_global_plan_call_count(self):
        cfg = {"orchestrator": True, "genStrategy": "global_plan",
               "genBatchPages": 4, "batchSize": 2000, "chunkTier": "80k"}
        with patch("backend.hub.ai_ops.ai_mod.load_config", return_value=cfg), \
                patch("backend.hub.ai_ops.ai_mod.chat",
                      side_effect=AssertionError("不应调用 AI")):
            est = ai_ops.estimate_calls(self.cfg, self.sid, op="enrich", fix=False)
        # 2 句 → 1 页 → 1 批 → 3 次（规划 + 批次 + 复核）
        self.assertEqual(est["calls"], 3)

    def test_enrich_without_zh_keeps_subtitle_version(self):
        before = store.get_subtitle(self.cfg, self.sid, "u001")[2]["version"]
        before_zh = store.get_subtitle(self.cfg, self.sid, "u001")[3][0].zh
        with patch("backend.hub.ai_ops.enrich_rows", side_effect=self._fake_enrich):
            result = ai_ops.enrich_unit(
                self.cfg, self.sid, "u001",
                parts=["words", "phrases", "grammar", "questions", "quiz", "summary"],
                fix_mode="none")
        self.assertIsNone(result["pack"])
        self.assertEqual(store.get_subtitle(self.cfg, self.sid, "u001")[2]["version"], before)
        self.assertEqual(store.get_subtitle(self.cfg, self.sid, "u001")[3][0].zh, before_zh)

    def test_enrich_with_fix_saves_corrected_english(self):
        before = store.get_subtitle(self.cfg, self.sid, "u001")[2]["version"]
        fixed = [
            Sentence(0.0, 1.0, "Hello corrected", "你好").to_dict(),
            Sentence(1.0, 2.0, "Bye corrected", "再见").to_dict(),
        ]
        def fake_enrich(*args, **kwargs):
            data = self._fake_enrich()
            data["sentences"] = fixed
            return data

        with patch("backend.hub.ai_ops.fix_unit", return_value={
                "sentences": fixed, "changed": 2, "warnings": []}), \
                patch("backend.hub.ai_ops.enrich_rows", side_effect=fake_enrich):
            result = ai_ops.enrich_unit(
                self.cfg, self.sid, "u001",
                parts=["words", "phrases", "grammar", "questions", "quiz", "summary"])

        self.assertEqual(result["fix"]["changed"], 2)
        _, _, pack, rows, _ = store.get_subtitle(self.cfg, self.sid, "u001")
        self.assertNotEqual(pack["version"], before)
        self.assertEqual(rows[0].en, "Hello corrected")
        self.assertEqual(rows[0].zh, "你好")

    def test_enrich_all_failed_raises_and_keeps_content(self):
        content_path = store.content_dir(store.series_dir(self.cfg, self.sid)) / "u001.json"
        store.save_content(self.cfg, self.sid, "u001", empty_content("u001", "原内容"))
        before = content_path.read_text(encoding="utf-8")
        with patch("backend.hub.ai_ops.enrich_rows",
                   side_effect=RuntimeError("3 段全部失败，未生成任何内容")):
            with self.assertRaises(RuntimeError):
                ai_ops.enrich_unit(self.cfg, self.sid, "u001", fix_mode="none")
        self.assertEqual(content_path.read_text(encoding="utf-8"), before)

    def test_job_progress_fields_and_list(self):
        srv = HubServer(("127.0.0.1", 0), Handler, self.cfg)
        started = threading.Event()
        gate = threading.Event()

        def fn(progress, cancel):
            progress(0.5, 1, "u001", "丰富第 1/2 段")
            started.set()
            gate.wait(5)
            return {"ok": 1}

        try:
            job_id = srv.start_job("t", "s", "enrich", 1, fn)
            self.assertTrue(started.wait(2))
            state = srv.job_status(job_id)
            self.assertEqual(state["percent"], 50.0)
            self.assertEqual(state["current"], "u001")
            self.assertEqual(state["detail"], "丰富第 1/2 段")
            self.assertIn("etaSec", state)
            jobs = srv.list_jobs()
            self.assertTrue(any(j["id"] == job_id for j in jobs))
            gate.set()
            for _ in range(40):
                state = srv.job_status(job_id)
                if state["status"] in ("done", "failed", "cancelled"):
                    break
                time.sleep(0.05)
            self.assertEqual(state["status"], "done")
        finally:
            gate.set()
            srv.server_close()

    def test_job_fifo_and_queued_cancel(self):
        srv = HubServer(("127.0.0.1", 0), Handler, self.cfg)
        started = threading.Event()
        gate = threading.Event()
        gate2 = threading.Event()

        def blocking(progress, cancel):
            started.set()
            gate.wait(5)
            return {"cancelled": cancel.is_set()}

        def quick(progress, cancel):
            return {"ok": 1}

        def wait_done(job_id):
            for _ in range(60):
                state = srv.job_status(job_id)
                if state["status"] in ("done", "failed", "cancelled"):
                    return state
                time.sleep(0.05)
            return srv.job_status(job_id)

        try:
            first = srv.start_job("t", "s", "fix", 1, blocking)
            self.assertTrue(started.wait(2))
            second = srv.start_job("t", "s", "fix", 1, quick)
            self.assertEqual("queued", srv.job_status(second)["status"])
            self.assertEqual(1, srv.job_status(second)["queuePosition"])
            gate.set()
            self.assertEqual("done", wait_done(first)["status"])
            self.assertEqual("done", wait_done(second)["status"])
            self.assertEqual({"ok": 1}, srv.job_status(second)["result"])

            started2 = threading.Event()

            def blocking2(progress, cancel):
                started2.set()
                gate2.wait(5)

            third = srv.start_job("t3", "s", "fix", 1, blocking2)
            self.assertTrue(started2.wait(2))
            fourth = srv.start_job("t4", "s", "fix", 1, quick)
            self.assertEqual("queued", srv.job_status(fourth)["status"])
            self.assertEqual("cancelled", srv.cancel_job(fourth)["status"])
            self.assertEqual("cancelled", wait_done(fourth)["status"])
            gate2.set()
            wait_done(third)
        finally:
            gate.set()
            gate2.set()
            srv.server_close()


    def test_job_history_survives_restart_and_marks_interrupted(self):
        srv = HubServer(("127.0.0.1", 0), Handler, self.cfg)
        started = threading.Event()
        release = threading.Event()

        def finish(progress, cancel):
            return {"ok": 1}

        def hang(progress, cancel):
            progress(0.4, 1, "u001", "处理中")
            started.set()
            release.wait(30)
            return {"ok": 1}

        try:
            done_id = srv.start_job("done", "s", "fix", 1, finish)
            for _ in range(40):
                if srv.job_status(done_id)["status"] == "done":
                    break
                time.sleep(0.05)
            running_id = srv.start_job("running", "s", "enrich", 1, hang)
            self.assertTrue(started.wait(2))
            self.assertTrue((self.cfg.data / "jobs.json").is_file())
        finally:
            srv.server_close()

        srv2 = HubServer(("127.0.0.1", 0), Handler, self.cfg)
        try:
            jobs = {j["id"]: j for j in srv2.list_jobs(limit=100)}
            self.assertEqual("done", jobs[done_id]["status"])
            self.assertEqual({"ok": 1}, jobs[done_id]["result"])
            self.assertEqual("interrupted", jobs[running_id]["status"])
            self.assertIn("重启", jobs[running_id]["error"])
            self.assertEqual(40.0, jobs[running_id]["percent"])
            self.assertFalse(any(
                j["status"] in ("queued", "running") for j in jobs.values()))
        finally:
            release.set()
            srv2.server_close()


if __name__ == "__main__":
    unittest.main()
