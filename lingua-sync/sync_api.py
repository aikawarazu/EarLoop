#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""sync_api.py · 「系列 → 期」资源的数据层（纯逻辑，不碰 HTTP）

历史说明：这份数据层原先同时给 lingua-sync/server.py（8788）和
lingua-android/tools/webserve/serve.py（31366，langsync.local）使用。2026-11-20 起
两个 HTTP 服务已收敛到 Lingua Hub（backend/run.py），本模块只作为历史数据层参考
保留；Hub 使用自己的 store / pack 实现，不再导入本模块。
"""
import hashlib
import json
import os
import re
import time

SAFE_ID = re.compile(r"^[A-Za-z0-9._-]+$")


def safe_id(value):
    """不接受路径分隔符与空值，避免越界读取。"""
    s = str(value or "")
    return s if SAFE_ID.match(s) else None


def file_sig(path):
    try:
        st = os.stat(path)
        return "%d:%d" % (st.st_mtime_ns, st.st_size)
    except OSError:
        return ""


def series_revision(sdir):
    h = hashlib.sha1()
    files = [os.path.join(sdir, "series.json")]
    epd = os.path.join(sdir, "episodes")
    if os.path.isdir(epd):
        files += [os.path.join(epd, f) for f in sorted(os.listdir(epd)) if f.lower().endswith(".json")]
    for f in files:
        h.update(os.path.basename(f).encode("utf-8"))
        h.update(file_sig(f).encode("ascii"))
    return h.hexdigest()[:16]


def load_json(path):
    with open(path, "r", encoding="utf-8") as fp:
        return json.load(fp)


def series_dir(root, sid):
    sid = safe_id(sid)
    if not sid:
        return None, None
    d = os.path.join(root, sid)
    if not os.path.isdir(d):
        return None, None
    return sid, d


def scan_library(root):
    series = []
    try:
        names = sorted(os.listdir(root))
    except OSError:
        names = []
    for name in names:
        sdir = os.path.join(root, name)
        sp = os.path.join(sdir, "series.json")
        if not os.path.isfile(sp):
            continue
        try:
            s = load_json(sp)
        except Exception:
            continue
        units = s.get("units") or []
        series.append({
            "id": s.get("id") or name,
            "title": s.get("title") or name,
            "subtitle": s.get("subtitle") or "",
            "mediaKind": s.get("mediaKind") or "audio",
            "cover": s.get("cover") or "",
            "episodeCount": len(units),
            "revision": series_revision(sdir),
            "updatedAt": s.get("updatedAt") or "",
            "license": (s.get("source") or {}).get("license") or s.get("license") or "",
        })
    return {
        "schemaVersion": 1,
        "name": "Lingua 自建资源库",
        "generatedAt": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "series": series,
        "revision": hashlib.sha1(
            "|".join("%s:%s" % (x["id"], x["revision"]) for x in series).encode("utf-8")
        ).hexdigest()[:16],
    }


def load_series(root, sid):
    sid, sdir = series_dir(root, sid)
    if not sdir:
        return None
    sp = os.path.join(sdir, "series.json")
    if not os.path.isfile(sp):
        return None
    pkg = load_json(sp)
    pkg["revision"] = series_revision(sdir)
    pkg.setdefault("id", sid)
    pkg["origin"] = "sync"
    for u in pkg.get("units") or []:
        u.setdefault("mediaKind", pkg.get("mediaKind") or "audio")
        u["lazy"] = True
    return pkg


def load_episode(root, sid, eid):
    sid, sdir = series_dir(root, sid)
    if not sdir:
        return None
    eid = safe_id(eid)
    if not eid:
        return None
    ep_path = os.path.join(sdir, "episodes", eid + ".json")
    if not os.path.isfile(ep_path):
        return None
    ep = load_json(ep_path)
    ep.setdefault("id", eid)
    ep.setdefault("seriesId", sid)
    try:
        sp = os.path.join(sdir, "series.json")
        if os.path.isfile(sp):
            ep["seriesTitle"] = load_json(sp).get("title") or sid
    except Exception:
        ep["seriesTitle"] = sid
    ep["rev"] = hashlib.sha1(file_sig(ep_path).encode("ascii")).hexdigest()[:12]
    return ep


def sync_delta(lib, since):
    """since 是整库 revision，无法逐系列比对；变了就让客户端刷新整个清单。"""
    if not since or since != lib["revision"]:
        return {
            "revision": lib["revision"],
            "changed": [x["id"] for x in lib["series"]],
            "series": lib["series"],
            "full": True,
        }
    return {"revision": lib["revision"], "changed": [], "full": False}


def counts(lib):
    return len(lib["series"]), sum(x["episodeCount"] for x in lib["series"])
