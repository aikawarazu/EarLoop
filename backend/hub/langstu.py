"""把 langstu 的 source-site / course-package 纳入 Hub 资源库。
langstu 的数据目录是：
  data/courses/index.json       # albums[] 清单
  data/courses/nce1.json        # 课程包
  data/courses/content/nce1/... # 教材内容
  data/courses/.../*.lrc        # 字幕
这里不重写 langstu 规范，只做三件事：
  1. 解析 index.json / course.json；
  2. 把相对路径按清单 URL 或本地目录解析；
  3. 将 content/lrc 落到本机，音频可按需下载，最后交给 store.import_package。
"""
from __future__ import annotations

import argparse
import copy
import json
import mimetypes
import shutil
import tempfile
import uuid
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlparse, urlunparse

from lrcstudio.engine.pack import safe_id

from . import netguard, store
from .config import Config

USER_AGENT = "LinguaHub/0.2 (+https://github.com/aikawarazu/langstu)"
TIMEOUT = 30
MAX_MEDIA = 1024 ** 3
MAX_MEDIA_TOTAL = 2 * 1024 ** 3
MAX_JSON = 16 * 1024 ** 2
MAX_ALBUMS = 20
MAX_UNITS = 500
MEDIA_KEYS = ("url", "lrc", "poster")


def _size_text(size: int) -> str:
    mb = int(size) / 1024 ** 2
    return f"{mb:.0f} MB" if mb >= 1 else f"{int(size)} B"


class _Budget:
    """单次导入的媒体体积预算；超限直接报错，由调用方整张专辑回滚。"""

    def __init__(self, limit: int):
        self.limit = int(limit)
        self.used = 0

    def spend(self, amount: int, label: str = "") -> None:
        self.used += int(amount)
        if self.used > self.limit:
            raise ValueError(
                f"媒体写入超过单次上限 {_size_text(self.limit)}"
                f"（当前 {_size_text(self.used)}，{label or '未知文件'}）"
            )


def is_remote(value: str) -> bool:
    return str(value or "").startswith(("http://", "https://"))


def _reason(exc: Exception) -> str:
    """URLError 在 Windows 上有时 str(e) 为空，把 reason 取出来。"""
    reason = getattr(exc, "reason", None)
    text = str(reason or exc).strip()
    return text or type(exc).__name__


def _base(value: str | Path) -> str:
    """返回用于 urljoin / 相对路径解析的基址。"""
    raw = str(value or "")
    if is_remote(raw):
        parsed = urlparse(raw)
        if parsed.path.endswith("/"):
            return raw
        # index.json / nce1.json 的父目录；urljoin 需要目录基址（带 /）。
        parent = parsed.path.rsplit("/", 1)[0] + "/"
        return urlunparse(parsed._replace(path=parent, params="", query="", fragment=""))
    p = Path(raw)
    return str(p if p.is_dir() else p.parent)


def _join(base: str, ref: str) -> str:
    ref = str(ref or "").strip()
    if not ref:
        return ""
    if is_remote(ref):
        return ref
    if is_remote(base):
        return urljoin(base if base.endswith("/") else base + "/", ref)
    return str((Path(base) / ref).resolve())


def _read_bytes(url: str, limit: int = MAX_JSON) -> bytes:
    if not is_remote(url):
        p = Path(url)
        size = p.stat().st_size
        if size > limit:
            raise ValueError(f"文件超过 {_size_text(limit)}：{p.name}")
        return p.read_bytes()
    with netguard.open_url(url, timeout=TIMEOUT,
                           headers={"User-Agent": USER_AGENT}) as r:
        data = r.read(limit + 1)
    if len(data) > limit:
        raise ValueError(f"文件超过 {_size_text(limit)}：{url}")
    return data


def _read_json(source: str | Path) -> tuple[dict, str]:
    raw = str(source)
    if is_remote(raw):
        data = json.loads(_read_bytes(raw).decode("utf-8-sig"))
        return data, raw
    p = Path(raw).resolve()
    data = json.loads(p.read_text(encoding="utf-8-sig"))
    return data, str(p)


def _guess_ext(url: str, kind: str = "audio", content_type: str = "") -> str:
    suffix = Path(urlparse(url).path).suffix.lower()
    if suffix in {
        ".mp3", ".m4a", ".aac", ".wav", ".flac", ".ogg", ".opus", ".wma",
        ".mp4", ".m4v", ".webm", ".mkv", ".mov",
    }:
        return suffix
    guessed = mimetypes.guess_extension((content_type or "").split(";")[0].strip()) or ""
    if guessed in {".mp3", ".m4a", ".aac", ".wav", ".flac", ".ogg", ".opus", ".wma",
                   ".mp4", ".m4v", ".webm", ".mkv", ".mov"}:
        return guessed
    return ".mp4" if kind == "video" else ".mp3"


def _download(url: str, dest: Path, *, kind: str = "audio",
              budget: _Budget | None = None) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    if not is_remote(url):
        size = Path(url).stat().st_size
        if budget is not None:
            budget.spend(size, Path(url).name)
        shutil.copy2(Path(url), dest)
        return dest
    req_headers = {"User-Agent": USER_AGENT}
    total = 0
    with netguard.open_url(url, timeout=TIMEOUT, headers=req_headers) as r, \
            open(dest, "wb") as fh:
        while True:
            chunk = r.read(1024 * 1024)
            if not chunk:
                break
            total += len(chunk)
            if total > MAX_MEDIA:
                raise ValueError(f"媒体超过 1 GB：{url}")
            if budget is not None:
                budget.spend(len(chunk), url)
            fh.write(chunk)
    return dest


def _download_text(url: str, dest: Path) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    if not is_remote(url):
        shutil.copy2(Path(url), dest)
    else:
        dest.write_bytes(_read_bytes(url))
    return dest


def _content_from_ref(ref: str, base: str) -> dict | None:
    url = _join(base, ref)
    if not url:
        return None
    try:
        data = json.loads(_read_bytes(url).decode("utf-8-sig"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def _stage(
    course: dict,
    base: str,
    stage: Path,
    *,
    download_media: bool,
    download_subtitles: bool,
    warnings: list[str],
    budget: _Budget | None = None,
) -> dict:
    """把课程包里的相对资源落到 stage，content 直接内联，lrc 落盘。

    媒体策略（显式）：
      - 本地文件必须复制进 stage，交付时才是“本地课程包”；
      - 远程媒体默认不下载，保留绝对外链，标记为 external；
      - download_media=True 才下载远程媒体，任何一条失败都抛错，由调用方回滚整张专辑，
        不允许产出“一半本地一半外链”却不自知的结果。
    """
    data = copy.deepcopy(course)
    media = stage / "media"
    subs = stage / "subs"
    media.mkdir(parents=True, exist_ok=True)
    subs.mkdir(parents=True, exist_ok=True)

    for raw in data.get("units") or []:
        uid = safe_id(raw.get("id") or "unit")
        # 教材正文：langstu 通常用 contentRef；能取到就内联，避免导入后为空。
        content_ref = str(raw.get("contentRef") or "")
        if content_ref and not isinstance(raw.get("content"), dict):
            content = _content_from_ref(content_ref, base)
            if content is not None:
                raw["content"] = content
            else:
                warnings.append(f"{uid} 教材内容未找到：{content_ref}")

        for track in raw.get("audio") or []:
            variant = safe_id(track.get("variant") or track.get("id") or "main")
            kind = track.get("kind") or "audio"
            url = str(track.get("url") or "")
            if url:
                resolved = _join(base, url)
                if is_remote(resolved) and not download_media:
                    # 外链媒体：不下载、不代理，原样交给客户端。
                    track["url"] = resolved
                else:
                    try:
                        suffix = _guess_ext(resolved, kind)
                        name = f"{uid}.{variant}.{uuid.uuid4().hex[:6]}{suffix}"
                        dst = _download(resolved, media / name, kind=kind,
                                        budget=budget)
                        track["url"] = f"media/{dst.name}"
                    except Exception as exc:
                        raise ValueError(
                            f"{uid}/{variant} 音频未落盘：{_reason(exc)}") from exc

            packs = track.get("subtitles") or []
            if track.get("lrc"):
                packs = packs + [{"id": "main", "file": track["lrc"]}]
            new_packs = []
            for i, pack in enumerate(packs, 1):
                lrc_url = str(pack.get("file") or "")
                if not lrc_url:
                    continue
                resolved_lrc = _join(base, lrc_url)
                # 本地 LRC 一律复制；远程 LRC 只在清单本身是远程且允许下载时抓取。
                # 本地清单保持离线语义，不因为一条外链字幕逐张超时。
                fetch_lrc = ((not is_remote(resolved_lrc)) or
                             (is_remote(base) and download_subtitles))
                if fetch_lrc:
                    try:
                        suffix = Path(urlparse(resolved_lrc).path).suffix or ".lrc"
                        name = f"{uid}.{variant}.{i}{suffix}"
                        dst = _download_text(resolved_lrc, subs / name)
                        lrc_url = f"subs/{dst.name}"
                    except Exception as exc:
                        warnings.append(f"{uid}/{variant} 字幕未落盘：{_reason(exc)}")
                        # 保留远端地址；APK 仍可自行加载
                else:
                    lrc_url = resolved_lrc
                new_packs.append({**pack, "file": lrc_url})
            if new_packs:
                track["subtitles"] = new_packs
                track.pop("lrc", None)

        # 本地视频（langstu 的 B 站视频由 provider 标记，保持外链不动）
        video = raw.get("video") or {}
        if isinstance(video, dict) and video.get("url") and not video.get("provider"):
            resolved = _join(base, str(video["url"]))
            if is_remote(resolved) and not download_media:
                video["url"] = resolved
            else:
                try:
                    suffix = _guess_ext(resolved, "video")
                    name = f"{uid}.video.{uuid.uuid4().hex[:6]}{suffix}"
                    dst = _download(resolved, media / name, kind="video",
                                    budget=budget)
                    video["url"] = f"media/{dst.name}"
                except Exception as exc:
                    raise ValueError(f"{uid} 视频未落盘：{_reason(exc)}") from exc
            if video.get("url"):
                raw["video"] = video

    return data


def _source_marker(album_id: str, album_url: str) -> dict:
    return {"id": album_id, "url": album_url}


def _already_imported(cfg: Config, marker: dict) -> dict | None:
    """用来源标记避免重复点击导入生成 nce1-2、nce1-3。"""
    for p in store.list_series_dirs(cfg):
        series = store.read_json(p / "series.json") or {}
        source = series.get("source") if isinstance(series.get("source"), dict) else {}
        lang = source.get("langstu") if isinstance(source.get("langstu"), dict) else {}
        if not lang:
            continue
        if marker.get("url") and lang.get("url") == marker["url"]:
            return series
        if marker.get("id") and lang.get("id") == marker["id"]:
            return series
    return None


def import_source(
    cfg: Config,
    source: str | Path,
    *,
    album_ids: list[str] | None = None,
    download_media: bool = False,
    download_subtitles: bool = True,
    max_albums: int = MAX_ALBUMS,
    max_units: int = MAX_UNITS,
    max_media_bytes: int = MAX_MEDIA_TOTAL,
) -> dict:
    """导入一个 langstu 清单（index.json）或单个课程包。

    结果恒带 status/ok/summary：imported（全部成功）、partial（有成功也有失败）、
    failed（全部失败）、skipped（全是已导入或超上限）、empty（清单里没有可导入项）。
    单张专辑失败时既不会留下半成品系列，也不会把外链媒体误当成“本地课程包”。
    """
    if not is_remote(str(source)):
        p = Path(source)
        if p.is_dir():
            for name in ("index.json", "course.json"):
                if (p / name).is_file():
                    source = p / name
                    break
            else:
                raise FileNotFoundError(f"目录里没有 index.json / course.json：{p}")
    try:
        manifest, manifest_base = _read_json(source)
    except Exception as exc:
        raise ValueError(
            f"无法读取 Langstu 清单 {source}：{_reason(exc)}。"
            "如果 CDN 被当前网络/防火墙中断，请在管理台改用本机目录或 index.json 路径。"
        ) from exc
    albums = manifest.get("albums")
    items: list[dict] = []
    if isinstance(albums, list) and albums:
        for a in albums:
            if not isinstance(a, dict):
                continue
            items.append({
                "id": str(a.get("id") or ""),
                "title": str(a.get("title") or a.get("id") or ""),
                "url": str(a.get("url") or ""),
                "inline": None,
            })
    else:
        # 直接把 course.json 当作单专辑清单
        items.append({
            "id": str(manifest.get("id") or ""),
            "title": str(manifest.get("title") or manifest.get("id") or ""),
            "url": "",
            "inline": manifest,
        })

    imported: list[dict] = []
    skipped: list[dict] = []
    errors: list[dict] = []
    warnings: list[str] = []
    license_text = str(manifest.get("license") or "")
    manifest_dir = _base(manifest_base)

    if album_ids:
        wanted = {str(x) for x in album_ids}
        known = {x["id"] for x in items}
        missing = wanted - known
        if missing:
            warnings.append("清单里没有这些专辑：" + "、".join(sorted(missing)))
        items = [x for x in items if x["id"] in wanted]

    # 范围上限：超出的专辑不静默导入，而是明确登记为 skipped。
    truncated = len(items) > max(0, int(max_albums))
    if truncated:
        for extra in items[max(0, int(max_albums)):]:
            skipped.append({
                "id": extra["id"],
                "title": extra["title"],
                "status": "skipped",
                "reason": f"超过单次导入上限 {max_albums} 个专辑，请分批或用 albums 指定",
            })
        items = items[:max(0, int(max_albums))]

    budget = _Budget(max_media_bytes)
    for item in items:
        album_id = item["id"]
        album_url = _join(manifest_dir, item["url"]) if item["url"] else manifest_base
        marker = _source_marker(album_id, album_url)
        old = _already_imported(cfg, marker)
        if old is not None:
            skipped.append({"id": old.get("id"), "title": old.get("title"),
                            "status": "skipped", "reason": "已导入"})
            continue
        album_warnings: list[str] = []
        stage: Path | None = None
        try:
            if item["inline"] is not None:
                course = copy.deepcopy(item["inline"])
            else:
                if not item["url"]:
                    raise ValueError("专辑没有 url")
                course, album_url = _read_json(album_url)
            if not isinstance(course, dict) or not course.get("title"):
                raise ValueError("不是合法的 langstu 课程包（缺 title）")
            units = course.get("units") or []
            if not isinstance(units, list) or len(units) > max(0, int(max_units)):
                raise ValueError(
                    f"课程包单元数 {len(units) if isinstance(units, list) else '?'} "
                    f"超过单次上限 {max_units}")

            course.setdefault("source", {})
            if not isinstance(course["source"], dict):
                course["source"] = {}
            course["source"]["langstu"] = marker
            if license_text:
                course["source"].setdefault("license", license_text)

            stage = Path(tempfile.mkdtemp(prefix="langstu-", dir=str(cfg.inbox)))
            prepared = _stage(
                course, _base(album_url), stage,
                download_media=download_media,
                download_subtitles=download_subtitles,
                warnings=album_warnings,
                budget=budget,
            )
            series = store.import_package(cfg, stage, prepared)
            warnings.extend(album_warnings)
            imported.append({
                "id": series["id"],
                "title": series.get("title"),
                "units": len(series.get("units") or []),
                "delivery": series.get("delivery") or "none",
                "status": "imported",
                "warnings": album_warnings,
            })
        except Exception as exc:
            warnings.extend(album_warnings)
            errors.append({"id": album_id, "title": item["title"],
                           "status": "failed", "error": _reason(exc),
                           "warnings": album_warnings})
        finally:
            if stage is not None:
                shutil.rmtree(stage, ignore_errors=True)

    if imported and not errors and not truncated:
        status = "imported"
    elif imported:
        status = "partial"
    elif errors:
        status = "failed"
    elif skipped:
        status = "skipped"
    else:
        status = "empty"

    delivery_counts: dict[str, int] = {}
    for row in imported:
        key = row.get("delivery") or "none"
        delivery_counts[key] = delivery_counts.get(key, 0) + 1

    return {
        "source": str(source),
        "status": status,
        "ok": status in ("imported", "skipped"),
        "imported": imported,
        "skipped": skipped,
        "errors": errors,
        "warnings": warnings,
        "truncated": truncated,
        "policy": {
            "downloadMedia": bool(download_media),
            "downloadSubtitles": bool(download_subtitles),
        },
        "limits": {
            "maxAlbums": max_albums,
            "maxUnits": max_units,
            "maxMediaBytes": max_media_bytes,
        },
        "summary": {
            "imported": len(imported),
            "skipped": len(skipped),
            "failed": len(errors),
            "delivery": delivery_counts,
            "mediaBytes": budget.used,
        },
    }


def _cli(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="导入 langstu 资源到 Lingua Hub")
    ap.add_argument("source", help="index.json / course.json，或 http(s) URL")
    ap.add_argument("--data", default=str(Path(__file__).resolve().parents[2] / "data"))
    ap.add_argument("--album", action="append", default=[], help="只导入指定专辑，可重复")
    ap.add_argument("--download-media", action="store_true", help="把音频/视频也下载到本机")
    ap.add_argument("--no-subtitles", action="store_true", help="不下载字幕")
    args = ap.parse_args(argv)
    cfg = Config(data=Path(args.data), legacy_roots=[])
    result = import_source(
        cfg, args.source, album_ids=args.album or None,
        download_media=args.download_media,
        download_subtitles=not args.no_subtitles,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if not result["errors"] else 1


if __name__ == "__main__":
    raise SystemExit(_cli())
