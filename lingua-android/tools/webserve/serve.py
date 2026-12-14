#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""兼容入口：旧资源站已合并到 Lingua Hub。

本文件不再实现 HTTP 服务，只把旧参数翻译成 backend/run.py 的参数。
旧的根级静态 URL（如 /课程包.zip）现在位于 /legacy/<序号>/课程包.zip。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from backend.run import main as hub_main  # noqa: E402


def _resolve_roots(specs: list[str] | None, auto: bool) -> list[str]:
    roots = list(specs or [])
    if not roots and auto:
        # Hub 默认挂载交接包课程库、lingua-sync/library、lrc-studio/output
        return []
    if not roots:
        roots = ["."]
    out: list[str] = []
    for spec in roots:
        _, _, raw = spec.partition("=")
        path = Path(raw).resolve()
        if not path.is_dir():
            raise SystemExit(f"目录不存在: {path}")
        out.append(str(path))
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="Lingua 局域网资源站（兼容入口；实际启动 Lingua Hub）")
    ap.add_argument("--dir", action="append", default=None,
                    help="旧资源根，可重复，支持 前缀=路径；对应 Hub 的 --root")
    ap.add_argument("--auto", action="store_true",
                    help="兼容旧参数；Hub 默认已自动挂载历史目录")
    ap.add_argument("--port", type=int, default=31366)
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--name", default=None, help="保留参数，Hub 使用固定站点名")
    ap.add_argument("--mdns-name", default="langsync")
    ap.add_argument("--no-mdns", action="store_true")
    ap.add_argument("--mdns-ip", action="append", default=None,
                    help="保留参数，Hub 自动选择网卡，忽略")
    ap.add_argument("--series-dir", default=None,
                    help="旧影音系列目录；作为额外的 --root 挂载")
    ap.add_argument("--app-dir", default=None, help="对应 Hub 的 --app")
    ap.add_argument("--log-dir", default=None,
                    help="保留参数，Hub 日志固定写入 data/logs/app.log，忽略")
    args = ap.parse_args(argv)

    hub_args = ["--host", args.host, "--port", str(args.port),
                "--mdns-name", args.mdns_name]
    if args.no_mdns:
        hub_args.append("--no-mdns")
    for root in _resolve_roots(args.dir, args.auto):
        hub_args.extend(["--root", root])
    if args.series_dir and Path(args.series_dir).is_dir():
        hub_args.extend(["--root", str(Path(args.series_dir).resolve())])
    if args.app_dir:
        hub_args.extend(["--app", args.app_dir])

    print("提示：serve.py 已收敛为兼容入口，HTTP 服务由 backend/run.py（Lingua Hub）提供。")
    print("      旧根级文件 URL 改为 /legacy/<序号>/<文件>，清单与 /index.json 不变。")
    for flag, value in (("--name", args.name), ("--mdns-ip", args.mdns_ip),
                        ("--log-dir", args.log_dir)):
        if value:
            print(f"      参数 {flag} 已忽略（Hub 使用固定站点名/自动 IP/data/logs）。")
    return hub_main(hub_args)


if __name__ == "__main__":
    raise SystemExit(main())
