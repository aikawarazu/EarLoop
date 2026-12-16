#!/usr/bin/env python3
"""验证「媒体放对象存储、经 CDN 公网播放」这条链路真的能跑通。

它把整条链路的每一段都换成本地可控的替身，但接口行为按真实服务来：

    上传脚本 → 假 S3（真校验 SigV4）→ 桶目录
                                    ↓
    浏览器 → 模拟 CDN（按对象键给文件、签名校验、Range 206、CORS）
                                    ↑
    真 Hub（--public --media-public-base-url 指向模拟 CDN）

为什么不用真桶：仓库不保存任何云凭据；这里用本地 HTTP 服务模拟 S3 与 CDN，
测的是「签名对不对、键和 URL 路径一不一致、浏览器能不能播/拖、签名过期或
篡改会不会被拒」，这些与换成 R2/S3/MinIO 后的行为完全一致。

用法（仓库根执行，需要 ffmpeg 与 Chrome；缺 Chrome 可加 --no-browser）：

    python scripts/media-cdn-smoke.py
    python scripts/media-cdn-smoke.py --keep --no-browser

输出 docs/deployment/media-cdn-smoke.md 作为证据；退出码 0 全通过，1 有失败，
2 环境/启动失败。
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import importlib.util
import json
import mimetypes
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from http.server import BaseHTTPRequestHandler, SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.hub import access, store  # noqa: E402
from backend.hub.config import Config  # noqa: E402
from backend.hub.transport import etag_matches, if_range_allows, parse_range  # noqa: E402

HUB_PORT = 31378
S3_PORT = 31379
CDN_PORT = 31380
APP_PORT = 31381
TOKEN = "media-smoke-token-not-a-real-secret"
ACCESS_KEY = "AKIAIOSFODNN7EXAMPLE"
SECRET_KEY = "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY"
REGION = "us-east-1"
BUCKET = "earloop-media"
PREFIX = "earloop"          # CDN 基地址带路径前缀，顺便验证「键 == URL 路径」
IMMUTABLE = "public, max-age=31536000, immutable"
CORS_EXPOSE = "Content-Range, ETag, Accept-Ranges, Content-Length"


def load_script(name: str):
    """加载 scripts/ 下的连字符脚本（不能直接 import）。"""
    spec = importlib.util.spec_from_file_location(
        name.replace("-", "_"), ROOT / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


pm = load_script("publish-media")


# ---------------------------------------------------------------- 证据

class Evidence:
    def __init__(self) -> None:
        self.rows: list[dict] = []

    def add(self, name: str, ok: bool, expect: str, got: str, extra: str = "") -> None:
        self.rows.append({"name": name, "ok": bool(ok), "expect": expect,
                          "got": got, "extra": extra})
        print(f"[{'PASS' if ok else 'FAIL'}] {name}：期望 {expect}，实际 {got}"
              + (f"（{extra}）" if extra else ""))

    @property
    def failed(self) -> list[dict]:
        return [r for r in self.rows if not r["ok"]]

    def report(self, sid: str, hub_cmd: list[str], publish_cmd: list[str],
               browser: str) -> str:
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        passed = len(self.rows) - len(self.failed)
        lines = [
            "# 媒体经 CDN 公网播放 · 实测证据",
            "",
            f"> 自动生成于 {now}，由 `python scripts/media-cdn-smoke.py` 执行。",
            "> 链路：`上传脚本 → 假 S3（校验 SigV4）→ 桶目录 → 模拟 CDN`，"
            "`Hub（--public）` 把课程包里的媒体地址指向模拟 CDN。",
            "",
            f"- 结果：**{passed}/{len(self.rows)} 通过**"
            + ("（全部通过）" if not self.failed else f"，{len(self.failed)} 项失败"),
            f"- 示例课程：`{sid}`；CDN 基地址 `http://127.0.0.1:{CDN_PORT}/{PREFIX}`；"
            f"对象键前缀 `{PREFIX}/`",
            f"- 浏览器：{browser or '未运行（--no-browser）'}",
            "- 说明：本地模拟，不代表真实 bucket 已上线；真实 bucket 需要凭据后"
            "按 `docs/deployment/public-access.md` 的步骤执行。",
            "",
            "## 命令",
            "",
            "```bash",
            " ".join(hub_cmd),
            " ".join(publish_cmd),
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
            "## 这条链路固定下来的约定",
            "",
            "1. **对象键 = 签名 URL 路径去掉开头的 `/`**。Hub 生成 "
            "`<媒体基地址>/media/<sid>/<rel>?exp=&sig=`，上传脚本写 "
            "`media/<sid>/<rel>`；基地址带路径前缀时两边都带同一前缀。",
            "2. 键里的中文与空格按 UTF-8 百分号编码一次；S3 的规范 URI 与浏览器"
            "看到的路径是同一份编码，不允许二次编码。",
            "3. CDN 必须支持 `Range`（206）、`HEAD`、`ETag`/`If-None-Match`（304），"
            "并回 `Access-Control-Allow-Origin` 与 "
            "`Access-Control-Expose-Headers: Content-Range, ETag`。",
            "4. 签名过期或篡改一律 403：本模拟器在边缘按 Hub 的规则校验；"
            "只做静态回源的真实 CDN 由 Hub 回源时校验，安全模型不变。",
            "",
        ]
        return "\n".join(lines)


# ---------------------------------------------------------------- 假 S3

class FakeS3:
    """够用的 S3：校验 SigV4、HEAD/PUT 到本地目录，返回 ETag。

    meta 里记下 PUT 时声明的 Content-Type / Cache-Control，模拟对象元数据，
    CDN 回源时按这份元数据回响应头（与真实对象存储一致）。
    """

    def __init__(self, root: Path) -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.puts: list[str] = []
        self.meta: dict[str, dict] = {}
        self.server = None

    def start(self) -> str:
        srv = ThreadingHTTPServer(("127.0.0.1", S3_PORT), _S3Handler)
        srv.daemon_threads = True
        srv.fake = self
        self.server = srv
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        return f"http://127.0.0.1:{S3_PORT}"

    def stop(self) -> None:
        if self.server is not None:
            self.server.shutdown()
            self.server.server_close()
            self.server = None


class _S3Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    @property
    def fake(self) -> FakeS3:
        return self.server.fake

    def log_message(self, fmt, *args):
        return

    def _plain(self, status: int, body: bytes = b"", headers: dict | None = None):
        self.send_response(status)
        for key, value in (headers or {}).items():
            self.send_header(key, str(value))
        if not any(k.lower() == "content-length" for k in (headers or {})):
            self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if body and self.command != "HEAD":
            self.wfile.write(body)

    def _check(self) -> bool:
        auth = self.headers.get("Authorization") or ""
        if not auth.startswith(pm.ALGORITHM + " "):
            self._plain(403, b"<Error><Code>AccessDenied</Code></Error>")
            return False
        try:
            fields = dict(part.strip().split("=", 1)
                          for part in auth[len(pm.ALGORITHM) + 1:].split(","))
            signed = fields["SignedHeaders"].split(";")
            signature = fields["Signature"]
            key_id, date, region, service, _term = fields["Credential"].split("/")
        except (KeyError, ValueError):
            self._plain(403, b"<Error><Code>AuthorizationHeaderMalformed</Code></Error>")
            return False
        if key_id != ACCESS_KEY or region != REGION or service != pm.SERVICE:
            self._plain(403, b"<Error><Code>InvalidAccessKeyId</Code></Error>")
            return False
        headers = {name: self.headers.get(name, "") for name in signed}
        payload_hash = self.headers.get("x-amz-content-sha256", pm.EMPTY_SHA256)
        canonical, _ = pm.canonical_request(
            self.command, urllib.parse.urlsplit(self.path).path,
            dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(self.path).query)),
            headers, payload_hash)
        want, _scope = pm.signature(canonical, SECRET_KEY, date, region,
                                    self.headers.get("x-amz-date", ""))
        if want != signature:
            self._plain(403, b"<Error><Code>SignatureDoesNotMatch</Code></Error>")
            return False
        return True

    def _key(self) -> str:
        path = urllib.parse.unquote(urllib.parse.urlsplit(self.path).path)
        return path[len(f"/{BUCKET}/"):] if path.startswith(f"/{BUCKET}/") else path.lstrip("/")

    def _path(self) -> Path:
        return self.fake.root / self._key()

    def do_HEAD(self):
        if not self._check():
            return
        path = self._path()
        if not path.is_file():
            self._plain(404)
            return
        st = path.stat()
        etag = '"%s"' % hashlib.md5(path.read_bytes()).hexdigest()
        self._plain(200, b"", {"Content-Length": str(st.st_size), "ETag": etag})

    def do_PUT(self):
        if not self._check():
            return
        length = int(self.headers.get("Content-Length") or 0)
        path = self._path()
        path.parent.mkdir(parents=True, exist_ok=True)
        digest = hashlib.md5()
        with open(path, "wb") as f:
            left = length
            while left > 0:
                chunk = self.rfile.read(min(1024 * 1024, left))
                if not chunk:
                    break
                digest.update(chunk)
                f.write(chunk)
                left -= len(chunk)
        self.fake.puts.append(self._key())
        self.fake.meta[self._key()] = {
            "content-type": self.headers.get("Content-Type") or "",
            "cache-control": self.headers.get("Cache-Control") or "",
        }
        self._plain(200, b"", {"ETag": '"%s"' % digest.hexdigest()})


# ---------------------------------------------------------------- 模拟 CDN

class FakeCDN:
    """静态 CDN：按对象键取文件，边缘校验签名，支持 Range/ETag/CORS。"""

    def __init__(self, bucket: Path, secret: bytes, prefix: str = PREFIX,
                 s3: FakeS3 | None = None) -> None:
        self.bucket = Path(bucket)
        self.secret = secret
        self.prefix = prefix.strip("/")
        self.s3 = s3
        self.requests: list[dict] = []
        self.server = None

    def start(self) -> str:
        srv = ThreadingHTTPServer(("127.0.0.1", CDN_PORT), _CDNHandler)
        srv.daemon_threads = True
        srv.cdn = self
        self.server = srv
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        return f"http://127.0.0.1:{CDN_PORT}/" + (self.prefix + "/" if self.prefix else "")

    def stop(self) -> None:
        if self.server is not None:
            self.server.shutdown()
            self.server.server_close()
            self.server = None

    def resolve(self, raw_path: str) -> tuple[str, str]:
        """URL 路径 → (sid, rel)；解码一次，和对象键的构造规则对齐。"""
        path = urllib.parse.unquote(raw_path)
        head = f"/{self.prefix}/media/" if self.prefix else "/media/"
        if not path.startswith(head):
            raise KeyError(path)
        rest = path[len(head):]
        sid, _, rel = rest.partition("/")
        if not sid or not rel:
            raise KeyError(path)
        return sid, rel


class _CDNHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    @property
    def cdn(self) -> FakeCDN:
        return self.server.cdn

    def log_message(self, fmt, *args):
        return

    def _cors(self) -> None:
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Expose-Headers", CORS_EXPOSE)

    def _json(self, status: int, message: str) -> None:
        body = json.dumps({"error": message}, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self._cors()
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def do_OPTIONS(self):
        self.send_response(204)
        self._cors()
        self.send_header("Access-Control-Allow-Methods", "GET, HEAD, OPTIONS")
        self.send_header("Access-Control-Allow-Headers",
                         "Range, If-Range, If-None-Match")
        self.send_header("Access-Control-Max-Age", "600")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_HEAD(self):
        self._serve(head=True)

    def do_GET(self):
        self._serve(head=False)

    def _serve(self, head: bool) -> None:
        parts = urllib.parse.urlsplit(self.path)
        query = dict(urllib.parse.parse_qsl(parts.query))
        try:
            sid, rel = self.cdn.resolve(parts.path)
        except KeyError:
            return self._json(404, "对象不存在")
        self.cdn.requests.append({"path": parts.path, "query": query,
                                  "range": self.headers.get("Range") or ""})
        # 有签名就按 Hub 的规则校验；没有签名的公开对象直接放行
        if query.get("exp") or query.get("sig"):
            reason = access.check_media(self.cdn.secret, sid, rel,
                                        query.get("exp", ""), query.get("sig", ""))
            if reason:
                return self._json(403, reason)
        key = (self.cdn.prefix + "/" if self.cdn.prefix else "") + f"media/{sid}/{rel}"
        path = self.cdn.bucket / key
        if not path.is_file():
            return self._json(404, "对象不存在")

        st = path.stat()
        size = st.st_size
        etag = '"%s"' % hashlib.md5(path.read_bytes()).hexdigest()
        meta = (self.cdn.s3.meta.get(key) if self.cdn.s3 is not None else None) or {}
        ctype = (meta.get("content-type")
                 or mimetypes.guess_type(path.name)[0]
                 or "application/octet-stream")
        cache = meta.get("cache-control") or IMMUTABLE
        if not head and etag_matches(self.headers.get("If-None-Match") or "", etag):
            self.send_response(304)
            self.send_header("ETag", etag)
            self.send_header("Cache-Control", cache)
            self.send_header("Accept-Ranges", "bytes")
            self._cors()
            self.end_headers()
            return

        start, end, limited = 0, size - 1, False
        rng = self.headers.get("Range") or ""
        if rng and if_range_allows(self.headers.get("If-Range") or "", etag,
                                   st.st_mtime):
            try:
                bounds = parse_range(rng, size)
            except ValueError:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.send_header("Content-Length", "0")
                self._cors()
                self.end_headers()
                return
            if bounds is not None:
                limited = True
                start, end = bounds
        length = max(0, end - start + 1)

        self.send_response(206 if limited else 200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(length))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Cache-Control", cache)
        self.send_header("ETag", etag)
        if limited:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self._cors()
        self.end_headers()
        if head or length <= 0:
            return
        with open(path, "rb") as f:
            f.seek(start)
            left = length
            while left > 0:
                chunk = f.read(min(1024 * 1024, left))
                if not chunk:
                    break
                self.wfile.write(chunk)
                left -= len(chunk)


# ---------------------------------------------------------------- 测试课程

def make_media(tmp: Path) -> dict:
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("缺少 ffmpeg（需要在 PATH 中）")
    tmp.mkdir(parents=True, exist_ok=True)
    audio = tmp / "audio.m4a"
    video = tmp / "video.mp4"
    poster = tmp / "poster.jpg"
    cmds = [
        [ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
         "-f", "lavfi", "-i", "sine=frequency=440:duration=8",
         "-c:a", "aac", "-b:a", "64k", "-movflags", "+faststart", str(audio)],
        [ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
         "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=15:duration=8",
         "-f", "lavfi", "-i", "sine=frequency=440:duration=8",
         "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p",
         "-c:a", "aac", "-b:a", "64k", "-shortest", "-movflags", "+faststart",
         str(video)],
        [ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
         "-ss", "1", "-i", str(video), "-frames:v", "1", "-q:v", "4", str(poster)],
    ]
    for cmd in cmds:
        done = subprocess.run(cmd, capture_output=True, text=True)
        if done.returncode != 0 or not Path(cmd[-1]).is_file():
            raise RuntimeError("ffmpeg 生成测试媒体失败：\n" + (done.stderr or "")[-1200:])
    return {"audio": audio, "video": video, "poster": poster}


def seed_course(data_dir: Path, media: dict) -> dict:
    cfg = Config(data=data_dir, legacy_roots=[], host="127.0.0.1", port=0)
    series = store.create_series(cfg, "CDN Smoke")
    sid = series["id"]
    sd = store.series_dir(cfg, sid)
    (sd / "media").mkdir(parents=True, exist_ok=True)
    (sd / "subtitles").mkdir(parents=True, exist_ok=True)

    audio_name = "课 01.601a83b9.exact.m4a"          # 中文 + 空格，验证转义
    video_name = "t-video.9a8b7c6d.mp4"
    poster_name = "t-video.9a8b7c6d.poster.jpg"
    lrc_name = "课 01.main.v1.12345678.lrc"
    shutil.copy2(media["audio"], sd / "media" / audio_name)
    shutil.copy2(media["video"], sd / "media" / video_name)
    shutil.copy2(media["poster"], sd / "media" / poster_name)
    (sd / "media" / "legacy.11111111.mp3").write_bytes(b"SHOULD-NOT-BE-PUBLISHED")
    (sd / "subtitles" / lrc_name).write_text(
        "[00:00.20]This is the first line.\n"
        "[00:02.00]Listen to the second line.\n"
        "[00:04.00]The third line is the seek target.\n"
        "[00:06.00]And this is the final line.\n", encoding="utf-8")

    store.save_unit(cfg, sid, "u001", {
        "id": "u001", "index": 1, "title": "音频课", "mediaKind": "audio",
        "duration": 8.0, "poster": "", "contentRef": "", "sentenceCount": 4,
        "audio": [{
            "id": "t-audio", "variant": "main", "label": "原声", "kind": "audio",
            "url": f"media/{audio_name}",
            "size": (sd / "media" / audio_name).stat().st_size, "duration": 8.0,
            "lrc": f"subtitles/{lrc_name}",
            "subtitles": [{"id": "main", "label": "原文",
                           "file": f"subtitles/{lrc_name}"}],
        }],
        "subtitles": [],
    })
    store.save_unit(cfg, sid, "u002", {
        "id": "u002", "index": 2, "title": "视频课", "mediaKind": "video",
        "duration": 8.0, "poster": f"media/{poster_name}", "contentRef": "",
        "audio": [{
            "id": "t-video", "variant": "video", "label": "讲解视频", "kind": "video",
            "url": f"media/{video_name}",
            "size": (sd / "media" / video_name).stat().st_size, "duration": 8.0,
            "poster": f"media/{poster_name}", "subtitles": [],
        }],
        "subtitles": [],
    })
    store.invalidate()
    return {"sid": sid, "audio_rel": f"media/{audio_name}", "video_rel": f"media/{video_name}",
            "lrc_rel": f"subtitles/{lrc_name}", "poster_rel": f"media/{poster_name}"}


# ---------------------------------------------------------------- Hub

_NO_REDIRECT = urllib.request.build_opener(
    type("_NR", (urllib.request.HTTPRedirectHandler,),
         {"redirect_request": lambda *a, **k: None}))


def call(url: str, *, headers: dict | None = None, method: str = "GET",
         timeout: float = 30.0):
    req = urllib.request.Request(url, headers=headers or {}, method=method)
    try:
        with _NO_REDIRECT.open(req, timeout=timeout) as resp:
            return resp.status, {k: v for k, v in resp.headers.items()}, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, {k: v for k, v in exc.headers.items()}, exc.read()


def wait_health(port: int, timeout: float = 25.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            code, _, _ = call(f"http://127.0.0.1:{port}/api/v1/health", timeout=3)
            if code == 200:
                return True
        except OSError:
            pass
        time.sleep(0.25)
    return False


PLAYER_HTML = """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<title>媒体 CDN 播放探针</title>
<style>body{font:14px system-ui;background:#111;color:#eee;margin:16px}
video{width:320px;height:180px;background:#000;display:block;margin-bottom:8px}</style>
</head><body>
<video id="v" preload="auto" playsinline muted></video>
<audio id="a" preload="auto"></audio>
<pre id="log">probe</pre>
<script>
const qs = new URLSearchParams(location.search);
const V = qs.get('v'), A = qs.get('a');
const log = (m) => { document.getElementById('log').textContent += '\\n' + m; };
function once(el, ev, ms) {
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => reject(new Error('等待 ' + ev + ' 超时')), ms || 10000);
    el.addEventListener(ev, () => { clearTimeout(timer); resolve(); }, {once: true});
  });
}
async function seekTo(el, target) {
  el.currentTime = target;
  await once(el, 'seeked', 8000);
  return el.currentTime;
}
window.probe = async () => {
  const out = {urls: {video: V, audio: A}};
  const v = document.getElementById('v');
  const a = document.getElementById('a');
  try {
    v.src = V; a.src = A;
    await Promise.all([once(v, 'canplay', 15000), once(a, 'canplay', 15000)]);
    out.video = {duration: v.duration, width: v.videoWidth, height: v.videoHeight,
                 readyState: v.readyState};
    out.audio = {duration: a.duration, readyState: a.readyState};
    await a.play();
    await new Promise(r => setTimeout(r, 700));
    out.audio.played = a.currentTime;
    out.audio.seek = await seekTo(a, 5.0);
    await v.play();
    await new Promise(r => setTimeout(r, 700));
    out.video.played = v.currentTime;
    out.video.seek = await seekTo(v, 4.0);
    out.video.afterSeek = v.currentTime;
    out.video.error = v.error ? v.error.code : null;
    out.audio.error = a.error ? a.error.code : null;
    out.video.paused = v.paused;
  } catch (e) {
    out.error = String(e);
  }
  try {
    const r = await fetch(V, {headers: {Range: 'bytes=0-99'}});
    const buf = await r.arrayBuffer();
    out.range = {status: r.status, bytes: buf.byteLength,
                 contentRange: r.headers.get('content-range'),
                 etag: r.headers.get('etag')};
  } catch (e) {
    out.range = {error: String(e)};
  }
  log(JSON.stringify(out));
  return out;
};
</script></body></html>
"""


def start_app(app_dir: Path) -> ThreadingHTTPServer:
    app_dir.mkdir(parents=True, exist_ok=True)
    (app_dir / "player.html").write_text(PLAYER_HTML, encoding="utf-8")

    class Handler(SimpleHTTPRequestHandler):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, directory=str(app_dir), **kwargs)

        def log_message(self, fmt, *args):
            return

    srv = ThreadingHTTPServer(("127.0.0.1", APP_PORT), Handler)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


# ---------------------------------------------------------------- 检查

def run_checks(ev: Evidence, sid: str, cdn_base: str, bucket: Path,
               signed: dict) -> None:
    """HTTP 层：URL/键一致、CDN 可取、Range/ETag/CORS、签名拒绝。"""
    hub = f"http://127.0.0.1:{HUB_PORT}"
    code, _h, body = call(hub + "/api/v1/health")
    health = json.loads(body) if code == 200 else {}
    ev.add("Hub 以公网模式启动", code == 200
           and (health.get("access") or {}).get("mode") == "public",
           "200 + mode=public", f"{code} + {(health.get('access') or {}).get('mode', '-')}")

    # 登录拿 Cookie
    code, heads, _ = call(hub + "/auth?token=" + TOKEN)
    cookie = (heads.get("Set-Cookie") or "").split(";", 1)[0]
    ev.add("令牌换签名 Cookie", code == 302 and cookie.startswith(access.SESSION_COOKIE),
           "302 + lingua_session", f"{code} + {cookie.split('=')[0] or '-'}")
    auth = {"Cookie": cookie}

    code, _h, body = call(f"{hub}/api/v1/course/{sid}.json", headers=auth)
    course = json.loads(body) if code == 200 else {}
    ev.add("读取课程包", code == 200 and bool(course.get("units")),
           "200 + units", f"{code} + {len(course.get('units') or [])} 期")

    urls: dict[str, str] = {}
    for unit in course.get("units") or []:
        for track in unit.get("audio") or []:
            if track.get("url"):
                urls[f"{unit['id']}:{track.get('kind')}"] = track["url"]
            if track.get("poster"):
                urls[f"{unit['id']}:poster"] = track["poster"]
            if track.get("lrc"):
                urls[f"{unit['id']}:lrc"] = track["lrc"]
            for pack in track.get("subtitles") or []:
                if pack.get("file"):
                    urls[f"{unit['id']}:subtitle"] = pack["file"]
    ev.add("课程包媒体地址指向 CDN", bool(urls) and all(
        u.startswith(cdn_base) for u in urls.values()),
        f"全部以 {cdn_base} 开头",
        f"{sum(1 for u in urls.values() if u.startswith(cdn_base))}/{len(urls)}")

    # 签名 URL 路径 == 对象键
    target = pm.Target(pm.Endpoint.parse(f"http://127.0.0.1:{S3_PORT}"), BUCKET,
                       REGION, PREFIX, pm.Credentials(ACCESS_KEY, SECRET_KEY))
    mismatched = []
    missing = []
    for label, url in urls.items():
        parts = urllib.parse.urlsplit(url)
        key = pm.key_for_url(url)
        if not parts.path.startswith(f"/{PREFIX}/media/{sid}/"):
            mismatched.append(f"{label}: {parts.path}")
        if not key.startswith(f"{PREFIX}/media/{sid}/"):
            mismatched.append(label)
        if not (bucket / key).is_file():
            missing.append(key)
    ev.add("签名 URL 路径与对象键一一对应",
           not mismatched and not missing,
           "路径去掉 / 即对象键，且文件已在桶里",
           f"错位 {len(mismatched)} · 缺失 {len(missing)}",
           "; ".join((mismatched + missing)[:3]))

    # 逐个 CDN 取
    for label, url in sorted(urls.items()):
        code, heads, body = call(url)
        ctype = heads.get("Content-Type") or "-"
        ok = code == 200 and "immutable" in (heads.get("Cache-Control") or "") and bool(
            heads.get("ETag")) and heads.get("Access-Control-Allow-Origin") == "*"
        if label.endswith(":lrc") or label.endswith(":subtitle"):
            ok = ok and "text/plain" in ctype
        elif label.endswith(":audio"):
            ok = ok and "audio/mp4" in ctype
        elif label.endswith(":video"):
            ok = ok and "video/mp4" in ctype
        elif label.endswith(":poster"):
            ok = ok and ctype.startswith("image/")
        ev.add(f"CDN 直接取 {label}", ok, "200 + 正确类型 + 长缓存 + CORS + ETag",
               f"{code} · {ctype} · {len(body)} B")

    audio_url = next(u for k, u in urls.items() if k.endswith(":audio"))
    video_url = next(u for k, u in urls.items() if k.endswith(":video"))
    for label, url in (("音频", audio_url), ("视频", video_url)):
        code, heads, body = call(url, headers={"Range": "bytes=0-99"})
        ev.add(f"{label} Range 206", code == 206 and len(body) == 100
               and heads.get("Content-Range", "").startswith("bytes 0-99/"),
               "206 + 100B + Content-Range", f"{code} + {len(body)}B + "
               f"{heads.get('Content-Range') or '-'}")
        code, heads, body = call(url, method="HEAD")
        total = (bucket / pm.key_for_url(url)).stat().st_size
        ev.add(f"{label} HEAD 元信息", code == 200
               and heads.get("Accept-Ranges") == "bytes"
               and int(heads.get("Content-Length") or 0) == total,
               f"200 + Content-Length={total} + Accept-Ranges",
               f"{code} + {heads.get('Content-Length') or '-'}")
        etag = heads.get("ETag") or ""
        code, _h, _b = call(url, headers={"If-None-Match": etag})
        ev.add(f"{label} If-None-Match 304", code == 304 and bool(etag),
               "304", f"{code} · ETag={etag or '-'}")

    code, heads, _ = call(audio_url, method="OPTIONS",
                          headers={"Origin": f"http://127.0.0.1:{APP_PORT}",
                                   "Access-Control-Request-Method": "GET",
                                   "Access-Control-Request-Headers": "range"})
    ev.add("CORS 预检 204", code == 204 and "Range"
           in (heads.get("Access-Control-Allow-Headers") or ""),
           "204 + Allow-Headers 含 Range",
           f"{code} + {heads.get('Access-Control-Allow-Headers') or '-'}")

    # 签名篡改/过期
    parts = urllib.parse.urlsplit(audio_url)
    query = dict(urllib.parse.parse_qsl(parts.query))
    tampered = parts.path + "?" + urllib.parse.urlencode(
        {"exp": query.get("exp", ""), "sig": (query.get("sig", "")[:-3] + "xxx")})
    code, _, _ = call(f"http://127.0.0.1:{CDN_PORT}" + tampered)
    ev.add("篡改签名被拒", code == 403, "403", str(code))
    expired = int(time.time()) - 120
    sid_dec, rel_dec = urllib.parse.unquote(parts.path).split(f"/{PREFIX}/media/", 1)[1].split("/", 1)
    old_sig = access.sign_media(access.derive(TOKEN, access.MEDIA_LABEL),
                                sid_dec, rel_dec, expired)
    code, _, _ = call(f"{cdn_base.rstrip('/')}/media/{urllib.parse.quote(sid_dec)}/"
                      f"{urllib.parse.quote(rel_dec, safe='/')}?exp={expired}&sig={old_sig}")
    ev.add("过期签名被拒", code == 403, "403", str(code))

    # /index.json 与 /api/v1/library
    code, _h, body = call(hub + "/index.json", headers=auth)
    index = json.loads(body) if code == 200 else {}
    ids = [c.get("id") for c in index.get("courses") or []]
    path_ok = False
    if sid in ids:
        entry = next(c for c in index["courses"] if c.get("id") == sid)
        pcode, _ph, _pb = call(f"{hub}/{entry.get('path', '')}", headers=auth)
        path_ok = pcode == 200
    ev.add("/index.json 收录课程且 course 路径可达",
           code == 200 and sid in ids and path_ok,
           "200 + 含课程 + course.json 200",
           f"{code} + {'含' if sid in ids else '缺'} + {'可达' if path_ok else '不可达'}")

    code, _h, body = call(hub + "/api/v1/library", headers=auth)
    library = json.loads(body) if code == 200 else {}
    series = [s.get("id") for s in library.get("series") or []]
    ev.add("/api/v1/library 返回课程", code == 200 and sid in series,
           "200 + 含课程", f"{code} + {'含' if sid in series else '缺'}")
    signed.update({"audio": audio_url, "video": video_url})


def browser_checks(ev: Evidence, urls: dict) -> str:
    """用真 Chrome 播放 + 拖动进度条，顺带验证跨域 Range 读取。"""
    try:
        ux = load_script("ux-smoke")
    except Exception as exc:  # noqa: BLE001
        ev.add("加载浏览器驱动", False, "可用的 Chrome CDP 封装", f"失败：{exc}")
        return ""
    browser = ux.Browser(Path(tempfile.mkdtemp(prefix="cdn-chrome-")) / "profile")
    query = urllib.parse.urlencode({"v": urls["video"], "a": urls["audio"]})
    page = f"http://127.0.0.1:{APP_PORT}/player.html?{query}"
    try:
        browser.start(page, timeout=40)
    except Exception as exc:  # noqa: BLE001
        ev.add("启动 Chrome", False, "headless Chrome 就绪", f"失败：{exc}")
        browser.stop()
        return ""
    binary = browser.binary
    try:
        probe = browser.eval("window.probe()", await_promise=True)
        ev.add("页面加载测试页", isinstance(probe, dict) and "urls" in probe,
               "probe 返回结果", "ok" if isinstance(probe, dict) else str(probe))
        if not isinstance(probe, dict):
            return binary
        ev.add("视频可解码", (probe.get("video") or {}).get("readyState", 0) >= 2
               and (probe.get("video") or {}).get("width", 0) > 0,
               "readyState≥2 + 有画面尺寸",
               f"readyState={(probe.get('video') or {}).get('readyState')} · "
               f"{((probe.get('video') or {}).get('width'))}x"
               f"{(probe.get('video') or {}).get('height')}")
        ev.add("视频播放推进", float((probe.get("video") or {}).get("played") or 0) > 0.3,
               "> 0.3s", f"{(probe.get('video') or {}).get('played')}s")
        ev.add("视频拖动到 4s", abs(float((probe.get("video") or {}).get("afterSeek") or 0)
                                   - 4.0) < 0.6,
               "≈ 4.0s", f"{(probe.get('video') or {}).get('afterSeek')}s")
        ev.add("音频可解码", float((probe.get("audio") or {}).get("duration") or 0) > 7,
               "时长 ≈ 8s", f"{((probe.get('audio') or {}).get('duration'))}s")
        ev.add("音频播放推进", float((probe.get("audio") or {}).get("played") or 0) > 0.3,
               "> 0.3s", f"{(probe.get('audio') or {}).get('played')}s")
        ev.add("音频拖动到 5s", abs(float((probe.get("audio") or {}).get("seek") or 0)
                                   - 5.0) < 0.6,
               "≈ 5.0s", f"{(probe.get('audio') or {}).get('seek')}s")
        range_info = probe.get("range") or {}
        ev.add("跨域 Range fetch 可读", range_info.get("status") == 206
               and range_info.get("bytes") == 100
               and str(range_info.get("contentRange") or "").startswith("bytes 0-99/"),
               "206 + 100B + Content-Range（CORS 暴露）",
               f"{range_info.get('status')} + {range_info.get('bytes')}B + "
               f"{range_info.get('contentRange') or range_info.get('error') or '-'}")
        ev.add("播放无媒体错误", not probe.get("error")
               and (probe.get("video") or {}).get("error") in (None, 0)
               and (probe.get("audio") or {}).get("error") in (None, 0),
               "无 error", str(probe.get("error") or "无"))
    finally:
        browser.stop()
    return binary


# ---------------------------------------------------------------- 主流程

def run(args) -> int:
    if any(p == 8080 for p in (args.port, args.s3_port, args.cdn_port, args.app_port)):
        print("端口不能用 8080：项目约定 Hub 31366 / Studio 8790")
        return 2
    global HUB_PORT, S3_PORT, CDN_PORT, APP_PORT
    HUB_PORT, S3_PORT = args.port, args.s3_port
    CDN_PORT, APP_PORT = args.cdn_port, args.app_port

    tmp = Path(tempfile.mkdtemp(prefix="earloop-cdn-"))
    data_dir = tmp / "data"
    bucket = tmp / "bucket"
    app_dir = tmp / "app"
    s3 = FakeS3(bucket)
    cdn = None
    app_srv = None
    hub = None
    ev = Evidence()
    browser_name = ""
    hub_cmd: list[str] = []
    publish_cmd: list[str] = []
    try:
        media = make_media(tmp / "src")
        seeded = seed_course(data_dir, media)
        sid = seeded["sid"]

        s3.start()
        cdn = FakeCDN(bucket, access.derive(TOKEN, access.MEDIA_LABEL), PREFIX, s3)
        cdn_base = cdn.start()
        app_srv = start_app(app_dir)

        hub_cmd = [
            sys.executable, "backend/run.py", "--data", str(data_dir),
            "--bind", "127.0.0.1", "--port", str(HUB_PORT), "--public",
            "--public-base-url", f"http://127.0.0.1:{HUB_PORT}",
            "--media-public-base-url", cdn_base,
            "--token", TOKEN, "--no-mdns", "--media-ttl", "3600",
            "--rate-limit", "0",
        ]
        hub = subprocess.Popen(hub_cmd, cwd=str(ROOT), stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT, text=True)
        if not wait_health(HUB_PORT):
            hub.terminate()
            out = hub.stdout.read() if hub.stdout else ""
            print("Hub 未能在 25s 内就绪：\n" + out[-3000:])
            return 2

        publish_cmd = [
            sys.executable, "scripts/publish-media.py", "--data", str(data_dir),
            "--course", sid, "--media-public-base-url", cdn_base,
            "--endpoint", f"http://127.0.0.1:{S3_PORT}", "--bucket", BUCKET,
            "--region", REGION, "--jobs", "4", "--retries", "3",
        ]
        env = dict(os.environ, S3_ACCESS_KEY_ID=ACCESS_KEY,
                   S3_SECRET_ACCESS_KEY=SECRET_KEY, S3_SESSION_TOKEN="")
        done = subprocess.run(publish_cmd, cwd=str(ROOT), env=env,
                              capture_output=True, text=True)
        print(done.stdout.strip())
        if done.returncode != 0:
            print(done.stderr.strip())
        ev.add("发布脚本上传成功", done.returncode == 0 and len(s3.puts) >= 4,
               "退出码 0 + 至少 4 个对象", f"退出码 {done.returncode} + {len(s3.puts)} 个对象")
        ev.add("裸 mp3 不外发", "check_audio.py" in done.stdout
               and not any(k.endswith(".mp3") for k in s3.puts),
               "跳过并在输出里提示 check_audio.py",
               "已提示" if "check_audio.py" in done.stdout else "未提示")

        again = subprocess.run(publish_cmd, cwd=str(ROOT), env=env,
                               capture_output=True, text=True)
        result_line = next((line for line in again.stdout.splitlines()
                            if line.startswith("结果")), "-")
        ev.add("重复发布会跳过（ETag 幂等）", again.returncode == 0
               and "上传 0" in again.stdout and "跳过" in again.stdout,
               "上传 0 + 跳过 N", result_line)

        signed: dict = {}
        run_checks(ev, sid, cdn_base, bucket, signed)
        if args.no_browser:
            browser_name = ""
        else:
            browser_name = browser_checks(ev, signed)

        report = ev.report(sid, hub_cmd, publish_cmd, browser_name)
        out = Path(args.report)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(report, encoding="utf-8")
        print("=" * 68)
        print(f"证据已写入：{out}")
        print(f"通过 {len(ev.rows) - len(ev.failed)}/{len(ev.rows)}")
        return 0 if not ev.failed else 1
    finally:
        if app_srv is not None:
            app_srv.shutdown()
            app_srv.server_close()
        if cdn is not None:
            cdn.stop()
        s3.stop()
        if hub is not None and hub.poll() is None:
            hub.terminate()
            try:
                hub.wait(timeout=10)
            except subprocess.TimeoutExpired:
                hub.kill()
        if args.keep:
            print(f"[保留] 临时目录：{tmp}")
        else:
            shutil.rmtree(tmp, ignore_errors=True)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="媒体经对象存储 + CDN 公网播放的本地端到端验收")
    parser.add_argument("--port", type=int, default=HUB_PORT)
    parser.add_argument("--s3-port", type=int, default=S3_PORT)
    parser.add_argument("--cdn-port", type=int, default=CDN_PORT)
    parser.add_argument("--app-port", type=int, default=APP_PORT)
    parser.add_argument("--report", default=str(ROOT / "docs" / "deployment"
                                               / "media-cdn-smoke.md"))
    parser.add_argument("--no-browser", action="store_true", help="跳过 Chrome 播放测试")
    parser.add_argument("--keep", action="store_true", help="保留临时目录")
    args = parser.parse_args(argv)
    try:
        return run(args)
    except KeyboardInterrupt:
        print("\n已中断")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
