"""任务中心 Job v2 的结构化状态工具。

只处理数据的构造与归并，不碰调度、HTTP 和持久化，便于单独测试。
旧任务没有 config / unitStates 时保持原样，不做补造。
"""
from __future__ import annotations

import time
from typing import Any

from .pipeline import STAGE_LABELS, warning_details

ACTIVE_STATUSES = ("queued", "running")
TERMINAL_STATUSES = ("done", "failed", "cancelled", "interrupted")
UNIT_ACTIVE_STATUSES = ("pending", "running")
UNIT_DONE_STATUSES = ("completed", "warning", "skipped")
UNIT_ALL_STATUSES = ("pending", "running", "completed", "warning", "failed",
                     "skipped", "interrupted")

_RESULT_FIELDS = (
    "before", "after", "changed", "merged", "chapters", "counts", "stats",
    "segments", "removedSec", "detected", "tooMuch", "fixChanged",
    "translationBefore", "translationAfter", "contentStatus", "skippedStage",
    "recovered", "error", "warnings", "warningDetails",
)


def initial_unit_states(units, stages=None, op="") -> list[dict]:
    """按提交时的单元顺序建立逐课状态；运行中逐条更新，不等最终结果。"""
    out = []
    for item in units or []:
        if not isinstance(item, dict):
            continue
        uid = str(item.get("unitId") or item.get("id") or "")
        if not uid:
            continue
        out.append({
            "unitId": uid,
            "title": str(item.get("title") or uid),
            "status": "pending",
            "stage": "",
            "stageResults": [],
            "subtitleBefore": 0,
            "subtitleAfter": 0,
            "translationBefore": 0,
            "translationAfter": 0,
            "contentStatus": "",
            "warnings": [],
            "error": "",
            "startedAt": 0,
            "finishedAt": 0,
        })
    return out


def normalize_warnings(result: dict) -> list[dict]:
    """把各引擎的文字警告统一成带 code 的对象，并去重。"""
    out: list[dict] = []
    seen = set()
    texts = []
    for row in result.get("warnings") or []:
        if isinstance(row, dict):
            key = (str(row.get("code") or "other"), str(row.get("message") or ""))
            if key not in seen:
                seen.add(key)
                out.append({"code": key[0], "label": str(row.get("label") or "其他"),
                            "message": key[1]})
        else:
            texts.append(str(row))
    for row in warning_details(list(dict.fromkeys(texts))):
        key = (row["code"], row["message"])
        if key not in seen:
            seen.add(key)
            out.append(row)
    return out


def _compact_stage(row: dict, op: str = "") -> dict:
    stage = str(row.get("stage") or op or "")
    out: dict[str, Any] = {"stage": stage, "label": STAGE_LABELS.get(stage, stage)}
    for key in _RESULT_FIELDS:
        if key in row and row[key] not in (None, "", [], {}):
            out[key] = row[key]
    return out


def apply_unit_result(state: dict, result: dict, op: str = "") -> dict:
    """把单个单元的执行结果归并到 unitStates，保留尚未知的字段不补造。"""
    out = dict(state or {})
    result = result or {}
    warnings = normalize_warnings(result)
    out["warnings"] = warnings

    stages = result.get("stages") or []
    if isinstance(stages, list) and stages:
        out["stageResults"] = [_compact_stage(x, op) for x in stages if isinstance(x, dict)]
    else:
        out["stageResults"] = [_compact_stage(result, op)]

    before = result.get("subtitleBefore", result.get("before"))
    after = result.get("subtitleAfter", result.get("after"))
    if before is not None:
        out["subtitleBefore"] = int(before or 0)
    if after is not None:
        out["subtitleAfter"] = int(after or 0)
    for key in ("translationBefore", "translationAfter"):
        if result.get(key) is not None:
            out[key] = int(result[key] or 0)
    content = result.get("contentStatus")
    if not content:
        if result.get("contentDeactivated"):
            content = "deactivated"
        elif op in ("enrich", "pipeline") and (result.get("counts") or result.get("stats")):
            content = "regenerated"
    if content:
        out["contentStatus"] = str(content)
    if result.get("error"):
        out["error"] = str(result["error"])

    if result.get("recovered") or result.get("skippedStage"):
        out["status"] = "warning"
    elif warnings:
        out["status"] = "warning"
    else:
        out["status"] = "completed"
    out["finishedAt"] = time.time()
    return out


def apply_unit_failure(state: dict, error: str, stage: str = "") -> dict:
    out = dict(state or {})
    out.update({"status": "failed", "error": str(error or ""),
                "finishedAt": time.time()})
    if stage:
        out["stage"] = str(stage)
        out["stageResults"] = [_compact_stage({"stage": stage, "error": str(error or "")})]
    return out


def summary_counts(states) -> dict:
    counts = {key: 0 for key in UNIT_ALL_STATUSES}
    warning_codes: dict[str, int] = {}
    warning_labels: dict[str, str] = {}
    stage_counts: dict[str, int] = {}
    for row in states or []:
        status = str(row.get("status") or "pending")
        counts[status] = counts.get(status, 0) + 1
        for item in row.get("warnings") or []:
            if not isinstance(item, dict):
                continue
            code = str(item.get("code") or "other")
            warning_codes[code] = warning_codes.get(code, 0) + 1
            warning_labels[code] = str(item.get("label") or "其他")
        for stage in row.get("stageResults") or []:
            key = str(stage.get("stage") or "")
            if key:
                stage_counts[key] = stage_counts.get(key, 0) + 1
    return {
        "counts": counts,
        "stageCounts": stage_counts,
        "warningSummary": [
            {"code": code, "label": warning_labels[code], "count": count}
            for code, count in sorted(warning_codes.items())
        ],
    }


def needs_attention(job: dict) -> bool:
    if job.get("acknowledged"):
        return False
    status = str(job.get("status") or "")
    if status in ("failed", "interrupted"):
        return True
    if status != "done":
        return False
    return bool(job.get("warningCount")) or bool(job.get("failedUnits"))


def one_line_summary(job: dict) -> str:
    """一句话结论：任务在做什么、做到哪、有没有失败、预计多久。"""
    status = str(job.get("status") or "")
    title = str(job.get("name") or "任务")
    sid = str(job.get("seriesTitle") or job.get("seriesId") or "")
    total = int(job.get("total") or 0)
    done = int(job.get("done") or 0)
    counts = job.get("unitCounts") or {}
    failed = int(counts.get("failed") or 0)
    warnings = int(job.get("warningCount") or 0)
    stage = str(job.get("currentStage") or job.get("stage") or "")
    current = str(job.get("current") or "")
    eta = int(job.get("etaSec") or 0)

    if job.get("op") == "ingest":
        return _ingest_summary(job, status, title, done, total, eta)
    if status == "queued":
        pos = int(job.get("queuePosition") or 1)
        return f"{title} 正在同课程队列第 {pos} 位等待，共计划处理 {total} 个单元。"
    if status == "running":
        line = f"正在处理第 {done + 1} / {total} 个单元" if total else "正在处理单元"
        if current:
            line += f"：{current}"
        if stage:
            line += f"，当前阶段「{stage}」"
        line += f"；失败 {failed} 个。"
        if eta > 0:
            line += f"按当前速度预计剩余约 {_eta_text(eta)}。"
        return line
    if status == "done":
        result = job.get("result") or {}
        ok = int(result.get("ok")) if result.get("ok") is not None else done
        line = f"{title} 已完成，{ok} / {total} 个单元成功"
        if failed:
            line += f"，{failed} 个单元失败"
        if warnings:
            line += f"，{warnings} 个单元有警告"
        return line + "。"
    if status == "failed":
        return f"{title} 失败：{str(job.get('error') or '未知错误')}；已完成 {done} / {total} 个单元。"
    if status == "interrupted":
        return f"服务重启导致 {title} 中断，已完成 {done} / {total} 个单元，可从失败和未完成单元继续。"
    return f"{title} 已取消，已完成 {done} / {total} 个单元。"


def _ingest_summary(job: dict, status: str, title: str, done: int,
                    total: int, eta: int) -> str:
    """添加课程不是逐单元任务，用阶段文案而不是「第 N / M 个单元」。"""
    target = str(job.get("seriesTitle") or title or "新课程").strip()
    detail = str(job.get("detail") or "").strip()
    current = str(job.get("current") or "").strip()
    if status == "queued":
        pos = int(job.get("queuePosition") or 1)
        return f"{target} 正在等待前面的添加任务（第 {pos} 位）。"
    if status == "running":
        line = f"{target}：{detail or current or '处理中'}"
        pct = int(float(job.get("percent") or 0))
        if pct:
            line += f"（{pct}%）"
        if eta > 0:
            line += f"，预计剩余约 {_eta_text(eta)}"
        return line + "。"
    if status == "done":
        result = job.get("result") or {}
        name = str(result.get("title") or target)
        sentences = int(result.get("sentenceCount") or 0)
        line = f"已加入课程库：{name}"
        line += f"（{sentences} 句字幕）" if sentences else "（无逐句字幕，可稍后补字幕）"
        if int(job.get("warningCount") or 0):
            line += f"，{int(job.get('warningCount'))} 条提示"
        return line + "。"
    if status == "failed":
        err = str(job.get("error") or "未知错误")
        err = err.removeprefix("IngestError: ").removeprefix("RuntimeError: ")
        return f"{target} 失败：{err}"
    if status == "interrupted":
        return f"服务重启导致「{target}」中断，可点重试重新处理。"
    return f"「{target}」已取消。"


def _eta_text(seconds: int) -> str:
    seconds = max(0, int(seconds))
    hours, rest = divmod(seconds, 3600)
    minutes = rest // 60
    if hours:
        return f"{hours} 小时 {minutes} 分" if minutes else f"{hours} 小时"
    if minutes:
        return f"{minutes} 分"
    return f"{seconds} 秒"


RECOVERY_MODES = ("failed_only", "failed_and_unfinished")


def recovery_units(job: dict, mode: str = "failed_and_unfinished") -> list[str]:
    """恢复范围：failed_only 只取失败单元；另一种含未开始/中断单元。"""
    states = job.get("unitStates") or []
    if not states:
        return []
    if mode == "failed_only":
        wanted = ("failed",)
    elif mode == "failed_and_unfinished":
        wanted = UNIT_ACTIVE_STATUSES + ("failed", "interrupted")
    else:
        raise ValueError("不支持的恢复模式：" + str(mode))
    ids = []
    for row in states:
        if str(row.get("status") or "pending") in wanted:
            uid = str(row.get("unitId") or "")
            if uid:
                ids.append(uid)
    return ids


def resumed_stages(job: dict, stages) -> dict[str, list[str]]:
    """失败单元从失败阶段继续：返回单元 ID → 待执行阶段列表。

    未记录失败阶段（历史任务）或阶段不在配置里的单元不写映射，沿用完整阶段。
    """
    stages = [str(x) for x in (stages or []) if str(x)]
    out: dict[str, list[str]] = {}
    for row in job.get("unitStates") or []:
        if str(row.get("status") or "") != "failed":
            continue
        uid = str(row.get("unitId") or "")
        failed = str(row.get("stage") or "")
        if not uid or not stages or failed not in stages:
            continue
        out[uid] = stages[stages.index(failed):]
    return out


def repair_interrupted_job(job: dict) -> bool:
    """把重启中断的历史任务整理成可恢复状态。

    老版本只在任务结束时才回填逐课结果，重启后会留下大量 `running` 且没有明细的
    单元。整体 `done` 是引擎按顺序推进的可靠下限：没有任何已完成结果时据此补记
    前 done 个单元，其余运行中单元改为 `interrupted`，避免恢复把已完成单元重跑。
    """
    states = job.get("unitStates") or []
    if not states:
        return False
    changed = False
    stamp = float(job.get("finishedAt") or time.time())
    done = min(max(0, int(job.get("done") or 0)), len(states))
    finished = sum(1 for row in states
                   if str(row.get("status") or "") in UNIT_DONE_STATUSES)
    if done and not finished:
        for row in states[:done]:
            if str(row.get("status") or "") in UNIT_ACTIVE_STATUSES:
                row["status"] = "completed"
                row["note"] = "历史任务按整体进度推定为已完成；没有保存逐课明细"
                row["finishedAt"] = stamp
                changed = True
    for row in states:
        if str(row.get("status") or "") == "running":
            row["status"] = "interrupted"
            row["finishedAt"] = stamp
            changed = True
    return changed
