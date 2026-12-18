"""全部 URL 的声明式注册表。

匹配顺序 = 注册顺序：先具体路径，后前缀通配。
新增接口只需在这里加一行，再到对应的 mixin 里实现 action。
"""
from __future__ import annotations

from .router import Router


def build_router() -> Router:
    r = Router()

    # ---------------------------------------------------------- 公网访问
    r.add("GET", r"/auth", "auth_page")
    r.add("POST", r"/auth/login", "auth_login")
    r.add("POST", r"/auth/logout", "auth_logout")
    r.add("GET", r"/media/(?P<sid>[^/]+)/(?P<rel>.+)", "media_file")

    # ---------------------------------------------------------- 页面与静态站
    r.add("GET", r"/", "page_root")
    r.add("GET", r"/favicon\.ico", "page_favicon")
    r.add("GET", r"/(?P<site>admin|studio|web)", "page_redirect")
    r.add("GET", r"/admin/", "site_admin_index")
    r.add("GET", r"/admin/(?P<rel>.+)", "site_admin_file")
    r.add("GET", r"/studio/", "studio_index")
    r.add("GET", r"/studio/(?P<rel>.+)", "studio_file")
    r.add("GET", r"/web/", "web_index")
    r.add("GET", r"/web/(?P<rel>.+)", "web_file")
    r.add("GET", r"/app/(?P<rel>.+)", "app_file")
    r.add("GET", r"/library/(?P<sid>[^/]+)(?:/(?P<rel>.*))?", "library_file")
    r.add("GET", r"/legacy/(?P<idx>[^/]+)/(?P<rel>.+)", "legacy_file")

    # ---------------------------------------------------------- 字幕工作台
    r.add("GET", r"/studio-api/media", "studio_media")
    r.add("GET", r"/studio-api/events", "studio_events")
    r.add("POST", r"/studio-api/upload", "upload_inbox")
    r.add("POST", r"/studio-api/(?P<method>[^/]+)/?", "studio_call")

    # ---------------------------------------------------------- 课程清单
    r.add("GET", r"/(?:index|lingua)\.json", "pack_index")

    # ---------------------------------------------------------- /api/v1
    r.add("GET", r"/api/v1/health", "v1_health")
    r.add("GET", r"/api/v1/access", "v1_access")
    r.add("GET", r"/api/v1/library", "v1_library")
    r.add("GET", r"/api/v1/catalog", "v1_catalog")
    r.add("POST", r"/api/v1/catalog/gc", "v1_post_catalog_gc")
    r.add("GET", r"/api/v1/series/(?P<sid>[^/]+)/releases", "v1_releases")
    r.add("POST", r"/api/v1/series/(?P<sid>[^/]+)/release", "v1_post_release")
    r.add("GET", r"/api/v1/ai/config", "v1_ai_config")
    r.add("GET", r"/api/v1/ai/models", "v1_ai_models")
    r.add("GET", r"/api/v1/progress", "v1_progress")
    r.add("GET", r"/api/v1/jobs", "v1_jobs")
    r.add("GET", r"/api/v1/jobs/(?P<job>[^/]+)", "v1_job")
    r.add("GET", r"/api/v1/ingest/capabilities", "v1_ingest_capabilities")
    r.add("GET", r"/api/v1/series/(?P<sid>[^/]+)/estimate", "v1_estimate")
    r.add("GET", r"/api/v1/series/(?P<sid>[^/]+)/units/(?P<uid>[^/]+)/paths", "v1_paths")
    r.add("GET", r"/api/v1/series/(?P<sid>[^/]+)/units/(?P<uid>[^/]+)/subtitles", "v1_subtitles")
    r.add("GET", r"/api/v1/series/(?P<sid>[^/]+)/units/(?P<uid>[^/]+)", "v1_unit")
    r.add("GET", r"/api/v1/series/(?P<sid>[^/]+)/units", "v1_units")
    r.add("GET", r"/api/v1/series/(?P<sid>[^/]+)", "v1_series")
    r.add("GET", r"/api/v1/course/(?P<sid>[^/]+)\.json", "v1_course")
    r.add("GET", r"/api/v1/export/(?P<sid>[^/]+)\.zip", "v1_export")
    r.add("GET", r"/api/v1/manifest/(?P<sid>[^/]+)", "v1_manifest")
    r.add("GET", r"/api/v1/content/(?P<sid>[^/]+)/(?P<uid>[^/]+)", "v1_content")

    r.add("POST", r"/api/v1/upload", "upload_inbox")
    r.add("POST", r"/api/v1/ingest", "v1_post_ingest")
    r.add("POST", r"/api/v1/ingest/jobs/(?P<job>[^/]+)/retry", "v1_post_ingest_retry")
    r.add("POST", r"/api/v1/import/langstu", "v1_post_import_langstu")
    r.add("POST", r"/api/v1/import", "v1_post_import")
    r.add("POST", r"/api/v1/progress", "v1_post_progress")
    r.add("POST", r"/api/v1/rescan", "v1_post_rescan")
    r.add("POST", r"/api/v1/ai/config", "v1_post_ai_config")
    r.add("POST", r"/api/v1/series", "v1_post_series")
    r.add("POST", r"/api/v1/jobs/(?P<job>[^/]+)/cancel", "v1_post_job_cancel")
    r.add("POST", r"/api/v1/jobs/(?P<job>[^/]+)/recover", "v1_post_job_recover")
    r.add("POST", r"/api/v1/jobs/(?P<job>[^/]+)/ack", "v1_post_job_ack")
    r.add("POST", r"/api/v1/series/(?P<sid>[^/]+)/batch", "v1_post_batch")
    r.add("POST", r"/api/v1/series/(?P<sid>[^/]+)/units/(?P<uid>[^/]+)/tracks", "v1_post_track")
    r.add("POST", r"/api/v1/series/(?P<sid>[^/]+)/units/(?P<uid>[^/]+)/subtitles/(?P<pid>[^/]+)/fix",
          "v1_post_fix")
    r.add("POST", r"/api/v1/series/(?P<sid>[^/]+)/units/(?P<uid>[^/]+)/subtitles", "v1_post_subtitle")
    r.add("POST", r"/api/v1/series/(?P<sid>[^/]+)/units/(?P<uid>[^/]+)/content", "v1_post_content")
    r.add("POST", r"/api/v1/series/(?P<sid>[^/]+)/units/(?P<uid>[^/]+)/enrich", "v1_post_enrich")
    r.add("POST", r"/api/v1/series/(?P<sid>[^/]+)/units/(?P<uid>[^/]+)/ads", "v1_post_ads")
    r.add("POST", r"/api/v1/series/(?P<sid>[^/]+)/units", "v1_post_units")
    r.add("POST", r"/api/v1/series/(?P<sid>[^/]+)/publish", "v1_post_publish")

    r.add("PATCH", r"/api/v1/series/(?P<sid>[^/]+)", "v1_patch_series")
    r.add("PATCH", r"/api/v1/series/(?P<sid>[^/]+)/units/(?P<uid>[^/]+)", "v1_patch_unit")

    r.add("DELETE", r"/api/v1/series/(?P<sid>[^/]+)/units/(?P<uid>[^/]+)/tracks/(?P<tid>[^/]+)",
          "v1_delete_track")
    r.add("DELETE", r"/api/v1/series/(?P<sid>[^/]+)/units/(?P<uid>[^/]+)", "v1_delete_unit")
    r.add("DELETE", r"/api/v1/series/(?P<sid>[^/]+)", "v1_delete_series")
    r.add("DELETE", r"/api/v1/upload", "v1_delete_upload")

    # ---------------------------------------------------------- PWA 兼容
    r.add("GET", r"/api/library", "pwa_library")
    r.add("GET", r"/api/series/(?P<sid>[^/]+)", "pwa_series")
    r.add("GET", r"/api/episode/(?P<sid>[^/]+)/(?P<uid>[^/]+)", "pwa_episode")

    # ---------------------------------------------------------- 旧接口
    r.add("GET", r"/api/health", "legacy_health")
    r.add("GET", r"/api/courses", "legacy_courses")
    r.add("GET", r"/api/course", "legacy_course")
    r.add("GET", r"/api/course-file", "legacy_course_file")
    r.add("GET", r"/api/rescan", "legacy_rescan")
    r.add("GET", r"/api/subtitles", "legacy_subtitles")
    r.add("GET", r"/api/app/version", "legacy_app_version")
    r.add("GET", r"/api/sync", "legacy_sync")

    r.add("POST", r"/api/upload", "legacy_upload")
    r.add("POST", r"/api/delete", "legacy_delete")
    r.add("POST", r"/api/rescan", "legacy_rescan")
    r.add("POST", r"/api/app/log", "legacy_app_log")

    r.add("POST", r"/api/feedback", "legacy_feedback_post")
    r.add("GET", r"/api/feedback", "legacy_feedback_list")
    r.add("PATCH", r"/api/feedback/(?P<id>[^/]+)", "legacy_feedback_patch")

    return r
