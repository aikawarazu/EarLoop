"""Lingua Hub：局域网资源中心（服务 + 内容管线）。

按 langstu 的顶层分层：
  app/       前端（管理台、PWA）
  backend/   服务与脚本
  data/      资源库与发布产物
  docs/      规范
  test/      契约/回归
"""
from __future__ import annotations

import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
LRC_STUDIO = REPO / "lrc-studio"
if str(LRC_STUDIO) not in sys.path:
    sys.path.insert(0, str(LRC_STUDIO))
