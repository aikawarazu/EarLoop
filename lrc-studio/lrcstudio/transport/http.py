"""LRC Studio 的无头 HTTP 壳。

把 StudioSession 暴露成 /api/<method>，并复用 /media 的 Range 实现。
既可以单独跑（python -m lrcstudio.transport.http），也可以被 hub 反向代理。
"""
from __future__ import annotations

import argparse
import json
import mimetypes
import queue
import sys
import threading
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlparse

from lrcstudio import APP_ROOT
from lrcstudio.engine import media
from lrcstudio.service.session import StudioSession

MAX_BODY = 4 * 1024 ** 3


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


class StudioServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, addr, handler, session: StudioSession, web_dir: Path):
        super().__init__(addr, handler)
        self.session = session
        self.web_dir = Path(web_dir).resolve()
        self.bus = EventBus()


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "LRCStudioHTTP/0.2"

    # ------------------------------------------------------------ 基础
    def log_message(self, fmt, *args):
        sys.stderr.write("[studio] " + (fmt % args) + "\n")

    def _send(self, status: int, body: bytes, ctype: str, extra: dict | None = None):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, status: int, obj):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self._send(status, body, "application/json; charset=utf-8")

    def _error(self, status: int, message: str, code: str = ""):
        self._json(status, {"error": {"code": code or "error", "message": message},
                            "message": message})

    def _cors(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET,POST,OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type,X-File-Name")
        self.send_header("Content-Length", "0")
        self.end_headers()

    # ------------------------------------------------------------ 路由
    def do_OPTIONS(self):
        self._cors()

    def do_HEAD(self):
        self.do_GET(head_only=True)

    def do_GET(self, head_only: bool = False):
        path = urlparse(self.path).path
        if path == "/media":
            try:
                media.serve_request(self, only_head=head_only)
            except Exception:
                traceback.print_exc()
                self._error(500, "读取媒体失败")
            return
        if path == "/events":
            self._events()
            return
        if path == "/favicon.ico":
            self._send(204, b"", "image/x-icon")
            return
        if path in ("/", "/index.html"):
            self._static("index.html", head_only)
            return
        self._static(path.lstrip("/"), head_only)

    def do_POST(self):
        path = urlparse(self.path).path
        if path == "/api/upload":
            self._upload()
            return
        if not path.startswith("/api/"):
            self._error(404, "not found", "not_found")
            return
        name = path[len("/api/"):].strip("/")
        try:
            payload = self._read_json()
            result = self._dispatch(name, payload)
            self._json(200, result if result is not None else {"ok": True})
        except PermissionError as e:
            self._error(403, str(e), "forbidden")
        except FileNotFoundError as e:
            self._error(404, str(e), "not_found")
        except (ValueError, RuntimeError) as e:
            self._error(400, str(e), "bad_request")
        except Exception as e:
            traceback.print_exc()
            self._error(500, f"{type(e).__name__}: {e}", "internal")

    # ------------------------------------------------------------ 静态
    def _static(self, rel: str, head_only: bool = False):
        rel = unquote(rel)
        target = (self.server.web_dir / rel).resolve()
        try:
            target.relative_to(self.server.web_dir)
        except Exception:
            self._error(403, "forbidden", "forbidden")
            return
        if not target.is_file():
            self._error(404, "not found", "not_found")
            return
        data = target.read_bytes()
        ctype = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript",):
            ctype += "; charset=utf-8"
        self._send(200, data, ctype)

    # ------------------------------------------------------------ 事件
    def _events(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.close_connection = True
        bus: EventBus = self.server.bus
        q = bus.attach()
        try:
            self.wfile.write(b": connected\n\n")
            self.wfile.flush()
            while True:
                try:
                    name, data = q.get(timeout=15)
                except queue.Empty:
                    self.wfile.write(b": ping\n\n")
                    self.wfile.flush()
                    continue
                frame = f"event: {name}\ndata: {data}\n\n".encode("utf-8")
                self.wfile.write(frame)
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            bus.detach(q)

    # ------------------------------------------------------------ 请求体
    def _read_json(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_BODY:
            raise ValueError("请求体过大")
        raw = self.rfile.read(length) if length else b"{}"
        if not raw.strip():
            return {}
        try:
            data = json.loads(raw.decode("utf-8"))
        except Exception as e:
            raise ValueError(f"JSON 解析失败：{e}") from e
        return data if isinstance(data, dict) else {"value": data}

    def _upload(self):
        try:
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0:
                raise ValueError("缺少 Content-Length")
            if length > MAX_BODY:
                raise ValueError("文件超过 4 GB")
            name = self.headers.get("X-File-Name") or "upload.bin"
            name = unquote(name)

            def chunks():
                left = length
                while left > 0:
                    chunk = self.rfile.read(min(1024 * 1024, left))
                    if not chunk:
                        break
                    left -= len(chunk)
                    yield chunk

            result = self.server.session.upload(name, chunks())
            self._json(201, result)
        except (ValueError, RuntimeError) as e:
            self._error(400, str(e), "upload_failed")
        except Exception as e:
            traceback.print_exc()
            self._error(500, f"{type(e).__name__}: {e}", "internal")

    # ------------------------------------------------------------ 方法表
    def _dispatch(self, name: str, p: dict):
        s: StudioSession = self.server.session
        if name == "env":
            return s.env()
        if name == "load":
            return s.load(p.get("path") or p.get("fileId") or "")
        if name == "read_subtitle":
            return s.read_subtitle(p.get("path") or "")
        if name == "read_subtitle_text":
            return s.read_subtitle_text(p.get("text") or "", p.get("name") or "subtitle")
        if name == "align":
            return s.align(p.get("path") or p.get("audioPath") or "", p)
        if name == "cancel_align":
            return {"ok": s.cancel_align()}
        if name == "probe":
            return s.probe(p.get("path") or "")
        if name == "ai_config":
            return s.ai_config()
        if name == "ai_save":
            return s.ai_save(p)
        if name == "ai_reset_prompts":
            return s.ai_reset_prompts()
        if name == "ai_models":
            return s.ai_models(p.get("baseUrl") or "", p.get("apiKey") or "")
        if name == "ai_test":
            return s.ai_test(p)
        if name == "ai_parse":
            return s.ai_parse(p)
        if name == "enrich":
            return s.enrich(p)
        if name == "ai_cancel":
            return {"ok": s.ai_cancel()}
        if name == "check":
            return s.check(p)
        if name == "export_text":
            return s.export_text(p)
        if name == "export_pack":
            return s.export_pack(p)
        if name == "verify_dir":
            target = Path(p.get("path") or "").resolve()
            target.relative_to(s.output.resolve())  # 只允许校验导出目录
            return s.verify_dir(str(target))
        raise ValueError(f"未知方法：{name}")


def make_session(work: Path, output: Path, allow_any: bool = False) -> StudioSession:
    return StudioSession(
        work, output,
        emit=lambda name, payload: None,   # 由 make_server 注入 bus
        media_url=lambda p: media.media_url(p, host=""),
        allow_any_path=allow_any,
    )


def make_server(host: str = "127.0.0.1", port: int = 8790, *,
                work: Path | None = None, output: Path | None = None,
                web_dir: Path | None = None, allow_any: bool = False) -> StudioServer:
    work = Path(work or (APP_ROOT / "_work"))
    output = Path(output or (APP_ROOT / "output"))
    web = Path(web_dir or (APP_ROOT / "web"))
    session = make_session(work, output, allow_any=allow_any)
    srv = StudioServer((host, int(port)), Handler, session, web)
    session._emit_cb = srv.bus.publish   # 进度事件直连 SSE
    return srv


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="LRC Studio 无头 HTTP 服务")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8790)
    ap.add_argument("--work", default="")
    ap.add_argument("--output", default="")
    ap.add_argument("--web", default="")
    ap.add_argument("--allow-any", action="store_true",
                    help="允许 load 任意路径（默认只允许上传目录，局域网慎用）")
    args = ap.parse_args(argv)

    srv = make_server(
        args.host, args.port,
        work=Path(args.work) if args.work else None,
        output=Path(args.output) if args.output else None,
        web_dir=Path(args.web) if args.web else None,
        allow_any=args.allow_any,
    )
    print(f"LRC Studio HTTP: http://{args.host}:{srv.server_address[1]}/  "
          f"(work={srv.session.work}, output={srv.session.output})")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
