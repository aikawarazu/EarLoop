"""添加课程：链接 / 上传文件 → 下载 → 音轨 → 字幕 → 课程包 → 入库。

只依赖标准库与仓库内已有的 ffmpeg 封装；外部能力（yt-dlp、Whisper /
FunASR）全部做探测，缺什么就跳过并给出可执行的下一步，绝不静默失败。

为什么不直接内嵌 lingua-android/tools/courseforge/forge.py：
- forge 是 schemaVersion 1 的纯音频包（media/ + subtitles/<uid>.lrc），
  没有视频轨、字幕包（units[].audio[].subtitles）和 contentRef；Hub 的
  schemaVersion 2 契约必须由 store.import_package 生成。
- forge 是 argparse CLI，函数签名依赖 args，导入时还会创建 DEPS/HF_HOME；
  它自带的 whisper/funasr 加载也无法复用 StudioSession 的模型缓存、
  取消、逐句进度与译文。
- 因此下载、转写、组包继续用 Hub 运行时实现，但与 forge 保持同一套能力
  语义：ffmpeg / yt-dlp / ASR 都是可选项，统一返回 ready/name/hint，
  缺失时降级并给出下一步；`doctor` 能查到的东西，这里也能查到。

产物仍走 `store.import_package`：先在 work 目录组装一份 schemaVersion 2 的
course.json + media/ + subtitles/，再交给现有导入链路，最后同步生成
seekfix 的 .exact.m4a，保证客户端能按样本精确 seek。
"""
from __future__ import annotations

import hashlib
import importlib.util
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import uuid
from pathlib import Path
from urllib.parse import unquote, urlparse

from lrcstudio.engine import media as studio_media
from lrcstudio.engine.align import (MEDIA_EXTS, SUB_EXTS, backend_status,
                                    extract_audio, ffmpeg_bin, has_ffmpeg,
                                    is_video, probe_duration)
from lrcstudio.engine.env import cached_models
from lrcstudio.engine.lrc import Sentence, finish, parse_any, to_lrc
from lrcstudio.engine.pack import empty_content, hhmm, mime_of, safe_id

from . import netguard, seekfix, store

USER_AGENT = "EarLoopHub/0.3 (+https://github.com/aikawarazu/EarLoop)"
TIMEOUT = 30
MAX_SOURCE = 4 * 1024 ** 3
STEPS = ("resolve", "prepare", "transcribe", "package")
STEP_LABELS = {
    "resolve": "获取来源",
    "prepare": "处理音轨",
    "transcribe": "生成字幕",
    "package": "入库",
}
# 每一步占总进度的区间，避免下载 100% 后进度条忽然回退
SPANS = {"resolve": (0.0, 35.0), "prepare": (35.0, 55.0),
         "transcribe": (55.0, 88.0), "package": (88.0, 100.0)}

_CONTENT_TYPE_EXT = {
    "audio/mpeg": ".mp3", "audio/mp3": ".mp3", "audio/mp4": ".m4a",
    "audio/x-m4a": ".m4a", "audio/aac": ".aac", "audio/wav": ".wav",
    "audio/x-wav": ".wav", "audio/wave": ".wav", "audio/flac": ".flac",
    "audio/ogg": ".ogg", "video/mp4": ".mp4", "video/webm": ".webm",
    "video/quicktime": ".mov", "video/x-matroska": ".mkv",
}

_CAP_CACHE = {"at": 0.0, "value": None}
CAP_TTL = 30.0


class IngestError(RuntimeError):
    """带可执行下一步的失败原因，HTTP 层会原样展示给用户。"""

    def __init__(self, message: str, hint: str = ""):
        text = str(message)
        if hint and hint not in text:
            text = f"{text} 下一步：{hint}"
        super().__init__(text)
        self.hint = hint


# ---------------------------------------------------------------- 能力探测

def _downloader() -> dict:
    exe = shutil.which("yt-dlp") or shutil.which("yt-dlp.exe")
    if exe:
        return {"ready": True, "name": "yt-dlp", "path": exe,
                "command": [exe],
                "hint": "可解析网页视频地址；直链与上传不依赖它"}
    if importlib.util.find_spec("yt_dlp") is not None:
        return {"ready": True, "name": "yt-dlp (python)", "path": "",
                "command": [sys.executable, "-m", "yt_dlp"],
                "hint": "可解析网页视频地址；直链与上传不依赖它"}
    return {
        "ready": False, "name": "", "path": "", "command": [],
        "hint": ("解析网页视频需要 yt-dlp（.mp4/.mp3 直链与上传不受影响）。"
                 "下一步：在 Hub 所在机器执行 pip install yt-dlp 后重启 Hub；"
                 "或改填音视频直链；或直接在网页上传文件。"),
    }


def _asr_status() -> dict:
    rows = {row.get("id"): row for row in backend_status()
            if isinstance(row, dict)}
    whisper = rows.get("whisper") or {}
    funasr = rows.get("funasr") or {}
    if whisper.get("ready"):
        cached = set(cached_models())
        preferred = [name for name in ("small.en", "base.en", "tiny.en",
                                       "medium.en", "large-v3") if name in cached]
        return {
            "ready": True, "backend": "whisper",
            "model": preferred[0] if preferred else "small.en",
            "cached": bool(preferred),
            "hint": str(whisper.get("hint") or "本地 Whisper 转写"),
        }
    if funasr.get("ready"):
        return {"ready": True, "backend": "funasr", "model": "paraformer-en",
                "cached": True, "hint": str(funasr.get("hint") or "本地 FunASR 转写")}
    return {
        "ready": False, "backend": "", "model": "", "cached": False,
        "hint": ("未找到本地转写能力（faster-whisper / FunASR），本次仍会生成"
                 "可播放课程，但没有逐句字幕。下一步：pip install faster-whisper "
                 "后重启 Hub 并重试；或上传同名 .srt/.vtt/.lrc 字幕。"),
    }


def capabilities(force: bool = False) -> dict:
    now = time.time()
    if (not force and _CAP_CACHE["value"] is not None
            and now - _CAP_CACHE["at"] < CAP_TTL):
        return _CAP_CACHE["value"]
    ffmpeg = has_ffmpeg()
    value = {
        "ffmpeg": {
            "ready": bool(ffmpeg), "path": ffmpeg_bin(),
            "hint": ("媒体读取与转码已就绪" if ffmpeg else
                     "缺少 ffmpeg，无法读取/转码媒体。下一步：安装 ffmpeg 并加入 PATH"
                     "（Windows: winget install Gyan.FFmpeg；macOS: brew install ffmpeg）"),
        },
        "downloader": _downloader(),
        "asr": _asr_status(),
        "maxBytes": MAX_SOURCE,
        "mediaExts": sorted(MEDIA_EXTS),
        "subtitleExts": sorted(SUB_EXTS),
    }
    _CAP_CACHE["at"] = now
    _CAP_CACHE["value"] = value
    return value


# ---------------------------------------------------------------- 配置

def _reason(exc: Exception | None) -> str:
    reason = getattr(exc, "reason", None)
    text = str(reason or exc or "").strip()
    return text or type(exc).__name__


def _is_http(value) -> bool:
    try:
        return urlparse(str(value or "")).scheme.lower() in ("http", "https")
    except ValueError:
        return False


def _url_suffix(url: str) -> str:
    try:
        return Path(unquote(urlparse(url).path)).suffix.lower()
    except ValueError:
        return ""


def looks_direct(url: str) -> bool:
    return _url_suffix(url) in MEDIA_EXTS


def _clean_title(raw: str, fallback: str = "新课程") -> str:
    text = re.sub(r"\s+", " ", str(raw or "").strip())
    text = re.sub(r"\.(mp4|m4v|webm|mkv|mov|avi|flv|wmv|ts|mp3|m4a|aac|wav|flac|ogg|opus|wma)$",
                  "", text, flags=re.I)
    return (text or fallback)[:80]


def _guess_name(conf: dict) -> str:
    if conf.get("title"):
        return _clean_title(conf["title"])
    if conf.get("url"):
        raw = unquote(urlparse(conf["url"]).path.rsplit("/", 1)[-1])
        if raw:
            return _clean_title(raw, urlparse(conf["url"]).netloc or "链接课程")
        return urlparse(conf["url"]).netloc or "链接课程"
    name = Path(str(conf.get("fileId") or "")).name
    return _clean_title(name, "上传课程")


def device_label(raw: dict | None, user_agent: str = "") -> dict:
    raw = raw if isinstance(raw, dict) else {}
    did = str(raw.get("id") or "").strip()[:80]
    name = str(raw.get("name") or "").strip()[:60]
    if not name:
        ua = str(user_agent or "")
        if "Android" in ua:
            name = "Android 浏览器"
        elif "iPhone" in ua:
            name = "iPhone 浏览器"
        elif "iPad" in ua:
            name = "iPad 浏览器"
        elif "Windows" in ua:
            name = "Windows 浏览器"
        elif "Macintosh" in ua or "Mac OS" in ua:
            name = "Mac 浏览器"
        elif "Linux" in ua:
            name = "Linux 浏览器"
        else:
            name = "局域网设备"
    return {"id": did or "anonymous", "name": name}


def normalize_config(payload: dict | None) -> dict:
    p = payload if isinstance(payload, dict) else {}
    url = str(p.get("url") or "").strip()
    file_id = str(p.get("fileId") or "").strip()
    subtitle_url = str(p.get("subtitleUrl") or "").strip()
    subtitle_file_id = str(p.get("subtitleFileId") or "").strip()
    if not url and not file_id:
        raise IngestError("缺少视频链接或上传文件", "粘贴一个 http(s) 地址，或选择本地视频/音频文件")
    for item in (url, subtitle_url):
        if item and not _is_http(item):
            raise IngestError("只支持 http(s) 链接", "请检查地址是否以 http:// 或 https:// 开头")
    lang = re.sub(r"[^a-zA-Z-]", "", str(p.get("lang") or "en").strip().lower())[:8] or "en"
    transcribe = p.get("transcribe")
    if transcribe is None:
        transcribe = True
    return {
        "url": url,
        "fileId": file_id,
        "subtitleUrl": subtitle_url,
        "subtitleFileId": subtitle_file_id,
        "title": _clean_title(p.get("title") or "", "") if p.get("title") else "",
        "lang": lang,
        "transcribe": bool(transcribe),
        "device": device_label(p.get("device")),
    }


# ---------------------------------------------------------------- HTTP 落盘

def _read_bytes(url: str, timeout: int = TIMEOUT) -> bytes:
    with netguard.open_url(url, timeout=timeout,
                           headers={"User-Agent": USER_AGENT}) as response:
        return response.read()


def probe_url(url: str) -> dict:
    """先 HEAD，必要时用 Range GET 探查类型；不改动服务端状态。"""
    netguard.check(url)  # 被策略拒绝时直接给出明确原因，不伪装成「网络不通」
    last = None
    for method, extra in (("HEAD", {}), ("GET", {"Range": "bytes=0-0"})):
        headers = {"User-Agent": USER_AGENT}
        headers.update(extra)
        try:
            with netguard.open_url(url, timeout=15, headers=headers,
                                   method=method) as response:
                ctype = (response.headers.get("Content-Type") or "").split(";")[0].strip().lower()
                try:
                    length = int(response.headers.get("Content-Length") or 0)
                except (TypeError, ValueError):
                    length = 0
                return {"contentType": ctype, "length": length,
                        "url": response.geturl(), "direct": _is_media_type(ctype)}
        except netguard.UrlBlocked:
            raise
        except urllib.error.HTTPError as exc:
            last = exc
            if method == "HEAD" and exc.code in (400, 403, 405, 501):
                continue
            break
        except (urllib.error.URLError, OSError, ValueError) as exc:
            last = exc
            if method == "HEAD":
                continue
            break
    raise IngestError(f"无法访问链接：{url}（{_reason(last)}）",
                      "确认 Hub 所在机器能打开这个地址，或改用上传文件")


def _is_media_type(ctype: str) -> bool:
    return str(ctype or "").startswith(("audio/", "video/"))


def _ext_for(url: str, ctype: str = "") -> str:
    suffix = _url_suffix(url)
    if suffix in MEDIA_EXTS:
        return suffix
    return _CONTENT_TYPE_EXT.get(str(ctype or "").lower()) or ".mp4"


def download_direct(url: str, dest: Path, *, ctype: str = "",
                    on_ratio=None, cancel=None) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        with netguard.open_url(url, timeout=60,
                               headers={"User-Agent": USER_AGENT}) as response, \
                open(dest, "wb") as fh:
            got_type = (response.headers.get("Content-Type") or ctype or "").split(";")[0].strip().lower()
            if got_type in ("text/html", "application/xhtml+xml"):
                raise IngestError("这个地址返回的是网页，不是音视频文件",
                                  "安装 yt-dlp 后可解析网页；或改填音视频直链；或直接上传文件")
            if not _is_media_type(got_type) and not looks_direct(url):
                raise IngestError("这个地址返回的是网页，不是音视频文件",
                                  "安装 yt-dlp 后可解析网页；或改填 .mp4/.mp3 直链；或直接上传文件")
            try:
                total = int(response.headers.get("Content-Length") or 0)
            except (TypeError, ValueError):
                total = 0
            received = 0
            while True:
                if cancel is not None and cancel.is_set():
                    raise RuntimeError("已取消")
                chunk = response.read(256 * 1024)
                if not chunk:
                    break
                received += len(chunk)
                if received > MAX_SOURCE:
                    raise IngestError("媒体超过 4 GB 上限", "请先自行压缩，或改用上传更小的文件")
                fh.write(chunk)
                if on_ratio and total:
                    on_ratio(min(1.0, received / total))
    except (IngestError, netguard.UrlBlocked):
        dest.unlink(missing_ok=True)
        raise
    except (urllib.error.URLError, OSError) as exc:
        dest.unlink(missing_ok=True)
        raise IngestError(f"下载失败：{_reason(exc)}", "确认链接可直接访问且网络稳定") from exc
    if dest.stat().st_size <= 1024:
        dest.unlink(missing_ok=True)
        raise IngestError("下载到的文件太小，可能不是有效音视频", "请检查链接或改用上传")
    return dest


def _ytdlp_download(url: str, work: Path, *, on_ratio=None, cancel=None) -> tuple[Path, list[Path], str]:
    dl = _downloader()
    if not dl["ready"]:
        raise IngestError("没有可用的下载器", dl["hint"])
    netguard.check(url)  # 下载器同样会出站，不能绕过守卫
    cmd = list(dl["command"]) + [
        "--no-playlist", "--no-warnings", "--newline", "--restrict-filenames",
        "--no-simulate",
        "--write-subs", "--write-auto-subs", "--sub-langs", "en.*,zh.*",
        "--convert-subs", "srt", "--merge-output-format", "mp4",
        "-f", "bv*[height<=720]+ba/b[height<=720]/b",
        "--print", "before_dl:%(title)s",
        "-o", str(work / "download.%(ext)s"), url,
    ]
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                text=True, encoding="utf-8", errors="replace", bufsize=1)
    except OSError as exc:
        raise IngestError(f"下载器启动失败：{_reason(exc)}", dl["hint"]) from exc
    tail: list[str] = []
    title = ""
    try:
        assert proc.stdout is not None
        for line in proc.stdout:
            text = line.strip()
            if not text:
                continue
            tail.append(text)
            if len(tail) > 20:
                del tail[:-20]
            if cancel is not None and cancel.is_set():
                proc.terminate()
                raise RuntimeError("已取消")
            found = re.search(r"\[download\]\s+([\d.]+)%", text)
            if found and on_ratio:
                on_ratio(min(1.0, float(found.group(1)) / 100.0))
            elif not text.startswith("[") and not title:
                title = text[:120]
        code = proc.wait(timeout=10)
    finally:
        if proc.poll() is None:
            proc.kill()
    if code != 0:
        detail = " / ".join(tail[-3:])[:400]
        raise IngestError(f"下载器解析失败（rc={code}）：{detail or '未知原因'}",
                          "确认链接在 Hub 所在网络可访问；或直接上传文件")
    media = [p for p in work.glob("download.*") if p.suffix.lower() in MEDIA_EXTS]
    if not media:
        raise IngestError("下载器没有产出音视频文件", "确认链接是单个视频，而不是频道或直播")
    source = max(media, key=lambda p: p.stat().st_size)
    subs = [p for p in work.glob("download*") if p.suffix.lower() in SUB_EXTS]
    return source, subs, title


# ---------------------------------------------------------------- 来源与字幕

def resolve_source(cfg, conf: dict, work: Path, *, on_ratio=None, cancel=None) -> dict:
    """把上传文件或 URL 变成 work 下的本地媒体；附带可能的字幕候选。"""
    if conf.get("fileId"):
        path = store.resolve_inbox(cfg, conf["fileId"])
        if path.suffix.lower() in SUB_EXTS:
            raise IngestError("上传的是字幕文件，不是音视频",
                              "请上传视频/音频；字幕可在「字幕文件」里单独选择")
        if path.suffix.lower() not in MEDIA_EXTS:
            raise IngestError(f"不支持的文件类型：{path.suffix or '未知'}",
                              "请上传常见视频/音频（mp4 / mkv / mov / webm / mp3 / m4a / wav）")
        return {"media": path, "subtitles": [], "title": "", "origin": "upload",
                "name": path.name, "url": ""}

    url = conf["url"]
    direct = looks_direct(url)
    ctype = ""
    if direct:
        try:
            info = probe_url(url)
        except IngestError:
            info = {"contentType": "", "length": 0}
        ctype = info.get("contentType") or ""
    else:
        info = probe_url(url)
        ctype = info.get("contentType") or ""
        direct = bool(info.get("direct"))
        if not direct and not _downloader()["ready"]:
            raise IngestError("这个链接是网页而不是音视频直链，Hub 上没有 yt-dlp",
                              _downloader()["hint"])
    if direct:
        dest = work / ("source" + _ext_for(url, ctype))
        download_direct(url, dest, ctype=ctype, on_ratio=on_ratio, cancel=cancel)
        return {"media": dest, "subtitles": [], "title": "", "origin": "url",
                "name": dest.name, "url": url}
    source, subs, title = _ytdlp_download(url, work, on_ratio=on_ratio, cancel=cancel)
    return {"media": source, "subtitles": subs, "title": title,
            "origin": "url", "name": source.name, "url": url}


def _rows_from_path(path: Path, duration: float) -> list[Sentence]:
    text = Path(path).read_text(encoding="utf-8-sig", errors="replace")
    rows = parse_any(text, Path(path).name)
    return finish(rows, duration or None)


def _rows_from_url(url: str, work: Path, duration: float) -> list[Sentence]:
    data = _read_bytes(url)
    name = Path(unquote(urlparse(url).path)).name or "subtitle.srt"
    suffix = Path(name).suffix.lower()
    if suffix not in SUB_EXTS:
        name = name + ".srt" if b"-->" in data else name + ".lrc"
    text = data.decode("utf-8-sig", errors="replace")
    return finish(parse_any(text, name), duration or None)


def _write_lrc(stage: Path, rows: list[Sentence], uid: str = "u001") -> tuple[str, str]:
    text = to_lrc(rows)
    sha = hashlib.sha1(text.encode("utf-8")).hexdigest()
    rel = f"subtitles/{uid}.main.v1.{sha[:8]}.lrc"
    target = stage / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    return rel, sha


def _transcribe(studio, media: Path, conf: dict, *, on_ratio=None, cancel=None):
    cap = capabilities(force=True)["asr"]
    if not cap.get("ready"):
        return None, cap.get("hint") or "缺少本地转写能力"
    opts = {
        "backend": cap["backend"], "model": cap["model"],
        "lang": conf.get("lang") or "en", "beamSize": 5, "cpuThreads": 4,
        "wordTimestamps": True, "mergeFragments": True,
    }
    if cap["backend"] == "funasr":
        opts.update({"funasrModel": cap["model"], "funasrSpeaker": False})
    result = studio.align(str(media), opts,
                          on_progress=(lambda value, _note: on_ratio(value / 100.0))
                          if on_ratio else None,
                          cancel=cancel)
    rows = finish([Sentence.from_dict(x) for x in (result.get("sentences") or [])],
                  probe_duration(media) or None)
    if not rows:
        raise RuntimeError("识别结果为空")
    return rows, ""


# ---------------------------------------------------------------- 组包入库

def _track(tid: str, kind: str, path: Path, duration: float) -> dict:
    return {
        "id": tid,
        "variant": "video" if kind == "video" else "main",
        "label": "视频" if kind == "video" else "原声",
        "kind": kind,
        "url": f"media/{path.name}",
        "mime": mime_of(path),
        "size": path.stat().st_size,
        "duration": round(float(duration or 0), 3),
    }


def prepare_media(source: Path, work: Path, stage: Path, *, cancel=None) -> dict:
    """把来源落到 stage/media，并抽出统一的 m4a 音轨供播放与识别。"""
    media = stage / "media"
    media.mkdir(parents=True, exist_ok=True)
    source = Path(source)
    suffix = source.suffix.lower()
    duration = float(probe_duration(source) or 0)
    tracks: list[dict] = []
    if is_video(source):
        video_path = media / f"t-video{suffix}"
        shutil.copy2(source, video_path)
        tracks.append(_track("t-video", "video", video_path, duration))
        if cancel is not None and cancel.is_set():
            raise RuntimeError("已取消")
        extracted = extract_audio(source, work)
        audio_path = media / "t-audio.m4a"
        shutil.copy2(extracted, audio_path)
        tracks.append(_track("t-audio", "audio", audio_path,
                             probe_duration(audio_path) or duration))
        return {"tracks": tracks,
                "asrMedia": audio_path, "duration": duration}

    audio_path = media / f"t-audio{suffix}"
    shutil.copy2(source, audio_path)
    tracks.append(_track("t-audio", "audio", audio_path, duration))
    return {"tracks": tracks, "asrMedia": audio_path,
            "duration": duration}


def build_course(conf: dict, source_name: str, title: str, prepared: dict,
                 rows: list[Sentence] | None, lrc_rel: str, lrc_sha: str,
                 *, warnings: list[str] | None = None) -> dict:
    duration = float(prepared.get("duration") or 0)
    tracks = prepared["tracks"]
    uid = "u001"
    sentence_count = len(rows or [])
    # 视频课默认播视频轨；音频副本也要能切过去看同一份字幕，所以两条轨都挂。
    for track in tracks:
        if not lrc_rel:
            continue
        track["subtitles"] = [{
            "id": "main", "label": "英中对照", "lang": "en", "translation": "zh",
            "file": lrc_rel, "version": 1, "sha256": lrc_sha,
            "source": "ingest", "segments": sentence_count,
        }]
    kinds = {t.get("kind") for t in tracks}
    media_kind = ("mixed" if kinds == {"audio", "video"}
                  else "video" if "video" in kinds else "audio")
    content = empty_content(uid, title)
    content["_meta"] = {
        "durationMs": int(duration * 1000),
        "sourceFile": source_name,
        "backend": "ingest",
        "generatedAt": time.strftime("%Y-%m-%d"),
        "sentenceCount": sentence_count,
        "origin": conf.get("url") or Path(str(conf.get("fileId") or "")).name,
        "tracks": [{"kind": t["kind"], "url": t["url"]} for t in tracks],
        "warnings": list(warnings or []),
    }
    lesson = f"{hhmm(duration)} · {sentence_count} 句" if sentence_count else hhmm(duration)
    return {
        "schemaVersion": 2,
        "specVersion": "1.0",
        "kind": "single",
        "id": safe_id(title),
        "version": "1.0.0",
        "title": title,
        "subtitle": "",
        "lang": {"from": "en", "to": "zh"},
        "level": "",
        "tags": [],
        "mediaKind": media_kind,
        "cover": "",
        "source": {
            "text": "添加课程",
            "audio": "",
            "video": "",
            "notes": "",
            "license": "",
            "ingest": {
                "url": conf.get("url") or "",
                "file": Path(str(conf.get("fileId") or "")).name,
                "device": (conf.get("device") or {}).get("name") or "",
                "at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            },
        },
        "groups": [{"id": "all", "title": "全部", "range": [1, 1]}],
        "units": [{
            "id": uid,
            "index": 1,
            "title": title,
            "lessonLabel": lesson,
            "mediaKind": media_kind,
            "duration": round(duration, 3),
            "audio": tracks,
            "content": content,
            "summary": "",
            "sentenceCount": sentence_count,
        }],
    }


def _exact_copies(cfg, sid: str) -> list[str]:
    """入库后立刻补齐 .exact.m4a；失败只警告，不阻塞课程可用。"""
    warnings: list[str] = []
    sd = store.series_dir(cfg, sid)
    series = store.load_series(cfg, sid)
    for summary in series.get("units") or []:
        try:
            unit = store.load_unit(cfg, sid, summary["id"])
        except (OSError, ValueError):
            continue
        for track in unit.get("audio") or []:
            if (track.get("kind") or "audio") != "audio":
                continue
            rel = str(track.get("url") or "")
            if "://" in rel or not rel:
                continue
            path = sd / rel
            if path.suffix.lower() not in (".mp3", ".ogg", ".wma", ".aac"):
                continue
            if seekfix.ready(path) is not None:
                continue
            if seekfix.build(path) is None:
                warnings.append(
                    f"音频精确副本生成失败：{path.name}；课程仍可播放，但点句定位可能偏早")
    store.invalidate()
    return warnings


def _register_studio_media(cfg, series: dict) -> None:
    """把新入库的媒体登记进 Studio 的媒体白名单。

    Hub 的 StudioSession 目前允许任意路径，但 Studio 的 /studio-api/media
    对未登记文件会 403。这里沿用 lrcstudio.engine.media 的 allow() 机制，
    保证刚导入的课程能被字幕工作台直接打开；如果以后把 Studio 收紧到
    固定根目录，也应该在这个入口补 roots 注册。
    """
    sd = store.series_dir(cfg, series["id"])
    media = sd / "media"
    if media.is_dir():
        studio_media.allow_root(media)


def register_studio_roots(cfg) -> None:
    """Hub 启动时把已有课程的 media 根目录补登记到 Studio 白名单。"""
    for sd in store.list_series_dirs(cfg):
        media = sd / "media"
        if media.is_dir():
            studio_media.allow_root(media)


def import_staged(cfg, stage: Path, course: dict) -> tuple[dict, list[str]]:
    series = store.import_package(cfg, stage, course)
    warnings = _exact_copies(cfg, series["id"])
    # seekfix 可能把音轨切到 .exact.m4a，重新加载后按目录整体登记
    _register_studio_media(cfg, store.load_series(cfg, series["id"]))
    return series, warnings


# ---------------------------------------------------------------- 任务

def _marker(step: str, inner: float) -> float:
    low, high = SPANS[step]
    return round(low + (high - low) * max(0.0, min(1.0, float(inner or 0))), 1)


def _job_payload(conf: dict) -> dict:
    """写进 jobs.json 的配置快照：重试只依赖它，不再找浏览器。"""
    return {
        "url": conf.get("url") or "",
        "fileId": conf.get("fileId") or "",
        "subtitleUrl": conf.get("subtitleUrl") or "",
        "subtitleFileId": conf.get("subtitleFileId") or "",
        "title": conf.get("title") or "",
        "lang": conf.get("lang") or "en",
        "transcribe": bool(conf.get("transcribe", True)),
        "device": dict(conf.get("device") or {}),
    }


def submit(server, payload: dict | None) -> dict:
    cfg = server.cfg
    conf = normalize_config(payload)
    # 出站策略先校验一次：不合法的地址立刻 400，不建任务、不落盘。
    # 任务里还会再校验一遍（覆盖重定向与字幕地址）。
    for key in ("url", "subtitleUrl"):
        if conf.get(key):
            netguard.check(conf[key])
    caps = capabilities(force=True)
    if not caps["ffmpeg"]["ready"]:
        raise IngestError("缺少 ffmpeg，无法处理音视频", caps["ffmpeg"]["hint"])
    if (conf.get("url") and not looks_direct(conf["url"])
            and not caps["downloader"]["ready"]):
        raise IngestError("这个链接是网页而不是音视频直链，Hub 上没有 yt-dlp",
                          caps["downloader"]["hint"])

    display = _guess_name(conf)
    state = {"title": display}
    has_sidecar = bool(conf.get("subtitleUrl") or conf.get("subtitleFileId"))
    pre_warnings: list[str] = []
    if conf.get("transcribe") and not has_sidecar and not caps["asr"]["ready"]:
        pre_warnings.append(str(caps["asr"]["hint"]))
    # 重复导入不再静默生成 demo-2：先告诉用户会另存，原课程不受影响
    guess_title = str(conf.get("title") or display)
    existing_sid = store.find_series_by_title(cfg, guess_title)
    if existing_sid:
        pre_warnings.append(
            f"已存在同名课程「{guess_title}」（{existing_sid}）；"
            "本次会另存为新课程，不会覆盖原来的课程。")

    def run(progress, cancel, on_unit):
        work = cfg.work / "ingest" / uuid.uuid4().hex
        work.mkdir(parents=True, exist_ok=True)
        warnings: list[str] = list(pre_warnings)
        title = state["title"]
        duplicate_of = ""
        last_emit = {"download": -1, "asr": -1}

        def mark(step: str, detail: str, inner: float = 0.0):
            on_unit("source", {"status": "running", "stage": step}, detail)
            progress(STEPS.index(step), len(STEPS), title, detail,
                     percent=_marker(step, inner))

        def download_ratio(ratio):
            pct = int(ratio * 100)
            if pct == last_emit["download"]:
                return
            last_emit["download"] = pct
            mark("resolve", f"正在下载 {pct}%", ratio)

        def asr_ratio(ratio):
            pct = int(ratio * 100)
            if pct == last_emit["asr"]:
                return
            last_emit["asr"] = pct
            mark("transcribe", f"正在识别字幕 {pct}%", 0.05 + ratio * 0.9)

        try:
            mark("resolve", "正在获取来源…")
            source = resolve_source(cfg, conf, work, cancel=cancel,
                                    on_ratio=download_ratio)
            if source.get("title"):
                state["title"] = _clean_title(source["title"], state["title"])
                title = state["title"]
            if cancel is not None and cancel.is_set():
                raise RuntimeError("已取消")

            mark("prepare", "正在读取时长与音轨…", 0.2)
            stage = work / "stage"
            stage.mkdir(parents=True, exist_ok=True)
            prepared = prepare_media(source["media"], work, stage, cancel=cancel)
            mark("prepare", "音轨已就绪", 0.9)

            rows: list[Sentence] | None = None
            lrc_rel = ""
            lrc_sha = ""
            sub_path: Path | None = None
            used_asr = False
            if conf.get("subtitleFileId"):
                sub_path = store.resolve_inbox(cfg, conf["subtitleFileId"])
            elif conf.get("subtitleUrl"):
                try:
                    rows = _rows_from_url(conf["subtitleUrl"], work,
                                          prepared["duration"])
                except Exception as exc:
                    warnings.append(f"字幕链接读取失败：{_reason(exc)}；已跳过外挂字幕")
            elif source.get("subtitles"):
                sub_path = source["subtitles"][0]

            if rows is None and sub_path is not None:
                try:
                    rows = _rows_from_path(sub_path, prepared["duration"])
                except Exception as exc:
                    warnings.append(f"字幕文件解析失败：{_reason(exc)}；已跳过外挂字幕")

            if not rows and conf.get("transcribe"):
                mark("transcribe", "正在识别字幕…", 0.05)
                try:
                    rows, reason = _transcribe(
                        server.studio, prepared["asrMedia"], conf,
                        cancel=cancel, on_ratio=asr_ratio)
                except Exception as exc:
                    if cancel is not None and cancel.is_set():
                        raise RuntimeError("已取消") from exc
                    rows = None
                    warnings.append(f"自动转写失败：{_reason(exc)}；课程已保留音频，"
                                    "可稍后重试或上传字幕")
                else:
                    used_asr = True
                    if reason:
                        warnings.append(str(reason))
            # 关闭自动转写是用户选择，不再额外报警；总结里会注明没有逐句字幕。

            if rows:
                lrc_rel, lrc_sha = _write_lrc(stage, rows)

            mark("package", "正在生成课程包…", 0.1)
            course = build_course(conf, source["name"], title, prepared,
                                  rows, lrc_rel, lrc_sha, warnings=warnings)
            if cancel is not None and cancel.is_set():
                raise RuntimeError("已取消")
            series, more = import_staged(cfg, stage, course)
            warnings.extend(more)
            # 同名课程已存在时会另存为 <id>-2：明确写进结果，不再静默
            same_sid = store.find_series_by_title(
                cfg, series.get("title") or title, exclude=series.get("id") or "")
            duplicate_of = same_sid
            if same_sid:
                warnings.append(
                    f"已存在同名课程「{series.get('title') or title}」，"
                    f"本次保存为新课程「{series.get('id')}」，原课程 {same_sid} 未改动。")
            mark("package", "已入库", 1.0)
            progress(len(STEPS), len(STEPS), title, "完成", percent=100)

            sentences = len(rows or [])
            warning_list = list(dict.fromkeys(warnings))
            delivery = series.get("delivery") or store.delivery_of_units(
                series.get("units") or [])
            delivery_text = {"local": "本地", "external": "外链",
                             "mixed": "本地+外链", "none": "无媒体"}.get(delivery, delivery)
            result = {
                "seriesId": series["id"],
                "title": series.get("title") or title,
                "units": len(series.get("units") or []),
                "sentenceCount": sentences,
                "duration": round(float(prepared.get("duration") or 0), 1),
                "mediaKind": course.get("mediaKind") or "audio",
                "delivery": delivery,
                "status": "partial" if warning_list else "ok",
                "ok": True,
                "summary": f"{series.get('title') or title}："
                           f"{len(series.get('units') or [])} 期 / {sentences} 句"
                           f"（{delivery_text}）",
                "origin": source.get("origin") or "",
                "transcribed": used_asr,
                "duplicateOf": duplicate_of,
                "warnings": warning_list,
                "capabilities": {
                    "downloader": caps["downloader"].get("name") or "",
                    "asr": (caps["asr"].get("backend") or "") if caps["asr"].get("ready") else "",
                },
            }
            on_unit("source", {"action": "result", "result": {
                "title": result["title"],
                "after": sentences,
                "warnings": result["warnings"],
            }}, "课程已入库")
            return result
        finally:
            shutil.rmtree(work, ignore_errors=True)

    meta = {
        "source": "url" if conf.get("url") else "upload",
        "url": conf.get("url") or "",
        "fileId": conf.get("fileId") or "",
        "device": dict(conf.get("device") or {}),
    }
    unit = {"id": "source", "title": display}
    job_id = server.start_job(
        f"添加课程：{display}", "", "ingest", len(STEPS), run,
        calls=0, meta=meta, config=_job_payload(conf), series_title=display,
        units=[unit], stages=list(STEPS))
    return {
        "jobId": job_id,
        "status": "queued",
        "ok": True,
        "summary": f"已提交：{display}",
        "title": display,
        "source": meta["source"],
        "device": meta["device"],
        "warnings": pre_warnings,
        "capabilities": caps,
    }


def retry(server, job_id: str, device: dict | None = None) -> dict:
    with server.jobs_lock:
        job = server.jobs.get(job_id)
        if not job or job.get("op") != "ingest":
            raise FileNotFoundError(f"添加课程任务不存在：{job_id}")
        if job.get("status") not in ("failed", "interrupted", "cancelled"):
            raise ValueError("任务仍在进行或已完成，不需要重试")
        conf = dict(job.get("config") or {})
        source_meta = dict(job.get("meta") or {})
    if not conf.get("url") and not conf.get("fileId"):
        raise ValueError("这个任务没有保存来源信息，无法重试；请重新提交链接或文件")
    if device:
        conf["device"] = device_label(device)
    elif source_meta.get("device"):
        conf["device"] = device_label(source_meta["device"])
    return submit(server, conf)
