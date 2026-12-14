"""运行环境探测：第三方依赖目录、模型缓存目录。

本程序自己不带任何深度学习依赖。如果机器上已经装过 faster-whisper
（例如别的工具用 `pip install --target` 装在某个目录里），这里把它挂到
sys.path 上；模型缓存同理，优先复用已经下好的，避免重复下载几十 MB。
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

from lrcstudio import APP_ROOT

ROOT = APP_ROOT
PARENT = ROOT.parent

WHISPER_MODELS = (
    "tiny.en", "base.en", "small.en", "medium.en",
    "tiny", "base", "small", "medium", "large-v3",
)

FUNASR_MODELS = ("paraformer-en", "sensevoice", "paraformer-zh")


def _dep_dirs():
    yield os.environ.get("LRC_STUDIO_DEPS")
    yield ROOT / "deps"
    yield PARENT / ".toolchain" / "py-deps"
    yield Path.home() / ".cache" / "lingua-forge" / "deps"
    yield Path.home() / ".cache" / "lrc-studio" / "deps"


def ensure_deps_on_path() -> Path | None:
    """找到含 faster_whisper 的依赖目录并挂上 sys.path。"""
    for raw in _dep_dirs():
        if not raw:
            continue
        p = Path(raw)
        if p.is_dir() and (p / "faster_whisper").is_dir():
            s = str(p)
            if s not in sys.path:
                sys.path.insert(0, s)
            return p
    return None


def _hf_dirs():
    yield os.environ.get("HF_HOME")
    yield ROOT / ".hf-cache"
    yield PARENT / ".toolchain" / "hf-cache"
    yield Path.home() / ".cache" / "lingua-forge" / "hf"
    yield Path.home() / ".cache" / "lrc-studio" / "hf"


def hf_home() -> Path:
    """模型缓存目录：优先选已经下过模型的那个。"""
    explicit = os.environ.get("LRC_STUDIO_HF_HOME")
    target: Path | None = None

    if explicit:
        target = Path(explicit)
    else:
        for raw in _hf_dirs():
            if not raw:
                continue
            cand = Path(raw)
            if cand.is_dir() and any(cand.glob("models--*")):
                target = cand
                break
        if target is None:
            target = Path(os.environ.get("HF_HOME") or (ROOT / ".hf-cache"))

    target.mkdir(parents=True, exist_ok=True)
    os.environ["HF_HOME"] = str(target)
    os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")
    return target


def cached_models() -> list[str]:
    prefix = "models--Systran--faster-whisper-"
    names = [d.name[len(prefix):] for d in hf_home().glob(prefix + "*") if d.is_dir()]
    return sorted(names)


def model_options() -> list[dict]:
    """给界面用的模型清单：已缓存的排前面，未缓存的标注要下载。"""
    cached = set(cached_models())
    out = [{"name": n, "cached": n in cached} for n in WHISPER_MODELS]
    out.sort(key=lambda m: (not m["cached"], WHISPER_MODELS.index(m["name"])))
    return out
