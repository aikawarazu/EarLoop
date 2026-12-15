#!/usr/bin/env bash
# 体验回归包装：在任意目录执行都能定位仓库根，并把参数透传给 ux-smoke.py。
#
#   bash scripts/check-ux.sh
#   bash scripts/check-ux.sh --widths 390,768 --keep
#   PYTHON=python3.12 bash scripts/check-ux.sh
#
# 退出码与 ux-smoke.py 一致：0 全 PASS；1 有失败项；2 环境/启动失败。
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
exec "${PYTHON:-python3}" scripts/ux-smoke.py "$@"
