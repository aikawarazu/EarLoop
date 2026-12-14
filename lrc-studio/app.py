"""LRC Studio —— 本地时间轴制作台（桌面壳）。

只负责窗口、文件对话框与事件转发；所有业务逻辑在
lrcstudio.service.session.StudioSession 里，HTTP 壳复用同一份实现。
"""
from __future__ import annotations

import json
import os
import sys
import traceback
from pathlib import Path

import webview

ROOT = Path(__file__).resolve().parent
WEB = ROOT / "web"
WORK = ROOT / "_work"
OUTPUT = ROOT / "output"

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from lrcstudio.engine import media  # noqa: E402
from lrcstudio.service.session import StudioSession  # noqa: E402


def _dialog_kind(name: str):
    """兼容 pywebview 4（OPEN_DIALOG）与 5（FileDialog.OPEN）。"""
    enum = getattr(webview, "FileDialog", None)
    if enum is not None:
        return getattr(enum, name)
    return getattr(webview, f"{name}_DIALOG")


class Api:
    def __init__(self) -> None:
        self._win = None
        self.session = StudioSession(
            WORK, OUTPUT, emit=self._emit, media_url=media.media_url, allow_any_path=True)

    # ------------------------------------------------------------ 事件
    def _emit(self, name: str, payload) -> None:
        if not self._win:
            return
        try:
            data = json.dumps(payload, ensure_ascii=False)
            self._win.evaluate_js(
                f"window.__onEvent && window.__onEvent({json.dumps(name)}, {data})")
        except Exception:
            pass

    # ------------------------------------------------------------ 环境
    def env(self) -> dict:
        return self.session.env()

    # ------------------------------------------------------------ 选择文件
    def pick_audio(self) -> list:
        # 描述里不能出现 / 和 -：pywebview 用 ^([\w ]+)\(...\)$ 校验，会让整个过滤器失效
        return self._pick("OPEN", (
            "音视频及字幕 (*.mp3;*.m4a;*.wav;*.flac;*.ogg;*.opus;*.aac;*.wma;"
            "*.mp4;*.mkv;*.mov;*.avi;*.webm;*.m4v;*.flv;*.ts;*.lrc;*.srt;*.vtt)",
            "所有文件 (*.*)",
        ), multiple=True)

    def pick_subtitle(self) -> list:
        return self._pick("OPEN", (
            "字幕 (*.lrc;*.srt;*.vtt)", "所有文件 (*.*)",
        ), multiple=False)

    def pick_text(self) -> list:
        return self._pick("OPEN", ("文本 (*.txt;*.md;*.csv)", "所有文件 (*.*)"),
                          multiple=False)

    def _pick(self, which: str, file_types, multiple: bool = False) -> list:
        win = self._win or (webview.windows[0] if webview.windows else None)
        if not win:
            return []
        try:
            result = win.create_file_dialog(
                _dialog_kind(which), allow_multiple=multiple, file_types=file_types)
        except Exception as e:
            self._emit("error", {"message": f"打开文件对话框失败：{e}"})
            return []
        if not result:
            return []
        return [str(x) for x in (result if isinstance(result, (list, tuple)) else [result])]

    # ------------------------------------------------------------ 读取
    def load(self, path: str) -> dict:
        return self.session.load(path)

    def read_subtitle(self, path: str) -> dict:
        return self.session.read_subtitle(path)

    # ------------------------------------------------------------ 对齐
    def align(self, audio_path: str, opts: dict) -> dict:
        return self.session.align(audio_path, opts)

    def cancel_align(self) -> bool:
        return self.session.cancel_align()

    def probe(self, path: str) -> dict:
        return self.session.probe(path)

    # ------------------------------------------------------------ AI 解析
    def ai_config(self) -> dict:
        return self.session.ai_config()

    def ai_save(self, patch: dict) -> dict:
        return self.session.ai_save(patch)

    def ai_reset_prompts(self) -> dict:
        return self.session.ai_reset_prompts()

    def ai_models(self, base_url: str = "", api_key: str = "") -> dict:
        return self.session.ai_models(base_url, api_key)

    def ai_test(self, patch: dict | None = None) -> dict:
        return self.session.ai_test(patch)

    def ai_parse(self, payload: dict | None = None) -> dict:
        return self.session.ai_parse(payload)

    def ai_cancel(self) -> bool:
        return self.session.ai_cancel()

    def enrich(self, payload: dict | None = None) -> dict:
        return self.session.enrich(payload)

    # ------------------------------------------------------------ 体检
    def check(self, payload: dict) -> dict:
        return self.session.check(payload)

    # ------------------------------------------------------------ 导出文本
    def export_text(self, payload: dict) -> dict:
        kind = (payload.get("kind") or "lrc").lower()
        name = payload.get("name") or "subtitle"
        target = self._ask_save(f"{name}.{kind}",
                                {"lrc": "LRC 字幕 (*.lrc)", "srt": "SRT 字幕 (*.srt)",
                                 "vtt": "WebVTT (*.vtt)"}.get(kind, "字幕"))
        if not target:
            return {"cancelled": True}
        return self.session.export_text(payload, target)

    def _ask_save(self, default_name: str, type_label: str) -> str | None:
        win = self._win or (webview.windows[0] if webview.windows else None)
        if not win:
            return None
        try:
            result = win.create_file_dialog(
                _dialog_kind("SAVE"), save_filename=default_name,
                file_types=(f"{type_label}", "所有文件 (*.*)"))
        except Exception as e:
            self._emit("error", {"message": f"保存对话框失败：{e}"})
            return None
        if not result:
            return None
        return str(result if not isinstance(result, (list, tuple)) else result[0])

    # ------------------------------------------------------------ 导出课程包
    def export_pack(self, payload: dict) -> dict:
        return self.session.export_pack(payload)

    def verify_dir(self, path: str) -> dict:
        return self.session.verify_dir(path)

    # ------------------------------------------------------------ 系统
    def reveal(self, path: str) -> bool:
        p = Path(path)
        if not p.exists():
            return False
        try:
            if sys.platform == "win32":
                os.startfile(str(p if p.is_dir() else p.parent))  # noqa: S606
            else:
                import subprocess
                subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open",
                                  str(p if p.is_dir() else p.parent)])
            return True
        except Exception:
            return False


def main() -> int:
    api = Api()
    port = media.start(WEB)   # 0 表示绑定失败，退回 file://
    url = (f"http://127.0.0.1:{port}/index.html?mode=desktop" if port
           else (WEB / "index.html").as_uri() + "?mode=desktop")
    win = webview.create_window(
        "LRC Studio · 时间轴制作台",
        url,
        js_api=api,
        width=1340,
        height=880,
        min_size=(1080, 700),
        background_color="#0f1115",
    )
    api._win = win
    debug = "--debug" in sys.argv
    try:
        webview.start(debug=debug)
    except Exception:
        with open(ROOT / "lrc-studio.log", "a", encoding="utf-8") as f:
            f.write("\n=== 窗口启动失败 ===\n")
            f.write(traceback.format_exc())
            f.write("\nWindows 需要 WebView2 运行时："
                    "https://developer.microsoft.com/microsoft-edge/webview2/\n")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
