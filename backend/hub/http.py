"""Lingua Hub 的 HTTP 外壳：服务对象、任务队列、路由分发与响应工具。

分工：
  routes.py      URL → 动作，唯一的路由真相
  api_v1.py      /api/v1/* 业务动作
  api_legacy.py  旧接口与 PWA 兼容
  site.py        页面与静态资源
  studio_api.py  字幕工作台接口
  transport.py   路径安全 / 文件发送 / 课程包读取
"""
from __future__ import annotations

import hmac
import inspect
import json
from datetime import datetime
from http.cookies import SimpleCookie
import queue
import re
import threading
import time
import traceback
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlencode, urlparse, urlsplit

from .api_legacy import ApiLegacy
from .api_v1 import ApiV1
from .access_api import AccessApi
from .config import Config
from .routes import build_router
from .site import SiteRoutes
from .studio_api import HubStudioSession, StudioApi, studio_roots
from . import access, coursesync, job_state, netguard, store
from .transport import MAX_BODY

JOB_RETENTION_DAYS = 30
JOB_SAVE_INTERVAL = 1.0
INTERRUPTED_ERROR = "服务重启导致任务中断"
# 读一个请求头的最长等待：没有它，慢连接会一直占着一个线程（慢速攻击）
REQUEST_TIMEOUT = 30
# 同时处理的连接上限；超了直接 503，避免线程被无限撑开
MAX_CONCURRENCY = 96


class EventBus:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._clients: set[queue.Queue] = set()

    def publish(self, name: str, payload) -> None:
        try:
            data = json.dumps(payload, ensure_ascii=False)
        except Exception:
            data = "{}"
        with self._lock:
            clients = list(self._clients)
        for q in clients:
            try:
                q.put_nowait((name, data))
            except Exception:
                pass

    def attach(self) -> queue.Queue:
        q: queue.Queue = queue.Queue()
        with self._lock:
            self._clients.add(q)
        return q

    def detach(self, q: queue.Queue) -> None:
        with self._lock:
            self._clients.discard(q)


def parse_progress_note(note: str) -> tuple[str, str]:
    """从引擎的中文进度文案里提取模块与分片号，保持引擎接口不变。"""
    s = str(note or "")
    stage = ""
    if "纠错" in s or "修复" in s:
        stage = "纠错"
    elif "广告" in s:
        stage = "去广告"
    elif "丰富" in s or "生成" in s or "教材" in s or "译文" in s:
        stage = "生成"
    m = (re.search(r"第\s*(\d+)\s*[/／]\s*(\d+)\s*(?:批|段|片)", s)
         or re.search(r"生成\s*(\d+)\s*[/／]\s*(\d+)", s))
    chunk = f"{m.group(1)}/{m.group(2)}" if m else ""
    return stage, chunk


class HubServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    max_concurrency = MAX_CONCURRENCY

    def __init__(self, addr, handler, cfg: Config):
        super().__init__(addr, handler)
        self.cfg = cfg
        from .ingest import register_studio_roots
        register_studio_roots(cfg)
        self.bus = EventBus()
        self.router = build_router()
        rate = int(cfg.rate_limit or 0)
        self.limiter = access.RateLimiter(rate, cfg.rate_burst or 0) if rate > 0 else None
        self._slots = threading.BoundedSemaphore(self.max_concurrency)
        self.studio = HubStudioSession(
            cfg.work / "studio", cfg.work / "studio-out",
            roots=studio_roots(cfg),
            emit=self.bus.publish,
            media_url=lambda p: "/studio-api/media?p=" + quote(str(Path(p).resolve())),
        )
        self.jobs: dict[str, dict] = {}
        self._job_cancels: dict[str, threading.Event] = {}
        self._job_started: set[str] = set()
        self._job_workers: dict[str, object] = {}
        self.jobs_lock = threading.Lock()
        self._jobs_path = cfg.data / "jobs.json"
        self._last_job_save = 0.0
        self._restore_jobs()
        # 旧的 flat 数据镜像同步只在 legacyMirror=true 时启用（迁移/兼容用）；
        # 新架构下课程资源以 release 发布到 OSS，Hub 只维护 catalog 指针与进度。
        self.course_sync = coursesync.BackgroundSync(cfg)
        if cfg.use_oss and cfg.oss_legacy_mirror:
            try:
                coursesync.pull(cfg)
            except Exception:
                traceback.print_exc()  # 冷启动拉取失败不应阻止 Hub 起来，后台会重试
            self.course_sync.start()

    # ---------------------------------------------------------- 并发闸门
    def process_request(self, request, client_address):
        """连接数超过上限时直接 503，不再新开线程（慢连接/扫描器防护）。"""
        if not self._slots.acquire(blocking=False):
            try:
                request.sendall(b"HTTP/1.1 503 Service Unavailable\r\n"
                                b"Retry-After: 5\r\n"
                                b"Content-Type: text/plain; charset=utf-8\r\n"
                                b"Content-Length: 0\r\nConnection: close\r\n\r\n")
            except OSError:
                pass
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except Exception:
            self._slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._slots.release()

    def _restore_jobs(self) -> None:
        """从磁盘恢复任务历史；重启时未结束的任务标记为 interrupted。"""
        doc = store.read_json(self._jobs_path, None)
        if not isinstance(doc, dict) or not isinstance(doc.get("jobs"), list):
            return
        changed = False
        repaired: list[str] = []
        for item in doc["jobs"]:
            if not isinstance(item, dict):
                continue
            job_id = str(item.get("id") or "")
            if not job_id or job_id in self.jobs:
                continue
            was_active = item.get("status") in ("queued", "running")
            if was_active:
                item["status"] = "interrupted"
                item["finishedAt"] = float(item.get("finishedAt") or time.time())
                item["error"] = INTERRUPTED_ERROR
                item["cancelRequested"] = bool(item.get("cancelRequested"))
                item.setdefault("events", []).append({
                    "at": 0, "pct": 100, "unit": "", "stage": "中断",
                    "chunk": "", "detail": INTERRUPTED_ERROR,
                })
                changed = True
            # 已经写成 interrupted 的历史任务同样需要整理逐课状态，但不要重复记事件
            if (was_active or item.get("status") == "interrupted") and \
                    job_state.repair_interrupted_job(item):
                repaired.append(job_id)
                changed = True
            self.jobs[job_id] = item
        count = len(self.jobs)
        self._prune_jobs_locked()
        changed = changed or len(self.jobs) != count
        for job_id in repaired:
            self._refresh_summary_locked(job_id)
        if changed or doc.get("version") != 1:
            self._save_jobs_locked(force=True)

    def _prune_jobs_locked(self) -> None:
        """按 30 天时间窗口淘汰已结束任务；活跃任务永不过期。"""
        cutoff = time.time() - JOB_RETENTION_DAYS * 86400
        expired = []
        for job in self.jobs.values():
            if job.get("status") in job_state.ACTIVE_STATUSES:
                continue
            stamp = float(job.get("finishedAt") or job.get("createdAt") or 0)
            if stamp and stamp < cutoff:
                expired.append(str(job.get("id") or ""))
        for job_id in expired:
            self.jobs.pop(job_id, None)

    def _save_jobs_locked(self, force: bool = False) -> None:
        """调用方必须持有 jobs_lock；进度写入按间隔节流。"""
        now = time.time()
        if not force and now - self._last_job_save < JOB_SAVE_INTERVAL:
            return
        self._last_job_save = now
        doc = {
            "version": 1,
            "jobs": sorted(self.jobs.values(),
                           key=lambda j: j.get("createdAt") or 0, reverse=True),
        }
        for attempt in range(3):
            try:
                store.write_json(self._jobs_path, doc)
                break
            except PermissionError:
                if attempt == 2:
                    traceback.print_exc()
                else:
                    time.sleep(0.02 * (attempt + 1))
            except Exception:
                traceback.print_exc()
                break

    def _save_jobs(self) -> None:
        with self.jobs_lock:
            self._save_jobs_locked(force=True)

    def server_close(self) -> None:
        try:
            self._save_jobs()
            if self.cfg.oss_legacy_mirror:
                self.course_sync.stop()  # 退出前把最后的本地改动回写 OSS
        finally:
            super().server_close()

    def find_active_job(self, sid: str, op: str = "") -> dict | None:
        with self.jobs_lock:
            for job in self.jobs.values():
                if (job.get("seriesId") == sid and (not op or job.get("op") == op)
                        and job.get("status") in job_state.ACTIVE_STATUSES):
                    return dict(job)
        return None

    @staticmethod
    def _accepts_unit_event(fn) -> bool:
        try:
            params = inspect.signature(fn).parameters.values()
            return sum(1 for p in params
                       if p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD)) >= 3
        except (TypeError, ValueError):
            return False

    def _active_for_sid_locked(self, sid: str) -> dict | None:
        for job in self.jobs.values():
            if (job.get("seriesId") == sid
                    and job.get("status") in job_state.ACTIVE_STATUSES):
                return job
        return None

    def _launch_locked(self, job_id: str, state: dict) -> None:
        """调用方必须持有 jobs_lock；启动该课程的下一个排队任务。"""
        factory = self._job_workers.get(job_id)
        if factory is None or job_id in self._job_started:
            return
        cancel = threading.Event()
        self._job_cancels[job_id] = cancel
        self._job_started.add(job_id)
        state["status"] = "running"
        state["startedAt"] = time.time()
        state["queuePosition"] = 0
        self._save_jobs_locked(force=True)
        worker = factory(cancel)
        threading.Thread(target=worker, daemon=True,
                         name=f"hub-job-{job_id}").start()

    @staticmethod
    def _queue_key(job: dict) -> str:
        """排队的归属键：默认是课程，但导入任务在课程创建前就要能排队。

        ingest 任务把 queueKey 设为任务自身 id（见 start_job 的 queue_key），
        因此多个「添加课程」可以并行；旧任务没有 queueKey 时回落到 seriesId。
        """
        return str(job.get("queueKey") or job.get("seriesId") or "")

    def _kick_queue_locked(self, qkey: str) -> None:
        """当前任务进入终态后，启动同队列最早的 queued 任务。"""
        if any(self._queue_key(j) == qkey and j.get("status") == "running"
               for j in self.jobs.values()):
            return
        waiting = [j for j in self.jobs.values()
                   if self._queue_key(j) == qkey and j.get("status") == "queued"]
        waiting.sort(key=lambda j: (float(j.get("createdAt") or 0), str(j.get("id") or "")))
        if waiting:
            self._launch_locked(str(waiting[0]["id"]), waiting[0])

    def _refresh_summary_locked(self, job_id: str) -> None:
        """统一收敛逐课计数、警告数、通知状态与一句话结论。"""
        job = self.jobs.get(job_id)
        if not job:
            return
        states = job.get("unitStates") or []
        summary = job_state.summary_counts(states)
        job["unitCounts"] = summary["counts"]
        job["completedUnits"] = summary["counts"].get("completed", 0)
        job["pendingUnits"] = summary["counts"].get("pending", 0)
        job["failedUnits"] = summary["counts"].get("failed", 0)
        job["stageCounts"] = summary["stageCounts"]
        job["warningSummary"] = summary["warningSummary"]
        job["warningCount"] = sum(1 for row in states if row.get("warnings"))
        job["notify"] = (job.get("status") == "done"
                         and not job["warningCount"] and not job["failedUnits"])
        job["summary"] = job_state.one_line_summary(job)

    def _finalize_locked(self, job_id: str) -> None:
        """任务进入终态：未完成的运行中单元回到待处理，再收敛统计。"""
        job = self.jobs.get(job_id)
        if not job:
            return
        for row in job.get("unitStates") or []:
            if row.get("status") == "running":
                row["status"] = "pending"
        self._refresh_summary_locked(job_id)

    def start_job(self, name: str, sid: str, op: str, total: int, fn, *,
                  calls: int = 0, meta: dict | None = None,
                  config: dict | None = None, series_title: str = "",
                  units=None, stages=None, parent_job_id: str = "",
                  recovery_mode: str = "", queue_key: str = "") -> str:
        """后台跑整门课任务；同队列 FIFO 排队，不同队列并行。

        sid 为空（如「添加课程」在导入前还没有系列）时，queue_key 默认用
        任务 id，避免所有导入任务被误当成同一门课串行排队。
        fn 可接收第三个参数 unit_event(unitId, patch)，用于逐课结构化上报；
        旧的两参数 fn 继续可用。
        """
        job_id = uuid.uuid4().hex[:12]
        qkey = str(queue_key or sid or job_id)
        now = time.time()
        state = {
            "id": job_id,
            "name": name,
            "seriesId": sid,
            "queueKey": qkey,
            "seriesTitle": str(series_title or sid),
            "op": op,
            "status": "queued",
            "done": 0,
            "total": int(total),
            "percent": 0.0,
            "current": "",
            "detail": "",
            "calls": int(calls),
            "meta": dict(meta or {}),
            "config": dict(config or {}),
            "unitStates": job_state.initial_unit_states(units, stages, op),
            "unitCounts": {},
            "completedUnits": 0,
            "currentUnit": "",
            "pendingUnits": int(total),
            "failedUnits": 0,
            "currentStage": "",
            "stageCounts": {},
            "warningSummary": [],
            "warningCount": 0,
            "queuePosition": 0,
            "parentJobId": str(parent_job_id or ""),
            "recoveryMode": str(recovery_mode or ""),
            "notify": False,
            "summary": "",
            "createdAt": now,
            "startedAt": 0,
            "finishedAt": 0,
            "error": "",
            "result": None,
            "stage": "",
            "chunk": "",
            "cancelRequested": False,
            "events": [],
        }
        accepts_unit = self._accepts_unit_event(fn)

        def unit_event(unit_id, patch, detail=""):
            with self.jobs_lock:
                job = self.jobs.get(job_id)
                if not job:
                    return
                states = job.setdefault("unitStates", [])
                uid = str(unit_id or "")
                index = next((i for i, row in enumerate(states)
                              if str(row.get("unitId")) == uid), -1)
                if index < 0:
                    seed = job_state.initial_unit_states(
                        [{"id": uid, "title": uid}], stages, op)
                    states.append(seed[0])
                    index = len(states) - 1
                row = states[index]
                action = str((patch or {}).get("action") or "")
                if action == "result":
                    row = job_state.apply_unit_result(row, patch.get("result") or {}, op)
                elif action == "fail":
                    row = job_state.apply_unit_failure(
                        row, patch.get("error") or "", patch.get("stage") or "")
                else:
                    row = dict(row)
                    for key in ("status", "stage", "error", "startedAt", "stageResults"):
                        if key in patch:
                            row[key] = patch[key]
                    if row.get("status") == "running" and not row.get("startedAt"):
                        row["startedAt"] = time.time()
                states[index] = row
                summary = job_state.summary_counts(states)
                job["unitCounts"] = summary["counts"]
                job["completedUnits"] = summary["counts"].get("completed", 0)
                job["failedUnits"] = summary["counts"].get("failed", 0)
                job["pendingUnits"] = summary["counts"].get("pending", 0)
                job["stageCounts"] = summary["stageCounts"]
                job["warningSummary"] = summary["warningSummary"]
                job["warningCount"] = sum(1 for x in states if x.get("warnings"))
                job["currentUnit"] = uid
                if row.get("stage"):
                    job["currentStage"] = str(row["stage"])
                job.setdefault("events", []).append({
                    "at": round(time.time() - float(job.get("startedAt") or now), 1),
                    "pct": float(job.get("percent") or 0),
                    "unit": uid,
                    "stage": str(row.get("stage") or ""),
                    "chunk": "",
                    "detail": str(detail or action or "单元状态更新"),
                    "kind": "key",
                })
                if len(job["events"]) > 400:
                    del job["events"][:-400]
                self._save_jobs_locked()

        def progress(done, total_n, current="", detail="", percent=None):
            with self.jobs_lock:
                job = self.jobs.get(job_id)
                if not job:
                    return
                try:
                    done_n = float(done or 0)
                except (TypeError, ValueError):
                    done_n = 0.0
                total_i = max(1, int(total_n or 0))
                pct = (float(percent) if percent is not None
                       else done_n / total_i * 100.0)
                # 整体进度 = 已完成单元 + 当前单元内部进度，阶段进度不覆盖它
                job["done"] = int(done_n)
                job["total"] = total_i
                job["percent"] = round(max(0.0, min(100.0, pct)), 1)
                name = str(current or "")
                if name and name != job.get("current"):
                    job["detail"] = ""
                    job["currentUnit"] = name
                job["current"] = name
                if detail:
                    job["detail"] = str(detail)
                stage, chunk = parse_progress_note(job["detail"])
                if stage:
                    job["stage"] = stage
                    job["currentStage"] = stage
                if chunk:
                    job["chunk"] = chunk
                events = job.setdefault("events", [])
                last = events[-1] if events else None
                if (not last or last.get("stage") != job["stage"]
                        or last.get("chunk") != job["chunk"]
                        or last.get("detail") != job["detail"]):
                    events.append({
                        "at": round(time.time() - float(job.get("startedAt") or now), 1),
                        "pct": job["percent"],
                        "unit": name,
                        "stage": job["stage"],
                        "chunk": job["chunk"],
                        "detail": job["detail"],
                        "kind": "progress",
                    })
                    if len(events) > 400:
                        del events[:-400]
                self._save_jobs_locked()

        def make_worker(cancel):
            def worker():
                try:
                    with netguard.local_allowed_scope(not self.cfg.public_mode):
                        result = (fn(progress, cancel, unit_event) if accepts_unit
                                  else fn(progress, cancel))
                    with self.jobs_lock:
                        job = self.jobs.get(job_id)
                        if not job:
                            return
                        cancelled = cancel.is_set() or bool(job.get("cancelRequested"))
                        job.update({
                            "status": "cancelled" if cancelled else "done",
                            "result": result,
                            "finishedAt": time.time(),
                        })
                        self._finalize_locked(job_id)
                        job.setdefault("events", []).append({
                            "at": 0, "pct": 100, "unit": "", "stage": "完成",
                            "chunk": "", "detail": "任务结束", "kind": "key",
                        })
                        self._save_jobs_locked(force=True)
                except Exception as exc:
                    with self.jobs_lock:
                        job = self.jobs.get(job_id)
                        if not job:
                            return
                        err = f"{type(exc).__name__}: {exc}"
                        cancelled = cancel.is_set() or bool(job.get("cancelRequested"))
                        job.update({
                            "status": "cancelled" if cancelled else "failed",
                            "error": err,
                            "finishedAt": time.time(),
                        })
                        self._finalize_locked(job_id)
                        job.setdefault("events", []).append({
                            "at": 0, "pct": 100, "unit": "", "stage": "失败",
                            "chunk": "", "detail": err, "kind": "key",
                        })
                        self._save_jobs_locked(force=True)
                finally:
                    with self.jobs_lock:
                        self._job_cancels.pop(job_id, None)
                        self._job_workers.pop(job_id, None)
                        self._job_started.discard(job_id)
                        self._kick_queue_locked(qkey)
            return worker

        with self.jobs_lock:
            self.jobs[job_id] = state
            self._job_workers[job_id] = make_worker
            self._prune_jobs_locked()
            self._save_jobs_locked(force=True)
            already = [j for j in self.jobs.values()
                       if str(j.get("id")) != job_id and self._queue_key(j) == qkey
                       and j.get("status") in job_state.ACTIVE_STATUSES]
            if not already:
                self._launch_locked(job_id, state)
        return job_id

    def cancel_job(self, job_id: str) -> dict:
        with self.jobs_lock:
            job = self.jobs.get(job_id)
            if not job:
                raise FileNotFoundError(f"任务不存在：{job_id}")
            status = str(job.get("status") or "")
            if status not in job_state.ACTIVE_STATUSES:
                return self._job_view(job)
            qkey = self._queue_key(job)
            if status == "queued" and job_id not in self._job_started:
                # 排队任务没有执行线程，可以立即取消并让调度器补位
                job.update({"status": "cancelled", "cancelRequested": True,
                            "finishedAt": time.time()})
                self._finalize_locked(job_id)
                job.setdefault("events", []).append({
                    "at": 0, "pct": 0, "unit": "", "stage": "取消",
                    "chunk": "", "detail": "排队任务已取消", "kind": "key",
                })
                self._save_jobs_locked(force=True)
                self._job_workers.pop(job_id, None)
                self._job_started.discard(job_id)
                self._kick_queue_locked(qkey)
                return self._job_view(job)
            event = self._job_cancels.get(job_id)
            if event:
                event.set()
                job["cancelRequested"] = True
                self._save_jobs_locked(force=True)
            return self._job_view(job)

    def acknowledge_job(self, job_id: str, acknowledged: bool = True) -> dict:
        """标记任务已处理，清除顶栏的“需要处理”提醒；不改动任务结果。"""
        with self.jobs_lock:
            job = self.jobs.get(job_id)
            if not job:
                raise FileNotFoundError(f"任务不存在：{job_id}")
            job["acknowledged"] = bool(acknowledged)
            job["acknowledgedAt"] = time.time() if acknowledged else 0
            self._save_jobs_locked(force=True)
            return self._job_view(job)

    def _job_view(self, job: dict) -> dict:
        """补上队列位置、耗时与预计剩余；任务结束后不再估算。"""
        data = dict(job)
        # 旧任务没有 v2 字段时提供只读空值，不补造历史配置
        for key, default in (("config", {}), ("unitStates", []), ("unitCounts", {}),
                             ("stageCounts", {}), ("warningSummary", []),
                             ("events", []), ("meta", {})):
            data.setdefault(key, default)
        data.setdefault("seriesTitle", str(data.get("seriesId") or ""))
        data.setdefault("warningCount", 0)
        data.setdefault("queuePosition", 0)
        created = float(data.get("createdAt") or 0)
        started = float(data.get("startedAt") or created or time.time())
        if data.get("status") in job_state.ACTIVE_STATUSES:
            elapsed = max(0.0, time.time() - started)
            pct = float(data.get("percent") or 0)
            data["etaSec"] = int(elapsed / pct * (100 - pct)) if pct >= 1 else 0
            data["elapsedSec"] = int(elapsed)
        else:
            finished = float(data.get("finishedAt") or time.time())
            data["etaSec"] = 0
            data["elapsedSec"] = int(max(0.0, finished - started))
        if data.get("status") == "queued":
            qkey = self._queue_key(data)
            waiting = sorted(
                [j for j in self.jobs.values()
                 if self._queue_key(j) == qkey and j.get("status") == "queued"],
                key=lambda j: (float(j.get("createdAt") or 0), str(j.get("id") or "")))
            data["queuePosition"] = next(
                (i + 1 for i, j in enumerate(waiting)
                 if str(j.get("id")) == str(data.get("id"))), 1)
            data["queueAhead"] = int(data["queuePosition"]) - 1
        elif data.get("status") == "running":
            data["queuePosition"] = 0
            data["queueAhead"] = 0
        data["displayStatus"] = (
            "cancelling" if data.get("cancelRequested")
            and data.get("status") in job_state.ACTIVE_STATUSES
            else data.get("status"))
        data["needsAttention"] = job_state.needs_attention(data)
        data["ackSupported"] = True
        data.setdefault("acknowledged", False)
        data["ok"] = str(data.get("status") or "") == "done"
        data["summary"] = job_state.one_line_summary(data)
        return data

    def job_status(self, job_id: str) -> dict:
        with self.jobs_lock:
            job = self.jobs.get(job_id)
            if not job:
                raise FileNotFoundError(f"任务不存在：{job_id}")
            return self._job_view(job)

    def list_jobs(self, sid: str = "", limit: int = 30, *, offset: int = 0,
                  status: str = "", op: str = "", q: str = "",
                  date_from: str = "", date_to: str = "",
                  with_total: bool = False):
        with self.jobs_lock:
            jobs = list(self.jobs.values())
            wanted = [x.strip() for x in str(status or "").split(",") if x.strip()]
            needle = str(q or "").strip().lower()
            low = str(date_from or "")
            high = str(date_to or "")

            def hit(job: dict) -> bool:
                if sid and job.get("seriesId") != sid:
                    return False
                if op and job.get("op") != op:
                    return False
                state = str(job.get("status") or "")
                if wanted and not any(
                        w == state or (w == "active" and state in job_state.ACTIVE_STATUSES)
                        or (w == "needs_attention" and job_state.needs_attention(job))
                        for w in wanted):
                    return False
                if needle and not any(
                        needle in str(job.get(key) or "").lower()
                        for key in ("name", "seriesTitle", "seriesId", "id",
                                    "current", "detail")):
                    return False
                if low or high:
                    stamp = float(job.get("createdAt") or 0)
                    day = datetime.fromtimestamp(stamp).strftime("%Y-%m-%d") if stamp else ""
                    if low and day < low:
                        return False
                    if high and day > high:
                        return False
                return True

            jobs = [j for j in jobs if hit(j)]
            jobs.sort(key=lambda j: (
                0 if j.get("status") in job_state.ACTIVE_STATUSES else 1,
                -(float(j.get("createdAt") or 0))))
            total = len(jobs)
            start = max(0, int(offset or 0))
            page = jobs[start:start + max(1, int(limit or 30))]
            views = [self._job_view(j) for j in page]
            return (views, total) if with_total else views


class Handler(ApiV1, ApiLegacy, SiteRoutes, StudioApi, AccessApi,
              BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "LinguaHub/0.3"
    # 读请求头/请求体的最长等待；超时由 handle_one_request 关闭连接
    timeout = REQUEST_TIMEOUT

    # 所有响应都带的安全头；CSP 只加在 HTML 文档上（见 _csp）
    SECURITY_HEADERS = (
        ("X-Content-Type-Options", "nosniff"),
        ("Referrer-Policy", "no-referrer"),
        ("X-Frame-Options", "SAMEORIGIN"),
        ("Cross-Origin-Opener-Policy", "same-origin"),
    )
    # 页面：脚本只允许同源，样式允许内联（页面里大量 style="" 属性）；
    # 图片/媒体允许 http(s)（海报与音频可能来自 mediaPublicBaseUrl 指向的 CDN）
    CSP_PAGE = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
                "img-src 'self' data: blob: https: http:; "
                "media-src 'self' blob: data: https: http:; "
                "font-src 'self' data:; connect-src 'self' https: http:; "
                "worker-src 'self' blob:; manifest-src 'self'; "
                "frame-ancestors 'self'; base-uri 'self'; object-src 'none'; "
                "form-action 'self'")
    # 登录页自带内联脚本与样式，不能套用页面级 CSP
    CSP_AUTH = ("default-src 'none'; script-src 'unsafe-inline'; "
                "style-src 'unsafe-inline'; connect-src 'self'; "
                "img-src 'self' data:; base-uri 'none'; form-action 'self'; "
                "frame-ancestors 'none'")

    # 公网模式下无需登录也能访问的路径：登录页、学习页外壳、健康检查。
    PUBLIC_OPEN_EXACT = frozenset({
        "/", "/web", "/favicon.ico", "/manifest.webmanifest",
        "/api/v1/health", "/api/v1/access", "/auth", "/auth/login",
    })
    PUBLIC_OPEN_PREFIXES = ("/web/", "/auth/")

    # ------------------------------------------------------------ 基础
    def log_message(self, fmt, *args):
        if "/library/" in (args[0] if args else ""):
            return
        print("[hub] " + (fmt % args))

    def end_headers(self):
        """统一补安全头；HTML 文档额外带 CSP（由发送方设置 self._csp）。"""
        for key, value in self.SECURITY_HEADERS:
            self.send_header(key, value)
        csp = getattr(self, "_csp", "")
        if csp:
            self.send_header("Content-Security-Policy", csp)
        super().end_headers()

    TOKEN_COOKIE = "lingua_token"

    def _meta(self) -> dict:
        """当前请求的真实来源：协议、Host、客户端 IP（仅信任代理时才读 X-Forwarded-*）。"""
        meta = getattr(self, "_req_meta", None)
        if meta is None:
            cfg = self.server.cfg
            remote = self.client_address[0] if self.client_address else ""
            meta = access.request_meta(
                self.headers, remote, trust_proxy=bool(cfg.trust_proxy),
                fallback_host=f"{cfg.host}:{cfg.port}")
            self._req_meta = meta
        return meta

    @staticmethod
    def _origin_key(value: str) -> str:
        u = urlsplit(str(value or "").strip())
        if u.scheme not in ("http", "https") or not u.netloc:
            return ""
        return f"{u.scheme.lower()}://{u.netloc.lower()}"

    def _configured_origins(self) -> set[str]:
        cfg = self.server.cfg
        out = set()
        for key in ("resourceBase", "personalBase"):
            origin = self._origin_key((cfg.site or {}).get(key) or "")
            if origin:
                out.add(origin)
        for value in (cfg.public_base_url, cfg.media_public_base_url):
            origin = self._origin_key(value or "")
            if origin:
                out.add(origin)
        return out

    def _origin_allowed(self, origin: str) -> bool:
        """只放行同源，以及 lingua.config.json 里声明的资源面/个人面/公网来源。"""
        key = self._origin_key(origin)
        if not key:
            return False
        cfg = self.server.cfg
        if cfg.public_base_url:
            # 公网部署必须声明对外地址：这时「当前请求来源」来自 Host /
            # X-Forwarded-Host，可能被反代原样透传，不能当作同源基准。
            return key == self._origin_key(cfg.public_base_url) or \
                key in self._configured_origins()
        if key == self._meta()["origin"].lower():
            return True
        return key in self._configured_origins()

    def _same_origin(self) -> bool:
        """浏览器跨站请求（CSRF）拦截：Origin 不匹配或 Sec-Fetch-Site 跨站都拒绝。"""
        site = (self.headers.get("Sec-Fetch-Site") or "").strip().lower()
        if site and site not in ("none", "same-origin"):
            return False
        origin = (self.headers.get("Origin") or "").strip()
        return not origin or self._origin_allowed(origin)

    def _cors_header(self) -> None:
        origin = (self.headers.get("Origin") or "").strip()
        if origin:
            self.send_header("Vary", "Origin")
        if origin and self._origin_allowed(origin):
            self.send_header("Access-Control-Allow-Origin", origin)

    def _cors(self):
        self.send_response(204)
        origin = (self.headers.get("Origin") or "").strip()
        if origin:
            self.send_header("Vary", "Origin")
        if origin and self._origin_allowed(origin):
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Access-Control-Allow-Methods",
                             "GET,POST,PATCH,DELETE,OPTIONS")
            self.send_header("Access-Control-Allow-Headers",
                             "Content-Type,X-File-Name,X-Lingua-Token,"
                             "Range,If-Range,If-None-Match")
            self.send_header("Access-Control-Max-Age", "600")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _json(self, status: int, obj, headers: dict | None = None) -> None:
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self._cors_header()
        self.send_header("Cache-Control", "no-store")
        for key, value in (headers or {}).items():
            self.send_header(key, str(value))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _error(self, status: int, message: str, code: str = "",
               headers: dict | None = None) -> None:
        self._json(status, {"error": {"code": code or "error", "message": str(message)},
                            "message": str(message)}, headers=headers)

    def _body(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_BODY:
            raise ValueError("请求体过大")
        raw = self.rfile.read(length) if length else b"{}"
        if not raw.strip():
            return {}
        data = json.loads(raw.decode("utf-8"))
        return data if isinstance(data, dict) else {"value": data}

    def _base(self) -> str:
        """对外绝对地址：publicBaseUrl 优先，其次按反代头还原的请求来源。"""
        configured = self.server.cfg.external_base()
        return configured or self._meta()["origin"]

    def _cookie_value(self, name: str) -> str:
        raw = self.headers.get("Cookie") or ""
        if not raw:
            return ""
        try:
            jar = SimpleCookie()
            jar.load(raw)
            morsel = jar.get(name)
            return morsel.value if morsel else ""
        except Exception:
            return ""

    def _cookie_token(self) -> str:
        return self._cookie_value(self.TOKEN_COOKIE)

    def _query_token(self) -> str:
        return (parse_qs(urlparse(self.path).query).get("token") or [""])[0]

    def _header_token(self) -> str:
        raw = (self.headers.get("X-Lingua-Token") or "").strip()
        if raw:
            return raw
        authz = (self.headers.get("Authorization") or "").strip()
        if authz.lower().startswith("bearer "):
            return authz[7:].strip()
        return ""

    def _session_ok(self) -> bool:
        """公网模式的签名 Cookie：自带过期时间，换令牌即全部失效。"""
        cfg = self.server.cfg
        if not cfg.public_mode or not cfg.token:
            return False
        value = self._cookie_value(access.SESSION_COOKIE)
        return access.verify_session(cfg.session_secret, value) is not None

    def _token_ok(self) -> bool:
        token = str(self.server.cfg.token or "")
        if not token:
            return True
        if self._session_ok():
            return True
        got = self._header_token() or self._query_token() or self._cookie_token()
        return bool(got) and hmac.compare_digest(str(got), token)

    def _authenticated(self) -> bool:
        return self._token_ok()

    def _token_login_redirect(self, method: str) -> bool:
        """浏览器带 ?token= 打开页面：写 HttpOnly Cookie 后重定向到干净 URL。"""
        cfg = self.server.cfg
        token = str(cfg.token or "")
        if not token or method != "GET" or self.command != "GET":
            return False
        if self._header_token():
            return False
        if self._session_ok():
            return False
        cookie = self._cookie_token()
        if cookie and hmac.compare_digest(cookie, token):
            return False
        supplied = self._query_token()
        if not supplied or not hmac.compare_digest(str(supplied), token):
            return False
        parsed = urlsplit(self.path)
        pairs = [(k, v) for k, values in
                 parse_qs(parsed.query, keep_blank_values=True).items()
                 if k != "token" for v in values]
        location = parsed.path + ("?" + urlencode(pairs) if pairs else "")
        if cfg.public_mode:
            self._send_auth_cookie(location)
            return True
        jar = SimpleCookie()
        jar[self.TOKEN_COOKIE] = token
        jar[self.TOKEN_COOKIE]["path"] = "/"
        jar[self.TOKEN_COOKIE]["httponly"] = True
        jar[self.TOKEN_COOKIE]["samesite"] = "Strict"
        jar[self.TOKEN_COOKIE]["max-age"] = 7 * 24 * 3600
        self.send_response(302)
        self.send_header("Location", location)
        self.send_header("Set-Cookie", jar[self.TOKEN_COOKIE].OutputString())
        self.send_header("Content-Length", "0")
        self.end_headers()
        return True

    # ------------------------------------------------------------ 公网门禁
    def _rate_limited(self) -> bool:
        """按「客户端 IP + 令牌」令牌桶限流；超限 429 + Retry-After。"""
        limiter = getattr(self.server, "limiter", None)
        if limiter is None:
            return False
        cfg = self.server.cfg
        authed = self._token_ok()
        key = access.rate_key(self._meta()["client_ip"],
                              cfg.token if authed else "")
        ok, retry = limiter.hit(key)
        if ok:
            return False
        retry_after = max(1, int(retry) + 1)
        self._error(429, f"请求过于频繁，请 {retry_after} 秒后重试", "rate_limited",
                    headers={"Retry-After": str(retry_after)})
        return True

    def _csrf_denied(self, method: str) -> bool:
        """写接口的 Origin / Sec-Fetch-Site 校验；非浏览器客户端（无 Origin）放行。"""
        if method in ("GET", "HEAD", "OPTIONS"):
            return False
        if self._same_origin():
            return False
        self._error(403, "来源不被允许：Origin/CSRF 校验未通过", "forbidden")
        return True

    def _public_open(self, path: str) -> bool:
        return path in self.PUBLIC_OPEN_EXACT or path.startswith(self.PUBLIC_OPEN_PREFIXES)

    def _public_gate(self, method: str, path: str) -> bool:
        """公网模式统一门禁：除登录页/学习页外壳/健康检查外一律要登录态。

        媒体走 /media/ 的 HMAC 签名，签名本身就是凭证，因此不在这里拦。
        """
        cfg = self.server.cfg
        if not cfg.public_mode:
            return False
        if path.startswith(access.MEDIA_PATH_PREFIX):
            return False
        if self._public_open(path):
            return False
        if self._token_ok():
            return False
        if (self.command in ("GET", "HEAD") and not path.startswith("/api/")
                and "text/html" in (self.headers.get("Accept") or "").lower()):
            nxt = urlencode({"next": self.path})
            self.send_response(302)
            self.send_header("Location", f"/auth?{nxt}")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return True
        self._error(401, "需要访问令牌：打开 /auth?token=… 或带 X-Lingua-Token",
                    "unauthorized")
        return True

    @staticmethod
    def _area(path: str) -> str:
        if path == "/admin" or path.startswith("/admin/"):
            return "admin"
        if path in ("/studio", "/studio-api") or path.startswith(("/studio/", "/studio-api/")):
            return "studio"
        return ""

    def _access_denied(self, area: str, method: str) -> bool:
        cfg = self.server.cfg
        if not cfg.features.get(area, True):
            self._error(404, "页面不存在", "not_found")
            return True
        if not self._same_origin():
            self._error(403, "来源不被允许", "forbidden")
            return True
        if not self._token_ok():
            self._error(401, "需要访问令牌", "unauthorized")
            return True
        return self._token_login_redirect(method)

    # ------------------------------------------------------------ 路由
    def do_OPTIONS(self):
        self._cors()

    def do_HEAD(self):
        self._dispatch("GET")

    def do_GET(self):
        self._dispatch("GET")

    def do_POST(self):
        self._dispatch("POST")

    def do_PATCH(self):
        self._dispatch("PATCH")

    def do_DELETE(self):
        self._dispatch("DELETE")

    def _dispatch(self, method: str) -> None:
        """查路由表 → 调动作，异常在这里统一映射成状态码。

        顺序：限流 → 写接口 CSRF → 公网门禁 → 区域开关/令牌 → 路由。
        提前返回时若请求体未读，关闭连接，避免污染 keep-alive 的下一个请求。
        """
        url = urlparse(self.path)
        path = unquote(url.path)
        query = parse_qs(url.query)
        # 同一连接会复用 Handler 实例，逐请求的状态必须显式复位
        self._req_meta = None
        self._csp = ""
        try:
            for denied in (self._rate_limited, lambda: self._csrf_denied(method),
                           lambda: self._public_gate(method, path)):
                if denied():
                    self._unread_body_guard()
                    return
            area = self._area(path)
            if area and self._access_denied(area, method):
                self._unread_body_guard()
                return
            route, match = self.server.router.match(method, path)
            if route is None:
                self._unread_body_guard()
                raise FileNotFoundError(path)
            # 公网模式下服务端主动出站（URL 导入）必须受 netguard 策略约束
            with netguard.local_allowed_scope(not self.server.cfg.public_mode):
                getattr(self, route.action)(match, query)
        except PermissionError as e:
            self._unread_body_guard()
            self._error(403, e, "forbidden")
        except FileNotFoundError as e:
            self._unread_body_guard()
            self._error(404, e, "not_found")
        except (ValueError, RuntimeError) as e:
            self._unread_body_guard()
            self._error(400, e, "bad_request")
        except Exception as e:
            # 500 只回一句通用文案：异常类型/堆栈只留在服务器日志里
            traceback.print_exc()
            self._unread_body_guard()
            self._error(500, "服务器内部错误，详情见 Hub 控制台日志", "internal")

    def _unread_body_guard(self) -> None:
        """写请求提前返回时请求体还在连接里，必须关连接，否则会被当下一个请求解析。"""
        if self.command not in ("GET", "HEAD"):
            self.close_connection = True
