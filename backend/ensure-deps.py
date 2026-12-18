"""确保 ASR/ffmpeg 运行依赖就绪（本地 → OSS 缓存 → 多官方源 → 回传 OSS）。

目标：别人准备好 OSS 后，拉下代码执行本脚本（或首次启动自动触发）即可补齐依赖；
没配 OSS 时直接从官方源下载到本地。依赖的下载源可配置，预置多个以防单一源不可达。

用法（仓库根目录）：
    python backend/ensure-deps.py --list              # 列出依赖与状态
    python backend/ensure-deps.py ffmpeg              # 只补 ffmpeg
    python backend/ensure-deps.py whisper:small.en    # 补某个 Whisper 模型归档
    python backend/ensure-deps.py --all               # 补全部已声明依赖
    python backend/ensure-deps.py --all --upload-only # 把本地已有依赖打包回传 OSS

说明：
  - Whisper/FunASR 模型的本地加载路径仍由 lrc-studio/engine/env.py 探测；
    这里缓存的是「模型归档包」，下载后解到配置的 local 目录。
  - 真正的大模型（hf-cache 3.5GB）建议用 --upload-only 从已有环境回传一次，
    之后其它机器直接从 OSS 拉，不再走公网。
  - 凭据只从环境变量 OSS_* / S3_* 读取。
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.hub import appconfig, deps, storage  # noqa: E402
from backend.hub.config import Config  # noqa: E402

TOOLCHAIN = ROOT / ".toolchain"

# 预置多下载源：国内镜像优先，官方源回退。可在 lingua.config.json 的
# deps.sources 里覆盖同名依赖的源列表。
DEFAULT_SOURCES: dict[str, list[str]] = {
    # ffmpeg 静态包：镜像优先（按平台选择），官方回退。
    "ffmpeg": [
        "https://registry.npmmirror.com/-/binary/ffmpeg-static/5.2.0/ffmpeg-win64.zip",
        "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip",
    ],
}

WHISPER_MODELS = (
    "tiny.en", "base.en", "small.en", "medium.en",
    "tiny", "base", "small", "medium", "large-v3",
)


def whisper_sources(model: str) -> list[str]:
    """HuggingFace 模型文件多源：hf-mirror 优先，官方回退。"""
    fn = f"model.bin"
    base = f"Systran/faster-whisper-{model}/resolve/main/{fn}"
    return [
        f"https://hf-mirror.com/{base}",
        f"https://huggingface.co/{base}",
    ]


def build_deps(conf: dict) -> list[deps.Dep]:
    custom = (conf.get("deps") or {}).get("sources") or {}
    out: list[deps.Dep] = []

    ffmpeg_sources = custom.get("ffmpeg") or DEFAULT_SOURCES["ffmpeg"]
    out.append(deps.Dep(
        name="ffmpeg",
        local=TOOLCHAIN / "ffmpeg" / ("ffmpeg.exe" if os.name == "nt" else "ffmpeg"),
        sources=ffmpeg_sources,
    ))

    for model in WHISPER_MODELS:
        local_dir = TOOLCHAIN / "hf-cache" / f"models--Systran--faster-whisper-{model}"
        out.append(deps.Dep(
            name=f"whisper:{model}",
            local=local_dir,
            sources=custom.get(f"whisper:{model}") or whisper_sources(model),
            archive="",
        ))
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="补齐 ASR/ffmpeg 运行依赖")
    ap.add_argument("names", nargs="*", help="依赖名，如 ffmpeg / whisper:small.en")
    ap.add_argument("--list", action="store_true", help="列出依赖与状态")
    ap.add_argument("--all", action="store_true", help="处理全部已声明依赖")
    ap.add_argument("--upload-only", action="store_true",
                    help="不下载，仅把本地已存在的依赖回传 OSS")
    ap.add_argument("--config", default="", help="产品配置文件")
    ap.add_argument("--profile", default="", help="部署 profile")
    args = ap.parse_args(argv)

    from backend.hub.dotenv import load_env
    load_env()  # 加载仓库根 .env（OSS 凭据等本地环境变量，不入库）
    conf = appconfig.load(args.config or None, args.profile or None)
    cfg = Config(data=ROOT / "data", app=conf)
    all_deps = build_deps(conf)

    if args.list:
        for row in deps.status(cfg, all_deps):
            mark = "本地有" if row["local"] else "本地无"
            oss = " / OSS有" if row.get("oss") else ""
            print(f"  {row['name']:<24} {mark}{oss}（源 {row['sources']} 个）")
        return 0

    selected = [d for d in all_deps if d.name in args.names]
    if args.all:
        selected = all_deps
    if not selected:
        print("请指定依赖名，或用 --all / --list。", file=sys.stderr)
        return 2

    rc = 0
    for dep in selected:
        if args.upload_only:
            if not dep.local.exists():
                print(f"[跳过] {dep.name}：本地不存在")
                continue
            store = cfg.store
            if not cfg.use_oss:
                print("[错误] --upload-only 需要 OSS 配置。", file=sys.stderr)
                return 2
            try:
                store.write_file(dep.oss_key, dep.local)
                print(f"[上传] {dep.name} -> {dep.oss_key}")
            except Exception as exc:
                print(f"[失败] {dep.name}: {exc}", file=sys.stderr)
                rc = 1
            continue
        try:
            path, origin = deps.ensure(cfg, dep)
            print(f"[就绪] {dep.name}: {path}（来源 {origin}）")
        except Exception as exc:
            print(f"[失败] {dep.name}: {exc}", file=sys.stderr)
            rc = 1
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
