"""任务中心第一阶段的后端验收测试（FIFO、快照、逐课状态、恢复、保留、兼容）。"""
from __future__ import annotations

import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from backend.hub import job_state, store
from backend.hub.api_v1 import ApiV1
from backend.hub.config import Config
from backend.hub.http import Handler, HubServer


class _HandlerStub(ApiV1):
    def __init__(self, server, body):
        self.server = server
        self._payload = body
        self.response = None

    def _body(self):
        return self._payload

    def _json(self, status, obj):
        self.response = (status, obj)


class TaskCenterTest(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.root = Path(self.td.name)
        self.cfg = Config(data=self.root / "data", legacy_roots=[])
        self.sid = store.create_series(self.cfg, "任务中心测试")["id"]
        self.other = store.create_series(self.cfg, "另一门课")["id"]

    def tearDown(self):
        self.td.cleanup()

    @staticmethod
    def _wait(srv, job_id, timeout=3):
        end = time.time() + timeout
        while time.time() < end:
            state = srv.job_status(job_id)
            if state["status"] in ("done", "failed", "cancelled"):
                return state
            time.sleep(0.02)
        return srv.job_status(job_id)

    def test_fifo_same_series_and_parallel_other_series(self):
        srv = HubServer(("127.0.0.1", 0), Handler, self.cfg)
        gate = threading.Event()
        started = threading.Event()

        def blocking(progress, cancel):
            started.set()
            gate.wait(5)

        def quick(progress, cancel):
            return {"ok": 1}

        try:
            first = srv.start_job("第一", self.sid, "fix", 1, blocking)
            self.assertTrue(started.wait(2))
            second = srv.start_job("第二", self.sid, "pipeline", 1, quick)
            other = srv.start_job("别的课", self.other, "fix", 1, quick)
            self.assertEqual("queued", srv.job_status(second)["status"])
            self.assertEqual(1, srv.job_status(second)["queuePosition"])
            self.assertIn(srv.job_status(other)["status"], ("running", "done"))
            self.assertEqual({"ok": 1}, self._wait(srv, other)["result"])
            gate.set()
            self.assertEqual("done", self._wait(srv, first)["status"])
            self.assertEqual("done", self._wait(srv, second)["status"])
        finally:
            gate.set()
            srv.server_close()

    def test_config_snapshot_is_immutable(self):
        srv = HubServer(("127.0.0.1", 0), Handler, self.cfg)
        snapshot = {"op": "fix", "mode": "ai", "model": "old-model"}
        job_id = None
        try:
            job_id = srv.start_job("快照", self.sid, "fix", 1,
                                   lambda p, c: {}, config=snapshot,
                                   series_title="课程标题快照")
            snapshot["model"] = "new-model"
            job = srv.job_status(job_id)
            self.assertEqual("old-model", job["config"]["model"])
            self.assertEqual("课程标题快照", job["seriesTitle"])
        finally:
            if job_id:
                self._wait(srv, job_id)
                time.sleep(0.05)
            srv.server_close()

    def test_jobs_without_series_get_independent_queue_keys(self):
        srv = HubServer(("127.0.0.1", 0), Handler, self.cfg)
        gate = threading.Event()

        def blocking(progress, cancel):
            gate.wait(5)

        ids = []
        try:
            ids.append(srv.start_job("导入 A", "", "ingest", 1, blocking))
            ids.append(srv.start_job("导入 B", "", "ingest", 1, blocking))
            # 两个导入任务在课程创建前都没有 seriesId，不能互相排队
            self.assertNotEqual(srv.jobs[ids[0]]["queueKey"],
                                srv.jobs[ids[1]]["queueKey"])
            self.assertEqual("running", srv.job_status(ids[0])["status"])
            self.assertEqual("running", srv.job_status(ids[1])["status"])
        finally:
            gate.set()
            for job_id in ids:
                self._wait(srv, job_id)
            time.sleep(0.05)
            srv.server_close()

    def test_progress_and_unit_states(self):
        srv = HubServer(("127.0.0.1", 0), Handler, self.cfg)
        units = [{"id": "u001", "title": "第一课"}, {"id": "u002", "title": "第二课"}]

        def fn(progress, cancel, on_unit):
            on_unit("u001", {"status": "running", "stage": "asr"}, "开始单元")
            progress(0.5, 2, "第一课", "识别中")
            on_unit("u001", {"action": "result", "result": {
                "unitId": "u001", "before": 10, "after": 12,
                "warnings": ["丢弃词条（原文没有）：test"],
                "stages": [{"stage": "asr", "changed": 2}],
            }}, "单元完成")
            progress(1, 2, "第一课", "完成")
            on_unit("u002", {"action": "fail", "error": "模型超时", "stage": "asr"},
                    "单元失败")
            progress(2, 2, "第二课", "完成")
            return {"ok": 1}

        try:
            job_id = srv.start_job("逐课状态", self.sid, "pipeline", 2, fn,
                                   units=units, stages=["asr"], config={"op": "pipeline"})
            state = self._wait(srv, job_id)
            self.assertEqual("done", state["status"])
            self.assertEqual(100.0, state["percent"])
            self.assertEqual(2, state["total"])
            self.assertEqual(2, len(state["unitStates"]))
            first, second = state["unitStates"]
            self.assertEqual("warning", first["status"])
            self.assertEqual(12, first["subtitleAfter"])
            self.assertEqual("word_not_in_source", first["warnings"][0]["code"])
            self.assertEqual("asr", first["stageResults"][0]["stage"])
            self.assertEqual("failed", second["status"])
            self.assertEqual("模型超时", second["error"])
            self.assertEqual(1, state["unitCounts"]["warning"])
            self.assertEqual(1, state["unitCounts"]["failed"])
            self.assertEqual(2, state["stageCounts"]["asr"])
            self.assertEqual(1, state["warningCount"])
            self.assertIn("已完成", state["summary"])
            self.assertTrue(job_state.needs_attention(state))
            self.assertTrue(any(e.get("kind") == "key" for e in state["events"]))
            self.assertTrue(any(e.get("kind") == "progress" for e in state["events"]))
        finally:
            srv.server_close()

    def test_list_filters_and_old_task_compat(self):
        srv = HubServer(("127.0.0.1", 0), Handler, self.cfg)
        old = {"id": "legacy1", "name": "历史任务", "seriesId": self.sid,
               "op": "fix", "status": "done", "createdAt": time.time() - 86400,
               "done": 1, "total": 1, "percent": 100.0}
        srv.jobs[old["id"]] = old
        try:
            new_id = srv.start_job("新任务", self.sid, "pipeline", 1,
                                   lambda p, c: {}, config={"op": "pipeline"})
            self._wait(srv, new_id)
            all_jobs, total = srv.list_jobs(with_total=True)
            self.assertEqual(2, total)
            self.assertEqual(2, len(all_jobs))
            by_op, total = srv.list_jobs(op="pipeline", with_total=True)
            self.assertEqual(1, total)
            self.assertEqual(new_id, by_op[0]["id"])
            by_q, _ = srv.list_jobs(q="历史", with_total=True)
            self.assertEqual("legacy1", by_q[0]["id"])
            by_status, _ = srv.list_jobs(status="done", with_total=True)
            self.assertEqual(2, len(by_status))
            legacy = srv.job_status("legacy1")
            self.assertEqual({}, legacy["config"])
            self.assertEqual([], legacy["unitStates"])
            self.assertIn("summary", legacy)
        finally:
            srv.server_close()

    def test_recovery_uses_snapshot_and_skips_completed(self):
        srv = HubServer(("127.0.0.1", 0), Handler, self.cfg)
        parent_id = "parent01"
        srv.jobs[parent_id] = {
            "id": parent_id, "name": "原任务", "seriesId": self.sid,
            "status": "failed", "op": "pipeline", "createdAt": time.time(),
            "config": {"op": "pipeline", "stages": ["asr", "zh"],
                       "model": "old-model", "force": False},
            "unitStates": [
                {"unitId": "u001", "status": "completed"},
                {"unitId": "u002", "status": "failed"},
                {"unitId": "u003", "status": "pending"},
                {"unitId": "u004", "status": "warning"},
            ],
        }
        handler = _HandlerStub(srv, {"mode": "failed_and_unfinished"})
        match = types.SimpleNamespace(group=lambda key: parent_id)
        try:
            with patch.object(ApiV1, "_submit_batch", return_value={
                    "jobId": "recovered1", "total": 2}) as submit:
                ApiV1.v1_post_job_recover(handler, match, {})
            self.assertEqual(202, handler.response[0])
            self.assertEqual("recovered1", handler.response[1]["jobId"])
            args, kwargs = submit.call_args
            self.assertEqual(self.sid, args[0])
            self.assertEqual(["u002", "u003"], args[1]["units"])
            self.assertEqual("old-model", args[1]["model"])
            self.assertTrue(args[1]["force"])
            self.assertEqual(parent_id, kwargs["parent_job_id"])
            self.assertEqual("failed_and_unfinished", kwargs["recovery_mode"])
        finally:
            srv.server_close()

    def test_30_day_retention_keeps_active_jobs(self):
        cutoff = time.time() - 31 * 86400
        stale = {"id": "stale", "seriesId": self.sid, "op": "fix",
                 "status": "done", "createdAt": cutoff, "finishedAt": cutoff,
                 "done": 1, "total": 1}
        active = {"id": "active", "seriesId": self.sid, "op": "fix",
                  "status": "queued", "createdAt": cutoff, "finishedAt": 0,
                  "done": 0, "total": 1}
        store.write_json(self.cfg.data / "jobs.json", {"version": 1,
                                                       "jobs": [stale, active]})
        srv = HubServer(("127.0.0.1", 0), Handler, self.cfg)
        try:
            ids = {j["id"] for j in srv.list_jobs(limit=100)}
            self.assertNotIn("stale", ids)
            self.assertIn("active", ids)
        finally:
            srv.server_close()


    def test_repair_legacy_interrupted_job_infers_completed_units(self):
        states = [
            {"unitId": "u001", "status": "running", "stage": "asr"},
            {"unitId": "u002", "status": "running", "stage": "zh"},
            {"unitId": "u003", "status": "running", "stage": "zh"},
            {"unitId": "u004", "status": "pending", "stage": ""},
        ]
        job = {"done": 2, "total": 4, "status": "interrupted",
               "finishedAt": time.time(), "unitStates": states}
        self.assertTrue(job_state.repair_interrupted_job(job))
        self.assertEqual("completed", states[0]["status"])
        self.assertEqual("completed", states[1]["status"])
        self.assertIn("推定", states[0]["note"])
        self.assertEqual("interrupted", states[2]["status"])
        self.assertEqual("pending", states[3]["status"])
        self.assertEqual(["u003", "u004"], job_state.recovery_units(job))
        self.assertFalse(job_state.repair_interrupted_job(job))

    def test_restore_repairs_interrupted_history(self):
        for saved_status in ("running", "interrupted"):
            with self.subTest(saved_status=saved_status):
                now = time.time()
                legacy = {
                    "id": "legacy-interrupted", "name": "老任务",
                    "seriesId": self.sid, "op": "pipeline",
                    "status": saved_status, "createdAt": now - 100,
                    "done": 2, "total": 4, "percent": 50.0,
                    "unitStates": [
                        {"unitId": "u001", "status": "running", "stage": "asr"},
                        {"unitId": "u002", "status": "running", "stage": "zh"},
                        {"unitId": "u003", "status": "running", "stage": "zh"},
                        {"unitId": "u004", "status": "pending", "stage": ""},
                    ],
                }
                store.write_json(self.cfg.data / "jobs.json",
                                 {"version": 1, "jobs": [legacy]})
                srv = HubServer(("127.0.0.1", 0), Handler, self.cfg)
                try:
                    job = srv.job_status("legacy-interrupted")
                    self.assertEqual("interrupted", job["status"])
                    self.assertEqual(2, job["unitCounts"]["completed"])
                    self.assertEqual(1, job["unitCounts"]["interrupted"])
                    self.assertEqual(
                        {"u003": "interrupted", "u004": "pending"},
                        {s["unitId"]: s["status"] for s in job["unitStates"]
                         if s["status"] in ("interrupted", "pending")})
                    self.assertIn("中断", job["summary"])
                    self.assertTrue(job["needsAttention"])
                    interrupt_events = sum(1 for e in job["events"]
                                           if e.get("stage") == "中断")
                    self.assertEqual(1 if saved_status == "running" else 0,
                                     interrupt_events)
                finally:
                    srv.server_close()

    def test_ack_clears_attention_marker(self):
        srv = HubServer(("127.0.0.1", 0), Handler, self.cfg)
        jid = "failed1"
        srv.jobs[jid] = {
            "id": jid, "name": "失败任务", "seriesId": self.sid,
            "op": "fix", "status": "failed", "createdAt": time.time(),
            "done": 0, "total": 1,
        }
        handler = _HandlerStub(srv, {"acknowledged": True})
        match = types.SimpleNamespace(group=lambda key: jid)
        try:
            self.assertTrue(srv.job_status(jid)["needsAttention"])
            ApiV1.v1_post_job_ack(handler, match, {})
            self.assertEqual(200, handler.response[0])
            self.assertFalse(handler.response[1]["needsAttention"])
            self.assertNotIn(jid, [j["id"] for j in
                                  srv.list_jobs(status="needs_attention")])
            self.assertFalse(job_state.needs_attention(srv.jobs[jid]))
            srv.acknowledge_job(jid, False)
            self.assertTrue(srv.job_status(jid)["needsAttention"])
        finally:
            srv.server_close()

    def test_engines_emit_unit_results_during_run(self):
        from backend.hub import asr, pipeline

        events = []
        on_unit = lambda uid, patch, note: events.append((uid, patch, note))
        series = {"units": [{"id": "u001", "title": "第一课"},
                            {"id": "u002", "title": "第二课"}]}
        fake = {"before": 2, "after": 3, "changed": 1, "warnings": []}
        with patch.object(store, "load_series", return_value=series), \
                patch.object(asr, "asr_unit", return_value=fake):
            result = asr.asr_series(self.cfg, self.sid, None, on_unit=on_unit)
        self.assertEqual(2, result["ok"])
        self.assertEqual(["u001", "u002"],
                         [uid for uid, patch, _ in events
                          if patch.get("action") == "result"])

        events.clear()
        with patch.object(store, "load_series", return_value=series), \
                patch.object(pipeline, "pipeline_unit",
                             side_effect=RuntimeError("模型不可用")):
            result = pipeline.pipeline_series(
                self.cfg, self.sid, None, ["asr"], strict=True, on_unit=on_unit)
        self.assertEqual(2, result["failed"])
        self.assertEqual(["u001", "u002"],
                         [uid for uid, patch, _ in events
                          if patch.get("action") == "fail"])


    def test_recovery_modes_and_resumed_stages(self):
        job = {"unitStates": [
            {"unitId": "u001", "status": "failed", "stage": "merge"},
            {"unitId": "u002", "status": "failed", "stage": "asr"},
            {"unitId": "u003", "status": "completed"},
            {"unitId": "u004", "status": "pending"},
        ]}
        stages = ["asr", "fix", "merge", "zh"]
        self.assertEqual(["u001", "u002"],
                         job_state.recovery_units(job, "failed_only"))
        self.assertEqual(["u001", "u002", "u004"],
                         job_state.recovery_units(job, "failed_and_unfinished"))
        resumed = job_state.resumed_stages(job, stages)
        self.assertEqual(stages[2:], resumed["u001"])
        self.assertEqual(stages, resumed["u002"])
        self.assertNotIn("u003", resumed)
        self.assertNotIn("u004", resumed)

    def test_pipeline_uses_per_unit_stages(self):
        from backend.hub import pipeline

        calls = []
        series = {"units": [{"id": "u001", "title": "一"},
                            {"id": "u002", "title": "二"}]}

        def fake_unit(cfg, sid, uid, studio, run_stages, **kwargs):
            calls.append((uid, list(run_stages)))
            return {"unitId": uid,
                    "stages": [{"stage": s} for s in run_stages]}

        with patch.object(store, "load_series", return_value=series), \
                patch.object(pipeline, "pipeline_unit", side_effect=fake_unit):
            result = pipeline.pipeline_series(
                self.cfg, self.sid, None, ["asr", "fix", "merge", "zh"],
                unit_stages={"u001": ["merge", "zh"]}, strict=True)
        self.assertEqual(2, result["ok"])
        self.assertEqual(
            [("u001", ["merge", "zh"]),
             ("u002", ["asr", "fix", "merge", "zh"])], calls)

    def test_recover_failed_only_resumes_failed_stage(self):
        srv = HubServer(("127.0.0.1", 0), Handler, self.cfg)
        parent_id = "parent02"
        srv.jobs[parent_id] = {
            "id": parent_id, "name": "原任务", "seriesId": self.sid,
            "status": "done", "op": "pipeline", "createdAt": time.time(),
            "config": {"op": "pipeline", "model": "m",
                       "stages": ["asr", "fix", "merge", "zh"]},
            "unitStates": [
                {"unitId": "u001", "status": "failed", "stage": "merge"},
                {"unitId": "u002", "status": "completed"},
                {"unitId": "u003", "status": "pending"},
            ],
        }
        handler = _HandlerStub(srv, {})
        match = types.SimpleNamespace(group=lambda key: parent_id)
        try:
            with patch.object(ApiV1, "_submit_batch", return_value={
                    "jobId": "recovered2", "total": 1}) as submit:
                ApiV1.v1_post_job_recover(handler, match, {})
            self.assertEqual(202, handler.response[0])
            args, kwargs = submit.call_args
            self.assertEqual(["u001"], args[1]["units"])
            self.assertEqual({"u001": ["merge", "zh"]}, kwargs["unit_stages"])
            self.assertEqual("failed_only", kwargs["recovery_mode"])
            self.assertEqual(1, handler.response[1]["resumedStageUnits"])
            self.assertEqual(2, handler.response[1]["skippedUnits"])
        finally:
            srv.server_close()


if __name__ == "__main__":
    unittest.main()
