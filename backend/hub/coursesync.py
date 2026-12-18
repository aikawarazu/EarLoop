"""课程资源同步层：OSS 为真相，data/courses 为可丢弃的本地工作视图。

设计依据（用户 2026-12-17 需求）：
  - 「OSS 只是一层存储抽象；没有 OSS 时本地存储照常工作」；
  - 「程序从 OSS 拉到本地就不动了；依赖缺了自动补」。

因此(store.py/asr/seekfix/Studio 全部继续在 data/courses 上工作，零改动，
保留原有 symlink/句柄替换等安全护栏)，本模块只负责两个方向：

  pull：启动时把 OSS 上 courses/* 对象拉到本地（按 manifest 增量，跳过未变的）；
  push：把本地变动写回 OSS（新增/修改上传，删除的对象在 OSS 侧删除，
        因为 bucket 开了 Versioning，历史版本仍可回溯）。

同步状态写在 <data>/cache/oss-sync.json：key -> {size, mtime, etag}。
  - mtime 变化即视为本地改动 → 上传；
  - etag 用于 pull 时判断是否远端更新。
  仅单写者模型（一个 Hub 实例写 OSS）；多实例并发写不在本版范围，见文档。

首次迁移（OSS 空、本地有 5.4GB 数据）：pull 拉不到东西，push 会把全部本地
文件上传，因此迁移脚本可直接复用 push()。
"""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path

from . import storage

_MANIFEST = "oss-sync.json"
_SKIP_NAMES = {"desktop.ini", "Thumbs.db"}
_SKIP_PARTS = {".tmp", "__pycache__"}


def _manifest_path(cfg) -> Path:
    return Path(cfg.cache) / _MANIFEST


def _load_manifest(cfg) -> dict[str, dict]:
    path = _manifest_path(cfg)
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_manifest(cfg, manifest: dict[str, dict]) -> None:
    path = _manifest_path(cfg)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".tmp-{os.getpid()}")
    tmp.write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, path)


def _local_files(cfg) -> dict[str, os.stat_result]:
    """扫描本地 courses/ 下所有文件，返回 key(相对 data) -> stat。"""
    root = Path(cfg.courses)
    out: dict[str, os.stat_result] = {}
    if not root.exists():
        return out
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        if path.name in _SKIP_NAMES or ".tmp-" in path.name:
            continue
        rel = path.relative_to(cfg.data).as_posix()
        if any(part in _SKIP_PARTS for part in rel.split("/")):
            continue
        try:
            out[rel] = path.stat()
        except OSError:
            continue
    return out


def _changed(st: os.stat_result, rec: dict | None) -> bool:
    if not rec:
        return True
    return (int(st.st_size) != int(rec.get("size", -1)) or
            st.st_mtime_ns != int(rec.get("mtime", -1)))


class SyncResult:
    def __init__(self):
        self.pulled = 0
        self.pushed = 0
        self.deleted = 0
        self.skipped = 0
        self.errors: list[str] = []

    def as_dict(self) -> dict:
        return {
            "pulled": self.pulled, "pushed": self.pushed, "deleted": self.deleted,
            "skipped": self.skipped, "errors": self.errors[:20],
            "errorCount": len(self.errors),
        }


def pull(cfg, *, result: SyncResult | None = None) -> SyncResult:
    """从 OSS 拉 courses/* 到本地。按 etag+size 判断，未变则跳过。"""
    result = result or SyncResult()
    store: storage.StorageBackend = cfg.store
    if not cfg.use_oss:
        return result
    manifest = _load_manifest(cfg)
    local = _local_files(cfg)
    for info in store.list("courses/"):
        key = info.key
        rec = manifest.get(key)
        target = Path(cfg.data) / key
        local_st = local.get(key)
        if (rec and rec.get("etag") == info.etag and
                local_st is not None and int(local_st.st_size) == info.size):
            result.skipped += 1
            continue
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(store.read_bytes(key))
            manifest[key] = {
                "size": info.size, "mtime": target.stat().st_mtime_ns, "etag": info.etag,
            }
            result.pulled += 1
        except Exception as exc:  # 单个对象失败不阻断其余
            result.errors.append(f"pull {key}: {exc}")
    _save_manifest(cfg, manifest)
    return result


def push(cfg, *, result: SyncResult | None = None, delete_remote: bool = True) -> SyncResult:
    """把本地 courses/* 变动写回 OSS。"""
    result = result or SyncResult()
    if not cfg.use_oss:
        return result
    store: storage.StorageBackend = cfg.store
    manifest = _load_manifest(cfg)
    local = _local_files(cfg)
    for key, st in local.items():
        if not _changed(st, manifest.get(key)):
            result.skipped += 1
            continue
        try:
            content_type = _content_type(key)
            store.write_file(key, Path(cfg.data) / key, content_type=content_type)
            manifest[key] = {
                "size": int(st.st_size), "mtime": st.st_mtime_ns,
                "etag": _safe_etag(store, key),
            }
            result.pushed += 1
        except Exception as exc:
            result.errors.append(f"push {key}: {exc}")
    if delete_remote:
        for key in list(manifest):
            if key in local:
                continue
            try:
                store.delete(key)
                manifest.pop(key, None)
                result.deleted += 1
            except storage.KeyNotFound:
                manifest.pop(key, None)
            except Exception as exc:
                result.errors.append(f"delete {key}: {exc}")
    _save_manifest(cfg, manifest)
    return result


def sync_once(cfg) -> dict:
    """一次完整双向同步：先 pull（吸收其它写者/冷启动），再 push（本地改动回写）。"""
    result = SyncResult()
    if not cfg.use_oss:
        return {}
    pull(cfg, result=result)
    push(cfg, result=result)
    return result.as_dict()


def _safe_etag(store: storage.StorageBackend, key: str) -> str:
    try:
        info = store.stat(key)
        return info.etag if info else ""
    except Exception:
        return ""


def _content_type(key: str) -> str:
    lower = key.lower()
    if lower.endswith(".json") or lower.endswith(".spk.json"):
        return "application/json; charset=utf-8"
    if lower.endswith(".lrc") or lower.endswith(".lrc.txt"):
        return "text/plain; charset=utf-8"
    if lower.endswith(".mp3"):
        return "audio/mpeg"
    if lower.endswith(".m4a") or lower.endswith(".mp4"):
        return "audio/mp4"
    if lower.endswith(".wav"):
        return "audio/wav"
    if lower.endswith(".jpg") or lower.endswith(".jpeg"):
        return "image/jpeg"
    if lower.endswith(".png"):
        return "image/png"
    return "application/octet-stream"


# ---------------------------------------------------------------- 后台线程

class BackgroundSync:
    """后台定时把本地工作视图回写 OSS；优雅退出时再强制同步一次。"""

    def __init__(self, cfg, interval: float = 15.0):
        self.cfg = cfg
        self.interval = interval
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self.last: dict = {}

    def start(self) -> None:
        if not self.cfg.use_oss:
            return
        self._thread = threading.Thread(target=self._run, name="oss-coursesync", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        # 启动后先给 ASR/请求一点时间落地，再做首轮同步。
        while not self._stop.wait(self.interval):
            self.flush()

    def flush(self) -> dict:
        if not self.cfg.use_oss:
            return {}
        with self._lock:
            try:
                self.last = sync_once(self.cfg)
            except Exception as exc:
                self.last = {"errors": [str(exc)]}
            return self.last

    def stop(self) -> None:
        self._stop.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=10)
        self.flush()
