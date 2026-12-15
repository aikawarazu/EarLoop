#!/usr/bin/env python3
"""公网访问模式的本地验收：起真 Hub + 本地反代，实测 401/403/206/304/429。

用法（仓库根执行，仅标准库）：

    python scripts/public-proxy-smoke.py
    python scripts/public-proxy-smoke.py --port 31366 --proxy-port 31367

它做三件事：
  1. 启动 backend/run.py（--public --bind 127.0.0.1 --trust-proxy），数据目录是临时目录；
  2. 在 127.0.0.1:<proxy-port> 起一个最小反代，模拟 Cloudflare 隧道 / Caddy：
     注入 X-Forwarded-Proto/Host/For，把请求转给 Hub；
  3. 逐项断言鉴权、签名过期、Range/ETag/If-Range、429、非法 Origin、Studio 关闭，
     并把结果写成 docs/deployment/public-mode-smoke.md。

这样可以在不真正暴露公网的前提下，验证「反代 + Access/防火墙」拓扑里的行为。
"""
from __future__ import annotations

import argparse
import http.client
import json
import math
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import wave
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit, urlencode

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.hub import access, store  # noqa: E402
from backend.hub.config import Config  # noqa: E402

PUBLIC_HOST = "learn.example.com"
TOKEN = "smoke-token-please-rotate"
HUB_PORT = 31366
PROXY_PORT = 31367


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def call(url: str, *, method: str = "GET", headers: dict | None = None,
         body: bytes | None = None):
    req = urllib.request.Request(url, data=body, headers=headers or {}, method=method)
    opener = urllib.request.build_opener(_NoRedirect)
    try:
        with opener.open(req, timeout=30) as r:
            return r.status, dict(r.headers), r.read()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), e.read()


# ---------------------------------------------------------------- 反代
class ProxyHandler(BaseHTTPRequestHandler):
    """把请求转给 127.0.0.1:<hub>，并像 Cloudflare/Caddy 一样补反代头。"""

    protocol_version = "HTTP/1.1"
    hub_port = HUB_PORT

    def log_message(self, fmt, *args):
        return

    def _relay(self):
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else None
        headers = {k: v for k, v in self.headers.items()
                   if k.lower() not in ("host", "connection", "proxy-connection",
                                        "content-length", "accept-encoding")}
        headers["Host"] = f"127.0.0.1:{self.hub_port}"
        headers["X-Forwarded-Proto"] = "https"
        headers["X-Forwarded-Host"] = PUBLIC_HOST
        headers["X-Forwarded-For"] = "203.0.113.9"
        if body is not None:
            headers["Content-Length"] = str(len(body))
        conn = http.client.HTTPConnection("127.0.0.1", self.hub_port, timeout=30)
        try:
            conn.request(self.command, self.path, body=body, headers=headers)
            resp = conn.getresponse()
            data = resp.read()
            self.send_response(resp.status)
            for key, value in resp.getheaders():
                if key.lower() in ("connection", "transfer-encoding",
                                   "content-length", "date", "server"):
                    continue
                self.send_header(key, value)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(data)
        finally:
            conn.close()

    do_GET = do_POST = do_HEAD = do_PATCH = do_DELETE = do_OPTIONS = _relay


def start_proxy(port: int):
    srv = ThreadingHTTPServer(("127.0.0.1", port), ProxyHandler)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


# ---------------------------------------------------------------- 准备数据
def make_wav(path: Path, seconds: float = 1.0) -> None:
    rate = 8000
    frames = b"".join(
        struct.pack("<h", int(6000 * math.sin(2 * math.pi * 440 * i / rate)))
        for i in range(int(rate * seconds)))
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(frames)


def seed_course(data_dir: Path) -> str:
    cfg = Config(data=data_dir, legacy_roots=[], host="127.0.0.1", port=0)
    series = store.create_series(cfg, "Public Smoke")
    sid = series["id"]
    sd = store.series_dir(cfg, sid)
    wav = sd / "media" / "sample.wav"
    make_wav(wav)
    store.save_unit(cfg, sid, "u001", {
        "id": "u001", "index": 1, "title": "Sample", "mediaKind": "audio",
        "duration": 1.0, "poster": "", "contentRef": "",
        "audio": [{"id": "t-audio", "variant": "main", "label": "原声",
                   "kind": "audio", "url": "media/sample.wav",
                   "size": wav.stat().st_size, "subtitles": []}],
        "subtitles": [],
    })
    return sid


def wait_health(port: int, timeout: float = 20.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            code, _, _ = call(f"http://127.0.0.1:{port}/api/v1/health")
            if code == 200:
                return True
        except OSError:
            pass
        time.sleep(0.25)
    return False


# ---------------------------------------------------------------- 检查
class Evidence:
    def __init__(self) -> None:
        self.rows: list[dict] = []

    def add(self, name: str, ok: bool, expect: str, got: str, extra: str = "") -> None:
        self.rows.append({"name": name, "ok": ok, "expect": expect,
                          "got": got, "extra": extra})
        mark = "PASS" if ok else "FAIL"
        print(f"[{mark}] {name}: 期望 {expect}，实际 {got}"
              + (f"（{extra}）" if extra else ""))

    @property
    def failed(self) -> list[dict]:
        return [r for r in self.rows if not r["ok"]]

    def report(self, sid: str, hub_cmd: list[str]) -> str:
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        passed = len(self.rows) - len(self.failed)
        lines = [
            "# 公网访问模式实测证据",
            "",
            f"> 自动生成于 {now}，由 `python scripts/public-proxy-smoke.py` 执行。",
            "> 拓扑：`客户端 → 本地反代（注入 X-Forwarded-*）→ Hub 127.0.0.1:"
            f"{HUB_PORT}`，等价于 Cloudflare 命名隧道 / Caddy 反代。",
            "",
            f"- 结果：**{passed}/{len(self.rows)} 通过**"
            + ("（全部通过）" if not self.failed else f"，{len(self.failed)} 项失败"),
            f"- 公网地址：`https://{PUBLIC_HOST}`（模拟）",
            f"- 示例课程：`{sid}`，媒体 `media/sample.wav`",
            "- Hub 启动命令：",
            "",
            "```bash",
            " ".join(hub_cmd),
            "```",
            "",
            "| # | 检查项 | 期望 | 实际 | 结论 |",
            "|---|---|---|---|---|",
        ]
        for i, row in enumerate(self.rows, 1):
            got = row["got"].replace("|", "\\|")
            extra = f"<br>`{row['extra']}`" if row["extra"] else ""
            lines.append(f"| {i} | {row['name']} | {row['expect']} | {got}{extra} | "
                         f"{'PASS' if row['ok'] else 'FAIL'} |")
        lines += [
            "",
            "## 说明",
            "",
            "- 401：公网模式下没有登录态时，`/api/v1/library` 与 `/library/*` 一律拒绝；",
            "  `/api/v1/health`、`/web/` 外壳与 `/auth` 保持开放，便于登录页渲染。",
            "- 403：媒体签名被篡改/过期、跨站 Origin 写请求、`/media/` 路径越界都返回 403。",
            "- 206/304：签名媒体支持 Range 与 ETag 条件请求，供移动端拖动进度条与弱网重试。",
            "- 429：按「客户端 IP + 令牌」令牌桶限流，超限带 `Retry-After`。",
            "- Studio：公网模式默认 404，需要 `--enable-studio` 才开放。",
            "",
        ]
        return "\n".join(lines)


def main(argv=None) -> int:
    global HUB_PORT, PROXY_PORT
    ap = argparse.ArgumentParser(description="EarLoop 公网访问模式本地反代验收")
    ap.add_argument("--port", type=int, default=HUB_PORT)
    ap.add_argument("--proxy-port", type=int, default=PROXY_PORT)
    ap.add_argument("--report", default=str(ROOT / "docs" / "deployment"
                                            / "public-mode-smoke.md"))
    ap.add_argument("--media-ttl", type=int, default=3600)
    ap.add_argument("--rate-limit", type=int, default=120)
    ap.add_argument("--rate-burst", type=int, default=40)
    args = ap.parse_args(argv)
    HUB_PORT, PROXY_PORT = args.port, args.proxy_port
    ProxyHandler.hub_port = HUB_PORT

    if HUB_PORT == 8080 or PROXY_PORT == 8080:
        print("端口不能是 8080：本项目固定 Hub 31366 / Studio 8790")
        return 2

    tmp = Path(tempfile.mkdtemp(prefix="earloop-smoke-"))
    hub = None
    proxy = None
    ev = Evidence()
    hub_cmd = [
        sys.executable, "backend/run.py",
        "--data", str(tmp / "data"), "--bind", "127.0.0.1",
        "--port", str(HUB_PORT), "--public",
        "--public-base-url", f"https://{PUBLIC_HOST}",
        "--trust-proxy", "--token", TOKEN, "--no-mdns",
        "--media-ttl", str(args.media_ttl),
        "--rate-limit", str(args.rate_limit), "--rate-burst", str(args.rate_burst),
    ]
    try:
        sid = seed_course(tmp / "data")
        hub = subprocess.Popen(hub_cmd, cwd=str(ROOT), stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT, text=True)
        if not wait_health(HUB_PORT):
            out = ""
            if hub.stdout is not None:
                hub.terminate()
                out = hub.stdout.read()
            print("Hub 未能在 20s 内就绪：\n" + out)
            return 1
        proxy = start_proxy(PROXY_PORT)
        base = f"http://127.0.0.1:{PROXY_PORT}"

        # 1) 未登录读接口
        code, _, _ = call(base + "/api/v1/library")
        ev.add("未登录读取课程库", code == 401, "401", str(code))

        code, _, body = call(base + "/api/v1/health")
        health = json.loads(body) if code == 200 else {}
        mode = str((health.get("access") or {}).get("mode"))
        ev.add("健康检查开放并自述公网模式", code == 200 and mode == "public",
               "200 + access.mode=public", f"{code} + access.mode={mode or '-'}")

        # 2) 令牌换签名 Cookie
        code, headers, _ = call(base + "/auth?token=" + TOKEN)
        cookie = (headers.get("Set-Cookie") or "").split(";", 1)[0]
        ev.add("令牌换签名 Cookie", code == 302 and access.SESSION_COOKIE in cookie,
               "302 + lingua_session", f"{code} + {cookie.split('=')[0] or '-'}")
        ev.add("Cookie 不是明文令牌", TOKEN not in cookie, "不含令牌明文",
               "不含" if TOKEN not in cookie else "含明文")
        authed = {"Cookie": cookie}

        code, _, body = call(base + "/api/v1/library", headers=authed)
        count = len(json.loads(body).get("series") or []) if code == 200 else -1
        ev.add("登录后读取课程库", code == 200 and count == 1, "200 + 1 门课程",
               f"{code} + {count} 门")

        # 3) 课程包输出签名媒体
        code, _, body = call(base + f"/api/v1/course/{sid}.json", headers=authed)
        course = json.loads(body) if code == 200 else {}
        media_url = ((course.get("units") or [{}])[0].get("audio") or [{}])[0].get("url", "")
        signed_ok = (media_url.startswith(f"https://{PUBLIC_HOST}/media/{sid}/")
                     and "exp=" in media_url and "sig=" in media_url)
        ev.add("course.json 使用 publicBaseUrl 的签名媒体", signed_ok,
               f"https://{PUBLIC_HOST}/media/{sid}/…?exp=&sig=", media_url or "-")

        parts = urlsplit(media_url)
        target = parts.path + ("?" + parts.query if parts.query else "")

        code, headers, body = call(base + target)
        ev.add("签名媒体直取", code == 200 and len(body) > 1000, "200 + 音频字节",
               f"{code} + {len(body)} bytes")
        ev.add("媒体长缓存头", "immutable" in (headers.get("Cache-Control") or ""),
               "Cache-Control: immutable", headers.get("Cache-Control") or "-")

        etag = headers.get("ETag") or ""
        code, headers, body = call(base + target, headers={"Range": "bytes=0-99"})
        ev.add("Range 请求返回 206", code == 206 and len(body) == 100
               and headers.get("Content-Range", "").startswith("bytes 0-99/"),
               "206 + Content-Range bytes 0-99/N",
               f"{code} + {headers.get('Content-Range') or '-'}")

        code, headers, _ = call(base + target, headers={"If-None-Match": etag})
        ev.add("If-None-Match 命中 304", code == 304 and bool(etag),
               "304 + ETag", f"{code} + ETag={etag or '-'}")

        code, _, body = call(base + target, headers={"If-Range": '"stale"',
                                                     "Range": "bytes=0-99"})
        ev.add("If-Range 不匹配回整包", code == 200 and len(body) > 1000,
               "200 + 完整文件", f"{code} + {len(body)} bytes")

        # 4) 签名失败
        query = dict(parse_qsl(parts.query))
        bad = parts.path + "?" + urlencode(
            {"exp": query.get("exp", ""), "sig": (query.get("sig", "")[:-2] + "xx")})
        code, _, _ = call(base + bad)
        ev.add("篡改签名被拒", code == 403, "403", str(code))

        expired = int(time.time()) - 60
        rel = f"media/sample.wav"
        sig = access.sign_media(access.derive(TOKEN, access.MEDIA_LABEL), sid, rel, expired)
        code, _, _ = call(base + f"/media/{sid}/{rel}?exp={expired}&sig={sig}")
        ev.add("签名过期被拒", code == 403, "403", str(code))

        # 5) 写接口 Origin 校验
        payload = json.dumps({"doc": {}}).encode()
        code, _, _ = call(base + "/api/v1/progress", method="POST",
                          headers={**authed, "Content-Type": "application/json",
                                   "Origin": "https://evil.example"},
                          body=payload)
        ev.add("跨站 Origin 写请求被拒", code == 403, "403", str(code))

        code, _, _ = call(base + "/api/v1/progress", method="POST",
                          headers={**authed, "Content-Type": "application/json",
                                   "Origin": f"https://{PUBLIC_HOST}",
                                   "Sec-Fetch-Site": "same-origin"},
                          body=payload)
        ev.add("同源 Origin 写请求放行", code == 200, "200", str(code))

        # 6) Studio 公网默认关闭
        code, _, _ = call(base + "/studio/", headers=authed)
        ev.add("Studio 公网默认关闭", code == 404, "404", str(code))

        # 7) 限流：连续请求直到 429
        limited = None
        retry_after = ""
        for _ in range(args.rate_burst + 80):
            code, headers, _ = call(base + "/api/v1/health")
            if code == 429:
                limited = code
                retry_after = headers.get("Retry-After") or ""
                break
        ev.add("超限返回 429 + Retry-After",
               limited == 429 and retry_after.isdigit(),
               "429 + Retry-After", f"{limited or '未触发'} + {retry_after or '-'}")

        report = ev.report(sid, hub_cmd)
        target_file = Path(args.report)
        target_file.parent.mkdir(parents=True, exist_ok=True)
        target_file.write_text(report, encoding="utf-8")
        print("=" * 64)
        print(f"证据已写入：{target_file}")
        print(f"通过 {len(ev.rows) - len(ev.failed)}/{len(ev.rows)}")
        return 0 if not ev.failed else 1
    finally:
        if proxy is not None:
            proxy.shutdown()
            proxy.server_close()
        if hub is not None and hub.poll() is None:
            hub.terminate()
            try:
                hub.wait(timeout=10)
            except subprocess.TimeoutExpired:
                hub.kill()
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
