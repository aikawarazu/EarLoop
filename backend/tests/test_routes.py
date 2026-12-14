"""路由表自检：动作必须存在、模式不重复、常见路径命中预期。

新增接口时如果忘了实现 action，或者正则写错，这里会先失败，
不用等到点开管理台才发现 404。
"""
from __future__ import annotations

import unittest

from backend.hub.http import Handler
from backend.hub.routes import build_router


class RouterTableTest(unittest.TestCase):
    def setUp(self):
        self.router = build_router()

    def test_every_action_exists_on_handler(self):
        missing = [(method, pattern, action)
                   for method, pattern, action in self.router.actions()
                   if not callable(getattr(Handler, action, None))]
        self.assertEqual(missing, [])

    def test_no_duplicate_method_and_pattern(self):
        seen = set()
        for method, pattern, _ in self.router.actions():
            key = (method, pattern)
            self.assertNotIn(key, seen)
            seen.add(key)

    def test_known_paths_hit_expected_action(self):
        cases = [
            ("GET", "/", "page_root"),
            ("GET", "/admin/", "site_admin_index"),
            ("GET", "/admin/app.js", "site_admin_file"),
            ("GET", "/studio/", "studio_index"),
            ("GET", "/web/", "web_index"),
            ("GET", "/app/app-release.apk", "app_file"),
            ("GET", "/legacy/0/demo.json", "legacy_file"),
            ("GET", "/index.json", "pack_index"),
            ("GET", "/api/v1/health", "v1_health"),
            ("GET", "/api/v1/jobs", "v1_jobs"),
            ("GET", "/api/v1/ai/models", "v1_ai_models"),
            ("GET", "/api/v1/series/cbe", "v1_series"),
            ("GET", "/api/v1/series/cbe/units", "v1_units"),
            ("GET", "/api/v1/series/cbe/units/u001/paths", "v1_paths"),
            ("GET", "/api/v1/course/cbe.json", "v1_course"),
            ("GET", "/api/library", "pwa_library"),
            ("GET", "/api/episode/cbe/u001", "pwa_episode"),
            ("GET", "/api/sync", "legacy_sync"),
            ("POST", "/studio-api/env", "studio_call"),
            ("POST", "/api/v1/upload", "upload_inbox"),
            ("POST", "/api/v1/series/cbe/units", "v1_post_units"),
            ("POST", "/api/v1/series/cbe/units/u001/ads", "v1_post_ads"),
            ("GET", "/api/feedback", "legacy_feedback_list"),
            ("POST", "/api/feedback", "legacy_feedback_post"),
            ("PATCH", "/api/feedback/fb-1", "legacy_feedback_patch"),
            ("PATCH", "/api/v1/series/cbe", "v1_patch_series"),
            ("DELETE", "/api/v1/series/cbe/units/u001/tracks/t1", "v1_delete_track"),
        ]
        for method, path, action in cases:
            route, match = self.router.match(method, path)
            self.assertIsNotNone(route, f"未命中路由：{method} {path}")
            self.assertEqual(route.action, action, path)
            self.assertIsNotNone(match, path)

    def test_unknown_paths_do_not_match(self):
        cases = [
            ("GET", "/api/v1/nope"),
            ("GET", "/api/foo"),
            ("GET", "/nope"),
            ("POST", "/api/foo"),
            ("DELETE", "/api/v1/series"),
        ]
        for method, path in cases:
            route, _ = self.router.match(method, path)
            self.assertIsNone(route, f"不该命中的路由被匹配：{method} {path}")

    def test_studio_upload_wins_over_generic_call(self):
        route, _ = self.router.match("POST", "/studio-api/upload")
        self.assertEqual(route.action, "upload_inbox")

    def test_library_catch_all_keeps_params(self):
        _, match = self.router.match("GET", "/library/cbe/media/a.mp3")
        self.assertEqual(match.group("sid"), "cbe")
        self.assertEqual(match.group("rel"), "media/a.mp3")

        _, match = self.router.match("GET", "/library/cbe")
        self.assertEqual(match.group("sid"), "cbe")
        self.assertFalse(match.group("rel"))


if __name__ == "__main__":
    unittest.main()
