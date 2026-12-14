"""FunASR 转写 worker：在独立的 `.toolchain/funasr-venv` 里运行。

调用方（lrcstudio.engine.align）用 subprocess 启动本文件，结果写成 JSON，
避免 FunASR / torch 的日志、进度条污染 stdout，也避免与 faster-whisper
的依赖目录互相覆盖。

默认模型是 FunASR 的 paraformer-en（英文专用，配 ct-punc 标点）；
sensevoice（中英日韩）和 paraformer-zh 作为备选。话者分离用 cam++，按 VAD 段聚类后
把 spk 映射到每句。

输出：
{
  "sentences": [{"start": 0.02, "end": 2.3, "text": "...", "speaker": "S1"}],
  "meta": {"model": "paraformer-en", "diarization": true, "elapsed_s": 12.3}
}
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
import traceback
from pathlib import Path

TAG_RE = re.compile(r"<\|[^|]*\|>")
SENT_END = ".!?。！？"
CLOSERS = "\"'”’)]}"


def clean(text) -> str:
    return TAG_RE.sub("", str(text or "")).strip()


def labels_for(values) -> dict:
    """把 FunASR 的 0/1/... 映射成按首次出现排序的 S1/S2/...。"""
    labels = {}
    for value in values:
        key = str(value)
        if key not in labels:
            labels[key] = f"S{len(labels) + 1}"
    return labels


def join_words(words) -> str:
    text = " ".join(words)
    text = re.sub(r"\s+([,.;:!?%])", r"\1", text)
    text = re.sub(r"\s*'\s*", "'", text)
    text = re.sub(r"\s+-\s+", "-", text)
    text = re.sub(r"\s{2,}", " ", text).strip()
    if text:
        text = text[0].upper() + text[1:]
    return text


def speak_of(start: float, end: float, segments) -> str:
    best, overlap = None, 0.0
    for seg in segments:
        left, right = seg.get("start", 0) / 1000.0, seg.get("end", 0) / 1000.0
        hit = min(end, right) - max(start, left)
        if hit > overlap:
            best, overlap = seg, hit
    return "" if best is None or best.get("spk") is None else str(best.get("spk"))


def split_sentences(words, stamps, segments) -> list[dict]:
    items = []
    for index, word in enumerate(words):
        text = clean(word)
        if not text:
            continue
        pair = stamps[index] if index < len(stamps) else None
        if not isinstance(pair, (list, tuple)) or len(pair) < 2:
            continue
        items.append((text, float(pair[0]) / 1000.0, float(pair[1]) / 1000.0))

    out: list[dict] = []
    buf: list[str] = []
    start = prev_end = None
    for text, left, right in items:
        if buf and start is not None:
            gap = left - prev_end
            long_pause = gap > 1.2 and text[:1].isupper()
            too_long = right - start > 14.0
            if long_pause or too_long:
                out.append({"start": start, "end": prev_end, "text": join_words(buf)})
                buf, start = [], None
        if start is None:
            start = left
        buf.append(text)
        prev_end = right
        bare = text.rstrip(CLOSERS)
        if bare and bare[-1] in SENT_END:
            out.append({"start": start, "end": prev_end, "text": join_words(buf)})
            buf, start = [], None
    if buf and start is not None:
        out.append({"start": start, "end": prev_end, "text": join_words(buf)})

    for item in out:
        item["spk"] = speak_of(item["start"], item["end"], segments)
    return [item for item in out if item["text"]]


def parse_result(data: dict) -> list[dict]:
    segments = data.get("sentence_info") or []
    words = data.get("words") or []
    stamps = data.get("timestamp") or []
    if words and stamps:
        return split_sentences(words, stamps, segments)

    out = []
    for seg in segments:
        text = clean(seg.get("text"))
        if not text:
            continue
        start = float(seg.get("start") or 0.0) / 1000.0
        end = float(seg.get("end") or 0.0) / 1000.0
        out.append({"start": start, "end": max(end, start + 0.05),
                    "text": text, "spk": seg.get("spk")})
    return out


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--wav", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--model", default="paraformer-en")
    parser.add_argument("--lang", default="")
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--speaker", action="store_true")
    parser.add_argument("--max-speakers", type=int, default=8)
    parser.add_argument("--batch-size-s", type=int, default=300)
    args = parser.parse_args()

    started = time.perf_counter()
    try:
        from funasr import AutoModel
    except Exception as exc:  # pragma: no cover - 只在独立环境异常时触发
        print(f"无法导入 funasr：{exc}", file=sys.stderr)
        return 2

    model_name = "iic/SenseVoiceSmall" if args.model in ("sensevoice", "sensevoice-small") \
        else args.model
    kwargs = {
        "model": model_name,
        "vad_model": "fsmn-vad",
        "hub": "ms",
        "device": "cpu",
        "ncpu": max(1, args.threads or 4),
        "disable_update": True,
        "disable_pbar": True,
        "vad_kwargs": {"max_single_segment_time": 8000},
    }
    if args.model in ("paraformer-en", "paraformer-zh", "paraformer"):
        kwargs["punc_model"] = "ct-punc"
    if args.speaker:
        kwargs.update({
            "spk_model": "cam++",
            "spk_mode": "vad_segment",
            "max_num_spks": max(1, args.max_speakers),
        })

    try:
        model = AutoModel(**kwargs)
        result = model.generate(
            input=args.wav,
            sentence_timestamp=True,
            output_timestamp=True,
            return_spk_res=bool(args.speaker),
            use_itn=True,
            batch_size_s=max(30, args.batch_size_s),
            disable_pbar=True,
        )
    except Exception:
        traceback.print_exc()
        return 1

    data = result[0] if result else {}
    sentences = parse_result(data)
    raw_words = data.get("words") or []
    raw_stamps = data.get("timestamp") or []
    word_rows = []
    for index, word in enumerate(raw_words):
        text = clean(word)
        if not text or index >= len(raw_stamps):
            continue
        pair = raw_stamps[index]
        if not isinstance(pair, (list, tuple)) or len(pair) < 2:
            continue
        word_rows.append({
            "word": (" " if index else "") + text,
            "start": round(float(pair[0]) / 1000.0, 3),
            "end": round(float(pair[1]) / 1000.0, 3),
            "probability": 1.0,
        })
    labels = labels_for([s["spk"] for s in sentences if s.get("spk")])
    for item in sentences:
        item["speaker"] = labels.get(str(item.pop("spk", "")), "")

    payload = {
        "sentences": sentences,
        "words": word_rows,
        "meta": {
            "model": args.model,
            "lang": args.lang,
            "diarization": bool(args.speaker),
            "speakerModel": "cam++" if args.speaker else "",
            "elapsed_s": round(time.perf_counter() - started, 2),
        },
    }
    Path(args.out).write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
