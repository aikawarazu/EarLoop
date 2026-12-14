#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""已停用：lingua-sync 独立同步服务（原 8788 端口）已合并到 Lingua Hub。

本文件只保留参数兼容并打印迁移提示，不再监听端口。
sync_api.py 仅作历史数据层参考；Hub 使用自己的 store/pack 实现。
"""
from __future__ import annotations

import argparse
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


def main() -> int:
    ap = argparse.ArgumentParser(description="lingua-sync 独立服务（已停用）")
    ap.add_argument("--dir", default=None, help="兼容旧参数，已忽略")
    ap.add_argument("--host", default="0.0.0.0", help="兼容旧参数，已忽略")
    ap.add_argument("--port", type=int, default=8788, help="兼容旧参数，已忽略")
    ap.parse_args()

    print("lingua-sync 独立服务已停用（原 8788 端口）。")
    print("请改用 Lingua Hub：")
    print(f"  python {REPO / 'backend' / 'run.py'} --port 31366")
    print("旧系列数据请先导入 Hub 的 data/courses/，再访问 /api/library。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
