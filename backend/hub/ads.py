"""AI 去广告：让模型在逐句字幕里标出广告段，再用 ffmpeg 剪掉并重排时间轴。

流程分两步，可以分开调用：
  detect_unit_ads  只识别，返回 {segments} 给管理台预览；
  cut_unit_ads     按选中段剪媒体、删广告句、平移剩余字幕、重映射教材里的 seg 下标。

设计取舍：
- 不改变课程包结构，剪完仍是普通音视频 + LRC，所有客户端直接可播；
- 原文件留在 media/ 里不删（只是不再被引用），误剪时还能手工找回；
- 单轨单元才允许剪。多轨（讲解视频 + 原声）时长不一定对齐，硬剪会不同步。
"""
from __future__ import annotations

import json
import re
import shutil
import uuid
from pathlib import Path
from urllib.parse import urlparse

from lrcstudio.engine.ai import chat, load_config, resolve_model
from lrcstudio.engine.align import ffmpeg_bin, probe_duration, run as ff_run
from lrcstudio.engine.lrc import Sentence
from lrcstudio.engine.pack import mime_of

from . import store

CHUNK_SEGMENTS = 120
MIN_ADS_SEC = 2.0
MAX_REMOVE_RATIO = 0.6
MAX_WARNINGS = 40
AD_KINDS = ("sponsor", "promo", "selfpromo", "intro", "outro", "ad")

SYSTEM = """你是播客/课程音频的广告剪辑师。根据逐句字幕，找出其中真正的广告内容。

广告类型（kind）：
- sponsor：付费赞助口播、优惠码、促销（"this episode is brought to you by…"）。
- promo：商业广告、付费推广插入。
- selfpromo：推广自家节目、课程、网站、速查表、视频版、社群，以及订阅/评论引导。
  例如 "look out for our related Coffee Break English lesson"、
  "check out our free cheat sheet in the description" 都属于 selfpromo。
- intro：片头广告或片头推广。
- outro：片尾广告或片尾推广。
- ad：其他在推销商品、服务或自家内容，但无法归入以上类型的段落。

不要标记：节目正常开场、课程正文、例句、版权声明或制作人员名单
（除非名单本身就在推销商品/服务）。

硬性要求：
- 只输出一个 JSON 对象，不要 Markdown，不要解释。
- 格式：{"ads":[{"from": 起始句号, "to": 结束句号, "kind": "sponsor|promo|selfpromo|intro|outro|ad", "reason": "一句话理由"}]}
- from / to 必须是给定范围内的整数句号，to 可以等于 from；没有广告就返回 {"ads": []}。
- 不要漏掉明确在推销的段落，也不要把正常课程内容标成广告。"""


def ad_kinds(value=None) -> list[str]:
    """本次要剪的广告类型；未指定时读 ai_config.json 的 adsKinds。"""
    raw = value if isinstance(value, (list, tuple, set)) else load_config().get("adsKinds")
    if not isinstance(raw, (list, tuple, set)) or not raw:
        return list(AD_KINDS)
    picked = [k for k in AD_KINDS if k in raw]
    return picked or list(AD_KINDS)


def _ai_cfg(model: str | None) -> dict:
    cfg = load_config()
    name = str(model or "").strip()
    if name:
        cfg["model"] = name
    return cfg


def _model_name(cfg: dict) -> str:
    try:
        return resolve_model(cfg)
    except Exception:
        return str(cfg.get("model") or "")


def _chunks(rows: list[Sentence]) -> list[tuple[int, int]]:
    """按句号切块，返回 [start, end) 半开区间。"""
    out: list[tuple[int, int]] = []
    for start in range(0, len(rows), CHUNK_SEGMENTS):
        out.append((start, min(len(rows), start + CHUNK_SEGMENTS)))
    return out


def _mmss(sec: float) -> str:
    sec = max(0, float(sec or 0))
    m = int(sec // 60)
    return f"{m:02d}:{int(sec % 60):02d}"


def _prompt(rows: list[Sentence], lo: int, hi: int) -> str:
    lines = [f"范围：句号 {lo} 到 {hi - 1}（含）。"]
    for i in range(lo, hi):
        s = rows[i]
        text = (s.en or "").strip()
        zh = (s.zh or "").strip()
        if zh:
            text = f"{text} | {zh}" if text else zh
        if not text:
            continue
        lines.append(f"[{i}] [{_mmss(s.start)}] {text}")
    return "\n".join(lines)


def _json_object(text: str) -> dict:
    raw = (text or "").strip()
    fence = re.search(r"```(?:json)?\s*(.*?)```", raw, re.S)
    if fence:
        raw = fence.group(1).strip()
    start, end = raw.find("{"), raw.rfind("}")
    if start >= 0 and end > start:
        raw = raw[start:end + 1]
    try:
        data = json.loads(raw)
    except Exception as exc:
        raise RuntimeError(f"模型没有返回 JSON：{str(text)[:160]}") from exc
    if not isinstance(data, dict):
        raise RuntimeError("模型返回的不是 JSON 对象")
    return data


def _parse_items(items, lo: int, hi: int, warnings: list[str]) -> list[dict]:
    out: list[dict] = []
    for it in items or []:
        if not isinstance(it, dict):
            continue
        a = it.get("from", it.get("start", it.get("i")))
        b = it.get("to", it.get("end", a))
        if isinstance(a, list) and len(a) == 2:
            a, b = a[0], a[1]
        try:
            a, b = int(a), int(b)
        except (TypeError, ValueError):
            warnings.append("丢弃广告段：句号不是整数")
            continue
        if a > b:
            a, b = b, a
        if b < lo or a >= hi:
            continue
        a = max(lo, a)
        b = min(hi - 1, b)
        kind = str(it.get("kind") or "ad")
        if kind not in ("sponsor", "promo", "selfpromo", "outro", "intro", "ad"):
            kind = "ad"
        out.append({"from": a, "to": b, "kind": kind,
                    "reason": str(it.get("reason") or "").strip()[:200]})
    return out


def _merge_ranges(items: list[dict]) -> list[dict]:
    items = sorted(items, key=lambda x: (x["from"], x["to"]))
    merged: list[dict] = []
    for it in items:
        if merged and it["from"] <= merged[-1]["to"] + 1:
            last = merged[-1]
            last["to"] = max(last["to"], it["to"])
            if it["reason"] and it["reason"] not in last["reason"]:
                last["reason"] = (last["reason"] + "；" + it["reason"]).strip("；")[:240]
            if last["kind"] != it["kind"]:
                last["kind"] = "ad"
        else:
            merged.append(dict(it))
    return merged


def _build_segments(rows: list[Sentence], ranges: list[dict], duration: float) -> list[dict]:
    n = len(rows)
    segments: list[dict] = []
    for r in ranges:
        a, b = r["from"], r["to"]
        if not (0 <= a <= b < n):
            continue
        start = max(0.0, float(rows[a].start or 0))
        if b + 1 < n:
            end = float(rows[b + 1].start or 0)
        else:
            end = max(duration, float(rows[b].end or 0))
        end = max(end, float(rows[b].end or 0))
        if end - start < MIN_ADS_SEC:
            continue
        preview = " ".join((s.en or "").strip() for s in rows[a:b + 1])[:180]
        segments.append({
            "from": a, "to": b,
            "start": round(start, 3), "end": round(end, 3),
            "duration": round(end - start, 3),
            "kind": r.get("kind") or "ad",
            "reason": r.get("reason") or "",
            "preview": preview,
        })
    return segments


def detect_unit_ads(cfg, sid: str, uid: str, *, pid: str = "main",
                    model: str | None = None, cancel=None,
                    on_progress=None, track_id: str | None = None) -> dict:
    unit, track, pack, rows, path = store.get_subtitle(cfg, sid, uid, pid, track_id=track_id)
    if not rows:
        raise RuntimeError("这个单元还没有字幕，无法识别广告")
    duration = float(unit.get("duration") or 0) or max(
        (float(s.end or s.start or 0) for s in rows), default=0.0)
    ai_cfg = _ai_cfg(model)
    chunks = _chunks(rows)
    warnings: list[str] = []
    items: list[dict] = []
    failed = 0
    for n, (lo, hi) in enumerate(chunks, 1):
        if cancel is not None and cancel.is_set():
            raise RuntimeError("已取消")
        if on_progress:
            on_progress((n - 1) / max(1, len(chunks)) * 100,
                        f"识别第 {n}/{len(chunks)} 段")
        try:
            data = _json_object(chat(ai_cfg, SYSTEM, _prompt(rows, lo, hi)))
            items.extend(_parse_items(data.get("ads"), lo, hi, warnings))
        except Exception as exc:
            failed += 1
            warnings.append(f"第 {n} 段识别失败：{exc}")
    if chunks and failed == len(chunks):
        raise RuntimeError("所有分段都识别失败：" + "；".join(warnings[:3]))
    ranges = _merge_ranges(items)
    segments = _build_segments(rows, ranges, duration)
    removed = round(sum(s["duration"] for s in segments), 3)
    too_much = bool(duration and removed > duration * MAX_REMOVE_RATIO)
    if on_progress:
        on_progress(100, "识别完成")
    return {
        "unitId": uid,
        "title": unit.get("title") or uid,
        "pid": pid,
        "model": _model_name(ai_cfg),
        "duration": round(duration, 3),
        "segments": segments,
        "removedSec": removed,
        "tooMuch": too_much,
        "warnings": warnings[:MAX_WARNINGS],
    }


def _merge_cuts(segments: list[dict], duration: float) -> list[tuple[float, float]]:
    cuts: list[tuple[float, float]] = []
    for s in segments or []:
        try:
            a = max(0.0, float(s.get("start") if s.get("start") is not None else 0))
            b = min(duration, float(s.get("end") if s.get("end") is not None else 0))
        except (TypeError, ValueError):
            continue
        if b - a >= 0.3:
            cuts.append((a, b))
    cuts.sort()
    merged: list[tuple[float, float]] = []
    for a, b in cuts:
        if merged and a <= merged[-1][1] + 0.05:
            merged[-1] = (merged[-1][0], max(merged[-1][1], b))
        else:
            merged.append((a, b))
    return merged


def _keep_ranges(cuts: list[tuple[float, float]], duration: float) -> list[tuple[float, float]]:
    keep: list[tuple[float, float]] = []
    cursor = 0.0
    for a, b in cuts:
        if a - cursor > 0.1:
            keep.append((cursor, a))
        cursor = max(cursor, b)
    if duration - cursor > 0.1:
        keep.append((cursor, duration))
    return keep


def _has_audio(path: Path) -> bool:
    try:
        r = ff_run([ffmpeg_bin(), "-hide_banner", "-i", str(path)])
    except Exception:
        return True
    return bool(re.search(r"Stream #\S+.*Audio:", r.stderr or ""))


def _cut_media(src: Path, dst: Path, keep: list[tuple[float, float]], video: bool) -> None:
    if not keep:
        raise RuntimeError("剪辑结果为空，已取消")
    filters: list[str] = []
    if video:
        has_audio = _has_audio(src)
        for i, (a, b) in enumerate(keep):
            filters.append(
                f"[0:v]trim=start={a:.3f}:end={b:.3f},setpts=PTS-STARTPTS[v{i}]")
            if has_audio:
                filters.append(
                    f"[0:a]atrim=start={a:.3f}:end={b:.3f},asetpts=PTS-STARTPTS[a{i}]")
        if has_audio:
            pads = "".join(f"[v{i}][a{i}]" for i in range(len(keep)))
            filters.append(f"{pads}concat=n={len(keep)}:v=1:a=1[vout][aout]")
            cmd = [ffmpeg_bin(), "-hide_banner", "-y", "-i", str(src),
                   "-filter_complex", ";".join(filters),
                   "-map", "[vout]", "-map", "[aout]",
                   "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
                   "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", str(dst)]
        else:
            pads = "".join(f"[v{i}]" for i in range(len(keep)))
            filters.append(f"{pads}concat=n={len(keep)}:v=1:a=0[vout]")
            cmd = [ffmpeg_bin(), "-hide_banner", "-y", "-i", str(src),
                   "-filter_complex", ";".join(filters),
                   "-map", "[vout]", "-c:v", "libx264", "-preset", "veryfast",
                   "-crf", "20", str(dst)]
    else:
        for i, (a, b) in enumerate(keep):
            filters.append(
                f"[0:a]atrim=start={a:.3f}:end={b:.3f},asetpts=PTS-STARTPTS[a{i}]")
        pads = "".join(f"[a{i}]" for i in range(len(keep)))
        filters.append(f"{pads}concat=n={len(keep)}:v=0:a=1[aout]")
        cmd = [ffmpeg_bin(), "-hide_banner", "-y", "-i", str(src),
               "-filter_complex", ";".join(filters),
               "-map", "[aout]", "-c:a", "libmp3lame", "-q:a", "2", str(dst)]
    r = ff_run(cmd)
    if r.returncode != 0 or not dst.is_file() or dst.stat().st_size < 1024:
        tail = (r.stderr or "")[-500:].replace("\n", " ")
        raise RuntimeError(f"ffmpeg 剪辑失败：{tail}")


def _remap_rows(rows: list[Sentence], cuts: list[tuple[float, float]]):
    kept: list[Sentence] = []
    keep_index: dict[int, int] = {}
    dropped = 0
    for i, s in enumerate(rows):
        start = float(s.start or 0)
        if any(a <= start < b for a, b in cuts):
            dropped += 1
            continue
        shift = sum(b - a for a, b in cuts if b <= start + 1e-6)
        keep_index[i] = len(kept)
        kept.append(Sentence(
            round(max(0.0, start - shift), 3),
            round(max(0.0, float(s.end or start) - shift), 3),
            s.en, s.zh,
        ))
    return kept, keep_index, dropped


def _remap_content(content: dict, rows: list[Sentence], keep_index: dict[int, int]) -> dict:
    if not isinstance(content, dict):
        return content
    for key in ("words", "phrases", "grammar", "patterns", "exercises",
                "questions", "quiz"):
        items = []
        for it in content.get(key) or []:
            if not isinstance(it, dict):
                continue
            seg = it.get("seg")
            if isinstance(seg, int):
                if seg not in keep_index:
                    continue
                item = dict(it)
                item["seg"] = keep_index[seg]
            else:
                # 没有 seg 的条目（例如独立的语法说明）原样保留
                item = it
            items.append(item)
        content[key] = items
    old_blocks = content.get("text") if isinstance(content.get("text"), list) else []
    titles = [b.get("title") or "" for b in old_blocks if isinstance(b, dict)]
    blocks = []
    for idx, i in enumerate(range(0, len(rows), 12)):
        blocks.append({
            "title": titles[idx] if idx < len(titles) else "",
            "lines": [
                {"en": s.en, "zh": s.zh, "seg": idx}
                for idx, s in enumerate(rows[i:i + 12], start=i)],
        })
    content["text"] = blocks
    meta = content.get("_meta")
    if isinstance(meta, dict):
        meta["sentenceCount"] = len(rows)
    return content


def _expand_segments(segments: list[dict], rows: list[Sentence],
                     duration: float) -> list[dict]:
    """允许调用方只给 from/to 句号；按行时间补出 start/end。"""
    out: list[dict] = []
    for raw in segments or []:
        if not isinstance(raw, dict):
            continue
        item = dict(raw)
        if item.get("start") is None and item.get("end") is None:
            try:
                a, b = int(item.get("from")), int(item.get("to"))
            except (TypeError, ValueError):
                continue
            if not (0 <= a <= b < len(rows)):
                continue
            item["start"] = float(rows[a].start or 0)
            item["end"] = (float(rows[b + 1].start or 0) if b + 1 < len(rows)
                           else max(duration, float(rows[b].end or 0)))
        out.append(item)
    return out


def cut_unit_ads(cfg, sid: str, uid: str, *, segments: list[dict] | None = None,
                 pid: str = "main", model: str | None = None, apply: bool = True,
                 cancel=None, on_progress=None, track_id: str | None = None) -> dict:
    unit, track, pack, rows, path = store.get_subtitle(cfg, sid, uid, pid, track_id=track_id)
    if not rows:
        raise RuntimeError("这个单元还没有字幕，无法去广告")
    duration = float(unit.get("duration") or 0) or max(
        (float(s.end or s.start or 0) for s in rows), default=0.0)
    if segments is None:
        segments = detect_unit_ads(cfg, sid, uid, pid=pid, model=model,
                                   cancel=cancel, on_progress=on_progress,
                                   track_id=track_id)["segments"]
    segments = _expand_segments(segments, rows, duration)
    cuts = _merge_cuts(segments, duration)
    if not cuts:
        return {"unitId": uid, "applied": False, "removedSec": 0.0,
                "segments": [], "before": len(rows), "after": len(rows),
                "duration": round(duration, 3), "warnings": ["没有识别到广告"],
                "model": ""}
    removed = round(sum(b - a for a, b in cuts), 3)
    if duration and removed > duration * MAX_REMOVE_RATIO:
        raise ValueError(
            f"识别出的广告占 {removed:.0f}s / 全长 {duration:.0f}s，超过 "
            f"{int(MAX_REMOVE_RATIO * 100)}%；请人工确认后再剪")
    keep = _keep_ranges(cuts, duration)
    ai_cfg = _ai_cfg(model)
    if not apply:
        return {"unitId": uid, "applied": False, "removedSec": removed,
                "segments": segments, "before": len(rows), "after": len(rows),
                "duration": round(duration, 3), "warnings": [],
                "model": _model_name(ai_cfg)}

    sd = store.series_dir(cfg, sid)
    local: list[tuple[dict, Path]] = []
    for t in unit.get("audio") or []:
        rel = str(t.get("url") or "")
        if not rel or urlparse(rel).scheme in ("http", "https"):
            continue
        p = (sd / rel).resolve()
        if p.is_file():
            local.append((t, p))
    if not local:
        raise RuntimeError("这个单元没有本地媒体文件，无法剪辑")
    if len(local) > 1:
        names = "、".join(str(t.get("label") or t.get("id")) for t, _ in local)
        raise RuntimeError(f"这个单元有 {len(local)} 条本地轨道（{names}）；"
                           "去广告暂只支持单轨单元，避免声画不同步")

    track, src = local[0]
    is_video = (track.get("kind") or "audio") == "video"
    if on_progress:
        on_progress(20, "剪辑媒体…")
    work = cfg.work / "ads"
    work.mkdir(parents=True, exist_ok=True)
    tmp = work / f"{uuid.uuid4().hex}.{'mp4' if is_video else 'mp3'}"
    try:
        _cut_media(src, tmp, keep, is_video)
        new_dur = probe_duration(tmp) or max(0.0, duration - removed)
        if on_progress:
            on_progress(60, "替换媒体…")
        ext = ".mp4" if is_video else ".mp3"
        sha = store.sha256_file(tmp, 8)
        dst = store.media_dir(sd) / f"{track.get('id') or 't-audio'}.{sha}{ext}"
        if dst.exists():
            tmp.unlink(missing_ok=True)
        else:
            shutil.move(str(tmp), str(dst))
        store._note_media(dst)
        track["url"] = f"media/{dst.name}"
        track["size"] = dst.stat().st_size
        track["duration"] = round(new_dur, 3)
        track["mime"] = mime_of(dst)
        track["adCut"] = {
            "at": store.now(),
            "removedSec": removed,
            "segments": len(segments),
            "model": _model_name(ai_cfg),
        }
    finally:
        tmp.unlink(missing_ok=True)

    track_dur = max(float(t.get("duration") or 0) for t in unit.get("audio") or [])
    unit["duration"] = round(track_dur or new_dur, 3)
    unit["adCut"] = {
        "at": store.now(),
        "removedSec": removed,
        "segments": len(segments),
        "model": _model_name(ai_cfg),
    }
    store.save_unit(cfg, sid, uid, unit)

    new_rows, keep_index, dropped = _remap_rows(rows, cuts)
    if not new_rows:
        raise RuntimeError("剪辑后没有剩余字幕，已取消保存")
    if on_progress:
        on_progress(80, "重排字幕…")
    store.save_subtitle_rows(cfg, sid, uid, new_rows, pid=pid,
                             label=pack.get("label") or "英中对照",
                             source="ads-cut", note="AI 去广告",
                             track_id=track.get("id"))

    content = store.load_content(cfg, sid, store.load_unit(cfg, sid, uid))
    warnings: list[str] = []
    if content.get("translation") or content.get("lead"):
        warnings.append("摘要/导语没有重写，可能仍提到已剪掉的广告；需要时重新生成教材")
    if any(content.get(k) for k in ("words", "phrases", "grammar",
                                    "questions", "quiz", "text")):
        content = _remap_content(content, new_rows, keep_index)
        meta = content.get("_meta")
        if isinstance(meta, dict):
            meta["durationMs"] = int(round(unit["duration"] * 1000))
            meta["adsRemovedSec"] = removed
        store.save_content(cfg, sid, uid, content)
    if on_progress:
        on_progress(100, "完成")

    return {
        "unitId": uid,
        "title": unit.get("title") or uid,
        "applied": True,
        "model": _model_name(ai_cfg),
        "segments": segments,
        "removedSec": removed,
        "duration": unit["duration"],
        "before": len(rows),
        "after": len(new_rows),
        "dropped": dropped,
        "warnings": warnings,
    }


def ads_series(cfg, sid: str, *, apply: bool = True, model: str | None = None,
               unit_ids: list[str] | None = None, kinds: list[str] | None = None,
               on_progress=None, on_detail=None, on_unit=None, cancel=None) -> dict:
    """整门课去广告。apply=False 时只识别，返回每集的广告段，不剪。"""
    series = store.load_series(cfg, sid)
    unit_filter = {str(x) for x in (unit_ids or []) if str(x).strip()}
    units = [u for u in (series.get("units") or [])
             if not unit_filter or (u.get("id") in unit_filter)]
    wanted_kinds = set(ad_kinds(kinds))
    total = len(units)
    ok = failed = 0
    removed_total = 0.0
    detected = 0
    skipped_kinds = 0
    fail_streak = 0
    aborted = ""
    details: list[dict] = []
    errors: list[dict] = []
    for i, summary in enumerate(units, 1):
        uid = summary.get("id") or ""
        title = summary.get("title") or uid
        if cancel is not None and cancel.is_set():
            aborted = "已取消"
            break
        if on_progress:
            on_progress(i - 1, total, title)
        if on_unit:
            on_unit(uid, {"status": "running", "stage": "ads"}, "开始单元")

        def sub(pct, note, _i=i, _title=title, _base=0.0, _span=1.0):
            if on_detail:
                done = _base + _span * max(0.0, min(100.0, float(pct))) / 100.0
                on_detail(_i - 1 + done, total, _title, note)

        def detect_sub(pct, note, _i=i, _title=title):
            # 要剪辑时：识别占 60%、剪辑占 40%（避免进度条先到 100 再回退）；
            # 只检测时：识别直接占满 100%。
            sub(pct, note, _i, _title, 0.0, 0.6 if apply else 1.0)

        def cut_sub(pct, note, _i=i, _title=title):
            sub(pct, note, _i, _title, 0.6, 0.4)

        try:
            found = detect_unit_ads(cfg, sid, uid, model=model,
                                    cancel=cancel, on_progress=detect_sub)
            segs = found.get("segments") or []
            detected += len(segs)
            # 只剪设置里勾选的广告类型；默认六类全选（含自家课程推广）。
            to_cut = ([s for s in segs if s.get("kind") in wanted_kinds]
                      if apply else segs)
            skipped = len(segs) - len(to_cut) if apply else 0
            skipped_kinds += skipped
            cut_warnings: list[str] = []
            if apply and to_cut:
                result = cut_unit_ads(cfg, sid, uid, segments=to_cut, model=model,
                                      apply=True, cancel=cancel, on_progress=cut_sub)
                removed_total += float(result.get("removedSec") or 0)
                cut_warnings = result.get("warnings") or []
            elif not apply:
                removed_total += float(found.get("removedSec") or 0)
            if apply and skipped:
                cut_warnings.append(f"按广告类型设置保留 {skipped} 段")
            ok += 1
            fail_streak = 0
            details.append({
                "unitId": uid, "title": title,
                "segments": len(segs),
                "removedSec": found.get("removedSec") or 0,
                "tooMuch": bool(found.get("tooMuch")),
                "warnings": (found.get("warnings") or []) + cut_warnings,
            })
            if on_unit:
                on_unit(uid, {"action": "result", "result": details[-1]}, "单元完成")
        except Exception as exc:
            failed += 1
            fail_streak += 1
            errors.append({"unitId": uid, "title": title, "error": str(exc)})
            if on_unit:
                on_unit(uid, {"action": "fail", "error": str(exc),
                              "stage": "ads"}, "单元失败")
            if fail_streak >= 5:
                aborted = f"连续 {fail_streak} 个单元失败，已中止"
                errors.append({"unitId": "", "title": "", "error": aborted})
                break
        if on_progress:
            on_progress(i, total, title)
    return {
        "seriesId": sid,
        "op": "ads",
        "apply": bool(apply),
        "model": _model_name(_ai_cfg(model)),
        "total": total,
        "ok": ok,
        "failed": failed,
        "detected": detected,
        "skippedKinds": skipped_kinds,
        "kinds": sorted(wanted_kinds),
        "removedSec": round(removed_total, 3),
        "aborted": aborted,
        "units": details,
        "errors": errors,
    }
