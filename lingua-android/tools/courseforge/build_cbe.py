#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""CBE 全量课程包构建器：下载整个频道 -> Whisper 逐句对齐 -> 打包成离线课程包。

分阶段执行、每步都可断点续跑（已下载的 mp3、已生成的 lrc 都会跳过）：

  python build_cbe.py --work OUT --stage download
  python build_cbe.py --work OUT --stage align --model base.en
  python build_cbe.py --work OUT --stage pack --zip

目录布局：
  OUT/episodes/001.mp3 ...   原始音频（下载缓存）
  OUT/lrc/001.lrc ...        逐句 LRC（对齐缓存）
  OUT/durations.json         每集时长（秒）
  OUT/meta.json              剧集标题等元数据
  OUT/pack/                  课程包目录（course.json / media / subtitles / content）
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import forge  # noqa: E402

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

CBE_ISBN = "wkWmrjP1P5xMu1gVp6oiVD"


def load_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def save_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


# --------------------------------------------------------------------------- 下载

def stage_download(work: Path, isbn: str, limit: int) -> int:
    episodes = forge.feiyan_episodes(isbn, limit)
    if not episodes:
        print("没有取到剧集", file=sys.stderr)
        return 1
    incoming = work / "episodes"
    incoming.mkdir(parents=True, exist_ok=True)
    meta = load_json(work / "meta.json", {})
    meta.update({"isbn": isbn, "total": len(episodes)})

    ok = skip = fail = 0
    for i, ep in enumerate(episodes, 1):
        dest = incoming / f"{i:03d}.mp3"
        meta.setdefault("titles", {})[f"{i:03d}"] = str(ep.get("name") or "").strip()
        if dest.exists() and dest.stat().st_size > 4096:
            skip += 1
            continue
        try:
            key = ep.get("unique_key")
            signed = forge.http_get(f"{forge.FEIYAN_API}/episodes/play_auth/key/{key}", timeout=20).strip()
            if not signed.startswith("http"):
                raise RuntimeError(f"未拿到播放地址：{signed[:80]}")
            forge.download(signed, dest)
            ok += 1
            print(f"  [{i}/{len(episodes)}] {dest.stat().st_size // 1024} KB  {meta['titles'][f'{i:03d}'][:50]}")
        except Exception as e:
            fail += 1
            print(f"  [{i}/{len(episodes)}] 下载失败：{str(e)[:140]}", file=sys.stderr)
        save_json(work / "meta.json", meta)
    save_json(work / "meta.json", meta)
    print(f"下载完成：新增 {ok} / 跳过 {skip} / 失败 {fail}")
    return 0 if fail == 0 else 1


# --------------------------------------------------------------------------- 对齐

def parse_lrc(path: Path) -> list[tuple[float, float, str]]:
    return forge.align_srt(path) if path.suffix.lower() == ".lrc" else []


def media_duration(path: Path) -> float:
    """音频时长（秒）：用 av 读容器头，不整段解码。"""
    try:
        import av
        with av.open(str(path)) as c:
            if c.duration and av.time_base:
                return round(float(c.duration) / av.time_base, 2)
    except Exception:
        pass
    try:
        r = forge.run([forge.ffmpeg_bin(), "-i", str(path)])
        for line in r.stderr.splitlines():
            if "Duration:" in line:
                hms = line.split("Duration:")[1].split(",")[0].strip().split(":")
                return round(int(hms[0]) * 3600 + int(hms[1]) * 60 + float(hms[2]), 2)
    except Exception:
        pass
    return 0.0


def stage_align(work: Path, model_name: str, lang: str,
                shard: tuple[int, int] = (0, 1), threads: int = 0,
                only: set[str] | None = None) -> int:
    from faster_whisper import WhisperModel

    incoming = work / "episodes"
    audio_files = sorted(f for f in incoming.glob("*.mp3"))
    if only:
        audio_files = [f for f in audio_files if f.stem in only]
    if not audio_files:
        print("还没有下载好的音频，先跑 --stage download", file=sys.stderr)
        return 1
    lrc_dir = work / "lrc"
    lrc_dir.mkdir(parents=True, exist_ok=True)
    durations = load_json(work / "durations.json", {})
    tmp = work / f"_work{shard[0]}" if shard[1] > 1 else work / "_work"
    tmp.mkdir(parents=True, exist_ok=True)

    started = time.time()
    tag = f"[分片 {shard[0]}/{shard[1]}] " if shard[1] > 1 else ""
    print(f"{tag}加载模型 {model_name} ...")
    model = WhisperModel(model_name, device="cpu", compute_type="int8",
                         cpu_threads=threads, download_root=str(forge.HF_HOME))
    print(f"{tag}模型就绪（{time.time() - started:.1f}s），共 {len(audio_files)} 集待处理")

    done = skip = fail = 0
    for idx, audio in enumerate(audio_files, 1):
        if shard[1] > 1 and (idx - 1) % shard[1] != shard[0]:
            continue
        stem = audio.stem
        lrc_path = lrc_dir / f"{stem}.lrc"
        if lrc_path.exists() and lrc_path.stat().st_size > 8:
            skip += 1
            continue
        t0 = time.time()
        try:
            wav = forge.to_wav(audio, tmp / f"{stem}.wav")
            segments, _info = model.transcribe(
                str(wav), language=lang or None, vad_filter=True, beam_size=5
            )
            rows = [(s.start, s.end, s.text.strip()) for s in segments if s.text.strip()]
            if not rows:
                raise RuntimeError("没有识别出任何句子")
            lrc_path.write_text(forge.rows_to_lrc(rows), encoding="utf-8")
            durations[stem] = round(forge.wav_duration(wav), 2)
            save_json(work / "durations.json", durations)
            wav.unlink(missing_ok=True)
            done += 1
            elapsed = time.time() - t0
            total_elapsed = time.time() - started
            eta = total_elapsed / done * (len(audio_files) - skip - done)
            print(f"  [{idx}/{len(audio_files)}] {stem} {len(rows)} 句 / "
                  f"{durations[stem]:.0f}s 用时 {elapsed:.1f}s  预计剩余 {eta / 60:.0f} 分钟")
        except Exception as e:
            fail += 1
            print(f"  [{idx}/{len(audio_files)}] {stem} 对齐失败：{str(e)[:160]}", file=sys.stderr)

    print(f"对齐完成：新增 {done} / 跳过 {skip} / 失败 {fail}　总耗时 {(time.time() - started) / 60:.1f} 分钟")
    return 0 if fail == 0 else 1


# --------------------------------------------------------------------------- 打包

def stage_pack(work: Path, title: str, course_id: str, zip_path: str | None) -> int:
    incoming = work / "episodes"
    lrc_dir = work / "lrc"
    audio_files = sorted(incoming.glob("*.mp3"))
    durations = load_json(work / "durations.json", {})
    meta = load_json(work / "meta.json", {})
    titles = meta.get("titles", {})

    audios, rows_list, durs, names = [], [], [], []
    missing = []
    for audio in audio_files:
        lrc = lrc_dir / f"{audio.stem}.lrc"
        if not lrc.exists():
            missing.append(audio.stem)
            continue
        rows = parse_lrc(lrc)
        if not rows:
            missing.append(audio.stem)
            continue
        dur = durations.get(audio.stem)
        if not dur:
            # durations.json 可能被多进程并发写覆盖，缺的现从音频里读
            dur = media_duration(audio)
            if dur:
                durations[audio.stem] = dur
            else:
                dur = max(r[1] for r in rows) if rows else 0.0
        audios.append(audio)
        rows_list.append(rows)
        durs.append(dur)
        names.append(titles.get(audio.stem) or audio.stem)

    if missing:
        print(f"还有 {len(missing)} 集没对齐好，先补齐再打包：{', '.join(missing[:10])}", file=sys.stderr)
        return 1
    if not audios:
        print("没有可打包的剧集", file=sys.stderr)
        return 1

    out = work / "pack"
    args = argparse.Namespace(
        backend="whisper",
        zh="",
        id=course_id,
        title=title,
        lang="en",
        zip=zip_path if zip_path else False,
        source_note=(
            "音频来自 feiyanpod.com 公开接口，仅个人学习使用，请勿再分发；"
            "版权归 Coffee Break Languages / Radio Lingua。逐句字幕由本地 Whisper 自动对齐生成，可能有识别误差。"
        ),
    )
    return forge.build_pack(audios, rows_list, durs, args, out, titles=names)


# --------------------------------------------------------------------------- 入口

def main() -> int:
    ap = argparse.ArgumentParser(description="CBE 全量课程包构建")
    ap.add_argument("--work", required=True, help="工作目录")
    ap.add_argument("--stage", choices=["download", "align", "pack", "all"], default="all")
    ap.add_argument("--isbn", default=CBE_ISBN)
    ap.add_argument("--limit", type=int, default=98)
    ap.add_argument("--model", default="base.en")
    ap.add_argument("--lang", default="en")
    ap.add_argument("--title", default="Coffee Break English（全集自动对齐）")
    ap.add_argument("--id", default="cbe")
    ap.add_argument("--zip", default="", help="zip 输出路径；留空则用 <work>/pack.zip")
    ap.add_argument("--shard", default="0/1", help="分片 K/N，把剧集按序号轮转分给 N 个进程")
    ap.add_argument("--threads", type=int, default=0, help="ctranslate2 线程数；0 为自动")
    ap.add_argument("--only", default="", help="只处理这些集号，逗号分隔，如 082,084,086")
    a = ap.parse_args()

    try:
        k, n = (int(x) for x in a.shard.split("/"))
        if n < 1 or not (0 <= k < n):
            raise ValueError
    except Exception:
        print(f"--shard 格式应为 K/N 且 0<=K<N，收到：{a.shard}", file=sys.stderr)
        return 2

    work = Path(a.work)
    work.mkdir(parents=True, exist_ok=True)
    if a.stage in ("download", "all"):
        if stage_download(work, a.isbn, a.limit) != 0 and a.stage == "download":
            return 1
    if a.stage in ("align", "all"):
        only = {s.strip() for s in a.only.split(",") if s.strip()} or None
        if stage_align(work, a.model, a.lang, (k, n), a.threads, only) != 0 and a.stage == "align":
            return 1
    if a.stage in ("pack", "all"):
        return stage_pack(work, a.title, a.id, a.zip or str(work / "pack.zip"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
