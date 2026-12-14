"""字幕工作台接口：/studio-api/*（方法调用、媒体流、SSE 事件）。

真正的实现在 lrcstudio.service.session.StudioSession，这里只做 HTTP 适配，
是 hub 与 lrc-studio 之间唯一允许的耦合点。
"""
from __future__ import annotations

import queue
from pathlib import Path
from urllib.parse import unquote

from lrcstudio.engine import media as media_engine


class StudioApi:
    def studio_media(self, m, q):
        raw = (q.get("p") or [""])[0]
        target = Path(unquote(raw)).resolve()
        media_engine.allow(str(target))
        media_engine.serve_request(self)

    def studio_events(self, m, q):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.close_connection = True
        bus = self.server.bus
        chan = bus.attach()
        try:
            self.wfile.write(b": connected\n\n")
            self.wfile.flush()
            while True:
                try:
                    name, data = chan.get(timeout=15)
                except queue.Empty:
                    self.wfile.write(b": ping\n\n")
                    self.wfile.flush()
                    continue
                self.wfile.write(f"event: {name}\ndata: {data}\n\n".encode("utf-8"))
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            bus.detach(chan)

    def studio_call(self, m, q):
        name = m.group("method")
        payload = self._body()
        s = self.server.studio
        methods = {
            "env": lambda: s.env(),
            "load": lambda: s.load(payload.get("path") or ""),
            "read_subtitle": lambda: s.read_subtitle(payload.get("path") or ""),
            "read_subtitle_text": lambda: s.read_subtitle_text(
                payload.get("text") or "", payload.get("name") or "subtitle"),
            "align": lambda: s.align(payload.get("path") or "", payload),
            "cancel_align": lambda: {"ok": s.cancel_align()},
            "probe": lambda: s.probe(payload.get("path") or ""),
            "ai_config": lambda: s.ai_config(),
            "ai_save": lambda: s.ai_save(payload),
            "ai_reset_prompts": lambda: s.ai_reset_prompts(),
            "ai_models": lambda: s.ai_models(payload.get("baseUrl") or "",
                                             payload.get("apiKey") or ""),
            "ai_test": lambda: s.ai_test(payload),
            "ai_parse": lambda: s.ai_parse(payload),
            "enrich": lambda: s.enrich(payload),
            "ai_cancel": lambda: {"ok": s.ai_cancel()},
            "check": lambda: s.check(payload),
            "export_text": lambda: s.export_text(payload),
            "export_pack": lambda: s.export_pack(payload),
        }
        fn = methods.get(name)
        if not fn:
            raise ValueError(f"未知 Studio 方法：{name}")
        result = fn()
        return self._json(200, result if result is not None else {"ok": True})
