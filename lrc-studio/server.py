"""无头入口：python server.py [--host 0.0.0.0] [--port 8790]

等价于 python -m lrcstudio.transport.http；给不熟悉 -m 的场景用。
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from lrcstudio.transport.http import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
