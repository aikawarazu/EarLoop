"""LRC Studio 的可复用内核与传输层。

桌面壳（pywebview）与无头 HTTP 壳都从这里取能力，避免两套实现漂移。
"""
from __future__ import annotations

from pathlib import Path

# lrc-studio/ 目录：ai_config.json、_work、output 都相对它
APP_ROOT = Path(__file__).resolve().parent.parent
__version__ = "0.2.0"
