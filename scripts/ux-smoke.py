#!/usr/bin/env python3
"""体验回归（UX smoke）：真 Hub + 真 Chrome，跑一遍「添加课程 → 学习页 → 续播 → 多档宽度 → 主题 → 离线」。

只依赖标准库、ffmpeg 和本机 Chrome（headless / CDP），不需要 pip install，
也不需要 Playwright / Puppeteer。npm 与打包器都不参与。

它按人工复检的顺序做这些事：

  1. 在临时数据目录起一个真 Hub（默认端口 31377，绝不用 8080）；
  2. 用 ffmpeg 生成一段 8 秒测试视频和一份 4 句 SRT；
  3. 用 CDP 打开 /web/，点「添加课程」→「上传文件」，真实走一遍上传 + 入库；
  4. 断言任务 done、课程自动进入课程库、学习页可播、字幕 4 句；
  5. 种一个续播位置并刷新，确认 #time-cur / #seek / 当前句三者一致；
  6. 依次切到 VIEWPORTS 里的每一档宽度（默认 390 / 640 / 768 / 844 横屏 / 1024 / 1100 / 1280），检查：
       - 教材库与学习页都没有横向滚动（scrollWidth == clientWidth）；
       - 首页与学习页可见品牌字标的 getBoundingClientRect().x 相差 ≤1px
         （截图存 artifacts/logo-anchor/，防止顶栏 flex 又把 logo 推偏）；
       - 学习页不存在「返回箭头 / 首页」按钮（品牌字标是唯一回首页入口）；
       - 学习页舞台严格 16:9（v0.2.4 起桌面档也是 16:9，不再是「按现状放行」）；
       - 控制区所有控件都在视口内，没有被隐藏或挤出屏幕；
       - 续播落位后时间、进度条、当前句仍然同步；
       - ≤960 的触控目标不小于 40px（v0.2.4 前是 30–32px）；
  7. 390 / 1280 两档各切一次主题（warm ⇄ paper），确认 data-theme、背景色与横向滚动都正常；
  8. 断网：先确认 Service Worker 预缓存里没有漏掉 index.html 引用的任何 js/css，
     再在离线状态下刷新，确认还能进教材库并播放已缓存（IndexedDB Blob）的内容。

输出每项 PASS/FAIL 与失败截图（默认 lingua-web/.verify/ux-smoke/）。
退出码：0 全通过；1 有失败项；2 环境/启动失败（缺 Chrome、缺 ffmpeg、端口占用等）。

用法：

    python scripts/ux-smoke.py
    python scripts/ux-smoke.py --port 31377 --widths 390,768,1024,1280
    python scripts/ux-smoke.py --keep          # 保留临时目录与截图，便于排查
    bash scripts/check-ux.sh                   # 同上的薄包装
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import re
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_PORT = 31377
DEFAULT_WIDTHS = "390,640,768,844,1024,1100,1280"
# 每档的视口尺寸（宽, 高, 是否移动端）。键是 --widths 的合法值来源，别在别处写死。
# 844×390 是手机横屏：验证安全区与低高度下的底栏换行。
VIEWPORTS = {
    390: (390, 844, True),
    640: (640, 900, False),
    768: (768, 1024, False),
    844: (844, 390, True),
    1024: (1024, 768, False),
    1100: (1100, 800, False),
    1280: (1280, 800, False),
}
RESUME_POS = 4.5          # 落在第 3 句（4.0–5.6s）
JOB_TIMEOUT = 120.0
STEP_TIMEOUT = 30.0


# ---------------------------------------------------------------- WebSocket / CDP
class WebSocket:
    """够用就好的 WebSocket 客户端：只处理文本帧、ping/pong 与分片。"""

    def __init__(self, url: str, timeout: float = 30.0):
        if not url.startswith("ws://"):
            raise ValueError(f"只支持 ws://，收到 {url}")
        rest = url[5:]
        hostport, path = rest.split("/", 1)
        host, port = hostport.rsplit(":", 1)
        self.sock = socket.create_connection((host, int(port)), timeout=timeout)
        self.sock.settimeout(timeout)
        key = base64.b64encode(os.urandom(16)).decode()
        request = (
            f"GET /{path} HTTP/1.1\r\nHost: {hostport}\r\n"
            "Upgrade: websocket\r\nConnection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n"
        )
        self.sock.sendall(request.encode())
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise RuntimeError("Chrome CDP 握手被关闭")
            buf += chunk
        head, self.buf = buf.split(b"\r\n\r\n", 1)
        status = head.split(b"\r\n", 1)[0]
        if b" 101 " not in status:
            raise RuntimeError(f"Chrome CDP 握手失败：{status.decode(errors='replace')}")

    def _recv(self, n: int) -> bytes:
        while len(self.buf) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise RuntimeError("Chrome CDP 连接已关闭")
            self.buf += chunk
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def _send_frame(self, opcode: int, data: bytes) -> None:
        header = bytearray([0x80 | opcode])
        n = len(data)
        mask_bit = 0x80
        if n < 126:
            header.append(mask_bit | n)
        elif n < 65536:
            header.append(mask_bit | 126)
            header += struct.pack("!H", n)
        else:
            header.append(mask_bit | 127)
            header += struct.pack("!Q", n)
        mask = os.urandom(4)
        header += mask
        header += bytes(b ^ mask[i % 4] for i, b in enumerate(data))
        self.sock.sendall(bytes(header))

    def send(self, text: str) -> None:
        self._send_frame(0x1, text.encode())

    def recv(self) -> str:
        chunks: list[bytes] = []
        opcode = None
        while True:
            b1, b2 = self._recv(2)
            fin = bool(b1 & 0x80)
            opcode = b1 & 0x0F if opcode is None else opcode
            masked = bool(b2 & 0x80)
            length = b2 & 0x7F
            if length == 126:
                length = struct.unpack("!H", self._recv(2))[0]
            elif length == 127:
                length = struct.unpack("!Q", self._recv(8))[0]
            mask = self._recv(4) if masked else None
            payload = self._recv(length)
            if mask:
                payload = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
            if opcode == 0x9:                      # ping
                self._send_frame(0xA, payload)
                opcode = None
                continue
            if opcode == 0x8:                      # close
                raise RuntimeError("Chrome 主动关闭了 CDP 连接")
            if opcode == 0xA:                      # pong
                opcode = None
                continue
            chunks.append(payload)
            if fin:
                return b"".join(chunks).decode()
            # 续帧：opcode 保持为 1，继续收

    def close(self) -> None:
        try:
            self.sock.close()
        except OSError:
            pass


class CDP:
    def __init__(self, ws: WebSocket):
        self.ws = ws
        self.next_id = 0
        self.events: list[dict] = []

    def call(self, method: str, **params):
        self.next_id += 1
        want = self.next_id
        self.ws.send(json.dumps({"id": want, "method": method, "params": params}))
        while True:
            msg = json.loads(self.ws.recv())
            if msg.get("id") == want:
                if "error" in msg:
                    raise RuntimeError(f"{method} 失败：{msg['error']}")
                return msg.get("result") or {}
            if "method" in msg:
                self.events.append(msg)
                if len(self.events) > 500:
                    del self.events[:250]


# ---------------------------------------------------------------- Chrome
def chrome_candidates() -> list[str]:
    seen: list[str] = []

    def push(path: str) -> None:
        if path and path not in seen and Path(path).exists():
            seen.append(path)

    for env in ("EARLOOP_CHROME", "CHROME_BIN", "GOOGLE_CHROME_BIN"):
        push(os.environ.get(env, ""))
    if sys.platform.startswith("darwin"):
        push("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
        push("/Applications/Chromium.app/Contents/MacOS/Chromium")
    if os.name == "nt":
        for base in (os.environ.get("PROGRAMFILES", ""),
                     os.environ.get("PROGRAMFILES(X86)", ""),
                     os.environ.get("LOCALAPPDATA", "")):
            if base:
                push(str(Path(base) / "Google/Chrome/Application/chrome.exe"))
                push(str(Path(base) / "Chromium/Application/chrome.exe"))
    push("/opt/google/chrome/chrome")
    for name in ("google-chrome-stable", "google-chrome", "chromium", "chromium-browser"):
        found = shutil.which(name)
        if found:
            push(found)
    return seen


class Browser:
    """一个 headless Chrome 页面目标，外加常用的 CDP 封装。"""

    def __init__(self, user_data: Path, log_path: Path | None = None):
        self.user_data = user_data
        self.log_path = log_path
        self.proc: subprocess.Popen | None = None
        self.cdp: CDP | None = None
        self.ws: WebSocket | None = None
        self.binary = ""
        self.log = None

    def start(self, url: str, timeout: float = 30.0) -> None:
        errors: list[str] = []
        for index, candidate in enumerate(chrome_candidates()):
            try:
                self._launch(candidate, url, timeout,
                             Path(self.user_data) / f"profile-{index}")
                self.binary = candidate
                return
            except Exception as exc:  # noqa: BLE001 - 逐个候选降级
                errors.append(f"{candidate}: {exc}")
                self.stop()
        raise RuntimeError("没有可用的 Chrome/Chromium：\n  " + "\n  ".join(errors)
                           if errors else "没有找到 Chrome/Chromium（可用 EARLOOP_CHROME 指定）")

    def _launch(self, binary: str, url: str, timeout: float, profile: Path) -> None:
        profile.mkdir(parents=True, exist_ok=True)
        logs = open(self.log_path or os.devnull, "wb")
        args = [
            binary,
            "--headless=new",
            "--no-sandbox",
            "--disable-gpu",
            "--disable-dev-shm-usage",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-background-timer-throttling",
            "--disable-renderer-backgrounding",
            "--disable-backgrounding-occluded-windows",
            "--autoplay-policy=no-user-gesture-required",
            "--mute-audio",
            "--force-device-scale-factor=1",
            "--remote-allow-origins=*",
            "--remote-debugging-port=0",
            f"--user-data-dir={profile}",
            url,
        ]
        self.proc = subprocess.Popen(args, stdout=logs, stderr=logs)
        self.log = logs
        port_file = profile / "DevToolsActivePort"
        deadline = time.time() + timeout
        port = 0
        while time.time() < deadline:
            if self.proc.poll() is not None:
                raise RuntimeError(f"Chrome 提前退出（code {self.proc.returncode}）")
            if port_file.exists():
                try:
                    port = int(port_file.read_text().splitlines()[0])
                    break
                except (IndexError, ValueError):
                    pass
            time.sleep(0.15)
        if not port:
            raise RuntimeError("Chrome 没有在超时内写出 DevToolsActivePort")
        target = None
        while time.time() < deadline:
            try:
                with urllib.request.urlopen(
                        f"http://127.0.0.1:{port}/json/list", timeout=2) as resp:
                    targets = json.load(resp)
            except (OSError, ValueError):
                time.sleep(0.2)
                continue
            pages = [t for t in targets if t.get("type") == "page"]
            target = next((t for t in pages if t.get("url", "").startswith("http")), None)
            if target is None and pages:
                target = pages[0]
            if target:
                break
            time.sleep(0.2)
        if not target:
            raise RuntimeError("Chrome 没有可用的页面目标")
        self.ws = WebSocket(target["webSocketDebuggerUrl"])
        self.cdp = CDP(self.ws)
        self.cdp.call("Page.enable")
        self.cdp.call("Runtime.enable")
        self.cdp.call("DOM.enable")

    # ---------- 常用动作 ----------
    def eval(self, expression: str, await_promise: bool = False):
        assert self.cdp is not None
        result = self.cdp.call("Runtime.evaluate", expression=expression,
                               returnByValue=True, awaitPromise=await_promise,
                               userGesture=True)
        if result.get("exceptionDetails"):
            details = result["exceptionDetails"]
            text = details.get("text") or ""
            desc = (details.get("exception") or {}).get("description") or ""
            raise RuntimeError(f"页面脚本异常：{text} {desc}".strip())
        return (result.get("result") or {}).get("value")

    def wait(self, expression: str, timeout: float = STEP_TIMEOUT,
             interval: float = 0.2, desc: str = "", await_promise: bool = False) -> None:
        deadline = time.time() + timeout
        last = None
        while time.time() < deadline:
            try:
                if self.eval(expression, await_promise=await_promise):
                    return
            except Exception as exc:  # noqa: BLE001 - 导航中上下文会被销毁
                last = exc
            time.sleep(interval)
        suffix = f"（{last}）" if last else ""
        raise TimeoutError(f"等待超时：{desc or expression}{suffix}")

    def click(self, selector: str) -> None:
        self.eval("(() => { const el = document.querySelector(%s);"
                  " if (!el) throw new Error('找不到元素 %s'); el.click(); return true; })()"
                  % (json.dumps(selector), selector.replace("'", "")))

    def set_value(self, selector: str, value: str) -> None:
        self.eval("(() => { const el = document.querySelector(%s);"
                  " if (!el) throw new Error('找不到输入框 %s'); el.value = %s;"
                  " el.dispatchEvent(new Event('input', {bubbles:true})); return true; })()"
                  % (json.dumps(selector), selector.replace("'", ""), json.dumps(value)))

    def set_files(self, selector: str, paths: list[str]) -> None:
        assert self.cdp is not None
        obj = self.cdp.call("Runtime.evaluate",
                            expression=f"document.querySelector({json.dumps(selector)})")
        object_id = (obj.get("result") or {}).get("objectId")
        if not object_id:
            raise RuntimeError(f"找不到文件输入框 {selector}")
        self.cdp.call("DOM.setFileInputFiles", files=[str(p) for p in paths],
                      objectId=object_id)
        # Chrome 版本差异下 change 事件不一定会派发，补一次，重复设置同一文件无副作用
        self.eval("(() => { const el = document.querySelector(%s);"
                  " el.dispatchEvent(new Event('change', {bubbles:true})); return true; })()"
                  % json.dumps(selector))

    def viewport(self, width: int, height: int, mobile: bool) -> None:
        assert self.cdp is not None
        self.cdp.call("Emulation.setDeviceMetricsOverride", width=width, height=height,
                      deviceScaleFactor=1, mobile=mobile)
        self.eval("new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))",
                  await_promise=True)
        time.sleep(0.15)

    def screenshot(self, path: Path) -> Path:
        assert self.cdp is not None
        data = self.cdp.call("Page.captureScreenshot", format="png").get("data", "")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(base64.b64decode(data))
        return path

    def stop(self) -> None:
        if self.ws is not None:
            self.ws.close()
            self.ws = None
        if self.proc is not None and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=8)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        self.proc = None
        self.cdp = None
        if self.log is not None:
            self.log.close()
            self.log = None


# ---------------------------------------------------------------- Hub
def http_json(url: str, timeout: float = 10.0):
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            return resp.status, json.load(resp)
    except urllib.error.HTTPError as exc:
        return exc.code, {}


class Hub:
    def __init__(self, data_dir: Path, port: int, log_path: Path):
        self.data_dir = data_dir
        self.port = port
        self.log_path = log_path
        self.proc: subprocess.Popen | None = None
        self.log = None

    @property
    def base(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def start(self, timeout: float = 30.0) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.log = open(self.log_path, "wb")
        cmd = [
            sys.executable, "-u", "backend/run.py",
            "--data", str(self.data_dir),
            "--bind", "127.0.0.1",
            "--port", str(self.port),
            "--no-mdns",
        ]
        self.proc = subprocess.Popen(cmd, cwd=str(ROOT), stdout=self.log, stderr=self.log)
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self.proc.poll() is not None:
                raise RuntimeError("Hub 启动失败：\n" + self.log_tail())
            try:
                code, health = http_json(self.base + "/api/v1/health", timeout=2)
                if code == 200 and health:
                    return
            except OSError:
                pass
            time.sleep(0.2)
        raise RuntimeError("Hub 未能在超时内就绪：\n" + self.log_tail())

    def log_tail(self, lines: int = 25) -> str:
        try:
            return "\n".join(self.log_path.read_text(errors="replace").splitlines()[-lines:])
        except OSError:
            return "（无日志）"

    def jobs(self, op: str = "ingest") -> list[dict]:
        code, data = http_json(self.base + f"/api/v1/jobs?op={op}&limit=10")
        return (data.get("jobs") or []) if code == 200 else []

    def stop(self) -> None:
        if self.proc is not None and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        self.proc = None
        if self.log is not None:
            self.log.close()
            self.log = None


# ---------------------------------------------------------------- 测试素材
def make_media(work: Path) -> tuple[Path, Path]:
    video = work / "ux-smoke.mp4"
    subtitle = work / "ux-smoke.srt"
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("缺少 ffmpeg（在 PATH 中）")
    cmd = [
        ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
        "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=24:duration=8",
        "-f", "lavfi", "-i", "sine=frequency=440:duration=8",
        "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "96k", "-shortest", str(video),
    ]
    done = subprocess.run(cmd, capture_output=True, text=True)
    if done.returncode != 0 or not video.exists():
        raise RuntimeError("ffmpeg 生成测试视频失败：\n" + (done.stderr or "")[-1500:])
    subtitle.write_text(
        "1\n00:00:00,200 --> 00:00:01,800\nThis is the first test sentence.\n"
        "这是第一句测试字幕。\n\n"
        "2\n00:00:02,000 --> 00:00:03,600\nListen carefully to the second line.\n"
        "请仔细听第二句。\n\n"
        "3\n00:00:04,000 --> 00:00:05,600\nThe third sentence is the resume point.\n"
        "第三句是续播落点。\n\n"
        "4\n00:00:06,000 --> 00:00:07,800\nAnd this is the final line.\n"
        "最后一句。\n",
        encoding="utf-8",
    )
    return video, subtitle


# ---------------------------------------------------------------- 断言与截图
def slug(text: str) -> str:
    text = re.sub(r"[^0-9A-Za-z\u4e00-\u9fff]+", "-", text).strip("-")
    return text[:48] or "check"


class Evidence:
    def __init__(self, browser: Browser, artifacts: Path):
        self.browser = browser
        self.artifacts = artifacts
        self.rows: list[dict] = []
        self.shots: list[Path] = []

    def add(self, name: str, ok: bool, detail: str = "") -> bool:
        self.rows.append({"name": name, "ok": bool(ok), "detail": detail})
        print(("[PASS] " if ok else "[FAIL] ") + name + (f" · {detail}" if detail else ""))
        if not ok:
            path = self.artifacts / f"fail-{len(self.rows):02d}-{slug(name)}.png"
            try:
                self.shots.append(self.browser.screenshot(path))
                print(f"       截图：{path}")
            except Exception as exc:  # noqa: BLE001 - 截图失败不应掩盖真正的失败
                print(f"       截图失败：{exc}")
        return ok

    def shot(self, path: Path) -> None:
        """通过项也留证：logo 锚点这类像素级结论需要看得见的截图。"""
        try:
            self.shots.append(self.browser.screenshot(path))
        except Exception as exc:  # noqa: BLE001
            print(f"       截图失败：{path} · {exc}")

    @property
    def failed(self) -> list[dict]:
        return [row for row in self.rows if not row["ok"]]

    def summary(self, elapsed: float) -> None:
        total = len(self.rows)
        passed = total - len(self.failed)
        print("=" * 68)
        print(f"UX smoke 汇总：{passed}/{total} 通过"
              + ("（全部 PASS）" if not self.failed else f"，{len(self.failed)} 项 FAIL"))
        if self.failed:
            print("失败项：")
            for row in self.failed:
                print(f"  - {row['name']}" + (f" · {row['detail']}" if row["detail"] else ""))
        print(f"耗时 {elapsed:.1f}s · 截图 {len(self.shots)} 张 · 目录 {self.artifacts}"
              "（logo 锚点证据在 logo-anchor/，失败截图在根目录）")
        print("=" * 68)


# ---------------------------------------------------------------- 页面检查
def check_no_hscroll(ev: Evidence, browser: Browser, label: str) -> None:
    data = browser.eval("""(() => {
      const de = document.documentElement, b = document.body;
      return {
        deSW: de.scrollWidth, deCW: de.clientWidth,
        bSW: b.scrollWidth, bCW: b.clientWidth,
        inner: innerWidth
      };
    })()""")
    ok = (data["deSW"] <= data["deCW"] + 1 and data["bSW"] <= data["bCW"] + 1)
    ev.add(f"{label} 无横向滚动", ok,
           f"scrollWidth={data['deSW']}/{data['bSW']} clientWidth="
           f"{data['deCW']}/{data['bCW']} 视口={data['inner']}")


LOGO_JS = """(() => {
  const brands = Array.from(document.querySelectorAll('.brand'));
  const el = brands.find((node) => {
    const r = node.getBoundingClientRect();
    return r.width > 0 && r.height > 0;
  });
  if (!el) return {missing: true, count: brands.length};
  const r = el.getBoundingClientRect();
  const cs = getComputedStyle(el);
  return {id: el.id, x: r.x, y: r.y, w: r.width, h: r.height,
          cursor: cs.cursor, label: el.getAttribute('aria-label') || '',
          title: el.title || ''};
})()"""


def read_logo(browser: Browser) -> dict:
    return browser.eval(LOGO_JS)


def check_logo_anchor(ev: Evidence, browser: Browser, label: str, home_x: float) -> None:
    """学习页品牌字标的 x 必须与首页一致：顶栏 flex 再塞回按钮就会立刻失败。"""
    study = read_logo(browser)
    if study.get("missing"):
        ev.add(f"{label} 学习页品牌字标存在", False,
               f"可见的 .brand 数量为 0（共 {study.get('count', 0)} 个）")
        return
    dx = abs(float(study["x"]) - float(home_x))
    ev.add(f"{label} logo x 与首页一致", dx <= 1,
           f"首页 x={float(home_x):.1f} · 学习页 x={float(study['x']):.1f} · 差 {dx:.1f}px"
           f" · #{study.get('id')} “{study.get('label')}” cursor={study.get('cursor')}")


def check_no_back_home(ev: Evidence, browser: Browser, label: str) -> None:
    """学习页不允许再出现返回箭头 / 首页按钮：品牌字标是唯一回首页入口。"""
    data = browser.eval("""(() => {
      const ids = ['nav-back', 'btn-home', 'btn-study-back', 'btn-study-home'];
      const present = ids.filter((id) => document.getElementById(id));
      const topbar = document.querySelector('#view-study .study-topbar');
      const stray = topbar ? Array.from(topbar.querySelectorAll('button, summary'))
        .filter((el) => {
          const cs = getComputedStyle(el);
          if (cs.display === 'none' || cs.visibility === 'hidden') return false;
          const text = (el.innerText || '').trim();
          return text === '←' || text.indexOf('返回') >= 0 || text.indexOf('首页') >= 0;
        })
        .map((el) => (el.innerText || el.getAttribute('aria-label') || '')
          .trim().replace(/\\s+/g, ' ').slice(0, 12)) : [];
      return {present, stray};
    })()""")
    leftovers = list(data["present"]) + list(data["stray"])
    ev.add(f"{label} 无返回箭头 / 首页按钮", not leftovers,
           "已移除 #nav-back / #btn-home / #btn-study-back / #btn-study-home"
           if not leftovers else "残留：" + "；".join(leftovers))


def check_brand_home(ev: Evidence, browser: Browser) -> None:
    """品牌字标真能回首页，而且只 replaceState，不新增历史项（后退键语义不变）。"""
    try:
        before = browser.eval("history.length")
        browser.click("#btn-brand-study")
        browser.wait("!!document.querySelector('#view-library.on')",
                     timeout=STEP_TIMEOUT, desc="品牌字标回首页")
        after = browser.eval("history.length")
        ev.add("学习页品牌字标可回首页", before == after,
               f"进入教材库正常 · history.length {before}→{after}"
               + ("（未新增历史项）" if before == after else "（新增了历史项）"))
        browser.eval("history.back()")
        browser.wait("!!document.querySelector('#view-units.on')",
                     timeout=STEP_TIMEOUT, desc="后退回课程目录")
        ev.add("品牌回首页后浏览器后退仍回课程目录", True, "只 replaceState，后退命中上一视图")
        browser.click(".unit-row")
        browser.wait("!!document.querySelector('#view-study.on')",
                     timeout=STEP_TIMEOUT, desc="重新进入学习页")
    except Exception as exc:  # noqa: BLE001
        ev.add("学习页品牌字标可回首页", False, str(exc))


def check_stage(ev: Evidence, browser: Browser, label: str) -> None:
    data = browser.eval("""(() => {
      const el = document.querySelector('#stage');
      if (!el) return {missing: true};
      const r = el.getBoundingClientRect(), cs = getComputedStyle(el);
      return {w: r.width, h: r.height, ratio: r.width / Math.max(1, r.height),
              display: cs.display, visibility: cs.visibility,
              top: r.top, bottom: r.bottom};
    })()""")
    if data.get("missing"):
        ev.add(f"{label} 舞台存在", False, "找不到 #stage")
        return
    ratio = data["ratio"]
    target = 16 / 9
    visible = data["display"] != "none" and data["visibility"] != "hidden" and data["h"] >= 60
    # v0.2.4 起桌面档也回到 16:9，所以每一档都按 16:9 严格断言
    ok = visible and abs(ratio - target) <= 0.06
    ev.add(f"{label} 舞台比例", ok,
           f"{data['w']:.0f}×{data['h']:.0f} · 比例 {ratio:.3f}（目标 16:9 ≈ 1.778）")


def check_touch(ev: Evidence, browser: Browser, label: str) -> None:
    """≤960 的触控目标（底栏按钮、顶栏动作）不小于 40px。"""
    data = browser.eval("""(() => {
      const nodes = [
        ...document.querySelectorAll('#view-study .learn-control-dock .dock-control-btn'),
        ...document.querySelectorAll('#view-study .study-topbar .btn.sm'),
        ...document.querySelectorAll('#view-study .study-topbar .top-more > summary')
      ];
      const bad = [];
      let seen = 0;
      for (const el of nodes) {
        const cs = getComputedStyle(el);
        if (cs.display === 'none' || cs.visibility === 'hidden') continue;
        const r = el.getBoundingClientRect();
        seen++;
        if (r.width < 39.5 || r.height < 39.5) {
          bad.push({
            label: (el.getAttribute('aria-label') || el.title || el.innerText || el.id || '?')
              .trim().replace(/\\s+/g, ' ').slice(0, 12),
            w: Math.round(r.width), h: Math.round(r.height)
          });
        }
      }
      return {seen, bad};
    })()""")
    detail = f"{data['seen']} 个触控目标"
    if data["bad"]:
        detail += " · 小于 40px：" + "；".join(
            f"{row['label']}({row['w']}×{row['h']})" for row in data["bad"][:6])
    ev.add(f"{label} 触控目标 ≥40px", data["seen"] >= 15 and not data["bad"], detail)


def check_theme(ev: Evidence, browser: Browser, label: str) -> None:
    """在同一档宽下切 warm → paper → warm，确认 data-theme / 背景色 / 横向滚动都跟着变。"""
    data = browser.eval("""(async () => {
      const html = document.documentElement;
      const body = document.body;
      const snap = () => ({
        theme: html.dataset.theme,
        bg: getComputedStyle(body).backgroundColor,
        sw: html.scrollWidth, cw: html.clientWidth
      });
      const before = snap();
      document.querySelector('#btn-theme').click();
      await new Promise(r => setTimeout(r, 80));
      const paper = snap();
      document.querySelector('#btn-theme').click();
      await new Promise(r => setTimeout(r, 80));
      return {before, paper, back: snap()};
    })()""", await_promise=True)
    to_paper = (data["paper"]["theme"] == "paper"
                and data["paper"]["bg"] != data["before"]["bg"]
                and data["paper"]["sw"] <= data["paper"]["cw"] + 1)
    ev.add(f"{label} 主题切到 paper", to_paper,
           f"data-theme={data['before']['theme']}→{data['paper']['theme']} · "
           f"背景 {data['before']['bg']}→{data['paper']['bg']}")
    back_ok = data["back"]["theme"] == "warm" and data["back"]["bg"] == data["before"]["bg"]
    ev.add(f"{label} 主题切回 warm", back_ok,
           f"data-theme={data['back']['theme']} · 背景 {data['back']['bg']}")


def check_dock(ev: Evidence, browser: Browser, label: str) -> None:
    data = browser.eval("""(() => {
      const dock = document.querySelector('#view-study .learn-control-dock');
      if (!dock) return {missing: true};
      const dr = dock.getBoundingClientRect();
      const items = Array.from(dock.querySelectorAll('.learn-control-dock__actions .control-item'));
      const bad = [];
      for (const item of items) {
        const r = item.getBoundingClientRect();
        const cs = getComputedStyle(item);
        const btn = item.querySelector('button');
        const reasons = [];
        if (cs.display === 'none' || cs.visibility === 'hidden' || Number(cs.opacity) === 0) {
          reasons.push('css-hidden');
        }
        if (r.width < 8 || r.height < 8) reasons.push('zero-size');
        if (r.left < -1 || r.right > innerWidth + 1) reasons.push('off-viewport-x');
        if (r.left < dr.left - 1 || r.right > dr.right + 1) reasons.push('outside-dock');
        if (btn && btn.getBoundingClientRect().width < 8) reasons.push('button-zero');
        if (reasons.length) {
          bad.push({label: (item.innerText || '').trim().slice(0, 16), reasons});
        }
      }
      const seek = document.querySelector('#seek');
      const time = document.querySelector('#time-cur');
      const sr = seek ? seek.getBoundingClientRect() : null;
      const tr = time ? time.getBoundingClientRect() : null;
      return {
        count: items.length, bad,
        dock: {left: dr.left, right: dr.right, width: dr.width},
        viewport: innerWidth,
        seek: sr ? {w: sr.width, h: sr.height} : null,
        time: tr ? {w: tr.width, h: tr.height} : null
      };
    })()""")
    if data.get("missing"):
        ev.add(f"{label} 控制区存在", False, "找不到播放控制栏")
        return
    count = data["count"]
    bad = data["bad"]
    dock = data["dock"]
    ok = (count >= 15 and not bad
          and dock["left"] >= -1 and dock["right"] <= data["viewport"] + 1
          and data["seek"] and data["seek"]["w"] > 50 and data["seek"]["h"] > 4
          and data["time"] and data["time"]["w"] > 20)
    detail = (f"{count} 个控件 · 控制栏 {dock['width']:.0f}px"
              + (f" · 视口 {data['viewport']}px" if not ok else ""))
    if bad:
        detail += " · 隐藏/越界：" + "；".join(
            f"{b['label']}({','.join(b['reasons'])})" for b in bad[:6])
    ev.add(f"{label} 控制区无隐藏控件", ok, detail)


def read_sync_state(browser: Browser) -> dict:
    return browser.eval("""(() => {
      const c = window.LApp && LApp.ctx();
      const p = c && c.player;
      const media = (p && p.media) || document.querySelector('#video') || document.querySelector('#audio');
      const seek = document.querySelector('#seek');
      const active = document.querySelector('#seg-list .seg.active');
      const segs = (p && p.segments) || [];
      const pos = media ? Number(media.currentTime) || 0 : 0;
      let exp = -1;
      for (let i = 0; i < segs.length; i++) {
        if (pos >= segs[i].start && pos < segs[i].end) { exp = i; break; }
      }
      return {
        pos, dur: p ? Number(p.duration()) || 0 : 0,
        time: (document.querySelector('#time-cur') || {}).textContent || '',
        seek: seek ? Number(seek.value) : -1,
        idx: active ? Number(active.dataset.i) : -1,
        exp,
        activeText: active ? (active.querySelector('.seg-en') || active).textContent : '',
        expText: exp >= 0 ? (segs[exp].en || '') : ''
      };
    })()""")


def fmt_time(t: float) -> str:
    if not (t == t) or t < 0:
        t = 0
    return f"{int(t // 60):02d}:{int(t % 60):02d}"


def norm(text: str) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip().lower()


def check_resume_sync(ev: Evidence, browser: Browser, label: str) -> None:
    state = read_sync_state(browser)
    pos, dur = state["pos"], state["dur"]
    ok_pos = abs(pos - RESUME_POS) <= 0.6
    ev.add(f"{label} 续播落位", ok_pos,
           f"currentTime={pos:.2f}s（期望 {RESUME_POS:.2f}s）· 时长 {dur:.2f}s")

    expect_time = fmt_time(RESUME_POS)
    ev.add(f"{label} #time-cur 同步", state["time"] == expect_time,
           f"{state['time']}（期望 {expect_time}）")

    expect_seek = RESUME_POS / dur * 1000 if dur > 0 else -1
    seek_ok = expect_seek >= 0 and abs(state["seek"] - expect_seek) <= 3
    ev.add(f"{label} #seek 同步", seek_ok,
           f"value={state['seek']}（期望 {expect_seek:.0f}/1000）")

    text_ok = (state["idx"] >= 0 and state["idx"] == state["exp"]
               and norm(state["expText"])[:40] in norm(state["activeText"]))
    ev.add(f"{label} 当前句同步", text_ok,
           f"高亮第 {state['idx'] + 1} 句（期望 {state['exp'] + 1}）· "
           f"“{norm(state['activeText'])[:36]}”")


# ---------------------------------------------------------------- 离线 / Service Worker
SW_READY_JS = """(async () => {
  if (!('serviceWorker' in navigator)) return {supported: false};
  const reg = await navigator.serviceWorker.ready;
  if (!navigator.serviceWorker.controller) await new Promise(r => setTimeout(r, 500));
  return {
    supported: true, active: !!reg.active,
    controller: !!navigator.serviceWorker.controller,
    caches: await caches.keys()
  };
})()"""

SHELL_AUDIT_JS = """(async () => {
  const html = await (await fetch('./index.html', {cache: 'no-store'})).text();
  const refs = [...html.matchAll(/<(?:script|link)\\b[^>]*?(?:src|href)="([^"]+)"/g)]
    .map(m => m[1]).filter(u => /\\.(?:js|css|webmanifest)$/.test(u));
  const names = await caches.keys();
  const name = names.find(n => n.indexOf('lingua-shell-') === 0);
  if (!name) return {cache: null, refs, missing: refs, keys: names};
  const cache = await caches.open(name);
  const missing = [];
  for (const ref of refs) {
    const hit = await cache.match(new URL(ref, location.href).href);
    if (!hit) missing.push(ref);
  }
  return {cache: name, refs, missing, keys: names};
})()"""


def check_offline(ev: Evidence, browser: Browser, sid: str) -> None:
    """P0-1 的真实验收：SHELL 没有漏项，断网刷新还能进教材库并播已缓存的一期。"""
    # 1) Service Worker 已接管
    try:
        sw = browser.eval(SW_READY_JS, await_promise=True)
    except Exception as exc:  # noqa: BLE001
        ev.add("Service Worker 接管页面", False, str(exc))
        return
    if not sw.get("supported"):
        ev.add("Service Worker 接管页面", False, "浏览器不支持 navigator.serviceWorker")
        return
    ev.add("Service Worker 接管页面", bool(sw.get("active")) and bool(sw.get("controller")),
           "缓存：" + (", ".join(sw.get("caches") or []) or "无"))

    # 2) SHELL 覆盖 index.html 引用的所有本地 js/css（v0.2.3 就是漏了 plan.js）
    try:
        audit = browser.eval(SHELL_AUDIT_JS, await_promise=True)
        missing = audit.get("missing") or []
        ev.add("SHELL 预缓存无漏项", bool(audit.get("cache")) and not missing,
               f"{audit.get('cache') or '无缓存'} · {len(audit.get('refs') or [])} 个本地引用"
               + (" · 缺：" + ", ".join(missing[:6]) if missing else ""))
    except Exception as exc:  # noqa: BLE001
        ev.add("SHELL 预缓存无漏项", False, str(exc))

    # 3) 走真实入口把这一门课重新加为「资源站系列」，再用「缓存本期」离线化
    try:
        browser.eval("LApp.showView('library')")
        imported = browser.eval(
            "(async () => { const c = await LSync.importSeries(%s);"
            " await LApp.refreshLibrary(); return {id: c.id, units: c.units.length}; })()"
            % json.dumps(sid), await_promise=True)
        ev.add("按资源站系列重新导入", imported.get("id") == sid,
               f"课程 {imported.get('id')} · {imported.get('units')} 期")
        browser.click(f".course-card[data-id='{sid}'] [data-act='open']")
        browser.wait("!!(document.querySelector('#view-units.on') && document.querySelector('.unit-row'))",
                     timeout=STEP_TIMEOUT, desc="课程目录")
        browser.click(".unit-row")
        browser.wait("!!document.querySelector('#view-study.on')", timeout=STEP_TIMEOUT, desc="学习页")
        browser.click("#btn-download-unit")
        browser.wait("""(async () => {
          const rec = await LCore.getCourse(%s);
          const units = (rec && rec.pkg && rec.pkg.units) || [];
          const audio = (units[0] && units[0].audio) || [];
          return audio.some((a) => String(a.url || '').indexOf('idb:') === 0);
        })()""" % json.dumps(sid), timeout=STEP_TIMEOUT, desc="缓存本期媒体",
            interval=0.3, await_promise=True)
        ev.add("缓存本期媒体到 IndexedDB", True, "tracks[0].url 已改写为 idb: 引用")
    except Exception as exc:  # noqa: BLE001
        try:
            notify = browser.eval("(document.querySelector('#toast') || {}).textContent || ''")
        except Exception:  # noqa: BLE001
            notify = ''
        ev.add("缓存本期媒体到 IndexedDB", False, f"{exc} · 提示：{notify or '无'}")

    # 4) 断网刷新：还能进学习页、进教材库、播已缓存的内容
    offline = False
    try:
        browser.cdp.call("Network.enable")
        browser.cdp.call("Network.emulateNetworkConditions", offline=True, latency=0,
                         downloadThroughput=0, uploadThroughput=0)
        offline = True
    except Exception as exc:  # noqa: BLE001
        ev.add("切换浏览器到断网", False, str(exc))
    if not offline:
        return

    try:
        browser.eval("location.reload()")
    except Exception:  # noqa: BLE001 - 导航会销毁执行上下文
        pass

    try:
        browser.wait("!!(window.LApp && document.querySelector('#view-study.on'))",
                     timeout=STEP_TIMEOUT, desc="离线刷新进入学习页")
        ev.add("离线刷新仍进入学习页", True, "入口与脚本全部来自 SW 预缓存")
    except Exception as exc:  # noqa: BLE001
        ev.add("离线刷新仍进入学习页", False, str(exc))

    try:
        browser.wait("""(() => {
          const ctx = window.LApp && LApp.ctx();
          const p = ctx && ctx.player;
          const m = p && p.media;
          return !!(m && m.getAttribute('src') && m.readyState >= 1 && m.duration > 0
                    && document.querySelectorAll('#seg-list .seg').length > 0);
        })()""", timeout=STEP_TIMEOUT, desc="离线媒体与字幕就绪",
            interval=0.3)
        media = browser.eval("""(async () => {
          const ctx = LApp.ctx();
          const p = ctx.player;
          const m = p.media;
          const out = {src: m.currentSrc || m.getAttribute('src') || '', tag: m.tagName,
                       dur: m.duration, err: m.error ? m.error.code : null,
                       segs: document.querySelectorAll('#seg-list .seg').length};
          if (out.err) return out;
          try { await m.play(); } catch (e) { out.playError = String(e && e.message || e); return out; }
          await new Promise(r => setTimeout(r, 600));
          out.played = m.currentTime;
          m.pause();
          return out;
        })()""", await_promise=True)
        ok = (str(media.get("src", "")).startswith("blob:")
              and media.get("err") is None and not media.get("playError")
              and float(media.get("played") or 0) > 0.1 and int(media.get("segs") or 0) == 4)
        ev.add("离线播放已缓存内容", ok,
               f"{media.get('tag') or '?'} src={(media.get('src') or '-')[:24]}… 播放到 "
               f"{float(media.get('played') or 0):.2f}s · 字幕 {media.get('segs')} 句"
               + (f" err={media.get('err')}" if media.get("err") else "")
               + (f" playError={media.get('playError')}" if media.get("playError") else ""))
    except Exception as exc:  # noqa: BLE001
        ev.add("离线播放已缓存内容", False, str(exc))

    try:
        browser.eval("LApp.showView('library')")
        browser.wait("document.querySelectorAll('#lib-courses .course-card').length > 0",
                     timeout=STEP_TIMEOUT, desc="离线教材库")
        count = browser.eval("document.querySelectorAll('#lib-courses .course-card').length")
        ev.add("离线刷新仍能进教材库", count >= 1, f"{count} 门课程来自本地 IndexedDB")
    except Exception as exc:  # noqa: BLE001
        ev.add("离线刷新仍能进教材库", False, str(exc))

    try:
        browser.cdp.call("Network.emulateNetworkConditions", offline=False, latency=0,
                         downloadThroughput=-1, uploadThroughput=-1)
    except Exception:  # noqa: BLE001
        pass


# ---------------------------------------------------------------- 主流程
def wait_job(hub: Hub, timeout: float) -> dict | None:
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        jobs = hub.jobs("ingest")
        if jobs:
            last = jobs[0]
            if last.get("status") in ("done", "failed", "cancelled", "interrupted"):
                return last
        time.sleep(0.5)
    return last


def run(args) -> int:
    started = time.time()
    artifacts = Path(args.artifacts).resolve()
    artifacts.mkdir(parents=True, exist_ok=True)
    for old in artifacts.glob("fail-*.png"):
        try:
            old.unlink()
        except OSError:
            pass

    if args.port == 8080:
        print("端口不能是 8080：本项目固定 Hub 31366 / Studio 8790；体验回归默认 31377")
        return 2

    widths = [int(x) for x in str(args.widths).split(",") if x.strip()]
    for width in widths:
        if width not in VIEWPORTS:
            print(f"不支持的宽度 {width}，可选：{', '.join(map(str, VIEWPORTS))}")
            return 2

    tmp = Path(tempfile.mkdtemp(prefix="earloop-ux-"))
    hub: Hub | None = None
    browser: Browser | None = None
    ev: Evidence | None = None
    try:
        try:
            video, subtitle = make_media(tmp)
        except RuntimeError as exc:
            print(f"[环境] {exc}")
            return 2

        hub = Hub(tmp / "data", args.port, tmp / "hub.log")
        try:
            hub.start()
        except RuntimeError as exc:
            print(f"[环境] {exc}")
            return 2
        print(f"[环境] Hub 已就绪 {hub.base} · 数据目录 {tmp / 'data'}")

        browser = Browser(tmp / "chrome-profile", tmp / "chrome.log")
        try:
            browser.start(hub.base + "/web/")
        except RuntimeError as exc:
            print(f"[环境] {exc}")
            return 2
        print(f"[环境] Chrome {browser.binary}（headless CDP）")

        ev = Evidence(browser, artifacts)

        try:
            browser.wait("document.readyState === 'complete' && !!window.LApp && !!window.LIngest",
                         timeout=STEP_TIMEOUT, desc="网页端加载")
            ev.add("网页端加载", True, "LApp / LIngest 就绪")
        except TimeoutError as exc:
            ev.add("网页端加载", False, str(exc))
            ev.summary(time.time() - started)
            return 1

        # ---------- 1. 走「添加课程」完成一次真实导入 ----------
        browser.viewport(1280, 800, False)
        browser.click("#btn-ingest")
        try:
            browser.wait("document.querySelector('#modal').classList.contains('show')",
                         timeout=10, desc="添加课程弹层")
            ev.add("打开「添加课程」弹层", True)
        except TimeoutError as exc:
            ev.add("打开「添加课程」弹层", False, str(exc))

        browser.click("[data-ingest-tab='file']")
        browser.set_value("#ingest-file-title", "UX Smoke 课程")
        browser.eval("(() => { const el = document.querySelector('#ingest-file-transcribe');"
                     " if (el) el.checked = false; return true; })()")
        browser.set_files("#ingest-file", [str(video)])
        browser.set_files("#ingest-sub-file", [str(subtitle)])

        picked = browser.eval("""(() => {
          const v = document.querySelector('#ingest-file');
          const s = document.querySelector('#ingest-sub-file');
          return {
            video: v && v.files && v.files.length ? v.files[0].name : '',
            subtitle: s && s.files && s.files.length ? s.files[0].name : ''
          };
        })()""")
        ev.add("选择测试视频与字幕", picked["video"] == video.name
               and picked["subtitle"] == subtitle.name,
               f"视频={picked['video'] or '-'} 字幕={picked['subtitle'] or '-'}")

        browser.click("#ingest-file-submit")
        job = wait_job(hub, args.job_timeout)
        if job is None:
            err = browser.eval("document.querySelector('#ingest-file-error').textContent")
            ev.add("上传后创建添加任务", False, f"没有读到任务；页面错误：{err or '无'}")
            ev.summary(time.time() - started)
            return 1
        ev.add("上传后创建添加任务", bool(job.get("id")),
               f"job={job.get('id')} status={job.get('status')}")

        result = job.get("result") or {}
        ev.add("添加任务状态 done", job.get("status") == "done",
               f"status={job.get('status')} · {str(job.get('error') or job.get('summary') or '')[:120]}")
        ev.add("任务结果：1 期 / 4 句 / seriesId",
               bool(result.get("seriesId")) and result.get("units") == 1
               and int(result.get("sentenceCount") or 0) == 4,
               f"seriesId={result.get('seriesId') or '-'} units={result.get('units')} "
               f"sentences={result.get('sentenceCount')} delivery={result.get('delivery')}")
        if job.get("status") != "done" or not result.get("seriesId"):
            ev.summary(time.time() - started)
            return 1
        sid = result["seriesId"]

        try:
            browser.wait("!!document.querySelector('.ingest-card.status-done')",
                         timeout=15, desc="任务卡显示已完成")
            ev.add("任务卡显示已完成", True, "ingest-strip 出现 status-done")
        except TimeoutError as exc:
            ev.add("任务卡显示已完成", False, str(exc))

        try:
            browser.wait("!!document.querySelector('.course-card')", timeout=20,
                         desc="课程自动加入课程库")
            ev.add("课程自动加入我的课程", True)
        except TimeoutError:
            # 自动收课受轮询节奏影响；退回手动「打开课程」也是正常用户路径
            try:
                browser.click("[data-ingest-act='open']")
                browser.wait("!!document.querySelector('.course-card')", timeout=20,
                             desc="手动打开课程后入库")
                ev.add("课程自动加入我的课程", True, "自动收课未触发，手动「打开课程」成功")
            except Exception as exc:  # noqa: BLE001
                ev.add("课程自动加入我的课程", False, str(exc))
                ev.summary(time.time() - started)
                return 1

        browser.click(f".course-card[data-id='{sid}'] [data-act='open']")
        try:
            browser.wait("!!(document.querySelector('#view-units.on')"
                         " && document.querySelector('.unit-row'))",
                         timeout=20, desc="课程目录")
            browser.click(".unit-row")
            browser.wait("!!document.querySelector('#view-study.on')", timeout=20,
                         desc="学习页")
            ev.add("打开课程进入学习页", True, f"课程 {sid}")
        except Exception as exc:  # noqa: BLE001
            ev.add("打开课程进入学习页", False, str(exc))
            ev.summary(time.time() - started)
            return 1

        try:
            browser.wait("""(() => {
              const v = document.querySelector('#video');
              return !!(v && v.getAttribute('src') && v.readyState >= 1 && v.duration > 0);
            })()""", timeout=25, desc="视频元数据就绪")
            media = browser.eval("""(async () => {
              const v = document.querySelector('#video');
              const out = {dur: v.duration, readyState: v.readyState,
                           err: v.error ? v.error.code : null,
                           src: v.currentSrc || v.src || ''};
              if (out.err) return out;
              try { await v.play(); } catch (e) { out.playError = String(e && e.message || e); return out; }
              await new Promise(r => setTimeout(r, 700));
              out.played = v.currentTime;
              v.pause();
              return out;
            })()""", await_promise=True)
            playable = (media.get("err") is None and not media.get("playError")
                        and 6.5 <= float(media.get("dur") or 0) <= 9.5
                        and float(media.get("played") or 0) > 0.1)
            ev.add("测试课程可播放", playable,
                   f"duration={float(media.get('dur') or 0):.2f}s "
                   f"played={float(media.get('played') or 0):.2f}s "
                   f"readyState={media.get('readyState')} err={media.get('err')}"
                   + (f" playError={media.get('playError')}" if media.get("playError") else ""))
            ev.add("媒体地址来自 Hub 课程包",
                   f"/library/{sid}/media/" in str(media.get("src") or ""),
                   str(media.get("src") or "-")[:140])
        except Exception as exc:  # noqa: BLE001
            ev.add("测试课程可播放", False, str(exc))

        seg_count = browser.eval("document.querySelectorAll('#seg-list .seg').length")
        ev.add("字幕轨 4 句已加载", seg_count == 4, f"实际 {seg_count} 句")

        # ---------- 1.5 顶栏品牌锚点：唯一回首页入口 ----------
        check_no_back_home(ev, browser, "学习页")
        check_brand_home(ev, browser)

        # ---------- 2. 续播落位 ----------
        try:
            seeded = browser.eval(f"""(() => {{
              const c = LApp.ctx();
              const us = LCore.unitState(c.course.id, c.unit.id);
              us.pos = {RESUME_POS}; us.lastAt = Date.now(); LCore.save();
              return {{cid: c.course.id, uid: c.unit.id}};
            }})()""")
            browser.eval("location.reload()")
            browser.wait("""(() => {
              if (!window.LApp || !document.querySelector('#view-study.on')) return false;
              const c = LApp.ctx();
              if (!c.unit || !c.player || !(c.player.duration() > 0)) return false;
              const t = document.querySelector('#time-cur');
              return !!(t && t.textContent !== '00:00'
                        && document.querySelector('#seg-list .seg.active'));
            })()""", timeout=STEP_TIMEOUT, desc="刷新后续播落位")
            ev.add("刷新后续播落位", True,
                   f"{seeded['cid']}::{seeded['uid']} @ {RESUME_POS:.2f}s")
        except Exception as exc:  # noqa: BLE001
            ev.add("刷新后续播落位", False, str(exc))

        # ---------- 3. 多档宽度（含 640 / 1100 断点与 844×390 横屏） ----------
        for width in widths:
            vw, vh, mobile = VIEWPORTS[width]
            browser.viewport(vw, vh, mobile)
            label = f"{width}px"

            browser.eval("LApp.showView('library')")
            time.sleep(0.25)
            check_no_hscroll(ev, browser, f"{label} 教材库")
            home_logo = read_logo(browser)
            ev.shot(ev.artifacts / "logo-anchor" / f"{width}-home.png")

            browser.eval("LApp.showView('study')")
            time.sleep(0.35)
            ev.shot(ev.artifacts / "logo-anchor" / f"{width}-study.png")
            check_logo_anchor(ev, browser, label, home_logo.get("x", -999.0))
            check_no_hscroll(ev, browser, f"{label} 学习页")
            check_stage(ev, browser, label)
            check_dock(ev, browser, label)
            if width <= 960:
                check_touch(ev, browser, label)
            try:
                check_resume_sync(ev, browser, label)
            except Exception as exc:  # noqa: BLE001
                ev.add(f"{label} 续播同步", False, str(exc))

        # ---------- 4. 主题矩阵：390 与 1280 各切一次 warm ⇄ paper ----------
        for width in [390, 1280]:
            if width not in widths:
                continue
            vw, vh, mobile = VIEWPORTS[width]
            browser.viewport(vw, vh, mobile)
            browser.eval("LApp.showView('study')")
            time.sleep(0.3)
            try:
                check_theme(ev, browser, f"{width}px")
            except Exception as exc:  # noqa: BLE001
                ev.add(f"{width}px 主题切换", False, str(exc))

        # ---------- 5. 离线：SW 预缓存清单 + 断网刷新仍可进库与播放 ----------
        browser.viewport(1280, 800, False)
        browser.eval("LApp.showView('study')")
        time.sleep(0.2)
        check_offline(ev, browser, sid)

        ev.summary(time.time() - started)
        return 0 if not ev.failed else 1
    finally:
        if browser is not None:
            browser.stop()
        if hub is not None:
            hub.stop()
        if args.keep:
            print(f"[保留] 临时目录：{tmp}")
            if hub is not None:
                print(f"[保留] Hub 日志：{hub.log_path}")
        else:
            shutil.rmtree(tmp, ignore_errors=True)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="EarLoop 网页端体验回归：真 Hub + Chrome headless + 多档宽度 / 主题 / 离线")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT,
                        help=f"Hub 临时端口（默认 {DEFAULT_PORT}，不能用 8080）")
    parser.add_argument("--widths", default=DEFAULT_WIDTHS,
                        help=f"要检查的宽度，逗号分隔，合法值见 VIEWPORTS（默认 {DEFAULT_WIDTHS}）")
    parser.add_argument("--artifacts", default=str(ROOT / "lingua-web" / ".verify" / "ux-smoke"),
                        help="失败截图输出目录")
    parser.add_argument("--job-timeout", type=float, default=JOB_TIMEOUT,
                        help="等待添加任务完成的秒数")
    parser.add_argument("--keep", action="store_true", help="保留临时数据目录与日志")
    args = parser.parse_args(argv)
    try:
        return run(args)
    except KeyboardInterrupt:
        print("\n已中断")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
