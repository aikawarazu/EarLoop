"""运行依赖自动获取：本地 → OSS 缓存 → 多官方源下载 → 回传 OSS。

目标（用户 2026-12-17 需求）：
  - ffmpeg、Whisper/FunASR 模型这些「程序/模型」，别人准备好 OSS 后拉下代码就能跑；
  - 依赖缺失时自动补：本地没有就从 OSS 缓存拉，OSS 也没有就从预置的多个下载源
    依次尝试（防止某些网络环境访问不了单一源），下载成功后回传 OSS 供下次复用；
  - OSS 只是一层抽象：没配 OSS 时，直接从官方源下载到本地即可，行为不变。

依赖以「归档包」为单位缓存到 OSS（对象键 deps/<name>/<file>）。本地缺失时按
manifest 里的 sources 顺序探测下载；sha256 校验后落到本地缓存目录，并向 OSS
推一份。已存在本地文件则直接复用，绝不重复下载。

注意：真正的模型/venv 体积很大（hf-cache 3.5GB / funasr-venv 2GB），本模块
只负责「传输/缓存」机制与可复用的下载器；具体某个依赖的本地路径来源仍由
lrc-studio/engine/env.py 探测。要缓存整个目录时，调用 pack_dir/unpack_dir。
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import tarfile
import urllib.error
import urllib.request
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

from . import storage

_DEPS_MANIFEST = "deps.json"


@dataclass
class Dep:
    name: str
    local: Path                      # 本地目标（文件或目录）
    sources: list[str] = field(default_factory=list)   # 下载源，按优先级
    sha256: str = ""                 # 可选校验
    archive: str = ""                # zip / tar.gz；空表示单文件直存
    oss_key: str = ""                # OSS 对象键；空则由 name 推导

    def __post_init__(self):
        if not self.oss_key:
            ext = ".zip" if self.archive == "zip" else (
                ".tar.gz" if self.archive == "tar.gz" else self.local.suffix)
            self.oss_key = f"deps/{self.name}{ext}"


def manifest_path(cfg) -> Path:
    return Path(cfg.cache) / _DEPS_MANIFEST


def load_manifest(cfg) -> dict:
    p = manifest_path(cfg)
    if not p.is_file():
        return {}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_manifest(cfg, data: dict) -> None:
    p = manifest_path(cfg)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _download(url: str, dest: Path, *, timeout: float = 60,
              on_progress=None) -> None:
    """单源下载到临时文件，成功后原子落位。失败抛异常。"""
    req = urllib.request.Request(url, headers={"User-Agent": "EarLoop-deps/1.0"})
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + f".part-{os.getpid()}")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp, tmp.open("wb") as f:
            while True:
                chunk = resp.read(1024 * 1024)
                if not chunk:
                    break
                f.write(chunk)
                if on_progress:
                    on_progress(len(chunk))
        os.replace(tmp, dest)
    finally:
        if tmp.exists():
            tmp.unlink()


def download_dep(dep: Dep, dest: Path, *, on_progress=None) -> str:
    """按 sources 顺序尝试下载，返回成功的 URL；全失败抛 RuntimeError。"""
    errors: list[str] = []
    for url in dep.sources:
        try:
            _download(url, dest, on_progress=on_progress)
            if dep.sha256:
                actual = _sha256(dest)
                if actual.lower() != dep.sha256.lower():
                    raise RuntimeError(f"sha256 不符（期望 {dep.sha256[:12]}…，实际 {actual[:12]}…）")
            return url
        except Exception as exc:
            errors.append(f"{url}: {exc}")
            if dest.exists():
                dest.unlink()
    raise RuntimeError("所有下载源都失败：\n  " + "\n  ".join(errors))


def ensure(cfg, dep: Dep, *, on_progress=None) -> tuple[Path, str]:
    """确保依赖在本地可用。返回 (本地路径, 来源标记)。

    来源标记：local / oss / download:<url> / download+oss:<url>。
    """
    # 1. 本地已有 → 直接用
    if dep.local.exists():
        return dep.local, "local"
    store: storage.StorageBackend | None = None
    if getattr(cfg, "use_oss", False):
        store = cfg.store

    dest_parent = dep.local.parent
    dest_parent.mkdir(parents=True, exist_ok=True)

    # 2. OSS 缓存命中 → 拉取并按需解包
    if store is not None:
        try:
            store.stat(dep.oss_key)
            archive = dest_parent / (Path(dep.oss_key).name)
            archive.write_bytes(store.read_bytes(dep.oss_key))
            _install_archive(dep, archive)
            if archive != dep.local and archive.exists():
                archive.unlink()
            _record(cfg, dep, "oss")
            return dep.local, "oss"
        except storage.KeyNotFound:
            pass
        except Exception:
            # OSS 读失败不应阻断下载回退
            pass

    # 3. 多源下载 → 校验 → 解包 → 可选回传 OSS
    archive = dest_parent / Path(dep.oss_key).name
    source = download_dep(dep, archive, on_progress=on_progress)
    # 回传的是归档包本身，所以在解包消费它之前先推给 OSS。
    origin = "download"
    if store is not None:
        try:
            store.write_file(dep.oss_key, archive)
            origin = "download+oss"
        except Exception:
            origin = "download"  # 上传失败不影响本地使用
    _install_archive(dep, archive)
    if archive.exists() and archive != dep.local:
        archive.unlink()
    tag = origin + ":" + source
    _record(cfg, dep, tag)
    return dep.local, tag


def _install_archive(dep: Dep, archive: Path) -> None:
    """把归档安装到 dep.local。单文件直接移动；zip/tar.gz 解到 local 所在目录。"""
    if not dep.archive:
        if archive != dep.local:
            shutil.move(str(archive), str(dep.local))
        return
    target = dep.local
    if target.exists():
        shutil.rmtree(target) if target.is_dir() else target.unlink()
    target.mkdir(parents=True, exist_ok=True)
    if dep.archive == "zip":
        with zipfile.ZipFile(archive) as zf:
            zf.extractall(target)
    elif dep.archive == "tar.gz":
        with tarfile.open(archive, "r:gz") as tf:
            tf.extractall(target)
    else:
        raise ValueError(f"未知归档类型：{dep.archive}")


def _record(cfg, dep: Dep, origin: str) -> None:
    data = load_manifest(cfg)
    data[dep.name] = {"origin": origin, "local": str(dep.local), "oss_key": dep.oss_key}
    save_manifest(cfg, data)


def status(cfg, deps: list[Dep]) -> list[dict]:
    """给健康检查/启动日志用的依赖状态。"""
    out = []
    store = cfg.store if getattr(cfg, "use_oss", False) else None
    for dep in deps:
        row = {"name": dep.name, "local": dep.local.exists(), "sources": len(dep.sources)}
        if store is not None:
            try:
                row["oss"] = store.stat(dep.oss_key) is not None
            except Exception:
                row["oss"] = False
        out.append(row)
    return out
