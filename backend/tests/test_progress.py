"""进度合并规则回归测试。

README 把 data/progress.json 称为「唯一的合并权威」，这里逐条锁定它的合并语义：
设备分片取最大、完成取并集且时间取早、位置 LWW、收藏/播单墓碑、计划 done 并集。
"""
from __future__ import annotations

import json
import shutil
import tempfile
import threading
import unittest
import urllib.request
from pathlib import Path
from types import SimpleNamespace

from backend.hub import progress
from backend.hub.config import Config
from backend.hub.http import Handler, HubServer


def merged(*docs, device=None) -> dict:
    doc = progress.empty()
    for item in docs:
        doc = progress.merge(doc, item, device)
    return doc


class DaysTest(unittest.TestCase):
    def test_same_device_takes_max_not_sum(self):
        doc = merged(
            {"days": {"2026-11-20": {"phone": 600}}},
            {"days": {"2026-11-20": {"phone": 300}}},
        )
        self.assertEqual(doc["days"]["2026-11-20"]["phone"], 600)

        doc = merged(doc, {"days": {"2026-11-20": {"phone": 900}}})
        self.assertEqual(doc["days"]["2026-11-20"]["phone"], 900)

    def test_devices_are_summed_in_summary(self):
        doc = merged(
            {"days": {"2026-11-20": {"phone": 600}}},
            {"days": {"2026-11-20": {"web": 300}}},
        )
        self.assertEqual(progress.summary(doc)["totalSeconds"], 900)

    def test_device_registry_comes_from_sync_payload(self):
        doc = merged({"days": {"2026-11-20": {"phone": 60}}},
                     device={"id": "phone", "name": "手机"})
        self.assertEqual(sorted(progress.summary(doc)["devices"]), ["phone"])
        self.assertEqual(doc["devices"]["phone"]["name"], "手机")

    def test_non_positive_seconds_dropped(self):
        doc = merged({"days": {"2026-11-20": {"phone": -5, "web": 0}}})
        self.assertEqual(doc["days"], {})


class UnitProgressTest(unittest.TestCase):
    def test_done_is_union_and_time_is_earliest(self):
        doc = merged(
            {"units": {"c|u": {"done": True, "doneAt": 5000}}},
            {"units": {"c|u": {"done": True, "doneAt": 3000}}},
        )
        self.assertTrue(doc["units"]["c|u"]["done"])
        self.assertEqual(doc["units"]["c|u"]["doneAt"], 3000)

    def test_second_device_without_unit_does_not_erase_history(self):
        doc = merged(
            {"units": {"c|u": {"done": True, "doneAt": 5000}}},
            {"units": {}, "days": {"2026-11-20": {"web": 60}}},
        )
        self.assertTrue(doc["units"]["c|u"]["done"])

    def test_position_lww_by_pos_at(self):
        doc = merged(
            {"units": {"c|u": {"seg": 3, "posMs": 9000, "posAt": 100}}},
            {"units": {"c|u": {"seg": 1, "posMs": 1000, "posAt": 90}}},
        )
        self.assertEqual(doc["units"]["c|u"]["posMs"], 9000)

        doc = merged(doc, {"units": {"c|u": {"seg": 5, "posMs": 5000, "posAt": 200}}})
        self.assertEqual(doc["units"]["c|u"]["posMs"], 5000)
        self.assertEqual(doc["units"]["c|u"]["seg"], 5)

    def test_seconds_per_device_take_max(self):
        doc = merged(
            {"units": {"c|u": {"seconds": {"phone": 120}}}},
            {"units": {"c|u": {"seconds": {"phone": 60, "web": 30}}}},
        )
        self.assertEqual(doc["units"]["c|u"]["seconds"], {"phone": 120, "web": 30})

    # ---- 跨端位置协议：posMs 与 posAt 必须同组搬运 ----
    # Android v0.2.0 及更早只发 seg + posAt。服务端若把「没带 posMs」当成 0，
    # 网页记下的 5754ms 会被一次手机同步抹成 0，两端秒级续播同时失效。

    def test_legacy_payload_without_pos_ms_keeps_web_position(self):
        doc = merged({"units": {"c|u": {"seg": 3, "posMs": 5754, "posAt": 100}}})
        doc = merged(doc, {"units": {"c|u": {"seg": 4, "posAt": 200}}})
        self.assertEqual(doc["units"]["c|u"]["posMs"], 5754)
        # seg / posAt 仍然按旧语义推进，旧客户端不会白同步
        self.assertEqual(doc["units"]["c|u"]["seg"], 4)
        self.assertEqual(doc["units"]["c|u"]["posAt"], 200)

    def test_legacy_done_only_unit_does_not_erase_position(self):
        doc = merged(
            {"units": {"c|u": {"seg": 3, "posMs": 5754, "posAt": 100}}},
            # Android 对「已完成但不在播」的单元只发完成标记
            {"units": {"c|u": {"done": True, "doneAt": 50}}},
        )
        self.assertTrue(doc["units"]["c|u"]["done"])
        self.assertEqual(doc["units"]["c|u"]["posMs"], 5754)

    def test_explicit_zero_position_is_still_authoritative(self):
        doc = merged({"units": {"c|u": {"seg": 3, "posMs": 5754, "posAt": 100}}})
        doc = merged(doc, {"units": {"c|u": {"seg": 0, "posMs": 0, "posAt": 200}}})
        # 显式报到 0 是「从头重听」，与「没带字段」区分开
        self.assertEqual(doc["units"]["c|u"]["posMs"], 0)
        self.assertEqual(doc["units"]["c|u"]["posAt"], 200)

    def test_old_alias_pos_still_counts_as_position(self):
        doc = merged({"units": {"c|u": {"seg": 1, "posMs": 900, "posAt": 10}}})
        doc = merged(doc, {"units": {"c|u": {"seg": 2, "pos": 1200, "posAt": 20}}})
        self.assertEqual(doc["units"]["c|u"]["posMs"], 1200)

    def test_legacy_payload_round_trip_keeps_android_and_web_in_sync(self):
        # 网页在 5754ms 停下
        doc = merged({"units": {"c|u": {"seg": 3, "posMs": 5754, "posAt": 100}},
                      "last": {"courseId": "c", "unitId": "u", "seg": 3,
                               "posMs": 5754, "at": 100}})
        # 手机（旧版）上报：只有 seg + posAt
        doc = merged(doc, {"units": {"c|u": {"seg": 4, "posAt": 200}},
                           "last": {"courseId": "c", "unitId": "u", "seg": 4, "at": 200}})
        self.assertEqual(doc["units"]["c|u"]["posMs"], 5754)
        self.assertEqual(doc["last"]["posMs"], 5754)
        self.assertEqual(doc["last"]["seg"], 4)


class LastPositionTest(unittest.TestCase):
    """last 也要带 posMs：只带 seg 时，另一端的「第几秒」续播就丢了。"""

    def test_last_keeps_pos_ms_from_writer(self):
        doc = merged({"last": {"courseId": "c", "unitId": "u", "seg": 2,
                               "posMs": 5754, "at": 100}})
        self.assertEqual(doc["last"], {"courseId": "c", "unitId": "u", "seg": 2,
                                       "posMs": 5754, "at": 100})

    def test_newer_last_wins_and_older_is_ignored(self):
        doc = merged({"last": {"courseId": "c", "unitId": "u", "seg": 2,
                               "posMs": 5754, "at": 100}})
        doc = merged(doc, {"last": {"courseId": "c", "unitId": "u", "seg": 5,
                                    "posMs": 9000, "at": 200}})
        self.assertEqual((doc["last"]["seg"], doc["last"]["posMs"]), (5, 9000))
        doc = merged(doc, {"last": {"courseId": "c", "unitId": "u", "seg": 1,
                                    "posMs": 10, "at": 50}})
        self.assertEqual((doc["last"]["seg"], doc["last"]["posMs"]), (5, 9000))

    def test_legacy_last_without_pos_ms_does_not_move_position_to_new_unit(self):
        doc = merged({"last": {"courseId": "c", "unitId": "u", "seg": 2,
                               "posMs": 5754, "at": 100}})
        doc = merged(doc, {"last": {"courseId": "c2", "unitId": "u2", "seg": 0, "at": 200}})
        self.assertEqual(doc["last"]["unitId"], "u2")
        self.assertEqual(doc["last"]["posMs"], 0)


class FavoritesAndPlaylistsTest(unittest.TestCase):
    def test_favorite_lww_keeps_newer(self):
        doc = merged(
            {"favorites": {"c|u|1": {"title": "旧", "at": 100}}},
            {"favorites": {"c|u|1": {"title": "新", "at": 200}}},
        )
        self.assertEqual(doc["favorites"]["c|u|1"]["title"], "新")

        doc = merged(doc, {"favorites": {"c|u|1": {"title": "更旧", "at": 50}}})
        self.assertEqual(doc["favorites"]["c|u|1"]["title"], "新")

    def test_favorite_tombstone_survives(self):
        doc = merged(
            {"favorites": {"c|u|1": {"title": "新", "at": 200}}},
            {"favorites": {"c|u|1": {"at": 300, "deletedAt": 300}}},
        )
        self.assertEqual(doc["favorites"]["c|u|1"]["deletedAt"], 300)

    def test_playlist_list_lww_and_ref_lww(self):
        doc = merged(
            {"playlists": {"p1": {"name": "旧名", "at": 100,
                                  "refs": {"c|u|1": {"at": 10, "title": "A"}}}}},
            {"playlists": {"p1": {"name": "新名", "at": 200,
                                  "refs": {"c|u|2": {"at": 20, "title": "B"}}}}},
        )
        self.assertEqual(doc["playlists"]["p1"]["name"], "新名")
        self.assertEqual(sorted(doc["playlists"]["p1"]["refs"]), ["c|u|1", "c|u|2"])

        # 更旧的列表整体不覆盖名字，但其中的新条目仍按条目 LWW 合入
        doc = merged(doc, {"playlists": {"p1": {"name": "更旧", "at": 50,
                                                "refs": {"c|u|3": {"at": 30}}}}})
        self.assertEqual(doc["playlists"]["p1"]["name"], "新名")
        self.assertIn("c|u|3", doc["playlists"]["p1"]["refs"])

    def test_playlist_tombstone_propagates(self):
        doc = merged(
            {"playlists": {"p1": {"name": "名", "at": 100}}},
            {"playlists": {"p1": {"at": 300, "deletedAt": 300}}},
        )
        self.assertEqual(doc["playlists"]["p1"]["deletedAt"], 300)


class PlanTest(unittest.TestCase):
    def test_params_lww_done_union_earliest(self):
        doc = merged(
            {"plan": {"startDate": "2026-11-01", "dailyNew": 3, "at": 100,
                      "done": {"c|u|0": 500}}},
            {"plan": {"startDate": "2026-11-02", "dailyNew": 5, "at": 200,
                      "done": {"c|u|0": 900, "c|u|1": 1000}}},
        )
        self.assertEqual(doc["plan"]["dailyNew"], 5)
        self.assertEqual(doc["plan"]["startDate"], "2026-11-02")
        self.assertEqual(doc["plan"]["done"]["c|u|0"], 500)
        self.assertEqual(doc["plan"]["done"]["c|u|1"], 1000)

    def test_older_params_do_not_override_but_done_still_unions(self):
        doc = merged(
            {"plan": {"dailyNew": 5, "at": 200, "done": {"c|u|0": 500}}},
            {"plan": {"dailyNew": 1, "at": 50, "done": {"c|u|9": 700}}},
        )
        self.assertEqual(doc["plan"]["dailyNew"], 5)
        self.assertEqual(doc["plan"]["done"]["c|u|9"], 700)

    def test_cleared_plan_is_lww(self):
        doc = merged(
            {"plan": {"dailyNew": 5, "at": 100, "done": {"c|u|0": 500}}},
            {"plan": {"cleared": True, "at": 50}},
        )
        self.assertIsNotNone(doc["plan"])

        doc = merged(doc, {"plan": {"cleared": True, "at": 200}})
        self.assertIsNone(doc["plan"])

    def test_plan_done_survives_course_removal(self):
        doc = merged({"plan": {"at": 100, "done": {"c|u|0": 500}}})
        doc = merged(doc, {"units": {}})
        self.assertEqual(doc["plan"]["done"]["c|u|0"], 500)


class PlanRemovedAndSkippedTest(unittest.TestCase):
    """每日计划新增的 removed（移出计划）与 skipped（跳过 / 撤销）。"""

    def test_new_fields_survive_doc_round_trip(self):
        plan = progress._doc({
            "plan": {"startDate": "2026-11-01", "dailyNew": 3, "intervals": [1, 2],
                     "maxDaily": 12, "units": ["c|u1", "c|u2"],
                     "removed": ["c|u2"], "done": {"c|u1|0": 500},
                     "skipped": {"c|u2|1": {"at": 100, "on": True}},
                     "createdAt": 10, "at": 200},
        })["plan"]
        self.assertEqual(plan["removed"], ["c|u2"])
        self.assertEqual(plan["skipped"], {"c|u2|1": {"at": 100, "on": True}})
        # 再过一次 _doc（相当于写盘后重新读回）不能丢字段
        again = progress._doc({"plan": plan})["plan"]
        self.assertEqual(again["removed"], ["c|u2"])
        self.assertEqual(again["skipped"], {"c|u2|1": {"at": 100, "on": True}})

    def test_dirty_new_fields_are_dropped(self):
        plan = progress._doc({
            "plan": {"at": 1,
                     "removed": ["c|u1", "", 7, None],
                     "skipped": {"c|u|0": {"at": "100", "on": 1},
                                 "c|u|1": "坏数据",
                                 "c|u|2": {"at": 5}}},
        })["plan"]
        # removed 只留非空字符串
        self.assertEqual(plan["removed"], ["c|u1"])
        # 非对象的 skipped 条目整条丢掉；at / on 补齐成 int / bool
        self.assertEqual(plan["skipped"], {"c|u|0": {"at": 100, "on": True},
                                           "c|u|2": {"at": 5, "on": False}})

    def test_legacy_document_gets_empty_new_fields(self):
        plan = progress._doc({"plan": {"at": 1, "dailyNew": 5}})["plan"]
        self.assertEqual(plan["removed"], [])
        self.assertEqual(plan["skipped"], {})

    def test_removed_follows_param_group_lww(self):
        doc = merged({"plan": {"dailyNew": 3, "at": 100, "units": ["c|u1", "c|u2"],
                               "removed": ["c|u2"]}})
        # at 更新的一端整组获胜，removed 跟着换
        doc = merged(doc, {"plan": {"dailyNew": 5, "at": 200, "units": ["c|u1"],
                                    "removed": ["c|u1"]}})
        self.assertEqual(doc["plan"]["removed"], ["c|u1"])
        # 更旧的一端不能只把 removed 换回去（参数来自新端、移除列表来自旧端会自相矛盾）
        doc = merged(doc, {"plan": {"dailyNew": 1, "at": 50, "units": ["c|u1", "c|u2"],
                                    "removed": ["c|u2"]}})
        self.assertEqual(doc["plan"]["dailyNew"], 5)
        self.assertEqual(doc["plan"]["removed"], ["c|u1"])

    def test_removed_follows_legacy_end_with_newer_at(self):
        # 老形状的一端 at 更新：整组 LWW 的既定取舍 —— removed 跟着换成它的空值
        doc = merged({"plan": {"dailyNew": 3, "at": 100, "units": ["c|u1", "c|u2"],
                               "removed": ["c|u2"],
                               "skipped": {"c|u2|0": {"at": 100, "on": True}}}})
        doc = merged(doc, {"plan": {"dailyNew": 5, "at": 200, "units": ["c|u1", "c|u2"]}})
        self.assertEqual(doc["plan"]["removed"], [])
        # 但 skipped 是逐条合并，老端没有这条不等于撤销，跳过记录必须留住
        self.assertEqual(doc["plan"]["skipped"], {"c|u2|0": {"at": 100, "on": True}})

    def test_skipped_per_entry_lww_undo_wins(self):
        doc = merged(
            {"plan": {"at": 100, "skipped": {"c|u|0": {"at": 100, "on": True}}}},
            {"plan": {"at": 200, "skipped": {"c|u|0": {"at": 200, "on": False}}}},
        )
        self.assertEqual(doc["plan"]["skipped"]["c|u|0"], {"at": 200, "on": False})

    def test_skipped_per_entry_lww_skip_wins(self):
        doc = merged(
            {"plan": {"at": 200, "skipped": {"c|u|0": {"at": 200, "on": False}}}},
            {"plan": {"at": 300, "skipped": {"c|u|0": {"at": 300, "on": True}}}},
        )
        self.assertEqual(doc["plan"]["skipped"]["c|u|0"], {"at": 300, "on": True})

    def test_skipped_older_entry_does_not_override(self):
        # 条目级 LWW 独立于计划参数：参数组由 at 大的一端赢，skipped 仍逐条比
        doc = merged(
            {"plan": {"dailyNew": 5, "at": 500,
                      "skipped": {"c|u|0": {"at": 500, "on": False},
                                  "c|u|1": {"at": 50, "on": True}}}},
            {"plan": {"dailyNew": 1, "at": 100,
                      "skipped": {"c|u|0": {"at": 100, "on": True},
                                  "c|u|1": {"at": 200, "on": False}}}},
        )
        self.assertEqual(doc["plan"]["dailyNew"], 5)
        self.assertEqual(doc["plan"]["skipped"]["c|u|0"], {"at": 500, "on": False})
        self.assertEqual(doc["plan"]["skipped"]["c|u|1"], {"at": 200, "on": False})

    def test_done_still_unions_with_new_fields(self):
        doc = merged(
            {"plan": {"at": 100, "removed": ["c|u2"], "done": {"c|u1|0": 500},
                      "skipped": {"c|u2|1": {"at": 100, "on": True}}}},
            {"plan": {"at": 200, "removed": ["c|u1"], "done": {"c|u1|0": 900, "c|u2|1": 1000},
                      "skipped": {"c|u2|1": {"at": 200, "on": False}}}},
        )
        self.assertEqual(doc["plan"]["done"], {"c|u1|0": 500, "c|u2|1": 1000})
        self.assertEqual(doc["plan"]["removed"], ["c|u1"])

    def test_legacy_end_does_not_erase_server_fields(self):
        doc = merged({"plan": {"dailyNew": 5, "at": 200, "units": ["c|u1", "c|u2"],
                               "removed": ["c|u2"], "done": {"c|u1|0": 500},
                               "skipped": {"c|u2|1": {"at": 100, "on": True}}}})
        # 老形状（没有 removed / skipped）且 at 更旧：两个新字段都必须原样留住
        doc = merged(doc, {"plan": {"dailyNew": 1, "at": 50, "done": {"c|u|9": 700}}})
        self.assertEqual(doc["plan"]["removed"], ["c|u2"])
        self.assertEqual(doc["plan"]["skipped"], {"c|u2|1": {"at": 100, "on": True}})
        self.assertEqual(doc["plan"]["done"]["c|u|9"], 700)

    def test_merge_save_keeps_new_fields_on_disk(self):
        td = Path(tempfile.mkdtemp())
        try:
            cfg = SimpleNamespace(data=td)
            progress.merge_save(cfg, {"plan": {"at": 100, "units": ["c|u1", "c|u2"],
                                               "removed": ["c|u2"],
                                               "skipped": {"c|u2|1": {"at": 100, "on": True}}}})
            doc = progress.load(cfg)
            self.assertEqual(doc["plan"]["removed"], ["c|u2"])
            self.assertEqual(doc["plan"]["skipped"], {"c|u2|1": {"at": 100, "on": True}})
        finally:
            shutil.rmtree(td, ignore_errors=True)


class DocumentShapeTest(unittest.TestCase):
    def test_dirty_document_is_repaired(self):
        doc = progress._doc({
            "version": "x",
            "days": {"2026-11-20": {"phone": "60", "bad": None, "web": -1}},
            "units": {"c|u": {"pos": 800, "done": 1}},
            "favorites": {"c|u|1": {"c": "c", "u": "u", "s": 2}},
            "playlists": {"p": {"title": "标题", "refs": None}},
            "settings": {"goalMinutes": 0},
            "unknown": {"keep": False},
        })
        self.assertEqual(doc["version"], 1)
        self.assertEqual(doc["days"], {"2026-11-20": {"phone": 60}})
        self.assertEqual(doc["units"]["c|u"]["posMs"], 800)
        self.assertTrue(doc["units"]["c|u"]["done"])
        self.assertEqual(doc["favorites"]["c|u|1"]["seg"], 2)
        self.assertEqual(doc["playlists"]["p"]["name"], "标题")
        self.assertEqual(doc["settings"]["goalMinutes"], 15)
        self.assertNotIn("unknown", doc)

    def test_merge_is_idempotent(self):
        incoming = {"days": {"2026-11-20": {"phone": 600}},
                    "units": {"c|u": {"seg": 1, "posMs": 1000, "posAt": 100}},
                    "favorites": {"c|u|1": {"at": 100}}}
        first = merged(incoming)
        second = progress.merge(first, incoming)
        first.pop("updatedAt")
        second.pop("updatedAt")
        self.assertEqual(first, second)

    def test_units_are_normalized_on_first_merge(self):
        doc = merged({"units": {"c|u": {"posMs": 500, "posAt": 10}}})
        self.assertEqual(doc["units"]["c|u"],
                         {"seg": 0, "posMs": 500, "posAt": 10,
                          "done": False, "doneAt": 0, "seconds": {}})

    def test_empty_document_round_trips(self):
        doc = progress.merge(progress.empty(), {})
        doc["updatedAt"] = 0
        self.assertEqual(doc, progress.empty())


class MergeSaveTest(unittest.TestCase):
    def setUp(self):
        self.td = Path(tempfile.mkdtemp())
        self.cfg = SimpleNamespace(data=self.td)

    def tearDown(self):
        shutil.rmtree(self.td, ignore_errors=True)

    def test_writes_file_without_temp_residue(self):
        progress.merge_save(self.cfg, {"days": {"2026-11-20": {"phone": 60}}})
        progress.merge_save(self.cfg, {"days": {"2026-11-20": {"phone": 30}}})
        path = progress.path_of(self.cfg)
        self.assertTrue(path.is_file())
        self.assertEqual(list(self.td.glob("*.tmp")), [])
        doc = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(doc["days"]["2026-11-20"]["phone"], 60)

    def test_missing_file_loads_empty(self):
        self.assertEqual(progress.load(self.cfg), progress.empty())


class ProgressApiTest(unittest.TestCase):
    """端到端：两端各自 POST，GET 拿到合并后的文档。"""

    @classmethod
    def setUpClass(cls):
        cls.td = tempfile.mkdtemp()
        cls.cfg = Config(data=Path(cls.td) / "data", legacy_roots=[],
                         host="127.0.0.1", port=0)
        cls.srv = HubServer(("127.0.0.1", 0), Handler, cls.cfg)
        cls.base = f"http://127.0.0.1:{cls.srv.server_address[1]}"
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()
        shutil.rmtree(cls.td, ignore_errors=True)

    def post(self, path, obj):
        req = urllib.request.Request(
            self.base + path, data=json.dumps(obj).encode(),
            headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, json.loads(r.read())

    def get(self, path):
        with urllib.request.urlopen(self.base + path, timeout=20) as r:
            return r.status, json.loads(r.read())

    def test_two_devices_merge_through_api(self):
        status, body = self.post("/api/v1/progress", {
            "device": {"id": "phone", "name": "手机"},
            "doc": {"days": {"2026-11-20": {"phone": 600}},
                    "units": {"c|u": {"done": True, "doneAt": 5000}}},
        })
        self.assertEqual(status, 200)
        self.assertEqual(body["summary"]["totalSeconds"], 600)

        status, body = self.post("/api/v1/progress", {
            "device": {"id": "web", "name": "网页"},
            "doc": {"days": {"2026-11-20": {"web": 300}},
                    "units": {"c|u": {"done": True, "doneAt": 3000}}},
        })
        self.assertEqual(status, 200)
        self.assertEqual(body["summary"]["totalSeconds"], 900)
        self.assertEqual(body["doc"]["units"]["c|u"]["doneAt"], 3000)

        status, body = self.get("/api/v1/progress")
        self.assertEqual(status, 200)
        self.assertEqual(sorted(body["doc"]["devices"]), ["phone", "web"])
        self.assertEqual(body["summary"]["doneCount"], 1)


if __name__ == "__main__":
    unittest.main()
