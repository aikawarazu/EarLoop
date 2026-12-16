"""HTTP 传输层工具：路径安全、文件发送、课程包读取。

这些函数不依赖 Handler 实例状态（send_file 只借 handler 写响应），
放在这里避免 http.py 与各路由模块互相 import 形成环。
"""
from __future__ import annotations

import json
import mimetypes
import re
import zipfile
from datetime import timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import unquote

from . import store

MAX_BODY = 4 * 1024 ** 3
RANGE = re.compile(r"bytes=(\d*)-(\d*)$")

# 精确副本用 .m4a；Windows 注册表能猜到，其他平台不一定，显式补一条
mimetypes.add_type("audio/mp4", ".m4a")


def safe_upload_name(raw: str) -> str:
    """X-File-Name → 安全的落盘文件名：只留最后一段，`.`/`..` 一律退化。

    上传头是客户端可控的，除了目录成分还必须挡住 `.`/`..`：`Path("..").name`
    仍是 `".."`，直接拼进去会变成「往上层目录写」。
    """
    name = Path(str(raw or "")).name
    return "upload.bin" if not name or name in (".", "..") else name


def safe_join(root: Path, rel: str) -> Path:
    target = (root / rel).resolve()
    try:
        target.relative_to(root.resolve())
    except Exception as exc:
        raise PermissionError("路径越界") from exc
    return target


def file_etag(stat_result) -> str:
    """强校验器：大小 + 纳秒 mtime；文件一改，ETag 必变。"""
    return f'"{int(stat_result.st_size):x}-{int(stat_result.st_mtime_ns):x}"'


def _normalize_etag(value: str) -> str:
    text = str(value or "").strip()
    return text[2:].strip() if text.startswith("W/") else text


def etag_matches(header: str, etag: str) -> bool:
    """If-None-Match 解析：支持 *、弱比较与逗号列表。"""
    raw = str(header or "").strip()
    if not raw:
        return False
    target = _normalize_etag(etag)
    for part in raw.split(","):
        item = part.strip()
        if not item:
            continue
        if item == "*":
            return True
        if _normalize_etag(item) == target:
            return True
    return False


def if_range_allows(header: str, etag: str, mtime: float) -> bool:
    """If-Range：只有校验器仍然匹配时才继续按 Range 返回 206。"""
    raw = str(header or "").strip()
    if not raw:
        return True
    if _normalize_etag(raw) == _normalize_etag(etag):
        return True
    if raw.startswith(("\"", "W/")):
        return False
    try:
        stamp = parsedate_to_datetime(raw)
    except (TypeError, ValueError):
        return False
    if stamp is None:
        return False
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    return int(mtime) <= int(stamp.timestamp())


def parse_range(header: str, size: int):
    """解析单段 Range；返回 (start, end)，整文件返回 None，非法抛 ValueError。"""
    raw = str(header or "").strip()
    if not raw:
        return None
    if not raw.startswith("bytes="):
        raise ValueError("只支持 bytes 范围")
    spec = raw[6:].split(",", 1)[0].strip()
    m = re.fullmatch(r"(\d*)-(\d*)", spec)
    if not m or (not m.group(1) and not m.group(2)):
        raise ValueError("Range 格式不正确")
    if m.group(1):
        start = int(m.group(1))
        end = int(m.group(2)) if m.group(2) else size - 1
    else:
        # 后缀范围：bytes=-500 表示最后 500 字节
        suffix = int(m.group(2))
        if suffix <= 0:
            raise ValueError("Range 长度必须大于 0")
        start = max(0, size - suffix)
        end = size - 1
    if size <= 0:
        raise ValueError("空文件没有可读范围")
    end = min(end, size - 1)
    if start > end or start >= size:
        raise ValueError("Range 超出文件大小")
    return start, end


def send_file(handler, path: Path, *, cache: str = "no-store",
              download: str = "", inline: bool = True,
              cors_origin: str = "") -> None:
    """发送文件：支持 Range/206、ETag + If-None-Match/304、If-Range。

    cors_origin 非空时补上跨域读取所需响应头：媒体放在 CDN 域名、页面在
    另一个域名时，`fetch`/Web Audio 需要 `Access-Control-Allow-Origin` 与
    `Access-Control-Expose-Headers` 才能读 `Content-Range`/`ETag`。
    `<audio>`/`<video>` 标签本身不需要 CORS，但调试与波形分析需要。
    """
    if not path.is_file():
        handler._error(404, "文件不存在", "not_found")
        return

    def cors() -> None:
        if not cors_origin:
            return
        handler.send_header("Access-Control-Allow-Origin", cors_origin)
        handler.send_header("Vary", "Origin")
        handler.send_header("Access-Control-Expose-Headers",
                            "Content-Range, ETag, Accept-Ranges, Content-Length")
        handler.send_header("Access-Control-Allow-Methods", "GET, HEAD, OPTIONS")
        handler.send_header("Access-Control-Allow-Headers",
                            "Range, If-Range, If-None-Match")

    st = path.stat()
    size = st.st_size
    etag = file_etag(st)
    ctype = mimetypes.guess_type(path.name)[0] or "application/octet-stream"

    if etag_matches(handler.headers.get("If-None-Match") or "", etag):
        handler.send_response(304)
        handler.send_header("ETag", etag)
        handler.send_header("Cache-Control", cache)
        handler.send_header("Accept-Ranges", "bytes")
        cors()
        handler.end_headers()
        return

    start, end = 0, max(0, size - 1)
    limited = False
    rng = handler.headers.get("Range") or ""
    if rng and if_range_allows(handler.headers.get("If-Range") or "",
                              etag, st.st_mtime):
        try:
            bounds = parse_range(rng, size)
        except ValueError:
            handler.send_response(416)
            handler.send_header("Content-Range", f"bytes */{size}")
            handler.send_header("Content-Length", "0")
            handler.end_headers()
            return
        if bounds is not None:
            limited = True
            start, end = bounds
    length = max(0, end - start + 1) if size else 0

    handler.send_response(206 if limited else 200)
    handler.send_header("Content-Type", ctype)
    handler.send_header("Accept-Ranges", "bytes")
    handler.send_header("Content-Length", str(length))
    handler.send_header("Cache-Control", cache)
    handler.send_header("ETag", etag)
    if download:
        handler.send_header("Content-Disposition",
                            f'attachment; filename="{download}"')
    elif inline:
        handler.send_header("Content-Disposition", "inline")
    if limited:
        handler.send_header("Content-Range", f"bytes {start}-{end}/{size}")
    cors()
    handler.end_headers()
    if handler.command == "HEAD" or length <= 0:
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
