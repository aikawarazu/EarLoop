"""兼容层：实现已迁移到 lrcstudio.engine.lrc。

保留此文件是为了让旧的 `from core.lrc import ...` 与历史脚本继续可用。
新代码请直接 import lrcstudio.engine.lrc。
"""
from lrcstudio.engine.lrc import *  # noqa: F401,F403
