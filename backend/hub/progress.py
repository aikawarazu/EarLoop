"""单用户学习进度：一份 JSON 文档，手机 / 网页各自上传，服务端负责合并。

为什么不用数据库：这个项目本来就是「一个资源站 + 几台自己的设备」，
用户量是 1，文件足够，出问题可以直接打开看、直接备份。

文档形状（version 1）::

    {
      "version": 1,
      "updatedAt": 0,
      "devices":  {"<deviceId>": {"name": "...", "lastSync": 0}},
      "days":     {"2026-11-19": {"<deviceId>": 1234}},      # 秒，按设备分片
      "units":    {"cid|uid": {"seg": 0, "posMs": 0, "posAt": 0,
                               "doneAt": 0, "seconds": {"<deviceId>": 120}}},
      "last":     {"courseId": "", "unitId": "", "seg": 0, "posMs": 0, "at": 0},
      "favorites": {"cid|uid|seg": {"at": 0, "deletedAt": 0, ...}},
      "playlists": {"<id>": {"at": 0, "deletedAt": 0, "name": "...",
                             "refs": {"cid|uid|seg": {"at": 0, "deletedAt": 0, ...}}}},
      "plan":     {"startDate": "...", "dailyNew": 3, "intervals": [1, 2, 4, 7, 15],
                   "maxDaily": 12, "units": ["cid|uid"],
                   "removed": ["cid|uid"],   # 移出计划的单元，仍在 units 里占位
                   "done": {"cid|uid|stage": 0},
                   "skipped": {"cid|uid|stage": {"at": 0, "on": True}},
                   "createdAt": 0, "at": 0},
      "settings": {"goalMinutes": 15, "at": 0}
    }

合并原则（对应「两端都有进度、资源删了统计不能丢」）：
  * 时长按「设备分片」存，同一设备重复上报取最大值（幂等），聚合时求和；
  * 完成记录取并集、完成时间取更早的，永不因为另一端没学过就抹掉；
  * 播放位置按 posAt 最新者胜；posMs（毫秒位置）与 seg 一起作为一组值搬运，
    但「没带 posMs 的旧载荷」只更新 seg / posAt，不把已存的 posMs 抹成 0
    （Android v0.2.0 及更早只发 seg + posAt，直接取 posMs 会让网页的秒级续播归零）；
  * 收藏 / 播单 / 条目删除用墓碑（deletedAt），按 at 最新者胜；
  * 计划参数（含 units / removed）整组按 at 最新者胜，但 done 永远并集，
    skipped 逐条按 at 胜（跳过与撤销都要能传播），删除课程不会丢历史。
"""
from __future__ import annotations

import copy
import json
import os
import tempfile
import threading
import time
from pathlib import Path

VERSION = 1

# merge_save 是「读 → 合并 → 写」的临界区：同一进程内的并发请求必须串行，
# 否则后读的请求会基于旧快照覆盖先写的结果。多进程部署不在当前范围内。
_SAVE_LOCK = threading.Lock()


def _now_ms() -> int:
    return int(time.time() * 1000)


def _int(v, default: int = 0) -> int:
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


def _dict(v) -> dict:
    return v if isinstance(v, dict) else {}


def _plan_ids(v) -> list:
    """计划里的 id 列表（目前只有 removed）：只留非空字符串，其余一律丢。

    为什么比 units 收得紧：removed 的语义是「这个单元不再排进每日任务，但仍在
    units 里占位」。混进数字或空串，客户端会把一个根本不存在的单元当成已移出，
    排期就会算错；脏数据宁可丢掉（回到「未移出」），也不能凭空多移出一个单元。
    """
    if not isinstance(v, (list, tuple)):
        return []
    return [x for x in v if isinstance(x, str) and x]


def _skip_entry(v) -> dict | None:
    """跳过的单条记录：at 用于逐条 LWW，on=False 表示这条跳过已被撤销。

    返回 None 表示这条脏到没法用（不是对象），调用方直接丢弃整条；
    缺 on 时补 False（当作「未跳过」），宁可少跳也不错跳 —— 撤销本身就是
    on=False，靠默认值把任务误标成跳过比漏跳更难恢复。
    """
    if not isinstance(v, dict):
        return None
    return {"at": _int(v.get("at")), "on": bool(v.get("on"))}


def empty() -> dict:
    return {
        "version": VERSION,
        "updatedAt": 0,
        "devices": {},
        "days": {},
        "units": {},
        "last": {"courseId": "", "unitId": "", "seg": 0, "posMs": 0, "at": 0},
        "favorites": {},
        "playlists": {},
        "plan": None,
        "settings": {},
    }


def path_of(cfg) -> Path:
    return Path(cfg.data) / "progress.json"


def load(cfg) -> dict:
    p = path_of(cfg)
    try:
        raw = json.loads(p.read_text(encoding="utf-8-sig"))
    except Exception:
        return empty()
    doc = _doc(raw)
    aliases = _catalog_unit_aliases(cfg)
    return apply_aliases_doc(doc, aliases) if aliases else doc


def _doc(raw) -> dict:
    """把任意历史形状补成完整文档，缺字段补默认值，脏数据丢掉。"""
    out = empty()
    raw = _dict(raw)
    out["version"] = _int(raw.get("version"), VERSION) or VERSION
    out["updatedAt"] = _int(raw.get("updatedAt"))
    out["devices"] = {str(k): _dict(v) for k, v in _dict(raw.get("devices")).items()}

    days = {}
    for date, per in _dict(raw.get("days")).items():
        if not isinstance(per, dict):
            continue
        kept = {str(d): _int(s) for d, s in per.items() if _int(s) > 0}
        if kept:
            days[str(date)] = kept
    out["days"] = days

    units = {}
    for key, u in _dict(raw.get("units")).items():
        u = _dict(u)
        done_at = _int(u.get("doneAt"))
        units[str(key)] = {
            "seg": _int(u.get("seg")),
            "posMs": _int(u.get("posMs") or u.get("pos")),
            "posAt": _int(u.get("posAt")),
            "done": bool(u.get("done")) or done_at > 0,
            "doneAt": done_at,
            "seconds": {str(d): _int(s) for d, s in _dict(u.get("seconds")).items()},
        }
    out["units"] = units

    last = _dict(raw.get("last"))
    out["last"] = {
        "courseId": str(last.get("courseId") or ""),
        "unitId": str(last.get("unitId") or ""),
        "seg": _int(last.get("seg")),
        "posMs": _int(last.get("posMs")),
        "at": _int(last.get("at")),
    }

    out["favorites"] = {
        str(k): _item(v) for k, v in _dict(raw.get("favorites")).items()
    }

    playlists = {}
    for pid, p in _dict(raw.get("playlists")).items():
        p = _dict(p)
        playlists[str(pid)] = {
            "name": str(p.get("name") or p.get("title") or ""),
            "at": _int(p.get("at") or p.get("updatedAt")),
            "deletedAt": _int(p.get("deletedAt")),
            "refs": {str(k): _item(v) for k, v in _dict(p.get("refs")).items()},
        }
    out["playlists"] = playlists

    plan = raw.get("plan")
    if isinstance(plan, dict):
        if plan.get("cleared"):
            out["plan"] = {"cleared": True, "at": _int(plan.get("at"))}
        else:
            skipped = {}
            for key, entry in _dict(plan.get("skipped")).items():
                entry = _skip_entry(entry)
                if entry is not None:
                    skipped[str(key)] = entry
            out["plan"] = {
                "startDate": str(plan.get("startDate") or ""),
                "dailyNew": _int(plan.get("dailyNew"), 3) or 3,
                "intervals": [_int(x) for x in (plan.get("intervals") or []) if _int(x) > 0],
                "maxDaily": _int(plan.get("maxDaily"), 12) or 12,
                "units": [str(x) for x in (plan.get("units") or []) if str(x)],
                # 旧文档没有 removed / skipped：补成空值即可，客户端按「没有移出、
                # 没有跳过」处理，不会因为缺字段而崩。
                "removed": _plan_ids(plan.get("removed")),
                "done": {str(k): _int(v) for k, v in _dict(plan.get("done")).items()},
                "skipped": skipped,
                "createdAt": _int(plan.get("createdAt")),
                "at": _int(plan.get("at")),
            }

    settings = _dict(raw.get("settings"))
    if settings:
        out["settings"] = {
            "goalMinutes": _int(settings.get("goalMinutes"), 15) or 15,
            "at": _int(settings.get("at")),
        }
    return out


def _item(v) -> dict:
    """收藏 / 播单条目：保留来源与文案，at 用于 LWW，deletedAt 非零即墓碑。"""
    v = _dict(v)
    return {
        "cid": str(v.get("cid") or v.get("c") or ""),
        "uid": str(v.get("uid") or v.get("u") or ""),
        "seg": _int(v.get("seg"), -1) if v.get("seg") is not None else _int(v.get("s"), -1),
        "title": str(v.get("title") or ""),
        "en": str(v.get("en") or ""),
        "zh": str(v.get("zh") or ""),
        "at": _int(v.get("at")),
        "deletedAt": _int(v.get("deletedAt")),
    }


def _has_position(v) -> bool:
    """载荷里是否真的带了位置字段（posMs，或旧别名 pos）。

    「没带 posMs」不等于「位置是 0」：Android v0.2.0 及更早只发 seg + posAt，
    把缺失当 0 会把另一端记下的秒级位置抹掉。只有显式写了 posMs / pos 才算一次
    位置上报，缺省时保留服务端已有的位置。
    """
    if not isinstance(v, dict):
        return False
    return v.get("posMs") is not None or v.get("pos") is not None


def merge(base: dict, incoming: dict, device: dict | None = None) -> dict:
    """把 incoming 合并进 base，返回新文档。incoming 与 base 同形状。"""
    out = copy.deepcopy(_doc(base))
    inc = _doc(incoming)
    now = _now_ms()
    # _doc 会把缺失的 posMs 补成 0，这里留一份原始载荷，用于区分「没带位置」与「位置为 0」
    raw = _dict(incoming)
    raw_units = _dict(raw.get("units"))
    raw_last = _dict(raw.get("last"))

    # 设备清单：保留最后一次同步时间与人类可读名字
    devices = out.setdefault("devices", {})
    for did, info in (inc.get("devices") or {}).items():
        devices[did] = {**(_dict(devices.get(did))), **_dict(info)}
    if device and device.get("id"):
        did = str(device["id"])
        prev = _dict(devices.get(did))
        devices[did] = {
            "name": str(device.get("name") or prev.get("name") or did),
            "lastSync": now,
        }

    # 每日时长：同一设备取最大值，避免重传叠加；跨设备求和交给客户端
    days = out.setdefault("days", {})
    for date, per in (inc.get("days") or {}).items():
        cur = _dict(days.get(date))
        for did, sec in _dict(per).items():
            sec = _int(sec)
            if sec > 0:
                cur[did] = max(_int(cur.get(did)), sec)
        if cur:
            days[date] = cur

    # 单元进度：位置 LWW，完成时间取最早，时长按设备取最大值
    units = out.setdefault("units", {})
    for key, u in (inc.get("units") or {}).items():
        u = _dict(u)
        cur = _dict(units.get(key))
        if not cur:
            # 新条目补齐默认键，保证「首次合并」与「再次合并」产出的文档同形
            cur = {"seg": 0, "posMs": 0, "posAt": 0,
                   "done": False, "doneAt": 0, "seconds": {}}
        pos_at = _int(u.get("posAt"))
        if pos_at >= _int(cur.get("posAt")):
            # 位置值只在载荷显式带了 posMs 时覆盖：缺 posMs 的旧客户端只推进 seg/posAt，
            # 不能把另一端已经记下的毫秒位置清零（否则网页秒级续播双向失效）。
            if _has_position(raw_units.get(key)):
                cur["posMs"] = _int(u.get("posMs"))
            cur["seg"] = _int(u.get("seg"))
            cur["posAt"] = pos_at
        done = _int(u.get("doneAt"))
        if u.get("done") or done > 0:
            cur["done"] = True
        if done > 0:
            prev_done = _int(cur.get("doneAt"))
            cur["doneAt"] = done if prev_done <= 0 else min(prev_done, done)
        seconds = _dict(cur.get("seconds"))
        for did, sec in _dict(u.get("seconds")).items():
            sec = _int(sec)
            if sec > 0:
                seconds[did] = max(_int(seconds.get(did)), sec)
        cur["seconds"] = seconds
        units[key] = cur

    # 上次播放位置（posMs 是「这一课停在第几毫秒」，与服务端 last 一起用于秒级续播）
    inc_last = _dict(inc.get("last"))
    cur_last = _dict(out.get("last"))
    if _int(inc_last.get("at")) >= _int(cur_last.get("at")):
        prev_ms = _int(cur_last.get("posMs"))
        same_unit = (
            str(inc_last.get("courseId") or "") == str(cur_last.get("courseId") or "")
            and str(inc_last.get("unitId") or "") == str(cur_last.get("unitId") or "")
        )
        if _has_position(raw_last):
            pos_ms = _int(inc_last.get("posMs"))
        else:
            # 旧载荷没带位置：只有还是同一课时才沿用已存的毫秒位置，换课必须清零。
            pos_ms = prev_ms if same_unit else 0
        out["last"] = {
            "courseId": str(inc_last.get("courseId") or ""),
            "unitId": str(inc_last.get("unitId") or ""),
            "seg": _int(inc_last.get("seg")),
            "posMs": pos_ms,
            "at": _int(inc_last.get("at")),
        }

    # 收藏：逐条 LWW
    favs = out.setdefault("favorites", {})
    for key, item in (inc.get("favorites") or {}).items():
        item = _item(item)
        cur = _dict(favs.get(key))
        if not cur or item["at"] >= _int(cur.get("at")):
            favs[key] = item

    # 播单：列表级 LWW + 条目级 LWW，删除靠 deletedAt 传播
    lists = out.setdefault("playlists", {})
    for pid, p in (inc.get("playlists") or {}).items():
        p = _dict(p)
        cur = _dict(lists.get(pid))
        if _int(p.get("at")) >= _int(cur.get("at")):
            base_refs = _dict(cur.get("refs"))
            for key, item in _dict(p.get("refs")).items():
                item = _item(item)
                old = _dict(base_refs.get(key))
                if not old or _int(item.get("at")) >= _int(old.get("at")):
                    base_refs[key] = item
            lists[pid] = {
                "name": str(p.get("name") or cur.get("name") or ""),
                "at": _int(p.get("at")),
                "deletedAt": _int(p.get("deletedAt")),
                "refs": base_refs,
            }
        else:
            base_refs = _dict(cur.get("refs"))
            for key, item in _dict(p.get("refs")).items():
                item = _item(item)
                old = _dict(base_refs.get(key))
                if not old or _int(item.get("at")) >= _int(old.get("at")):
                    base_refs[key] = item
            cur["refs"] = base_refs
            lists[pid] = cur

    # 计划：参数组整体 LWW，done 永远并集，skipped 逐条 LWW
    inc_plan = inc.get("plan")
    cur_plan = out.get("plan")
    if isinstance(inc_plan, dict) and inc_plan.get("cleared"):
        # 清空计划：按时间 LWW，但不会影响已有的完成历史
        if not isinstance(cur_plan, dict) or _int(inc_plan.get("at")) >= _int(cur_plan.get("at")):
            out["plan"] = None
    elif isinstance(inc_plan, dict):
        if not isinstance(cur_plan, dict):
            out["plan"] = inc_plan
        else:
            # 参数组（startDate / dailyNew / intervals / maxDaily / units / removed）
            # 必须整组取 at 较大的一端，不能分开合并：units 和 removed 是同一份排期
            # 的两面，分开取会拼出「units 来自 A、removed 来自 B」的自相矛盾组合
            # （比如 removed 里出现 units 中根本不存在的单元）。
            # 代价（有意接受）：传老形状的一端 at 更新时，它那份「没有 removed」
            # 会把服务端已有的 removed 抹成空 —— 整组 LWW 就是这个取舍，不做特殊兼容；
            # skipped 不受影响，它走下面的逐条合并。
            params = inc_plan if _int(inc_plan.get("at")) >= _int(cur_plan.get("at")) else cur_plan
            done = dict(_dict(cur_plan.get("done")))
            for key, ts in _dict(inc_plan.get("done")).items():
                ts = _int(ts)
                old = _int(done.get(key))
                done[key] = ts if old <= 0 else (min(old, ts) if ts > 0 else old)
            # skipped 逐条比 at，而不是看 on：跳过（on=True）和撤销（on=False）都是
            # 一次写操作，只比 on 会让「撤销」永远输给「跳过」，撤销就传播不回去。
            # 只有一端有这条时直接收下，另一端没有不等于「没跳过」。
            # at 相等时取 incoming，与本文件其它 LWW 的取舍保持一致。
            skipped = dict(_dict(cur_plan.get("skipped")))
            for key, entry in _dict(inc_plan.get("skipped")).items():
                entry = _skip_entry(entry)
                if entry is None:
                    continue
                old = _dict(skipped.get(key))
                if not old or entry["at"] >= _int(old.get("at")):
                    skipped[key] = entry
            merged_plan = {
                "startDate": str(params.get("startDate") or ""),
                "dailyNew": _int(params.get("dailyNew"), 3) or 3,
                "intervals": [_int(x) for x in (params.get("intervals") or []) if _int(x) > 0],
                "maxDaily": _int(params.get("maxDaily"), 12) or 12,
                "units": [str(x) for x in (params.get("units") or []) if str(x)],
                "removed": _plan_ids(params.get("removed")),
                "createdAt": _int(params.get("createdAt")),
                "at": _int(params.get("at")),
                "done": done,
                "skipped": skipped,
            }
            out["plan"] = merged_plan

    # 设置（目前只同步每日目标分钟数）：LWW
    inc_settings = _dict(inc.get("settings"))
    if inc_settings:
        cur_settings = _dict(out.get("settings"))
        if _int(inc_settings.get("at")) >= _int(cur_settings.get("at")):
            out["settings"] = {
                "goalMinutes": _int(inc_settings.get("goalMinutes"), 15) or 15,
                "at": _int(inc_settings.get("at")),
            }

    out["version"] = VERSION
    out["updatedAt"] = now
    return out


def merge_save(cfg, incoming: dict, device: dict | None = None) -> dict:
    """读取磁盘文档 → 合并 → 原子写回 → 返回合并结果。

    并发请求在同一把进程内锁里串行；临时文件用 mkstemp 生成唯一名字，
    避免固定 ``.tmp`` 被并发写/替换踩掉（会让 os.replace 找不到文件）。
    """
    p = path_of(cfg)
    p.parent.mkdir(parents=True, exist_ok=True)
    aliases = _catalog_unit_aliases(cfg)
    with _SAVE_LOCK:
        incoming = apply_aliases_raw(incoming, aliases)
        merged = merge(load(cfg), incoming, device)
        fd, tmp_name = tempfile.mkstemp(prefix=f".{p.name}.", suffix=".tmp",
                                        dir=str(p.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(json.dumps(merged, ensure_ascii=False, indent=2) + "\n")
                f.flush()
            os.replace(tmp_name, p)
        except BaseException:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise
    return merged


# ---------------------------------------------------------------- 单元别名迁移
# 课程更新后若单元 id 变化（例如重排/重录），catalog 的 unitAliases 给出
# 旧 unitId → 新 unitId；进度按「seriesId|unitId」存，必须在读写两侧都改名，
# 旧设备继续上报旧 id 也要能落到新 id，否则更新教材后进度就对不上了。

def _catalog_unit_aliases(cfg) -> dict[str, dict[str, str]]:
    try:
        from . import catalog
        doc = catalog.load(cfg)
    except Exception:
        return {}
    out: dict[str, dict[str, str]] = {}
    for sid, entry in (doc.get("series") or {}).items():
        aliases = entry.get("unitAliases") if isinstance(entry, dict) else None
        if isinstance(aliases, dict) and aliases:
            flat: dict[str, str] = {}
            for old, new in aliases.items():
                if not isinstance(old, str) or not isinstance(new, str) or old == new:
                    continue
                # 处理链式改名并防环：旧 -> 中间 -> 新 最终落到最后一个
                cur, seen = new, {old}
                while True:
                    nxt = aliases.get(cur)
                    if not isinstance(nxt, str) or nxt in seen or cur == nxt:
                        break
                    seen.add(cur)
                    cur = nxt
                if cur != old:
                    flat[old] = cur
            if flat:
                out[sid] = flat
    return out


def _rename_progress_key(key: str, aliases: dict[str, dict[str, str]]) -> str:
    parts = str(key).split("|")
    if len(parts) < 2:
        return key
    cid, uid = parts[0], parts[1]
    new_uid = (aliases.get(cid) or {}).get(uid)
    if not new_uid:
        return key
    parts[1] = new_uid
    return "|".join(parts)


def _merge_unit_state(a: dict, b: dict) -> dict:
    out = copy.deepcopy(a)
    if _int(b.get("posAt")) >= _int(out.get("posAt")):
        out["seg"] = _int(b.get("seg"))
        out["posMs"] = _int(b.get("posMs"))
        out["posAt"] = _int(b.get("posAt"))
    if b.get("done") or _int(b.get("doneAt")) > 0:
        out["done"] = True
    b_done = _int(b.get("doneAt"))
    if b_done > 0:
        a_done = _int(out.get("doneAt"))
        out["doneAt"] = b_done if a_done <= 0 else min(a_done, b_done)
    seconds = _dict(out.get("seconds"))
    for did, sec in _dict(b.get("seconds")).items():
        sec = _int(sec)
        if sec > 0:
            seconds[did] = max(_int(seconds.get(did)), sec)
    out["seconds"] = seconds
    return out


def apply_aliases_doc(doc: dict, aliases: dict[str, dict[str, str]]) -> dict:
    """把已补全形状的进度文档按 unitAliases 改名并合并。"""
    if not aliases or not isinstance(doc, dict):
        return doc
    out = copy.deepcopy(doc)
    units = out.get("units")
    if isinstance(units, dict):
        renamed: dict[str, dict] = {}
        for key, state in units.items():
            nk = _rename_progress_key(key, aliases)
            state = _dict(state)
            if nk in renamed:
                renamed[nk] = _merge_unit_state(renamed[nk], state)
            else:
                renamed[nk] = state
        out["units"] = renamed
    for container in ("favorites",):
        mapping = out.get(container)
        if isinstance(mapping, dict):
            renamed = {}
            for key, value in mapping.items():
                nk = _rename_progress_key(key, aliases)
                if nk in renamed and isinstance(renamed[nk], dict) and isinstance(value, dict):
                    # 同一句两处改名冲突时保留 at 较新者
                    if _int(value.get("at")) >= _int(renamed[nk].get("at")):
                        renamed[nk] = value
                else:
                    renamed[nk] = value
            out[container] = renamed
    playlists = out.get("playlists")
    if isinstance(playlists, dict):
        for pid, pl in playlists.items():
            refs = _dict(pl).get("refs") if isinstance(pl, dict) else None
            if isinstance(refs, dict):
                renamed_refs = {}
                for key, value in refs.items():
                    nk = _rename_progress_key(key, aliases)
                    if nk in renamed_refs and isinstance(renamed_refs[nk], dict) and isinstance(value, dict):
                        if _int(value.get("at")) >= _int(renamed_refs[nk].get("at")):
                            renamed_refs[nk] = value
                    else:
                        renamed_refs[nk] = value
                pl["refs"] = renamed_refs
    plan = out.get("plan")
    if isinstance(plan, dict):
        for field in ("units", "removed"):
            if isinstance(plan.get(field), list):
                seen = set()
                seq = []
                for item in plan[field]:
                    nk = _rename_progress_key(str(item), aliases)
                    if nk and nk not in seen:
                        seen.add(nk)
                        seq.append(nk)
                plan[field] = seq
        for field in ("done", "skipped"):
            mapping = plan.get(field)
            if isinstance(mapping, dict):
                renamed = {}
                for key, value in mapping.items():
                    nk = _rename_progress_key(key, aliases)
                    if nk in renamed:
                        if field == "done":
                            # 两个旧单元合一：完成时间取更早的有效值
                            a, b = _int(renamed[nk]), _int(value)
                            renamed[nk] = b if a <= 0 else (a if b <= 0 else min(a, b))
                        else:
                            if _int(_dict(value).get("at")) >= _int(_dict(renamed[nk]).get("at")):
                                renamed[nk] = value
                    else:
                        renamed[nk] = value
                plan[field] = renamed
    last = out.get("last")
    if isinstance(last, dict) and last.get("courseId"):
        cid = str(last.get("courseId"))
        new_uid = (aliases.get(cid) or {}).get(str(last.get("unitId")))
        if new_uid:
            last["unitId"] = new_uid
    return out


def apply_aliases_raw(raw: dict, aliases: dict[str, dict[str, str]]) -> dict:
    """对客户端上传的原始载荷按别名改名（保留 posMs 是否出现的原始语义）。"""
    if not aliases or not isinstance(raw, dict):
        return raw
    out = copy.deepcopy(raw)
    units = out.get("units")
    if isinstance(units, dict):
        renamed = {}
        for key, value in units.items():
            nk = _rename_progress_key(key, aliases)
            if nk in renamed and isinstance(renamed[nk], dict) and isinstance(value, dict):
                # 合并原始载荷时沿用「谁带 posMs / 谁 posAt 新」的语义
                cur = renamed[nk]
                if _int(value.get("posAt")) >= _int(cur.get("posAt")):
                    if _has_position(value):
                        cur["posMs"] = _int(value.get("posMs"))
                    cur["seg"] = _int(value.get("seg"))
                    cur["posAt"] = _int(value.get("posAt"))
                    renamed[nk] = cur
                if value.get("done") or _int(value.get("doneAt")) > 0:
                    cur["done"] = True
                if _int(value.get("doneAt")) > 0:
                    a_done = _int(cur.get("doneAt"))
                    cur["doneAt"] = _int(value.get("doneAt")) if a_done <= 0 else min(a_done, _int(value.get("doneAt")))
                secs = _dict(cur.get("seconds"))
                for did, sec in _dict(value.get("seconds")).items():
                    secs[did] = max(_int(secs.get(did)), _int(sec))
                cur["seconds"] = secs
            else:
                renamed[nk] = value
        out["units"] = renamed
    for container in ("favorites",):
        mapping = out.get(container)
        if isinstance(mapping, dict):
            out[container] = {_rename_progress_key(k, aliases): v for k, v in mapping.items()}
    playlists = out.get("playlists")
    if isinstance(playlists, dict):
        for pl in playlists.values():
            refs = _dict(pl).get("refs") if isinstance(pl, dict) else None
            if isinstance(refs, dict):
                pl["refs"] = {_rename_progress_key(k, aliases): v for k, v in refs.items()}
    plan = out.get("plan")
    if isinstance(plan, dict):
        for field in ("units", "removed"):
            if isinstance(plan.get(field), list):
                plan[field] = [_rename_progress_key(str(x), aliases) for x in plan[field]]
        for field in ("done", "skipped"):
            mapping = plan.get(field)
            if isinstance(mapping, dict):
                plan[field] = {_rename_progress_key(k, aliases): v for k, v in mapping.items()}
    last = out.get("last")
    if isinstance(last, dict) and last.get("courseId"):
        cid = str(last.get("courseId"))
        new_uid = (aliases.get(cid) or {}).get(str(last.get("unitId")))
        if new_uid:
            last["unitId"] = new_uid
    return out


def summary(doc: dict) -> dict:
    """给管理台 / 状态条用的聚合视图。"""
    days = _dict(doc.get("days"))
    total = 0
    for per in days.values():
        total += sum(_int(v) for v in _dict(per).values())
    units = _dict(doc.get("units"))
    done = sum(1 for u in units.values()
               if _dict(u).get("done") or _int(_dict(u).get("doneAt")) > 0)
    last = _dict(doc.get("last"))
    return {
        "totalSeconds": total,
        "unitCount": len(units),
        "doneCount": done,
        "lastCourseId": str(last.get("courseId") or ""),
        "lastUnitId": str(last.get("unitId") or ""),
        "devices": list(_dict(doc.get("devices")).keys()),
        "updatedAt": _int(doc.get("updatedAt")),
    }
