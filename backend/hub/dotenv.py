"""极简 .env 加载器：把仓库根的本地环境变量（如 OSS 凭据）载入进程。

为什么需要：OSS 的 AK/SK 绝不能写进被 git 跟踪的配置文件，只从环境变量读取；
但让每个人手工 export 又不利于「拉下代码就能跑」。所以约定把凭据放到本地的
`<repo>/.env`（已在 .gitignore 忽略），由入口脚本自动加载。

只依赖标准库；只在入口（run.py / migrate-to-oss.py / ensure-deps.py / publish-release.py）调用，
不在库导入路径里调用——避免单元测试被本地 .env 里的真实凭据意外影响。

支持语法：
    KEY=value
    KEY="quoted value"
    export KEY=value
    # 注释行 / 空行忽略
已有环境变量优先（不覆盖已显式设置的值）。
"""
from __future__ import annotations

import os
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]


def parse_env_file(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    try:
        text = Path(path).read_text(encoding="utf-8-sig")
    except OSError:
        return out
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export "):].lstrip()
        key, sep, value = line.partition("=")
        if not sep:
            continue
        key = key.strip()
        if not key or not (key[0].isalpha() or key[0] == "_"):
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ('"', "'"):
            value = value[1:-1]
        out[key] = value
    return out


def load_env(path: str | Path | None = None, *, override: bool = False) -> dict[str, str]:
    """加载 .env 到 os.environ；默认不覆盖已有环境变量。返回被实际采用的键值。"""
    target = Path(path) if path else Path(os.environ.get("LINGUA_ENV_FILE") or (REPO / ".env"))
    values = parse_env_file(target)
    applied: dict[str, str] = {}
    for key, value in values.items():
        if not override and key in os.environ and os.environ[key] != "":
            continue
        os.environ[key] = value
        applied[key] = value
    return applied
