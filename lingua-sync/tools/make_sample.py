#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""make_sample.py · 生成完全自制的示例资源（无第三方版权内容）

用 Windows SAPI（Zira en-US）把 6 句英文合成语音，按句切分并精确计时，
再合成一个音频系列与一个视频系列，各 2 期。用于验证：
  视频 / 音频双形态 · 逐句字幕 · 上一期下一期 · 重点词 · 同步服务器全链路

用法：
  python make_sample.py            # 生成到 ../library/sample-audio|sample-video
  python make_sample.py --force    # 重新生成

依赖：Windows + PowerShell（System.Speech）、ffmpeg / ffprobe。
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

HERE = os.path.dirname(os.path.abspath(__file__))
LIBRARY = os.path.abspath(os.path.join(HERE, "..", "library"))

LINES = [
    ("Hello and welcome to Lingua.", "你好，欢迎来到 Lingua。"),
    ("Today we practice listening, one sentence at a time.", "今天我们练听力，一句一句来。"),
    ("Listen first, then repeat after the speaker.", "先听，然后跟着说话者复述。"),
    ("Keep a steady rhythm and do not rush.", "保持稳定的节奏，不要着急。"),
    ("If a word is unclear, replay the sentence.", "如果有词没听清，就把这一句重播一遍。"),
    ("Small steps every day beat one long session.", "每天一小步，胜过偶尔一次长练。"),
]

WORDS = [
    {"word": "welcome", "phonetic": "/ˈwelkəm/", "meanings": [{"pos": "v.", "meaning": "欢迎"}], "note": "welcome to + 地点"},
    {"word": "practice", "phonetic": "/ˈpræktɪs/", "meanings": [{"pos": "v.", "meaning": "练习"}], "note": "practice doing sth"},
    {"word": "sentence", "phonetic": "/ˈsentəns/", "meanings": [{"pos": "n.", "meaning": "句子"}], "note": "one sentence at a time"},
    {"word": "repeat", "phonetic": "/rɪˈpiːt/", "meanings": [{"pos": "v.", "meaning": "重复；复述"}], "note": "repeat after the speaker"},
    {"word": "steady", "phonetic": "/ˈstedi/", "meanings": [{"pos": "adj.", "meaning": "稳定的"}], "note": "keep a steady rhythm"},
    {"word": "rhythm", "phonetic": "/ˈrɪðəm/", "meanings": [{"pos": "n.", "meaning": "节奏"}], "note": "注意 th 的发音"},
    {"word": "unclear", "phonetic": "/ˌʌnˈklɪə(r)/", "meanings": [{"pos": "adj.", "meaning": "不清楚的"}], "note": "un- + clear"},
    {"word": "replay", "phonetic": "/ˌriːˈpleɪ/", "meanings": [{"pos": "v.", "meaning": "重播"}], "note": "re- 表示再一次"},
]

PS_TMPL = """
Add-Type -AssemblyName System.Speech
$s = New-Object System.Speech.Synthesis.SpeechSynthesizer
try { $s.SelectVoice("Microsoft Zira Desktop") } catch {}
$s.Rate = -1
$s.SetOutputToWaveFile("{wav}")
$t = Get-Content -Raw -Encoding UTF8 "{txt}"
$s.Speak($t)
$s.Dispose()
"""


def run(cmd, **kw):
    return subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, **kw)


def need(name):
    p = shutil.which(name)
    if not p:
        raise SystemExit("需要 %s 在 PATH 中" % name)
    return p


def say(text, wav, tmp):
    txt = os.path.join(tmp, "line.txt")
    with open(txt, "w", encoding="utf-8") as fp:
        fp.write(text)
    ps = os.path.join(tmp, "say.ps1")
    script = PS_TMPL.replace("{wav}", wav.replace("\\", "\\\\")).replace("{txt}", txt.replace("\\", "\\\\"))
    with open(ps, "w", encoding="utf-8-sig") as fp:
        fp.write(script)
    r = run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", ps])
    if r.returncode != 0 or not os.path.isfile(wav):
        sys.stderr.write(r.stderr.decode("utf-8", "ignore")[-1500:])
        raise RuntimeError("SAPI 合成失败")
    return wav


def duration(path):
    ffprobe = shutil.which("ffprobe")
    if ffprobe:
        r = run([ffprobe, "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path])
        try:
            return float(r.stdout.decode().strip() or 0)
        except ValueError:
            pass
    ffmpeg = need("ffmpeg")
    r = run([ffmpeg, "-hide_banner", "-i", path])
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", r.stderr.decode("utf-8", "ignore"))
    if not m:
        return 0.0
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))


def norm(src, dst):
    ffmpeg = need("ffmpeg")
    r = run([ffmpeg, "-y", "-i", src, "-ac", "1", "-ar", "44100", "-c:a", "pcm_s16le", dst])
    if r.returncode != 0:
        raise RuntimeError("重采样失败：" + src)


def silence(dst, seconds):
    ffmpeg = need("ffmpeg")
    r = run([ffmpeg, "-y", "-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono",
             "-t", "%.3f" % seconds, "-c:a", "pcm_s16le", dst])
    if r.returncode != 0:
        raise RuntimeError("生成静音失败")


def concat(parts, dst):
    ffmpeg = need("ffmpeg")
    listfile = dst + ".txt"
    with open(listfile, "w", encoding="utf-8") as fp:
        for p in parts:
            fp.write("file '%s'\n" % p.replace("\\", "/").replace("'", "'\\''"))
    r = run([ffmpeg, "-y", "-f", "concat", "-safe", "0", "-i", listfile, "-c", "copy", dst])
    if r.returncode != 0:
        sys.stderr.write(r.stderr.decode("utf-8", "ignore")[-1200:])
        raise RuntimeError("拼接失败")


def to_mp3(src, dst):
    ffmpeg = need("ffmpeg")
    r = run([ffmpeg, "-y", "-i", src, "-codec:a", "libmp3lame", "-q:a", "4", dst])
    if r.returncode != 0:
        raise RuntimeError("mp3 编码失败")


def to_mp4(audio, dst):
    ffmpeg = need("ffmpeg")
    r = run([ffmpeg, "-y", "-f", "lavfi", "-i", "color=c=0x0d1a24:s=1280x720:r=25",
             "-i", audio, "-shortest", "-vf", "vignette=PI/5,noise=alls=4:allf=t",
             "-c:v", "libx264", "-preset", "veryfast", "-crf", "26", "-pix_fmt", "yuv420p",
             "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", dst])
    if r.returncode != 0:
        sys.stderr.write(r.stderr.decode("utf-8", "ignore")[-1200:])
        raise RuntimeError("mp4 合成失败")


def lrc_line(t, en, zh):
    m = int(t // 60)
    s = t - m * 60
    return "[%02d:%05.2f]%s | %s" % (m, s, en, zh)


def make_part(group, tag, tmp, out_dir, kind, force):
    media_name = "ep" + tag
    parts, starts, durs = [], [], []
    cursor = 0.35
    sil = os.path.join(tmp, "sil_%.3f.wav" % 0.45)
    if not os.path.isfile(sil):
        silence(sil, 0.45)
    silence(os.path.join(tmp, "lead.wav"), 0.35)
    parts.append(os.path.join(tmp, "lead.wav"))

    for i, (en, zh) in enumerate(group, 1):
        raw = os.path.join(tmp, "raw_%s_%d.wav" % (tag, i))
        nrm = os.path.join(tmp, "nrm_%s_%d.wav" % (tag, i))
        say(en, raw, tmp)
        norm(raw, nrm)
        d = duration(nrm)
        durs.append(d)
        starts.append((cursor, cursor + d))
        parts.append(nrm)
        if i < len(group):
            parts.append(sil)
            cursor += d + 0.45
        else:
            cursor += d

    full_wav = os.path.join(tmp, "full_%s.wav" % tag)
    concat(parts, full_wav)
    total = duration(full_wav)

    os.makedirs(out_dir, exist_ok=True)
    mp3 = os.path.join(out_dir, media_name + ".mp3")
    to_mp3(full_wav, mp3)
    media = mp3
    if kind == "video":
        mp4 = os.path.join(out_dir, media_name + ".mp4")
        to_mp4(mp3, mp4)
        media = mp4

    with open(os.path.join(out_dir, media_name + ".lrc"), "w", encoding="utf-8") as fp:
        for i, (en, zh) in enumerate(group):
            fp.write(lrc_line(starts[i][0], en, zh) + "\n")

    with open(os.path.join(out_dir, media_name + ".words.json"), "w", encoding="utf-8") as fp:
        words = []
        for w in WORDS:
            item = dict(w)
            for i, (en, _) in enumerate(group):
                if w["word"].lower() in en.lower():
                    item = dict(w, seg=i)
                    break
            words.append(item)
        json.dump(words, fp, ensure_ascii=False, indent=2)

    print("  %s · %.2fs · %s" % (media_name, total, os.path.basename(media)))
    return media, starts, total


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()
    need("ffmpeg")

    tmp = tempfile.mkdtemp(prefix="lingua-sample-")
    groups = [LINES[:3], LINES[3:]]
    for kind, sid, title in (
        ("audio", "sample-audio", "Lingua 示例 · 音频精听"),
        ("video", "sample-video", "Lingua 示例 · 视频精听"),
    ):
        sdir = os.path.join(LIBRARY, sid)
        if os.path.isdir(sdir) and not args.force:
            print("跳过已存在的 %s（--force 重新生成）" % sid)
            continue
        if os.path.isdir(sdir):
            shutil.rmtree(sdir)
        raw = os.path.join(tmp, "raw-" + sid)
        os.makedirs(raw, exist_ok=True)
        print("生成 %s" % sid)
        for tag, group in zip(("01", "02"), groups):
            media, starts, total = make_part(group, tag, tmp, raw, kind, args.force)
            cmd = [sys.executable, os.path.join(HERE, "prepare_episode.py"),
                   "--library", LIBRARY, "--series", sid,
                   "--title", title,
                   "--subtitle", "自制示例 · 6 句英文 · 可自由使用",
                   "--license", "自制示例内容，CC0 / 可自由使用",
                   "--media", media,
                   "--subs", os.path.splitext(media)[0] + ".lrc",
                   "--episode", "ep" + tag,
                   "--index", "1" if tag == "01" else "2",
                   "--episode-title", ("Part %d · 听与复述" % int(tag)),
                   "--words", os.path.splitext(media)[0] + ".words.json",
                   "--poster-auto", "--force"]
            r = run(cmd)
            if r.returncode != 0:
                sys.stderr.write(r.stdout.decode("utf-8", "ignore"))
                sys.stderr.write(r.stderr.decode("utf-8", "ignore"))
                raise SystemExit("prepare_episode 失败")
            print("    " + r.stdout.decode("utf-8", "ignore").strip().replace("\n", "\n    "))

    print("\n示例资源已生成：%s" % LIBRARY)
    print("  sample-audio  ← 纯音频两期")
    print("  sample-video  ← 视频两期（同台词）")
    print("现有资源站已自动收录：http://langsync.local:31366/api/library")
    print("PWA 填 http://langsync.local:31366 即可（无需另起服务）。")


if __name__ == "__main__":
    main()
