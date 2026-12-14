"""HTTP 传输层工具：路径安全、文件发送、课程包读取。

这些函数不依赖 Handler 实例状态（send_file 只借 handler 写响应），
放在这里避免 http.py 与各路由模块互相 import 形成环。
"""
from __future__ import annotations

import json
import mimetypes
import re
import zipfile
from pathlib import Path
from urllib.parse import unquote

from . import store

MAX_BODY = 4 * 1024 ** 3
RANGE = re.compile(r"bytes=(\d*)-(\d*)$")

# 精确副本用 .m4a；Windows 注册表能猜到，其他平台不一定，显式补一条
mimetypes.add_type("audio/mp4", ".m4a")


def safe_join(root: Path, rel: str) -> Path:
    target = (root / rel).resolve()
    try:
        target.relative_to(root.resolve())
    except Exception as exc:
        raise PermissionError("路径越界") from exc
    return target


def send_file(handler, path: Path, *, cache: str = "no-store",
              download: str = "", inline: bool = True) -> None:
    if not path.is_file():
        handler._error(404, "文件不存在", "not_found")
        return
    size = path.stat().st_size
    ctype = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    start, end = 0, size - 1
    limited = False
    m = RANGE.match(handler.headers.get("Range") or "")
    if m:
        limited = True
        start = int(m.group(1) or 0)
        if m.group(2):
            end = min(int(m.group(2)), size - 1)
        if start > end or start >= size:
            handler.send_response(416)
            handler.send_header("Content-Range", f"bytes */{size}")
            handler.end_headers()
            return
    length = end - start + 1
    handler.send_response(206 if limited else 200)
    handler.send_header("Content-Type", ctype)
    handler.send_header("Accept-Ranges", "bytes")
    handler.send_header("Content-Length", str(length))
    handler.send_header("Cache-Control", cache)
    if download:
        handler.send_header("Content-Disposition",
                            f'attachment; filename="{download}"')
    elif inline:
        handler.send_header("Content-Disposition", "inline")
    if limited:
        handler.send_header("Content-Range", f"bytes {start}-{end}/{size}")
    handler.end_headers()
    if handler.command == "HEAD":
        return
    try:
        with open(path, "rb") as f:
            f.seek(start)
            left = length
            while left > 0:
                buf = f.read(min(1024 * 1024, left))
                if not buf:
                    break
                handler.wfile.write(buf)
                left -= len(buf)
    except (BrokenPipeError, ConnectionResetError):
        pass


def read_json_course(path: Path):
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        return data if isinstance(data, dict) and isinstance(data.get("units"), list) else None
    except Exception:
        return None


def read_zip_course(path: Path):
    try:
        with zipfile.ZipFile(path) as zf:
            names = [n for n in zf.namelist() if n.lower().endswith(".json")]
            names.sort(key=lambda n: (0 if Path(n).name.lower() == "course.json" else 1, len(n)))
            for name in names:
                try:
                    data = json.loads(zf.read(name).decode("utf-8-sig"))
                except Exception:
                    continue
                if isinstance(data, dict) and isinstance(data.get("units"), list):
                    return data
    except Exception:
        return None
    return None


def course_target(cfg, rel: str):
    """courses[].path -> 磁盘上的课程包（legacy zip/json 或库内 course.json）。"""
    rel = unquote(rel or "").lstrip("/")
    if rel.startswith("legacy/"):
        _prefix, _, sub = rel.partition("/")
        idx, _, sub = sub.partition("/")
        try:
            root = cfg.legacy_roots[int(idx)]
        except (ValueError, IndexError):
            return None
        if not sub:
            return None
        try:
            target = safe_join(root, sub)
        except PermissionError:
            return None
        return target if target.is_file() else None
    m = re.match(r"^api/v1/course/([^/]+)\.json$", rel)
    if m:
        target = store.series_dir(cfg, m.group(1)) / "course.json"
        return target if target.is_file() else None
    return None
