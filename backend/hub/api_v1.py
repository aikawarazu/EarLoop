"""`/api/v1/*` 接口动作。

每个动作只负责：解析路由参数 → 调 service/store → 写响应。
异常不在这里捕获，由 Handler._dispatch 统一映射成 HTTP 状态码。
"""
from __future__ import annotations

import copy
import hashlib
import re
import time
import uuid
from pathlib import Path

from lrcstudio.engine import ai as ai_mod
from lrcstudio.engine.env import FUNASR_MODELS, WHISPER_MODELS
from lrcstudio.engine.lrc import parse_any

from . import (ads, ai_ops, asr, catalog, importer, ingest, job_state, langstu, netguard,
               pack, pipeline, progress as progress_store, release, seekfix, storage, store)
from .transport import MAX_BODY, safe_upload_name, send_file

MAX_JOB_AI_CALLS = 2000


def _asr_options(p: dict) -> dict:
    """解析识别层参数；缺省值保持历史行为，非法值直接报错。"""
    def as_int(key: str, default: int, label: str, low: int, high: int) -> int:
        value = p.get(key)
        if value in (None, ""):
            return default
        try:
            number = int(value)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{label} 必须是整数") from exc
        if not low <= number <= high:
            raise ValueError(f"{label} 必须在 {low} 到 {high} 之间")
        return number

    raw = p.get("logProbThreshold")
    if raw in (None, ""):
        log_prob = None
    else:
        try:
            log_prob = float(raw)
        except (TypeError, ValueError) as exc:
            raise ValueError("logProbThreshold 必须是数字") from exc
        if not -5.0 <= log_prob <= 0.0:
            raise ValueError("logProbThreshold 必须在 -5 到 0 之间")
    backend = str(p.get("asrBackend") or "whisper").strip().lower()
    if backend not in ("whisper", "funasr"):
        raise ValueError("ASR 后端只能是 whisper 或 funasr")
    funasr_model = str(p.get("funasrModel") or "paraformer-en").strip()
    if backend == "funasr" and funasr_model not in FUNASR_MODELS:
        raise ValueError("不支持的 FunASR 模型")
    return {
        "asr_backend": backend,
        "funasr_model": funasr_model,
        "funasr_speaker": bool(p.get("funasrSpeaker", True)),
        "vad_min_silence_ms": as_int("vadMinSilenceMs", 300, "vadMinSilenceMs", 0, 10000),
        "vad_speech_pad_ms": as_int("vadSpeechPadMs", 100, "vadSpeechPadMs", 0, 2000),
        "log_prob_threshold": log_prob,
        "condition_on_previous_text": bool(p.get("conditionOnPreviousText", True)),
    }


class ApiV1:
    def _require_token(self) -> None:
        """导入接口会写磁盘、拉外部媒体，不依赖 /api/v1 的默认门禁。"""
        if not self._token_ok():
            raise PermissionError(
                "需要 Hub 访问令牌：请在网页地址后追加 ?token=… 后重试")

    # ------------------------------------------------------------ GET
    def v1_health(self, m, q):
        cfg = self.server.cfg
        snap = store.library_snapshot(cfg)
        return self._json(200, {
            "ok": True, "name": "Lingua Hub", "revision": snap["revision"],
            "series": len(snap["series"]), "data": str(cfg.data),
            "version": "0.2.2",
            "profile": cfg.profile,
            "site": cfg.site,
            "features": cfg.features,
            # 公网访问模式自述：客户端据此决定要不要提示登录 / 用签名媒体
            "access": {
                "mode": "public" if cfg.public_mode else "lan",
                "label": cfg.mode_label(),
                "tokenRequired": cfg.token_required,
                "signedMedia": cfg.signed_media,
                "mediaTtl": int(cfg.media_ttl),
                "rateLimit": int(cfg.rate_limit or 0),
                "studio": bool(cfg.features.get("studio")),
            },
            # 课程资源存储后端（OSS / local），便于确认抽象层实际走哪条路
            "storage": storage.describe(cfg.store),
        })

    def v1_library(self, m, q):
        cfg = self.server.cfg
        snap = store.library_snapshot(cfg)
        since = (q.get("since") or [""])[0]
        if since and since == snap["revision"]:
            return self._json(200, {"revision": since, "unchanged": True,
                                    "series": [], "deleted": []})
        return self._json(200, snap)

    # ---------------------------------------------------------- catalog / release
    def v1_catalog(self, m, q):
        """消费端指针清单：只给 seriesId + release 入口地址，资源直连 OSS。"""
        cfg = self.server.cfg
        return self._json(200, catalog.public_payload(cfg))

    def v1_releases(self, m, q):
        cfg = self.server.cfg
        sid = m.group("sid")
        if not getattr(cfg, "use_oss", False):
            return self._error(400, "未配置 OSS，release 管理不可用", "oss_required")
        inv = release.release_inventory(cfg, sid)
        inv["pointer"] = catalog.get_entry(cfg, sid)
        return self._json(200, inv)

    def v1_post_release(self, m, q):
        """把本地课程发布成不可变 release（上传 assets/entry 并切换指针）。"""
        cfg = self.server.cfg
        p = self._body() or {}
        sid = m.group("sid")
        if not getattr(cfg, "use_oss", False):
            return self._error(400, "未配置 OSS，无法发布 release", "oss_required")
        aliases = p.get("unitAliases") if isinstance(p.get("unitAliases"), dict) else None
        try:
            res = release.publish_series(
                cfg, sid, unit_aliases=aliases,
                keep_sources=p.get("keepSources") if isinstance(p.get("keepSources"), bool) else None,
                dry_run=bool(p.get("dryRun")),
                gc=bool(p.get("gc", True)),
            )
        except FileNotFoundError:
            return self._error(404, f"系列不存在：{sid}", "not_found")
        except release.PublishError as e:
            return self._error(400, str(e), "publish_failed")
        out = {k: res[k] for k in (
            "seriesId", "releaseId", "entryUrl", "entryKey", "changed", "units",
            "assets", "sources", "gc", "dryRun") if k in res}
        return self._json(200, out)

    def v1_post_catalog_gc(self, m, q):
        """清理历史 release 与未引用的 assets/sources（管理员操作）。"""
        cfg = self.server.cfg
        p = self._body() or {}
        if not getattr(cfg, "use_oss", False):
            return self._error(400, "未配置 OSS，无需清理", "oss_required")
        try:
            retention = int(p["retention"]) if "retention" in p else None
        except (TypeError, ValueError):
            return self._error(400, "retention 必须是整数", "bad_request")
        try:
            grace = int(p["graceSeconds"]) if "graceSeconds" in p else None
        except (TypeError, ValueError):
            return self._error(400, "graceSeconds 必须是整数", "bad_request")
        sid = str(p.get("seriesId") or "").strip()
        if sid:
            res = release.gc_series(cfg, sid, retention=retention, grace_seconds=grace,
                                    dry_run=bool(p.get("dryRun")))
        else:
            res = release.gc_all(cfg, retention=retention, grace_seconds=grace,
                                 dry_run=bool(p.get("dryRun")))
        return self._json(200, res)

    def v1_ai_config(self, m, q):
        return self._json(200, ai_mod.load_config())

    def v1_ai_models(self, m, q):
        cfg = ai_mod.load_config()
        force = str((q.get("force") or [""])[0]).lower() in ("1", "true", "yes")
        models = ai_mod.list_models(str(cfg.get("baseUrl") or ""),
                                    str(cfg.get("apiKey") or ""), force=force)
        current = str(cfg.get("model") or "").strip()
        provider = str(cfg.get("provider") or ai_mod.DEFAULT_PROVIDER)
        providers = cfg.get("providers") or {}
        profile = providers.get(provider) or {}
        owned = set(str(x).strip() for x in (profile.get("models") or []) if str(x).strip())
        if current:
            owned.add(current)
        # 探测结果里剔除只属于其它服务商的模型，避免本地网关下拉混入火山 eco 模型。
        foreign = set()
        for pid, prof in providers.items():
            if pid != provider and isinstance(prof, dict):
                foreign |= set(str(x).strip() for x in (prof.get("models") or [])
                               if str(x).strip())
        foreign -= owned
        models = [x for x in models if x not in foreign]
        for name in owned:
            if name and name not in models:
                models.insert(0, name)
        return self._json(200, {"models": models, "configured": current,
                                "default": ai_mod.DEFAULT_MODEL,
                                "provider": provider,
                                "baseUrl": cfg.get("baseUrl") or ""})

    def v1_progress(self, m, q):
        cfg = self.server.cfg
        doc = progress_store.load(cfg)
        return self._json(200, {"ok": True, "doc": doc,
                                "summary": progress_store.summary(doc)})

    def v1_jobs(self, m, q):
        def first(key, default=""):
            return str((q.get(key) or [default])[0] or default)

        try:
            limit = int(first("limit", "60") or 60)
            offset = int(first("offset", "0") or 0)
        except (TypeError, ValueError):
            limit, offset = 60, 0
        op = first("op")
        jobs, total = self.server.list_jobs(
            sid=first("sid"), limit=limit, offset=offset,
            status=first("status"), op=op, q=first("q"),
            date_from=first("from"), date_to=first("to"), with_total=True)
        return self._json(200, {"jobs": jobs, "total": total,
                                "limit": limit, "offset": offset})

    def v1_job(self, m, q):
        return self._json(200, self.server.job_status(m.group("job")))

    def v1_ingest_capabilities(self, m, q):
        self._require_token()
        force = str((q.get("force") or [""])[0]).lower() in ("1", "true", "yes")
        return self._json(200, ingest.capabilities(force=force))

    def v1_estimate(self, m, q):
        cfg = self.server.cfg
        fix = str((q.get("fix") or ["1"])[0]).lower() not in ("0", "false", "no")
        raw_units = str((q.get("units") or [""])[0])
        unit_ids = [x for x in raw_units.split(",") if x] or None
        raw_stages = (q.get("stages") or [""])[0]
        stages = pipeline.normalize_stages(raw_stages) if raw_stages else None
        return self._json(200, ai_ops.estimate_calls(
            cfg, m.group("sid"),
            op=(q.get("op") or ["fix"])[0],
            mode=(q.get("mode") or ["rules"])[0],
            fix=fix, unit_ids=unit_ids, stages=stages))

    def v1_series(self, m, q):
        return self._json(200, self._series_detail(m.group("sid")))

    def v1_units(self, m, q):
        return self._json(200, {"units": self._series_detail(m.group("sid"))["units"]})

    def v1_unit(self, m, q):
        cfg = self.server.cfg
        sid = m.group("sid")
        unit = store.load_unit(cfg, sid, m.group("uid"))
        seekfix.apply(unit, store.series_dir(cfg, sid))
        unit["content"] = store.load_content(cfg, sid, unit)
        return self._json(200, unit)

    def v1_paths(self, m, q):
        cfg = self.server.cfg
        sid, uid = m.group("sid"), m.group("uid")
        unit = store.load_unit(cfg, sid, uid)
        sd = store.series_dir(cfg, sid)
        audio = video = lrc = pid = ""
        for track in unit.get("audio") or []:
            rel = str(track.get("url") or "")
            if rel and not rel.startswith(("http://", "https://")):
                p = store._package_file(sd, rel)
                if p is not None:
                    if track.get("kind") == "video" and not video:
                        video = str(p)
                    elif not audio:
                        audio = str(p)
            for sub in track.get("subtitles") or []:
                if not lrc and sub.get("file"):
                    sub_path = store._package_file(sd, sub["file"])
                    if sub_path is not None:
                        lrc = str(sub_path)
                        pid = sub.get("id") or "main"
        if not audio and video:
            audio = video
        return self._json(200, {"sid": sid, "uid": uid,
                                "name": unit.get("title") or uid,
                                "audio": audio, "video": video, "lrc": lrc,
                                "pid": pid or "main",
                                "content": store.load_content(cfg, sid, unit)})

    def v1_subtitles(self, m, q):
        cfg = self.server.cfg
        sid, uid = m.group("sid"), m.group("uid")
        unit = store.load_unit(cfg, sid, uid)
        packs = []
        for track in unit.get("audio") or []:
            for p in track.get("subtitles") or []:
                item = dict(p)
                item["trackId"] = track.get("id")
                try:
                    _, _, _, rows, _ = store.get_subtitle(
                        cfg, sid, uid, p.get("id") or "main",
                        track_id=track.get("id"))
                    item["sentences"] = [s.to_dict() for s in rows]
                except Exception:
                    item["sentences"] = []
                packs.append(item)
        return self._json(200, {"packs": packs})

    def v1_course(self, m, q):
        cfg = self.server.cfg
        sid = m.group("sid")
        return self._json(200, pack.course_json(
            cfg, sid, self._base() + f"/library/{sid}/"))

    def v1_export(self, m, q):
        cfg = self.server.cfg
        sid = m.group("sid")
        target = pack.export_zip(cfg, sid)
        return send_file(self, target, cache="no-store", download=f"{sid}.zip")

    def v1_manifest(self, m, q):
        return self._json(200, store.manifest(self.server.cfg, m.group("sid")))

    def v1_content(self, m, q):
        return self._json(200, pack.content_for(
            self.server.cfg, m.group("sid"), m.group("uid")))

    # ------------------------------------------------------------ POST
    def v1_post_progress(self, m, q):
        cfg = self.server.cfg
        p = self._body()
        merged = progress_store.merge_save(cfg, p.get("doc") or {},
                                           p.get("device") or {})
        return self._json(200, {"ok": True, "doc": merged,
                                "summary": progress_store.summary(merged)})

    def v1_post_series(self, m, q):
        cfg = self.server.cfg
        p = self._body()
        files = [store.resolve_inbox(cfg, x) for x in (p.get("files") or [])]
        series = store.create_series(cfg, p.get("title") or "未命名系列",
                                     p.get("id"), p.get("subtitle") or "")
        if files:
            store.add_units_from_files(cfg, series["id"], files, p.get("unitTitle"))
        return self._json(201, self._series_detail(series["id"]))

    def v1_post_import(self, m, q):
        cfg = self.server.cfg
        p = self._body()
        file_id = p.get("fileId") or ""
        src = store.resolve_inbox(cfg, file_id) if file_id else Path(p.get("path") or "")
        imported = importer.import_package(cfg, src)
        return self._json(201, self._series_detail(imported["id"]))

    def v1_post_ingest(self, m, q):
        self._require_token()
        p = self._body()
        device = p.get("device")
        if not isinstance(device, dict) or not str(device.get("name") or "").strip():
            p["device"] = ingest.device_label(device, self.headers.get("User-Agent") or "")
        return self._json(202, ingest.submit(self.server, p))

    def v1_post_ingest_retry(self, m, q):
        self._require_token()
        p = self._body()
        device = p.get("device")
        if not isinstance(device, dict) or not str(device.get("name") or "").strip():
            device = ingest.device_label(device, self.headers.get("User-Agent") or "")
        return self._json(202, ingest.retry(self.server, m.group("job"), device))

    def v1_post_import_langstu(self, m, q):
        cfg = self.server.cfg
        p = self._body()
        file_id = p.get("fileId") or ""
        local_path = str(p.get("path") or "").strip()
        source = (str(store.resolve_inbox(cfg, file_id)) if file_id
                  else local_path or str(p.get("url") or "").strip())
        if not source:
            raise ValueError("缺少 url、path 或 fileId")
        if langstu.is_remote(source):
            # 公网模式下不能让「导入」变成访问内网/云元数据的跳板
            netguard.check(source)
        result = langstu.import_source(
            cfg,
            source,
            album_ids=[str(x) for x in (p.get("albums") or [])] or None,
            download_media=bool(p.get("downloadMedia")),
            download_subtitles=p.get("downloadSubtitles") is not False,
        )
        return self._json(201, result)

    def v1_post_rescan(self, m, q):
        cfg = self.server.cfg
        self._body()  # 请求体必须消费，否则 keep-alive 连接里会残留字节
        store.invalidate()
        return self._json(200, {"ok": True,
                                "revision": store.library_snapshot(cfg)["revision"]})

    def v1_post_ai_config(self, m, q):
        return self._json(200, ai_mod.save_config(self._body()))

    def v1_post_job_cancel(self, m, q):
        self._body()  # 请求体必须消费，否则 keep-alive 连接里会残留字节
        return self._json(200, self.server.cancel_job(m.group("job")))

    def v1_post_job_ack(self, m, q):
        p = self._body()
        value = bool(p.get("acknowledged", True))
        return self._json(200, self.server.acknowledge_job(m.group("job"), value))

    @staticmethod
    def _sync_unit_results(on_unit, result, reported=None) -> None:
        """兜底回填逐课结果；运行中已通过 on_unit 上报过的单元不重复写入。"""
        if not callable(on_unit):
            return
        reported = reported if reported is not None else set()
        for row in (result or {}).get("units") or []:
            uid = str(row.get("unitId") or "") if isinstance(row, dict) else ""
            if uid and uid not in reported:
                on_unit(uid, {"action": "result", "result": row}, "单元完成")
                reported.add(uid)
        for row in (result or {}).get("errors") or []:
            if not isinstance(row, dict):
                continue
            uid = str(row.get("unitId") or "")
            if uid and uid not in reported:
                on_unit(uid, {"action": "fail", "error": row.get("error") or "",
                              "stage": row.get("stage") or ""}, "单元失败")
                reported.add(uid)

    def _submit_batch(self, sid: str, p: dict, *, parent_job_id: str = "",
                      recovery_mode: str = "", name_suffix: str = "",
                      unit_stages: dict | None = None) -> dict:
        cfg = self.server.cfg
        op = str(p.get("op") or "fix").lower()
        series = store.load_series(cfg, sid)
        all_units = series.get("units") or []
        raw_units = p.get("units") or []
        if isinstance(raw_units, str):
            unit_ids = [x.strip() for x in raw_units.split(",") if x.strip()]
        else:
            unit_ids = [str(x).strip() for x in raw_units if str(x).strip()]
        if unit_ids:
            known = {str(u.get("id") or "") for u in all_units}
            unknown = [x for x in unit_ids if x not in known]
            if unknown:
                raise ValueError("选中的单元不存在：" + ", ".join(unknown))
        selected = [u for u in all_units
                    if not unit_ids or str(u.get("id") or "") in set(unit_ids)]
        total = len(selected)
        if total <= 0:
            raise ValueError("这个系列没有可处理的单元")
        scope = "选中单元" if unit_ids else "全课"
        mode = str(p.get("mode") or "rules").lower()
        apply = bool(p.get("apply", True))
        model = str(p.get("model") or "").strip() or None
        asr_model = model or "small.en"
        stages: list[str] = []
        ai_model = None
        asr_opts: dict | None = None
        asr_backend = "whisper"
        funasr_model = ""
        funasr_speaker = False

        def detail(progress):
            return lambda done, total_n, title, note: progress(
                done, total_n, title, note)

        if op == "fix":
            def fn(progress, cancel, begin):
                def engine_on_unit(uid, patch, note=""):
                    on_unit_ref[0](uid, patch, note)
                return ai_ops.fix_series(cfg, sid, mode=mode, apply=apply,
                                         unit_ids=unit_ids,
                                         on_progress=progress,
                                         on_detail=detail(progress),
                                         on_unit=engine_on_unit,
                                         cancel=cancel, model=model)
            on_unit_ref: list = [None]
            label = f"{scope}纠错（{mode}）"
        elif op == "enrich":
            fix_mode = "both" if p.get("fix", True) else "none"
            on_unit_ref = [None]

            def fn(progress, cancel, begin):
                def engine_on_unit(uid, patch, note=""):
                    on_unit_ref[0](uid, patch, note)
                return ai_ops.enrich_series(cfg, sid, apply=apply,
                                            parts=p.get("parts"),
                                            fix_mode=fix_mode,
                                            unit_ids=unit_ids,
                                            on_progress=progress,
                                            on_detail=detail(progress),
                                            on_unit=engine_on_unit,
                                            cancel=cancel, model=model)
            label = f"{scope}生成教材"
        elif op == "ads":
            on_unit_ref = [None]

            def fn(progress, cancel, begin):
                def engine_on_unit(uid, patch, note=""):
                    on_unit_ref[0](uid, patch, note)
                return ads.ads_series(cfg, sid, apply=apply, model=model,
                                      unit_ids=unit_ids,
                                      kinds=p.get("kinds"),
                                      on_progress=progress,
                                      on_detail=detail(progress),
                                      on_unit=engine_on_unit,
                                      cancel=cancel)
            label = f"{scope}去广告" if apply else f"{scope}广告检测"
        elif op == "pipeline":
            stages = pipeline.normalize_stages(p.get("stages"))
            asr_opts = _asr_options(p)
            asr_backend = asr_opts.pop("asr_backend")
            funasr_model = asr_opts.pop("funasr_model")
            funasr_speaker = asr_opts.pop("funasr_speaker")
            if asr_backend == "funasr":
                asr_model = funasr_model
            else:
                asr_model = str(p.get("asrModel") or
                                (model if model in WHISPER_MODELS else "small.en")).strip()
                if asr_model not in WHISPER_MODELS:
                    raise ValueError("不支持的 Whisper 模型")
            ai_model = None if model in WHISPER_MODELS else model
            lang = str(p.get("lang") or "").strip().lower()
            if lang and not re.fullmatch(r"[a-z]{2,3}", lang):
                raise ValueError("语言代码格式不正确，例如 en、zh、ja")
            try:
                beam_size = int(p.get("beamSize") or 5)
                cpu_threads = int(p.get("cpuThreads", 8))
            except (TypeError, ValueError) as exc:
                raise ValueError("beamSize 和 cpuThreads 必须是整数") from exc
            if not 1 <= beam_size <= 10:
                raise ValueError("beamSize 必须在 1 到 10 之间")
            if not 0 <= cpu_threads <= 64:
                raise ValueError("cpuThreads 必须在 0 到 64 之间")
            on_unit_ref = [None]

            def fn(progress, cancel, begin):
                def engine_on_unit(uid, patch, note=""):
                    on_unit_ref[0](uid, patch, note)
                return pipeline.pipeline_series(
                    cfg, sid, self.server.studio, stages,
                    model=ai_model, asr_model=asr_model, lang=lang,
                    asr_backend=asr_backend, funasr_model=funasr_model,
                    funasr_speaker=funasr_speaker,
                    beam_size=beam_size, cpu_threads=cpu_threads,
                    word_timestamps=bool(p.get("wordTimestamps", True)),
                    merge_fragments=bool(p.get("mergeFragments", True)),
                    **asr_opts,
                    unit_ids=unit_ids, strict=bool(p.get("strict", False)),
                    unit_stages=unit_stages,
                    on_progress=progress, on_detail=detail(progress),
                    on_unit=engine_on_unit, cancel=cancel)
            label = f"{scope}生成教材（{' → '.join(pipeline.STAGE_LABELS[x] for x in stages)}）"
            if p.get("strict"):
                label += " · 严格模式"
        elif op == "asr":
            asr_opts = _asr_options(p)
            asr_backend = asr_opts.pop("asr_backend")
            funasr_model = asr_opts.pop("funasr_model")
            funasr_speaker = asr_opts.pop("funasr_speaker")
            if asr_backend == "funasr":
                asr_model = funasr_model
            else:
                asr_model = str(p.get("asrModel") or asr_model).strip()
                if asr_model not in WHISPER_MODELS:
                    raise ValueError("不支持的 Whisper 模型")
            lang = str(p.get("lang") or "").strip().lower()
            if lang and not re.fullmatch(r"[a-z]{2,3}", lang):
                raise ValueError("语言代码格式不正确，例如 en、zh、ja")
            try:
                beam_size = int(p.get("beamSize") or 5)
                cpu_threads = int(p.get("cpuThreads", 8))
            except (TypeError, ValueError) as exc:
                raise ValueError("beamSize 和 cpuThreads 必须是整数") from exc
            if not 1 <= beam_size <= 10:
                raise ValueError("beamSize 必须在 1 到 10 之间")
            if not 0 <= cpu_threads <= 64:
                raise ValueError("cpuThreads 必须在 0 到 64 之间")
            on_unit_ref = [None]

            def fn(progress, cancel, begin):
                def engine_on_unit(uid, patch, note=""):
                    on_unit_ref[0](uid, patch, note)
                return asr.asr_series(
                    cfg, sid, self.server.studio, backend=asr_backend,
                    model=asr_model, funasr_model=funasr_model,
                    funasr_speaker=funasr_speaker, lang=lang,
                    beam_size=beam_size, cpu_threads=cpu_threads,
                    word_timestamps=bool(p.get("wordTimestamps", True)),
                    merge_fragments=bool(p.get("mergeFragments", True)),
                    **asr_opts,
                    apply=apply, unit_ids=unit_ids,
                    on_progress=progress, on_detail=detail(progress),
                    on_unit=engine_on_unit, cancel=cancel)
            label = f"{scope}重新识别字幕"
        else:
            raise ValueError("op 只能是 fix、enrich、ads、asr 或 pipeline")

        def run(progress, cancel, on_unit):
            reported = set()

            def tracked(uid, patch, detail=""):
                if str(uid or ""):
                    reported.add(str(uid))
                on_unit(uid, patch, detail)

            on_unit_ref[0] = tracked
            try:
                result = fn(progress, cancel, tracked)
                self._sync_unit_results(on_unit, result, reported)
                return result
            finally:
                on_unit_ref[0] = None

        if op in ("asr", "pipeline"):
            est = {"calls": 0} if op == "asr" else ai_ops.estimate_calls(
                cfg, sid, op=op, mode=mode, fix=bool(p.get("fix", True)),
                unit_ids=unit_ids, stages=stages)
        else:
            est = ai_ops.estimate_calls(cfg, sid, op=op, mode=mode,
                                        fix=bool(p.get("fix", True)),
                                        unit_ids=unit_ids)
        if est["calls"] > MAX_JOB_AI_CALLS and not p.get("force"):
            raise ValueError(
                f"该任务预计调用 AI {est['calls']} 次，超过单次上限 "
                f"{MAX_JOB_AI_CALLS}。请缩小范围或显式确认 force。")
        effective_model = (asr_model if op == "asr" else
                           ((asr_model if "asr" in stages else ai_model)
                            if op == "pipeline" else
                            (model or ai_mod.load_config().get("model")
                             or ai_mod.DEFAULT_MODEL)))
        submitted = time.time()
        snapshot = copy.deepcopy(dict(p))
        snapshot.update({
            "seriesId": sid, "op": op, "scope": scope,
            "units": list(unit_ids), "unitCount": total,
            "mode": mode, "apply": apply,
            "model": effective_model, "asrModel": asr_model,
            "asrBackend": asr_backend,
            "funasrModel": funasr_model if asr_backend == "funasr" else None,
            "funasrSpeaker": funasr_speaker if asr_backend == "funasr" else None,
            "stages": list(stages),
            "unitStages": {str(uid): list(ss)
                           for uid, ss in (unit_stages or {}).items()},
            "lang": str(p.get("lang") or ""),
            "beamSize": int(p.get("beamSize") or 5) if op in ("asr", "pipeline") else None,
            "cpuThreads": int(p.get("cpuThreads", 8)) if op in ("asr", "pipeline") else None,
            "wordTimestamps": bool(p.get("wordTimestamps", True)) if op in ("asr", "pipeline") else None,
            "mergeFragments": bool(p.get("mergeFragments", True)) if op in ("asr", "pipeline") else None,
            "vadMinSilenceMs": asr_opts["vad_min_silence_ms"] if asr_opts else None,
            "vadSpeechPadMs": asr_opts["vad_speech_pad_ms"] if asr_opts else None,
            "logProbThreshold": asr_opts["log_prob_threshold"] if asr_opts else None,
            "conditionOnPreviousText": asr_opts["condition_on_previous_text"] if asr_opts else None,
            "strict": bool(p.get("strict", False)) if op == "pipeline" else None,
            "estimatedCalls": int(est["calls"]),
            "submittedAt": submitted,
        })
        job_id = self.server.start_job(
            label + name_suffix, sid, op, total, run, calls=est["calls"],
            meta={"model": effective_model, "apply": apply, "units": unit_ids},
            config=snapshot, series_title=str(series.get("title") or sid),
            units=selected, stages=stages,
            parent_job_id=parent_job_id, recovery_mode=recovery_mode)
        return {"jobId": job_id, "seriesId": sid, "op": op, "total": total,
                "calls": est["calls"], "status": "queued",
                "queuePosition": self.server.job_status(job_id).get("queuePosition", 0)}

    def v1_post_batch(self, m, q):
        result = self._submit_batch(m.group("sid"), self._body())
        return self._json(202, result)

    def v1_post_job_recover(self, m, q):
        parent_id = m.group("job")
        p = self._body()
        mode = str(p.get("mode") or "failed_only")
        if mode not in job_state.RECOVERY_MODES:
            raise ValueError("恢复模式只能是 failed_only 或 failed_and_unfinished")
        with self.server.jobs_lock:
            parent = self.server.jobs.get(parent_id)
            if not parent:
                raise FileNotFoundError(f"任务不存在：{parent_id}")
            parent = dict(parent)
        snapshot = parent.get("config") or {}
        states = parent.get("unitStates") or []
        if not snapshot or not states:
            raise ValueError("历史任务未记录完整配置，无法恢复；请重新提交任务")
        ids = job_state.recovery_units(parent, mode)
        if not ids:
            raise ValueError("这个任务没有失败单元，无需恢复" if mode == "failed_only"
                             else "这个任务没有失败或未完成的单元，无需恢复")
        stages = list(snapshot.get("stages") or
                      (parent.get("result") or {}).get("stages") or [])
        unit_stages = job_state.resumed_stages(parent, stages) if stages else {}
        body = copy.deepcopy(snapshot)
        body["units"] = ids
        body["op"] = snapshot.get("op") or parent.get("op") or "fix"
        body["force"] = True
        result = self._submit_batch(
            str(parent.get("seriesId") or ""), body,
            parent_job_id=parent_id, recovery_mode=mode,
            unit_stages=unit_stages,
            name_suffix=f"（从 {parent_id[:8]} 恢复）")
        result.update({
            "parentJobId": parent_id,
            "recoveredUnits": len(ids),
            "parentTotalUnits": len(states),
            "skippedUnits": len(states) - len(ids),
            "resumedStageUnits": len(unit_stages),
            "mode": mode,
        })
        return self._json(202, result)

    def v1_post_ads(self, m, q):
        cfg = self.server.cfg
        p = self._body()
        sid, uid = m.group("sid"), m.group("uid")
        pid = p.get("pid") or "main"
        model = str(p.get("model") or "").strip() or None
        segments = p.get("segments")
        if segments is not None and not isinstance(segments, list):
            raise ValueError("segments 必须是数组")
        track_id = p.get("trackId")
        found = None
        if segments is None:
            found = ads.detect_unit_ads(cfg, sid, uid, pid=pid, model=model, track_id=track_id)
            if not p.get("apply"):
                found["applied"] = False
                return self._json(200, found)
            allowed = set(ads.ad_kinds(p.get("kinds")))
            segments = [s for s in found.get("segments") or []
                        if s.get("kind") in allowed]
        if not p.get("apply"):
            return self._json(200, {"unitId": uid, "applied": False,
                                    "segments": segments, "model": model or "",
                                    "removedSec": round(sum(
                                        float(x.get("duration") or 0)
                                        for x in segments), 3)})
        result = ads.cut_unit_ads(cfg, sid, uid, segments=segments, pid=pid,
                                  model=model, apply=True, track_id=track_id)
        if found:
            result["warnings"] = list(dict.fromkeys(
                (found.get("warnings") or []) + (result.get("warnings") or [])))
            result["detectRemovedSec"] = found.get("removedSec")
        return self._json(200, result)

    def v1_post_units(self, m, q):
        cfg = self.server.cfg
        p = self._body()
        files = [store.resolve_inbox(cfg, x) for x in (p.get("files") or [])]
        units = store.add_units_from_files(cfg, m.group("sid"), files, p.get("title"))
        return self._json(201, {"units": units})

    def v1_post_track(self, m, q):
        cfg = self.server.cfg
        p = self._body()
        src = store.resolve_inbox(cfg, p.get("fileId") or "")
        unit = store.add_track(cfg, m.group("sid"), m.group("uid"), src,
                               label=p.get("label") or "",
                               variant=p.get("variant") or "",
                               kind=p.get("kind") or "")
        return self._json(201, unit)

    def v1_post_subtitle(self, m, q):
        cfg = self.server.cfg
        p = self._body()
        text = p.get("text") or ""
        if not text and p.get("fileId"):
            src = store.resolve_inbox(cfg, p["fileId"])
            text = src.read_text(encoding="utf-8-sig", errors="replace")
        rows = parse_any(text, p.get("name") or "subtitle")
        if not rows:
            raise ValueError("没有解析出句子")
        saved = store.save_subtitle_rows(
            cfg, m.group("sid"), m.group("uid"), rows,
            pid=p.get("pid") or "main",
            label=p.get("label") or "英中对照",
            source="manual",
            track_id=p.get("trackId"))
        return self._json(201, saved)

    def v1_post_content(self, m, q):
        cfg = self.server.cfg
        p = self._body()
        content = p.get("content")
        if not isinstance(content, dict):
            content = p
        return self._json(200, store.save_content(
            cfg, m.group("sid"), m.group("uid"), content))

    def v1_post_fix(self, m, q):
        cfg = self.server.cfg
        p = self._body()
        return self._json(200, ai_ops.fix_unit(
            cfg, m.group("sid"), m.group("uid"), m.group("pid"),
            mode=p.get("mode") or "both",
            apply=bool(p.get("apply", True)),
            model=p.get("model"), track_id=p.get("trackId")))

    def v1_post_enrich(self, m, q):
        cfg = self.server.cfg
        p = self._body()
        return self._json(200, ai_ops.enrich_unit(
            cfg, m.group("sid"), m.group("uid"), p.get("pid") or "main",
            parts=p.get("parts"),
            apply=bool(p.get("apply", True)),
            fix_mode="both" if p.get("fix", True) else "none",
            model=p.get("model"), track_id=p.get("trackId")))

    def v1_post_publish(self, m, q):
        cfg = self.server.cfg
        self._body()  # 请求体必须消费，否则 keep-alive 连接里会残留字节
        sid = m.group("sid")
        course = pack.course_json(cfg, sid, self._base() + f"/library/{sid}/")
        target = cfg.cache / "publish" / f"{sid}.json"
        target.parent.mkdir(parents=True, exist_ok=True)
        store.write_json(target, course)
        z = pack.export_zip(cfg, sid)
        payload = {"course": str(target), "zip": str(z),
                   "kind": course["kind"], "units": len(course["units"])}
        if getattr(cfg, "use_oss", False):
            try:
                res = release.publish_series(cfg, sid)
            except FileNotFoundError:
                return self._error(404, f"系列不存在：{sid}", "not_found")
            except release.PublishError as e:
                return self._error(400, str(e), "publish_failed")
            payload["release"] = {k: res[k] for k in (
                "seriesId", "releaseId", "entryUrl", "changed", "units",
                "assets", "sources", "gc") if k in res}
        return self._json(200, payload)

    def upload_inbox(self, m, q):
        cfg = self.server.cfg
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            raise ValueError("缺少 Content-Length")
        if length > MAX_BODY:
            raise ValueError("文件超过 4 GB")
        name = safe_upload_name(self.headers.get("X-File-Name") or "")
        folder = cfg.inbox / uuid.uuid4().hex
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / name
        h = hashlib.sha256()
        left = length
        with open(target, "wb") as f:
            while left > 0:
                chunk = self.rfile.read(min(1024 * 1024, left))
                if not chunk:
                    break
                left -= len(chunk)
                h.update(chunk)
                f.write(chunk)
        return self._json(201, {
            "fileId": f"inbox/{folder.name}/{name}",
            "path": str(target),
            "name": name,
            "size": target.stat().st_size,
            "sha256": h.hexdigest(),
        })

    # ------------------------------------------------------------ PATCH
    def v1_patch_series(self, m, q):
        return self._json(200, store.update_series(
            self.server.cfg, m.group("sid"), self._body()))

    def v1_patch_unit(self, m, q):
        return self._json(200, store.update_unit(
            self.server.cfg, m.group("sid"), m.group("uid"), self._body()))

    # ------------------------------------------------------------ DELETE
    def v1_delete_series(self, m, q):
        return self._json(200, store.delete_series(self.server.cfg, m.group("sid")))

    def v1_delete_unit(self, m, q):
        return self._json(200, store.delete_unit(
            self.server.cfg, m.group("sid"), m.group("uid")))

    def v1_delete_track(self, m, q):
        return self._json(200, store.delete_track(
            self.server.cfg, m.group("sid"), m.group("uid"), m.group("tid")))

    def v1_delete_upload(self, m, q):
        return self._json(200, {"ok": True})

    # ------------------------------------------------------------ 聚合
    def _series_detail(self, sid: str) -> dict:
        cfg = self.server.cfg
        series = store.refresh_series(cfg, store.load_series(cfg, sid))
        units = []
        for summary in series.get("units") or []:
            unit = store.load_unit(cfg, sid, summary["id"])
            seekfix.apply(unit, store.series_dir(cfg, sid))
            content = store.load_content(cfg, sid, unit)
            lead = content.get("lead") or {}
            bilingual = False
            for track in unit.get("audio") or []:
                for sub in track.get("subtitles") or []:
                    if bilingual:
                        break
                    try:
                        _, _, _, rows, _ = store.get_subtitle(
                            cfg, sid, summary["id"], sub.get("id") or "main")
                        bilingual = any(str(s.zh or "").strip() for s in rows)
                    except Exception:
                        pass
            status = {
                # translation 必须只表示「逐句中文字幕」，不能把中文摘要算进来，
                # 否则管理台的「译」会误导：有摘要但字幕仍只有英文。
                "translation": bilingual,
                "translationSummary": bool(content.get("translation")),
                "lead": bool(isinstance(lead, dict) and any(lead.values())),
                "text": bool(content.get("text")),
                "words": len(content.get("words") or []),
                "phrases": len(content.get("phrases") or []),
                "grammar": len(content.get("grammar") or []),
                "patterns": len(content.get("patterns") or []),
                "exercises": len(content.get("exercises") or []),
                "questions": len(content.get("questions") or []),
                "quiz": len(content.get("quiz") or []),
                "bilingual": bilingual,
            }
            unit["counts"] = unit.get("counts") or {}
            unit["contentStatus"] = status
            unit["hasContent"] = any(status.get(k) for k in
                                     ("translation", "translationSummary", "lead", "text", "words",
                                      "phrases", "grammar", "patterns",
                                      "exercises", "questions", "quiz"))
            units.append(unit)
        series["units"] = units
        series["kind"] = "single" if len(units) == 1 else "series"
        series["count"] = len(units)
        return series
