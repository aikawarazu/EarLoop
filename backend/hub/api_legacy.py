"""旧接口：/index.json、/api/*、PWA 兼容端点、旧版上传。

这些路径被 Android 旧版本和 PWA 直接引用，行为必须保持不变；
新代码一律走 api_v1.py，这里只做兼容与转发。
"""
from __future__ import annotations

import json
import mimetypes
import re
import threading
import time
import uuid
import zipfile
from pathlib import Path
from urllib.parse import quote, unquote

from lrcstudio.engine.lrc import parse_any

from . import importer, pack, seekfix, storage, store
from .transport import (MAX_BODY, course_target, read_json_course,
                        read_zip_course, safe_join, safe_upload_name)


class ApiLegacy:
    # ------------------------------------------------------------ GET
    def legacy_health(self, m, q):
        cfg = self.server.cfg
        snap = store.library_snapshot(cfg)
        return self._json(200, {
            "ok": True, "name": "lingua-hub", "version": "0.2.2",
            "series": len(snap["series"]),
            "episodes": sum(s.get("units") or 0 for s in snap["series"]),
            "revision": snap["revision"],
            "storage": storage.describe(cfg.store),
        })

    def legacy_courses(self, m, q):
        return self._json(200, pack.courses_payload(self.server.cfg))

    def legacy_course(self, m, q):
        cfg = self.server.cfg
        rel = (q.get("path") or [""])[0]
        unq = unquote(rel or "").lstrip("/")
        mm = re.match(r"^api/v1/course/([^/]+)\.json$", unq)
        if mm:
            sid = mm.group(1)
            data = pack.course_json(cfg, sid, self._base() + f"/library/{sid}/")
        else:
            data = self._course_payload(rel)
        if data is None:
            return self._error(404, "找不到或无法解析这个课程包", "not_found")
        return self._json(200, data)

    def legacy_course_file(self, m, q):
        return self._serve_course_file((q.get("p") or [""])[0],
                                       (q.get("f") or [""])[0])

    def legacy_rescan(self, m, q):
        cfg = self.server.cfg
        store.invalidate()
        return self._json(200, {"ok": True,
                                "revision": store.library_snapshot(cfg)["revision"]})

    def legacy_subtitles(self, m, q):
        cfg = self.server.cfg
        rel = (q.get("path") or [""])[0]
        if not rel:
            raise ValueError("缺少 path")
        target = Path(rel)
        if not target.is_file():
            target = (cfg.courses / rel).resolve()
        if not target.is_file():
            for root in cfg.legacy_roots:
                cand = (root / rel).resolve()
                if cand.is_file():
                    target = cand
                    break
        if not target.is_file():
            raise FileNotFoundError(rel)
        rows = parse_any(target.read_text(encoding="utf-8-sig", errors="replace"),
                         target.name)
        return self._json(200, {
            "packs": [{"id": "main", "label": "字幕", "file": rel,
                       "sentences": [s.to_dict() for s in rows]}],
            "sentences": [s.to_dict() for s in rows],
        })

    def legacy_app_version(self, m, q):
        return self._json(200, self._app_version())

    def legacy_sync(self, m, q):
        return self._json(200, pack.pwa_sync(
            self.server.cfg, (q.get("since") or [""])[0]))

    # ------------------------------------------------------------ PWA 兼容
    def pwa_library(self, m, q):
        return self._json(200, pack.pwa_library(self.server.cfg))

    def pwa_series(self, m, q):
        return self._json(200, pack.pwa_series(self.server.cfg, m.group("sid")))

    def pwa_episode(self, m, q):
        cfg = self.server.cfg
        sid, uid = m.group("sid"), m.group("uid")
        unit = store.load_unit(cfg, sid, uid)
        seekfix.apply(unit, store.series_dir(cfg, sid))
        unit["content"] = store.load_content(cfg, sid, unit)
        # 音轨换成精确副本后 rev 必须跟着变，否则网页端会一直用 IndexedDB 里的旧缓存
        unit["rev"] = store.unit_rev(unit, unit["content"])
        unit["revision"] = unit["rev"]
        subs = []
        for audio_index, track in enumerate(unit.get("audio") or []):
            for p in track.get("subtitles") or []:
                pack = dict(p)
                pack["lrc"] = pack.get("file") or pack.get("lrc") or ""
                pack["segments"] = pack.get("segments")
                pack["audioIndex"] = audio_index
                subs.append(pack)
            track.pop("subtitles", None)
        for p in unit.get("subtitles") or []:
            pack = dict(p)
            pack["lrc"] = pack.get("file") or pack.get("lrc") or ""
            pack["segments"] = pack.get("segments")
            pack["audioIndex"] = pack.get("audioIndex", -1)
            subs.append(pack)
        unit["subtitles"] = subs
        if getattr(cfg, "use_oss", False):
            self._rewrite_episode_for_oss(cfg, sid, unit)
        return self._json(200, unit)

    @staticmethod
    def _rewrite_episode_for_oss(cfg, sid: str, unit: dict) -> None:
        """OSS 模式：把单期里的资源地址改成 OSS 预签名直链，客户端直连 OSS。

        原文不再内联进响应（前端按 contentRef 直接向 OSS 取 JSON）；
        rev 已在改写前用原始相对数据算好，不受预签名地址/有效期影响。
        """
        if unit.get("poster"):
            unit["poster"] = pack.media_ref(cfg, sid, unit["poster"])
        if unit.get("contentRef"):
            unit["contentRef"] = pack.media_ref(cfg, sid, unit["contentRef"])
        for track in unit.get("audio") or []:
            for field in ("url", "lrc", "poster"):
                if track.get(field):
                    track[field] = pack.media_ref(cfg, sid, track[field])
        for sub in unit.get("subtitles") or []:
            src = sub.get("file") or sub.get("lrc") or ""
            if src:
                url = pack.media_ref(cfg, sid, src)
                sub["file"] = url
                sub["lrc"] = url
        unit.pop("content", None)

    # ------------------------------------------------------------ POST
    def legacy_upload(self, m, q):
        """旧站 /api/upload：课程包自动解包入库，媒体落 inbox。"""
        cfg = self.server.cfg
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            raise ValueError("缺少 Content-Length")
        if length > MAX_BODY:
            raise ValueError("文件超过 4 GB")
        name = safe_upload_name(unquote(self.headers.get("X-File-Name") or ""))
        is_pack = Path(name).suffix.lower() in (".zip", ".json")
        folder = (cfg.data / "imports") if is_pack else cfg.inbox
        folder = folder / uuid.uuid4().hex
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / name
        left = length
        with open(target, "wb") as f:
            while left > 0:
                chunk = self.rfile.read(min(1024 * 1024, left))
                if not chunk:
                    break
                left -= len(chunk)
                f.write(chunk)
        result = {"name": name, "path": str(target), "size": target.stat().st_size}
        if is_pack:
            try:
                imported = importer.import_package(cfg, target)
                result.update({"ok": True, "imported": imported["id"],
                               "series": imported})
            except Exception as e:
                result.update({"ok": False, "error": str(e)})
        else:
            result["fileId"] = f"inbox/{folder.name}/{name}"
        return self._json(200, result)

    def legacy_delete(self, m, q):
        return self._json(200, self._delete_path(self._body()))

    def legacy_app_log(self, m, q):
        cfg = self.server.cfg
        p = self._body()
        cfg.logs.mkdir(parents=True, exist_ok=True)
        with open(cfg.logs / "app.log", "a", encoding="utf-8") as f:
            f.write(json.dumps(p, ensure_ascii=False) + "\n")
        return self._json(200, {"ok": True})

    # ------------------------------------------------------------ 意见反馈
    # Hub 是 ThreadingHTTPServer：读全文 / 改 / 重写必须整体加锁。
    _feedback_lock = threading.Lock()

    def _feedback_path(self):
        return self.server.cfg.logs / "feedback.jsonl"

    def _read_feedback(self):
        path = self._feedback_path()
        if not path.exists():
            return []
        items = []
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict):
                items.append(row)
        return items

    def _write_feedback(self, items):
        cfg = self.server.cfg
        cfg.logs.mkdir(parents=True, exist_ok=True)
        tmp = cfg.logs / "feedback.jsonl.tmp"
        text = "".join(json.dumps(x, ensure_ascii=False) + "\n" for x in items)
        tmp.write_text(text, encoding="utf-8")
        tmp.replace(self._feedback_path())

    def legacy_feedback_post(self, m, q):
        p = self._body()
        fid = str(p.get("id", "")).strip() if isinstance(p, dict) else ""
        if not fid:
            return self._json(400, {"error": "缺少反馈 id"})
        with self._feedback_lock:
            items = self._read_feedback()
            # 幂等：同一客户端 id 只落一条，重提交返回原记录。
            for old in items:
                if old.get("id") == fid:
                    return self._json(200, {
                        "ok": True, "id": fid,
                        "status": old.get("status", "sent"),
                        "reply": old.get("reply", ""), "item": old,
                    })
            record = {
                key: p.get(key, "") for key in
                ("id", "text", "contact", "withDiag", "status",
                 "createdAt", "updatedAt", "reply")
            }
            record["id"] = fid
            record.setdefault("status", "sent")
            if isinstance(p.get("diag"), dict):
                record["diag"] = p["diag"]
            items.append(record)
            self._write_feedback(items)
        return self._json(200, {
            "ok": True, "id": fid,
            "status": record["status"], "reply": record.get("reply", ""),
            "item": record,
        })

    def legacy_feedback_list(self, m, q):
        with self._feedback_lock:
            items = self._read_feedback()
        try:
            since = int(q.get("since", 0) or 0)
        except (TypeError, ValueError):
            since = 0
        status = str(q.get("status", "") or "").strip()
        if status:
            items = [x for x in items if x.get("status") == status]
        if since > 0:
            items = [x for x in items if int(x.get("updatedAt", 0) or 0) >= since]
        total = len(items)
        try:
            offset = max(0, int(q.get("offset", 0) or 0))
            limit = int(q.get("limit", total) or total)
        except (TypeError, ValueError):
            offset, limit = 0, total
        return self._json(200, {"items": items[offset:offset + limit], "total": total})

    def legacy_feedback_patch(self, m, q):
        fid = m.group("id") if m else ""
        p = self._body()
        with self._feedback_lock:
            items = self._read_feedback()
            found = None
            for item in items:
                if item.get("id") == fid:
                    if "status" in p:
                        item["status"] = p["status"]
                    if "reply" in p:
                        item["reply"] = p["reply"]
                    item["updatedAt"] = p.get("updatedAt", int(time.time() * 1000))
                    found = item
                    break
            if found is None:
                return self._json(404, {"error": "反馈不存在"})
            self._write_feedback(items)
        return self._json(200, {"ok": True, "item": found})

    # ------------------------------------------------------------ 课程包读取
    def _course_payload(self, rel: str):
        cfg = self.server.cfg
        target = course_target(cfg, rel)
        if target is None:
            return None
        if target.suffix.lower() == ".zip":
            data = read_zip_course(target)
        elif target.suffix.lower() == ".json":
            data = read_json_course(target)
        else:
            data = None
        if not data:
            return None
        p = quote(rel, safe="")
        is_zip = target.suffix.lower() == ".zip"
        zf = zipfile.ZipFile(target) if is_zip else None

        def api_file(value):
            s = str(value or "").strip()
            if not s or s.startswith("/") or re.match(r"^[A-Za-z][A-Za-z0-9+.-]*:", s):
                return s
            return "/api/course-file?p=" + p + "&f=" + quote(s, safe="")

        def has(name):
            return (name in zf.namelist()) if is_zip else (target.parent / name).is_file()

        def pack_text(name):
            if is_zip:
                return zf.read(name).decode("utf-8-sig")
            return (target.parent / name).read_text(encoding="utf-8-sig")

        out = dict(data)
        units = []
        for u in data["units"]:
            if not isinstance(u, dict):
                units.append(u)
                continue
            nu = dict(u)
            if nu.get("contentRef"):
                nu["contentRef"] = api_file(nu["contentRef"])
            if isinstance(nu.get("audio"), list):
                tracks = []
                for a in nu["audio"]:
                    if isinstance(a, dict):
                        na = dict(a)
                        if na.get("url"):
                            na["url"] = api_file(na["url"])
                        if na.get("lrc"):
                            na["lrc"] = api_file(na["lrc"])
                        tracks.append(na)
                    else:
                        tracks.append(a)
                nu["audio"] = tracks
            if isinstance(nu.get("subtitles"), list):
                subs = []
                for st in nu["subtitles"]:
                    if isinstance(st, dict):
                        ns = dict(st)
                        if ns.get("lrc"):
                            ns["lrc"] = api_file(ns["lrc"])
                        subs.append(ns)
                    else:
                        subs.append(st)
                nu["subtitles"] = subs
            uid = str(nu.get("id") or "")
            if uid:
                zh = "subtitles/" + uid + ".zh.lrc"
                if has(zh):
                    subs = [x for x in (nu.get("subtitles") or []) if isinstance(x, dict)]
                    zu = api_file(zh)
                    if zu not in {str(x.get("lrc") or "") for x in subs}:
                        subs.append({"label": "中文字幕", "lrc": zu, "lang": "zh"})
                        nu["subtitles"] = subs
                study = "content/" + uid + ".study.json"
                if has(study):
                    try:
                        extra = json.loads(pack_text(study))
                        if isinstance(extra, dict):
                            merged = dict(nu.get("content") or {})
                            merged.update(extra)
                            nu["content"] = merged
                    except Exception:
                        pass
            units.append(nu)
        if zf:
            zf.close()
        out["units"] = units
        out["origin"] = "backend"
        out["backendPath"] = rel
        out["mediaKind"] = out.get("mediaKind") or "audio"
        return out

    def _serve_course_file(self, rel: str, entry: str) -> None:
        cfg = self.server.cfg
        target = course_target(cfg, rel)
        if target is None or not entry:
            self._error(404, "找不到课程包内文件", "not_found")
            return
        entry = "/".join(p for p in entry.replace("\\", "/").split("/") if p)
        if not entry or ".." in entry.split("/"):
            self._error(403, "路径越界", "forbidden")
            return
        is_zip = target.suffix.lower() == ".zip"
        zf = None
        fp = None
        if is_zip:
            try:
                zf = zipfile.ZipFile(target)
                info = zf.getinfo(entry)
                total = info.file_size
            except Exception:
                if zf:
                    zf.close()
                self._error(404, "文件不存在", "not_found")
                return
        else:
            try:
                fp = safe_join(target.parent, entry)
            except PermissionError:
                self._error(403, "路径越界", "forbidden")
                return
            if not fp.is_file():
                self._error(404, "文件不存在", "not_found")
                return
            total = fp.stat().st_size

        start, end, status = 0, max(0, total - 1), 200
        rng = self.headers.get("Range")
        if rng and rng.startswith("bytes="):
            spec = rng[6:].split(",")[0].strip()
            try:
                if spec.startswith("-"):
                    start = max(0, total - int(spec[1:]))
                else:
                    a, _, b = spec.partition("-")
                    start = int(a) if a else 0
                    end = int(b) if b else total - 1
                end = min(end, total - 1)
                if start > end or start >= total:
                    raise ValueError
                status = 206
            except Exception:
                if zf:
                    zf.close()
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{total}")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return

        length = end - start + 1
        ctype = mimetypes.guess_type(entry)[0] or "application/octet-stream"
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(length))
        self.send_header("Accept-Ranges", "bytes")
        self._cors_header()
        self.send_header("Cache-Control", "public, max-age=3600")
        if status == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{total}")
        self.end_headers()
        if self.command == "HEAD":
            if zf:
                zf.close()
            return
        try:
            stream = zf.open(entry) if is_zip else open(fp, "rb")
            with stream:
                stream.seek(start)
                left = length
                while left > 0:
                    buf = stream.read(min(256 * 1024, left))
                    if not buf:
                        break
                    self.wfile.write(buf)
                    left -= len(buf)
        except (BrokenPipeError, ConnectionResetError):
            pass
        finally:
            if zf:
                zf.close()

    def _app_version(self) -> dict:
        """读 assembleRelease 生成的 version.json，返回 AppUpdater 需要的完整字段。"""
        cfg = self.server.cfg
        root = cfg.app_dir
        if root is None or not root.is_dir():
            return {"error": "没有找到 APK 输出目录：先运行 assembleRelease，或用 --app 指定"}
        meta: dict = {}
        meta_file = root / "version.json"
        if meta_file.is_file():
            try:
                meta = json.loads(meta_file.read_text("utf-8"))
            except Exception as exc:
                return {"error": f"version.json 解析失败：{exc}"}
        if not meta:
            # writeUpdateMeta 还没跑过时，退回 AGP 的 output-metadata.json
            om = root / "output-metadata.json"
            if om.is_file():
                try:
                    elements = json.loads(om.read_text("utf-8")).get("elements") or []
                    if elements:
                        e = elements[0]
                        meta = {"versionCode": e.get("versionCode") or 0,
                                "versionName": e.get("versionName") or "",
                                "apk": e.get("outputFile") or ""}
                except Exception:
                    meta = {}
        apk_name = str(meta.get("apk") or "").strip()
        if not apk_name:
            apks = sorted(root.glob("*.apk"),
                          key=lambda p: p.stat().st_mtime, reverse=True)
            apk_name = apks[0].name if apks else ""
        apk = root / apk_name if apk_name else None
        if apk is None or not apk.is_file():
            return {"error": f"APK 不存在：{apk_name or '目录里没有 .apk'}"}
        try:
            version_code = int(meta.get("versionCode") or 0)
        except (TypeError, ValueError):
            version_code = 0
        if version_code <= 0:
            return {"error": "APK 目录缺少版本号：重新运行 assembleRelease 生成 version.json"}
        name = apk.name
        size = int(meta.get("size") or 0) or apk.stat().st_size
        return {
            "schemaVersion": 1,
            "kind": "lingua-app-update",
            "versionCode": version_code,
            "versionName": str(meta.get("versionName") or version_code),
            "path": f"app/{name}",
            "apk": name,
            "url": f"/app/{quote(name)}",
            "size": size,
            "sha256": str(meta.get("sha256") or ""),
            "notes": str(meta.get("notes") or ""),
        }

    def _delete_path(self, p: dict) -> dict:
        cfg = self.server.cfg
        raw = str(p.get("path") or "")
        if not raw:
            raise ValueError("缺少 path")
        if raw in {s["id"] for s in store.library_snapshot(cfg)["series"]}:
            return store.delete_series(cfg, raw)
        for i, root in enumerate(cfg.legacy_roots):
            if raw.startswith(f"legacy/{i}/"):
                target = safe_join(root, raw[len(f"legacy/{i}/"):])
                target.unlink(missing_ok=True)
                store.invalidate()
                return {"deleted": raw}
        raise FileNotFoundError(raw)
