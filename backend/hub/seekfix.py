"""给 MP3 音轨生成「按样本精确定位」的 M4A 副本。

为什么需要：MP3 的 Xing/Info 目录只有 100 个 8 位刻度，5 MB 文件下每格约
19 KB（≈1.6 s 音频）。Media3 的 XingSeeker 用它在线性插值字节与时间，
seek 落位实测偏早 0.2–2.3 s（docs/engineering-notes §13.11），点句子就会
从上一句尾巴开始。MP4 的样本表是精确的（误差 ≤ 1 个 AAC 帧 ≈ 23 ms），
所以给每首 MP3 生成一份 AAC 副本，客户端优先用它；原文件保持不动。

副本与源文件同目录、同 stem，只多 `.exact` 后缀：
    t-audio.601a83b9.mp3 -> t-audio.601a83b9.exact.m4a
文件名里的 sha 是内容摘要，源文件变了名字就会变，所以「副本存在」即可信，
不需要额外的校验文件；写入用 `.part` + 原子改名，避免半截文件被播放。
"""
from __future__ import annotations

import logging
import os
import queue
import threading
import time
from pathlib import Path

from lrcstudio.engine.align import ffmpeg_bin, run as ff_run

log = logging.getLogger("lingua.seekfix")

TAG = ".exact"
MIME = "audio/mp4"
FAIL_COOLDOWN = 600.0

_state_lock = threading.Lock()  # 只保护队列与 worker，不被转换阻塞
_queue: "queue.Queue[Path]" = queue.Queue()
_queued: set[Path] = set()
_failed: dict[Path, float] = {}   # 转换失败的文件 -> 冷却截止时刻
_worker: threading.Thread | None = None


def exact_path(src: Path) -> Path:
    return src.with_name(src.stem + TAG + ".m4a")


def ready(src: Path) -> Path | None:
    """副本已就绪就返回路径（只做磁盘检查，不触发转换）。"""
    dst = exact_path(src)
    try:
        if dst.is_file() and dst.stat().st_size > 1024:
            return dst
    except OSError:
        pass
    return None


def build(src: Path) -> Path | None:
    """同步生成副本；失败返回 None，调用方继续用原文件。"""
    src = Path(src)
    if not src.is_file():
        return None
    if src.suffix.lower() not in (".mp3", ".ogg", ".wma", ".aac"):
        return None
    dst = exact_path(src)
    if ready(src):
        return dst
    # 每个进程/线程各写各的临时文件：并发转换同一首时不会互相截断，
    # 最后 os.replace 只有一份生效
    tmp = dst.with_name(f"{dst.name}.{os.getpid()}-{threading.get_ident()}.part")
    cmd = [
        ffmpeg_bin(), "-hide_banner", "-v", "error", "-y", "-i", str(src),
        "-vn", "-map_metadata", "-1", "-ac", "1", "-c:a", "aac", "-b:a", "64k",
        "-movflags", "+faststart", "-f", "mp4", str(tmp),
    ]
    try:
        r = ff_run(cmd)
    except OSError as exc:
        log.warning("seekfix 启动 ffmpeg 失败 %s: %s", src.name, exc)
        tmp.unlink(missing_ok=True)
        return None
    if r.returncode != 0 or not tmp.is_file() or tmp.stat().st_size < 1024:
        tail = (getattr(r, "stderr", "") or "")[-300:].replace("\n", " ")
        log.warning("seekfix 转换失败 %s rc=%s %s", src.name, r.returncode, tail)
        tmp.unlink(missing_ok=True)
        return None
    try:
        os.replace(tmp, dst)
    except OSError as exc:
        log.warning("seekfix 落盘失败 %s: %s", dst.name, exc)
        tmp.unlink(missing_ok=True)
        return None
    log.info("seekfix %s -> %s (%.1f MB)", src.name, dst.name,
             dst.stat().st_size / 1048576)
    return dst


def _drain() -> None:
    while True:
        src = _queue.get()
        try:
            if build(src) is None:
                # ffmpeg 被拦截/文件损坏时别在每次刷新清单都重试，冷却 10 分钟
                with _state_lock:
                    _failed[src] = time.time() + FAIL_COOLDOWN
        except Exception as exc:  # 后台线程不能死
            log.warning("seekfix 异常 %s: %s", src, exc)
        finally:
            with _state_lock:
                _queued.discard(src)
            _queue.task_done()


def enqueue(src: Path) -> None:
    """排进后台队列：同一路径只排一次，线程按顺序一首一首转。"""
    src = Path(src)
    if not src.is_file() or ready(src):
        return
    try:
        # 过小的文件多是测试替身/占位，转码只会报错
        if src.stat().st_size < 64 * 1024:
            return
    except OSError:
        return
    now = time.time()
    global _worker
    with _state_lock:
        if src in _queued or _failed.get(src, 0.0) > now:
            return
        _queued.add(src)
        _queue.put(src)
        if _worker is None or not _worker.is_alive():
            _worker = threading.Thread(target=_drain, name="seekfix", daemon=True)
            _worker.start()


def apply(unit: dict, sd: Path, queue_missing: bool = True) -> None:
    """把单元里可直接替换的 MP3 换成精确副本；没副本就排后台转换。

    只改本次响应里的字典，不落盘：源数据里的 url 永远指向原始媒体。
    """
    for track in unit.get("audio") or []:
        if (track.get("kind") or "audio") != "audio":
            continue
        rel = str(track.get("url") or "")
        if not rel.lower().endswith(".mp3"):
            continue
        if "://" in rel:
            continue
        src = (Path(sd) / rel)
        try:
            src.resolve().relative_to(Path(sd).resolve())
        except (OSError, ValueError):
            continue
        dst = ready(src)
        if dst is None:
            if queue_missing:
                enqueue(src)
            continue
        track["url"] = dst.relative_to(Path(sd)).as_posix()
        track["mime"] = MIME
        try:
            track["size"] = dst.stat().st_size
        except OSError:
            pass
