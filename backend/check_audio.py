"""审计音频定位精度：客户端只该播样本表精确的音频。

MP3 的 Xing 目录只有 100 个 8 位刻度（5 MB 文件每格 ≈1.6 s），
Media3 / 浏览器的 seek 会偏早 0.2–2.3 s；句间常只有 20 ms，
偏一点就落到上一句尾巴。所以每首 MP3 都要有同目录的 `<名>.exact.m4a`。

用法（仓库根目录）：
    python backend/check_audio.py          # 只检查，有缺失退出码 1
    python backend/check_audio.py --fix    # 缺副本的立刻转（串行，占 CPU）
    python backend/check_audio.py --all    # 连 media/ 里没被单元引用的 mp3 也查
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.hub import seekfix, store  # noqa: E402
from backend.hub.config import Config  # noqa: E402


def _tracks(sd: Path):
    """按单元列出本地音轨：(uid, track_id, 源文件)。"""
    for f in sorted((sd / "episodes").glob("*.json")):
        unit = store.read_json(f)
        if not isinstance(unit, dict):
            continue
        for track in unit.get("audio") or []:
            if (track.get("kind") or "audio") != "audio":
                continue
            url = str(track.get("url") or "")
            if not url.lower().endswith(".mp3") or "://" in url:
                continue
            src = (sd / url).resolve()
            try:
                src.relative_to(sd.resolve())
            except ValueError:
                continue
            yield str(unit.get("id") or f.stem), str(track.get("id") or "t-audio"), src


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="检查/修复音频定位精度")
    ap.add_argument("--fix", action="store_true", help="缺精确副本的立刻转换")
    ap.add_argument("--all", action="store_true", help="连未被引用的 media/*.mp3 也查")
    args = ap.parse_args(argv)

    cfg = Config.from_args([])
    rows = []
    for sd in store.list_series_dirs(cfg):
        tracks = list(_tracks(sd))
        missing = [t for t in tracks if seekfix.ready(t[2]) is None]
        rows.append((sd.name, tracks, missing))
        if args.all:
            seen = {t[2] for t in tracks}
            extra = [p for p in (sd / "media").glob("*.mp3")
                     if p.resolve() not in seen and seekfix.ready(p) is None]
            if extra:
                rows[-1] = (sd.name, tracks, missing + [("-", "-", p) for p in extra])

    total = sum(len(t) for _, t, _ in rows)
    bad = sum(len(m) for _, _, m in rows)
    for sid, tracks, missing in rows:
        print(f"{sid:24s} 音轨 {len(tracks):4d}  精确 {len(tracks) - len(missing):4d}  缺 {len(missing):3d}")
    for sid, _, missing in rows:
        for uid, tid, src in missing[:10]:
            print(f"  缺 {sid}/{uid}/{tid}: {src.name}")
        if len(missing) > 10:
            print(f"  ... 还有 {len(missing) - 10} 条")
    print(f"合计 {total} 条，缺 {bad}")

    if bad and args.fix:
        ok = 0
        for _, _, missing in rows:
            for _, _, src in missing:
                if seekfix.build(src):
                    ok += 1
        print(f"已补 {ok}/{bad}")
        bad -= ok

    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
