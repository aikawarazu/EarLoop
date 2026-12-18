"""把本地 data/courses 全量迁移到 OSS（课程资源上云）。

真相在 OSS，本地 data/courses 变成可丢弃的工作视图。迁移基于 manifest 增量：
跳过内容未变的对象，因此可反复执行（断点续传）；对象键与目录同构
（courses/<sid>/...），开启 Versioning 后覆盖写也能回溯。

用法（仓库根目录）：
    # 0. 凭据放仓库根 .env（已 gitignore，推荐）或导出环境变量（AK/SK 不入库）
    #    OSS_ENDPOINT / OSS_BUCKET / OSS_ACCESS_KEY_ID / OSS_SECRET_ACCESS_KEY / OSS_REGION

    python backend/migrate-to-oss.py --dry-run     # 只看要传什么，不写 OSS
    python backend/migrate-to-oss.py               # 全量上传（需二次确认）
    python backend/migrate-to-oss.py --yes         # 自动确认（CI/自动化）
    python backend/migrate-to-oss.py --verify      # 只校验本地每个文件在 OSS 上都命中
    python backend/migrate-to-oss.py --no-delete   # 不删除 OSS 上本地已没有的对象

说明：凭据只从环境变量 / .env 读取；endpoint/bucket 也可由 lingua.config.json 的 oss 段提供。
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.hub import coursesync, storage  # noqa: E402
from backend.hub.config import Config  # noqa: E402


def _human(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return f"{n:.1f}{unit}"
        n /= 1024
    return f"{n:.1f}TB"


def _describe(cfg) -> dict:
    return storage.describe(cfg.store)


def cmd_dry_run(cfg) -> int:
    local = coursesync._local_files(cfg)
    manifest = coursesync._load_manifest(cfg)
    todo = [(k, st) for k, st in sorted(local.items()) if coursesync._changed(st, manifest.get(k))]
    total = sum(st.st_size for _, st in todo)
    print(f"[dry-run] 本地课程文件 {len(local)} 个，待上传 {len(todo)} 个（{_human(total)}）")
    print(f"[dry-run] 后端：{_describe(cfg)}")
    for key, st in todo[:30]:
        print(f"  {_human(st.st_size):>9}  {key}")
    if len(todo) > 30:
        print(f"  ... 还有 {len(todo) - 30} 个")
    return 0


def cmd_migrate(cfg, *, delete_remote: bool, assume_yes: bool = False) -> int:
    desc = _describe(cfg)
    if desc.get("backend") != "oss":
        print("错误：未检测到 OSS 配置（OSS_ENDPOINT/OSS_BUCKET/AK/SK），拒绝迁移到本地后端。", file=sys.stderr)
        return 2
    local = coursesync._local_files(cfg)
    print(f"后端：{desc['endpoint']} / {desc['bucket']}（versioning={desc.get('versioning')}）")
    print(f"本地课程文件 {len(local)} 个，总计 {_human(sum(s.st_size for s in local.values()))}")
    if not assume_yes:
        answer = input("确认把这些文件上传到上述 OSS bucket？输入 yes 继续：").strip().lower()
        if answer != "yes":
            print("已取消。")
            return 1

    t0 = time.time()
    # 先确保 bucket 与版本管理就绪
    cfg.store.ensure_bucket()
    result = coursesync.push(cfg, delete_remote=delete_remote)
    print(f"\n完成：上传 {result.pushed}，删除远端 {result.deleted}，"
          f"跳过未变 {result.skipped}，耗时 {time.time() - t0:.1f}s")
    if result.errors:
        print(f"有 {len(result.errors)} 个错误：", file=sys.stderr)
        for err in result.errors[:20]:
            print(f"  - {err}", file=sys.stderr)
        return 3
    return 0


def cmd_verify(cfg) -> int:
    if not cfg.use_oss:
        print("错误：未检测到 OSS 配置。", file=sys.stderr)
        return 2
    local = coursesync._local_files(cfg)
    missing = []
    size_bad = []
    for key, st in local.items():
        try:
            info = cfg.store.stat(key)
            if info is None or info.size != int(st.st_size):
                size_bad.append((key, st.st_size, info.size if info else -1))
        except storage.KeyNotFound:
            missing.append(key)
    print(f"校验 {len(local)} 个本地文件：缺失 {len(missing)}，大小不符 {len(size_bad)}")
    for key in missing[:20]:
        print(f"  缺失  {key}")
    for key, a, b in size_bad[:20]:
        print(f"  大小不符  {key}（本地 {a} / OSS {b}）")
    return 1 if (missing or size_bad) else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="把本地课程资源迁移到 OSS")
    ap.add_argument("--data", default=str(ROOT / "data"), help="数据目录")
    ap.add_argument("--config", default="", help="产品配置文件")
    ap.add_argument("--profile", default="", help="部署 profile")
    ap.add_argument("--dry-run", action="store_true", help="只列出待上传，不写 OSS")
    ap.add_argument("--verify", action="store_true", help="只校验本地文件是否都在 OSS 上")
    ap.add_argument("--no-delete", action="store_true", help="不删除 OSS 上本地已不存在的文件")
    ap.add_argument("--yes", action="store_true", help="跳过交互确认（自动化/CI 用）")
    args = ap.parse_args(argv)

    from backend.hub import appconfig
    from backend.hub.dotenv import load_env
    load_env()  # 加载仓库根 .env（OSS 凭据等本地环境变量，不入库）
    conf = appconfig.load(args.config or None, args.profile or None)
    cfg = Config(data=Path(args.data), app=conf)
    if args.dry_run:
        return cmd_dry_run(cfg)
    if args.verify:
        return cmd_verify(cfg)
    return cmd_migrate(cfg, delete_remote=not args.no_delete, assume_yes=args.yes)


if __name__ == "__main__":
    raise SystemExit(main())
