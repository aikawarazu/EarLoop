"""发布 release / 管理 OSS 历史资源 / GC 的命令行工具。

用法（仓库根目录；凭据由 .env 自动加载）：
    python backend/publish-release.py --all                 # 发布全部系列（幂等）
    python backend/publish-release.py <sid> [...]           # 发布指定系列
    python backend/publish-release.py --all --dry-run       # 只看会生成什么
    python backend/publish-release.py --all --delete-flat   # 迁移后删除旧 flat 对象
    python backend/publish-release.py --all --prune-local   # 清理本地未被引用的文件
    python backend/publish-release.py --gc                  # 对所有系列执行 GC
    python backend/publish-release.py --gc --sid <sid> --grace-seconds 0
    python backend/publish-release.py --inventory [--sid]   # 查看 OSS 占用
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.hub import appconfig, catalog, release, storage  # noqa: E402
from backend.hub.config import Config  # noqa: E402
from backend.hub.dotenv import load_env  # noqa: E402


def _human(n: int) -> str:
    n = float(n or 0)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024:
            return f"{n:.1f}{unit}"
        n /= 1024
    return f"{n:.1f}PB"


def _all_sids(cfg) -> list[str]:
    if getattr(cfg, "use_oss", False):
        doc = catalog.load(cfg)
        return sorted((doc.get("series") or {}).keys())
    return []


def _local_sids(cfg) -> list[str]:
    try:
        from backend.hub import store
        cfg.courses.mkdir(parents=True, exist_ok=True)
        return [p.name for p in sorted(cfg.courses.iterdir())
                if p.is_dir() and (p / "series.json").is_file()]
    except Exception:
        return []


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="发布课程 release 到 OSS 并管理历史资源")
    ap.add_argument("sids", nargs="*", help="要操作的系列 id（留空配合 --all）")
    ap.add_argument("--all", action="store_true", help="操作本地全部系列")
    ap.add_argument("--data", default=str(ROOT / "data"), help="数据目录")
    ap.add_argument("--config", default="", help="产品配置文件")
    ap.add_argument("--profile", default="", help="部署 profile")
    ap.add_argument("--dry-run", action="store_true", help="只预览，不写 OSS/不删除")
    ap.add_argument("--no-gc", action="store_true", help="发布后不执行 GC")
    ap.add_argument("--no-sources", action="store_true", help="不保留原始源音频")
    ap.add_argument("--retention", type=int, default=None, help="每系列保留 release 数")
    ap.add_argument("--grace-seconds", type=int, default=None, help="GC 宽限期（秒）")
    ap.add_argument("--gc", action="store_true", help="执行 GC（清理旧 release/未引用对象）")
    ap.add_argument("--inventory", action="store_true", help="查看 OSS 资源占用")
    ap.add_argument("--delete-flat", action="store_true",
                    help="发布成功后删除旧 flat 布局对象（释放历史占用）")
    ap.add_argument("--prune-local", action="store_true",
                    help="清理本地工作目录未被引用的文件")
    args = ap.parse_args(argv)

    load_env()
    conf = appconfig.load(args.config or None, args.profile or None)
    cfg = Config(data=Path(args.data), app=conf)

    if not getattr(cfg, "use_oss", False):
        print("错误：未配置 OSS（检查 .env 的 OSS_* 变量），无法进行 release/GC 操作。",
              file=sys.stderr)
        return 2
    backend = cfg.store
    backend.ensure_bucket()
    print("后端：", json.dumps(storage.describe(backend), ensure_ascii=False))

    if args.inventory:
        sids = [args.sids[0]] if args.sids else (_all_sids(cfg) or _local_sids(cfg))
        for sid in sids:
            inv = release.release_inventory(cfg, sid)
            print(f"\n[{sid}] releases={len(inv['releases'])} "
                  f"assets={inv['assets']['count']}({_human(inv['assets']['bytes'])}) "
                  f"sources={inv['sources']['count']}({_human(inv['sources']['bytes'])}) "
                  f"legacyFlat={inv['legacyFlat']['count']}({_human(inv['legacyFlat']['bytes'])})")
            for r in inv["releases"]:
                print(f"   release {r['releaseId']}  {r['objects']} obj  {_human(r['bytes'])}")
        return 0

    if args.gc:
        if args.sids:
            results = [release.gc_series(cfg, sid, retention=args.retention,
                                         grace_seconds=args.grace_seconds,
                                         dry_run=args.dry_run) for sid in args.sids]
            print(json.dumps(results, ensure_ascii=False, indent=2, default=str))
        else:
            res = release.gc_all(cfg, retention=args.retention,
                                 grace_seconds=args.grace_seconds, dry_run=args.dry_run)
            print(json.dumps(res, ensure_ascii=False, indent=2, default=str))
        return 0

    sids = list(args.sids)
    if args.all:
        sids = _local_sids(cfg)
        if not sids:
            sids = _all_sids(cfg)
    if not sids:
        print("没有要发布的系列（用 --all 或指定 sid）。", file=sys.stderr)
        return 2

    rc = 0
    for sid in sids:
        try:
            res = release.publish_series(
                cfg, sid,
                keep_sources=False if args.no_sources else None,
                dry_run=args.dry_run,
                gc=not args.no_gc,
                gc_grace=args.grace_seconds,
                retention=args.retention,
            )
        except FileNotFoundError:
            print(f"[失败] {sid}: 本地系列不存在", file=sys.stderr)
            rc = 1
            continue
        except release.PublishError as exc:
            print(f"[失败] {sid}: {exc}", file=sys.stderr)
            rc = 1
            continue
        changed = res.get("changed")
        print(f"[发布] {sid}: changed={changed} release={res.get('releaseId')} "
              f"units={res.get('units')} assets={res.get('assets')} sources={res.get('sources')} "
              f"entry={res.get('entryUrl')}")
        if args.delete_flat:
            flat = release.cleanup_legacy_flat(cfg, sid, dry_run=args.dry_run)
            print(f"       清理旧 flat：{flat['legacyKeys']} 个对象（{_human(flat['legacyBytes'])}）")
            if flat.get("errors"):
                print("       errors:", flat["errors"][:3], file=sys.stderr)
                rc = 1
        if args.prune_local:
            pr = release.prune_local_orphans(cfg, sid, dry_run=args.dry_run)
            print(f"       清理本地未引用：{pr['removed']} 个文件（{_human(pr['freedBytes'])}）")
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
