"""课程目录指针（catalog）：后端只保存「seriesId → 最新 release 入口指针」。

生产者（Hub 管理/流水线）把课程资源发布成不可变的 OSS release，并把指针写入
本目录；消费端（网页/App）只向后端要这份指针，然后直接去 OSS 取 entry.json、
units/*.json 与 assets/*，资源字节不经过 Hub。

存储：通过 cfg.store 读写 `catalog.json`（有 OSS 就在 OSS，没有就本地 data/ 下）。
结构::

    {
      "schemaVersion": 1,
      "updatedAt": "2026-12-17T14:00:00",
      "series": {
        "<seriesId>": {
          "seriesId": "...",
          "title": "...",
          "subtitle": "...",
          "mediaKind": "audio",
          "episodeCount": 12,
          "releaseId": "20261217T140000-a1b2c3d4",
          "entryKey": "courses/<sid>/releases/<rid>/entry.json",
          "entryUrl": "http://oss.../courses/<sid>/releases/<rid>/entry.json",
          "rev": "...",
          "fingerprint": "...",
          "updatedAt": "...",
          "unitAliases": {"旧unitId": "新unitId"},
          "releases": ["<rid>"]
        }
      }
    }

progress/学习进度仍按 seriesId|unitId 存在后端 progress.json，不依赖 release。
"""
from __future__ import annotations

import copy
import hashlib
import json
import threading
import time
from pathlib import Path

from . import storage

CATALOG_KEY = "catalog.json"
SCHEMA = 1
_LOCK = threading.RLock()


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime())


def _empty() -> dict:
    return {"schemaVersion": SCHEMA, "updatedAt": "", "series": {}}


def _normalize(raw) -> dict:
    if not isinstance(raw, dict):
        return _empty()
    series = raw.get("series")
    cleaned: dict[str, dict] = {}
    if isinstance(series, dict):
        for sid, entry in series.items():
            if isinstance(sid, str) and sid and isinstance(entry, dict):
                item = copy.deepcopy(entry)
                item.setdefault("seriesId", sid)
                cleaned[sid] = item
    out = {
        "schemaVersion": int(raw.get("schemaVersion") or SCHEMA),
        "updatedAt": str(raw.get("updatedAt") or ""),
        "series": cleaned,
    }
    return out


def load(cfg) -> dict:
    """读 catalog；对象不存在返回空目录，JSON 损坏则报错（避免误覆盖）。"""
    try:
        raw = cfg.store.read_bytes(CATALOG_KEY)
    except storage.KeyNotFound:
        return _empty()
    try:
        data = json.loads(raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise RuntimeError("catalog.json 损坏，拒绝覆盖") from exc
    return _normalize(data)


def save(cfg, doc: dict) -> None:
    doc = _normalize(doc)
    doc["updatedAt"] = _now()
    payload = json.dumps(doc, ensure_ascii=False, indent=2).encode("utf-8")
    cfg.store.write_bytes(CATALOG_KEY, payload, content_type="application/json; charset=utf-8")


def revision(doc: dict) -> str:
    """目录版本标识：任一课程指针/版本变化都会改变，用于前端探测更新。"""
    series = doc.get("series") or {}
    rows = []
    for sid in sorted(series):
        e = series[sid]
        rows.append([sid, e.get("releaseId", ""), e.get("rev", ""), e.get("updatedAt", "")])
    blob = json.dumps(rows, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha1(blob.encode("utf-8")).hexdigest()[:16]


def public_payload(cfg, doc: dict | None = None) -> dict:
    """给客户端的指针清单：只暴露指针与展示元数据。"""
    doc = doc if doc is not None else load(cfg)
    items = []
    for sid in sorted((doc.get("series") or {})):
        e = doc["series"][sid]
        items.append({
            "seriesId": sid,
            "title": e.get("title") or sid,
            "subtitle": e.get("subtitle") or "",
            "mediaKind": e.get("mediaKind") or "audio",
            "license": e.get("license") or "",
            "episodeCount": int(e.get("episodeCount") or e.get("units") or 0),
            "subtitleUnits": int(e["subtitleUnits"]) if isinstance(e.get("subtitleUnits"), int) else None,
            "sizeBytes": int(e["sizeBytes"]) if isinstance(e.get("sizeBytes"), (int, float)) else None,
            "releaseId": e.get("releaseId") or "",
            "entryUrl": e.get("entryUrl") or "",
            "entryKey": e.get("entryKey") or "",
            "rev": e.get("rev") or "",
            "updatedAt": e.get("updatedAt") or "",
            "unitAliases": e.get("unitAliases") or {},
        })
    return {
        "schemaVersion": 1,
        "revision": revision(doc),
        "updatedAt": doc.get("updatedAt") or "",
        "series": items,
    }


def get_entry(cfg, sid: str, doc: dict | None = None) -> dict | None:
    doc = doc if doc is not None else load(cfg)
    entry = (doc.get("series") or {}).get(sid)
    return copy.deepcopy(entry) if isinstance(entry, dict) else None


def upsert_entry(cfg, sid: str, entry: dict) -> dict:
    """写入/替换某课程的最新指针（原子读改写），返回完整 doc。"""
    with _LOCK:
        doc = load(cfg)
        item = copy.deepcopy(entry)
        item["seriesId"] = sid
        item.setdefault("updatedAt", _now())
        doc.setdefault("series", {})[sid] = item
        save(cfg, doc)
        return doc


def mutate_series(cfg, sid: str, fn) -> dict:
    """在锁内读改写某课程的 entry；fn(entry_or_None) 返回新 entry 或 None 表示删除。"""
    with _LOCK:
        doc = load(cfg)
        current = (doc.get("series") or {}).get(sid)
        updated = fn(copy.deepcopy(current) if isinstance(current, dict) else None)
        if updated is None:
            (doc.get("series") or {}).pop(sid, None)
        else:
            item = copy.deepcopy(updated)
            item["seriesId"] = sid
            doc.setdefault("series", {})[sid] = item
        save(cfg, doc)
        return doc


def remove_entry(cfg, sid: str) -> bool:
    with _LOCK:
        doc = load(cfg)
        existed = sid in (doc.get("series") or {})
        if existed:
            doc["series"].pop(sid, None)
            save(cfg, doc)
        return existed
