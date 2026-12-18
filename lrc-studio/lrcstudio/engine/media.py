"""本地媒体服务。

pywebview 5 会把窗口页面挂在 http://127.0.0.1:<随机端口> 上，而音频如果还用
file:// 就会被 Chromium 的跨协议规则拦掉（audio.error.code 变成 4 =
MEDIA_ERR_SRC_NOT_SUPPORTED，看着像"播放坏了"）。

这里自己起一个只绑 127.0.0.1 的服务，页面和音频都从同一个源发出去：
  /media?p=<绝对路径>   只放行用户真正导入过的文件，其余一律 403。
支持 Range 请求，长音频拖进度条才不会整段重下。
"""
from __future__ import annotations

import mimetypes
import re
import threading
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlparse

TYPES = {
    ".mp3": "audio/mpeg", ".m4a": "audio/mp4", ".aac": "audio/aac",
    ".wav": "audio/wav", ".flac": "audio/flac", ".ogg": "audio/ogg",
    ".opus": "audio/ogg", ".wma": "audio/x-ms-wma",
    ".mp4": "video/mp4", ".m4v": "video/mp4", ".webm": "video/webm",
    ".mkv": "video/x-matroska", ".mov": "video/quicktime",
}

_RANGE = re.compile(r"bytes=(\d*)-(\d*)")
_ALLOWED: set[str] = set()
_ROOTS: set[str] = set()
_LOCK = threading.Lock()
_PORT = {"value": 0}

CHUNK = 256 * 1024


def allow(path) -> str:
    """登记一个可播放文件，返回它的绝对路径字符串。"""
    p = str(Path(path).resolve())
    with _LOCK:
        _ALLOWED.add(p)
    return p


def allow_root(path) -> str:
    """登记一个媒体根目录；目录下新生成的文件无需逐个 allow。

    Hub 导入课程后会把 <course>/media 登记进来，这样 seekfix 生成的
    .exact.m4a、海报、后补字幕等新文件不会因为没登记而 403。
    """
    p = str(Path(path).resolve())
    with _LOCK:
        _ROOTS.add(p)
    return p


def is_allowed(path: str) -> bool:
    target = Path(path).resolve()
    with _LOCK:
        if str(target) in _ALLOWED:
            return True
        return any(target == Path(root) or Path(root) in target.parents
                   for root in _ROOTS)


def set_port(port: int) -> None:
    _PORT["value"] = int(port or 0)


def media_url(path, host: str | None = None) -> str:
    """给音频生成 http 地址；服务没起来时退回 file://。

    host 为空时用 127.0.0.1（桌面/本机）；HTTP 壳可用相对地址，
    让浏览器按当前访问的主机名解析，局域网设备也能播。
    """
    p = allow(path)
    if host == "":
        return f"/media?p={quote(p)}"
    port = _PORT["value"]
    if not port:
        return Path(p).as_uri()
    return f"http://{host or '127.0.0.1'}:{port}/media?p={quote(p)}"


def _content_type(name: str) -> str:
    ext = Path(name).suffix.lower()
    return TYPES.get(ext) or mimetypes.guess_type(name)[0] or "application/octet-stream"


class _Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, directory=None, **kwargs):
        super().__init__(*args, directory=str(directory or Path.cwd()), **kwargs)

    def log_message(self, fmt, *args):  # 别刷控制台
        pass

    def do_HEAD(self):
        if urlparse(self.path).path == "/media":
            self._serve(only_head=True)
        else:
            super().do_HEAD()

    def do_GET(self):
        if urlparse(self.path).path == "/media":
            self._serve()
        else:
            super().do_GET()

    def _serve(self, only_head: bool = False):
        serve_request(self, only_head)


def serve_request(handler, only_head: bool = False):
    """解析 /media?p=... 并交给 send_media；HTTP 壳直接复用。"""
    raw = (parse_qs(urlparse(handler.path).query).get("p") or [""])[0]
    target = Path(unquote(raw)).resolve() if raw else None
    if not target or not is_allowed(str(target)) or not target.is_file():
        handler.send_error(403, "file not allowed")
        return
    send_media(handler, target, only_head)


def send_media(handler, target: Path, only_head: bool = False):
    size = target.stat().st_size
    ctype = _content_type(target.name)
    start, end = 0, size - 1
    limited = False
    header = handler.headers.get("Range") or ""
    m = _RANGE.match(header)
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
    handler.send_header("Cache-Control", "no-store")
    if limited:
        handler.send_header("Content-Range", f"bytes {start}-{end}/{size}")
    handler.end_headers()
    if only_head:
        return
    try:
        with open(target, "rb") as fh:
            fh.seek(start)
            left = length
            while left > 0:
                buf = fh.read(min(CHUNK, left))
                if not buf:
                    break
                handler.wfile.write(buf)
                left -= len(buf)
    except (BrokenPipeError, ConnectionResetError):
        pass  # 用户拖进度条或关窗口，正常现象


def start(web_dir, port: int = 0) -> int:
    """起服务，返回实际端口。绑定失败时返回 0，调用方退回 file://。"""
    directory = str(web_dir)

    def factory(*args, **kwargs):
        return _Handler(*args, directory=directory, **kwargs)

    try:
        srv = ThreadingHTTPServer(("127.0.0.1", port), factory)
    except OSError:
        return 0
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    set_port(srv.server_address[1])
    return srv.server_address[1]
