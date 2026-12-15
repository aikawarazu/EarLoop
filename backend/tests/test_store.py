from __future__ import annotations

import hashlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from backend.hub import pack, store
from backend.hub.config import Config


class StoreTest(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.root = Path(self.td.name)
        self.cfg = Config(data=self.root / "data", legacy_roots=[])

    def tearDown(self):
        self.td.cleanup()

    def _files(self):
        audio = self.root / "lesson1.mp3"
        audio.write_bytes(b"ID3fake-audio")
        lrc = self.root / "lesson1.lrc"
        lrc.write_text("[00:00.00]hello | 你好\n[00:01.00]bye | 再见\n", encoding="utf-8")
        return audio, lrc

    def _seed_series_revision(self, sid):
        series = store.refresh_series(self.cfg, store.load_series(self.cfg, sid))
        series["updatedAt"] = "2000-01-01T00:00:00"
        store.write_json(store.series_dir(self.cfg, sid) / "series.json", series)
        return sid

    def _series_with_units(self, *units):
        series = store.create_series(self.cfg, "Revision")
        for unit in units:
            store.save_unit(self.cfg, series["id"], unit["id"], unit)
        return self._seed_series_revision(series["id"])

    def _assert_persisted_series_revision(self, sid, previous_rev=None,
                                         previous_updated_at=None):
        series = store.load_series(self.cfg, sid)
        self.assertEqual(store.series_rev(series), series.get("rev"))
        manifest = store.manifest(self.cfg, sid)
        self.assertEqual(series["rev"], manifest["rev"])
        snapshot = next(item for item in store.library_snapshot(
            self.cfg, use_cache=False)["series"] if item["id"] == sid)
        self.assertEqual(series["rev"], snapshot["rev"])
        for summary in series["units"]:
            detail = store.load_unit(self.cfg, sid, summary["id"])
            self.assertEqual(detail["rev"], summary["rev"])
        if previous_rev is not None:
            self.assertNotEqual(previous_rev, series["rev"])
            self.assertNotEqual(previous_rev, manifest["rev"])
        if previous_updated_at is not None:
            self.assertNotEqual(previous_updated_at, series["updatedAt"])
        return series

    def test_create_series_and_units(self):
        s = store.create_series(self.cfg, "演示系列")
        self.assertTrue(s["id"].startswith("series-"))
        audio, lrc = self._files()
        units = store.add_units_from_files(self.cfg, s["id"], [audio, lrc])
        self.assertEqual(len(units), 1)
        unit = units[0]
        self.assertEqual(unit["id"], "u001")
        self.assertEqual(unit["mediaKind"], "audio")
        self.assertEqual(unit["sentenceCount"], 2)
        self.assertEqual(unit["audio"][0]["subtitles"][0]["segments"], 2)
        self.assertTrue((store.series_dir(self.cfg, s["id"]) / unit["audio"][0]["url"]).is_file())

        snap = store.library_snapshot(self.cfg)
        self.assertEqual(len(snap["series"]), 1)
        self.assertEqual(snap["series"][0]["units"], 1)
        self.assertEqual(snap["series"][0]["count"], 1)
        self.assertEqual(snap["series"][0]["sentenceCount"], 2)

    def test_revision_changes_after_edit(self):
        s = store.create_series(self.cfg, "Rev")
        r1 = store.library_snapshot(self.cfg)["revision"]
        store.update_series(self.cfg, s["id"], {"title": "Rev 2"})
        r2 = store.library_snapshot(self.cfg)["revision"]
        self.assertNotEqual(r1, r2)

    def test_unit_rev_changes_when_content_changes(self):
        unit = {"id": "u001", "index": 1, "title": "Lesson", "contentRef": "content/u001.json"}
        before = {"words": [{"word": "alpha", "meanings": [{"meaning": "甲"}]}]}
        after = {"words": [{"word": "alpha", "meanings": [
            {"meaning": "甲", "definition_en": "first"}]}]}
        self.assertNotEqual(store.unit_rev(unit, before), store.unit_rev(unit, after))
        self.assertEqual(store.unit_rev(unit, before), store.unit_rev(unit, before))

    def test_unit_rev_handles_lone_surrogates_stably(self):
        unit = {"id": "u001", "index": 1, "title": "Lesson"}
        content = json.loads(r'{"text":"\ud800","nested":{"value":"\udfff"}}')

        first = store.unit_rev(unit, content)
        second = store.unit_rev(unit, content)

        self.assertRegex(first, r"^[0-9a-f]{16}$")
        self.assertEqual(first, second)
        self.assertEqual("\ud800", content["text"])

    def test_revisions_ignore_nested_dictionary_key_order(self):
        def reorder(value):
            if isinstance(value, dict):
                return {key: reorder(value[key]) for key in reversed(list(value))}
            if isinstance(value, list):
                return [reorder(item) for item in value]
            return value

        unit = {
            "id": "u001", "index": 1, "title": "Lesson",
            "video": {"provider": "external", "options": {
                "z": 1, "a": {"y": 2, "b": 3}}},
            "subtitles": [{"id": "main", "file": "subtitles/u001.main.lrc",
                           "version": 1, "sha256": "abc", "segmentation": {
                               "mode": "explicit", "paragraphs": [{
                                   "start": 0, "end": 1,
                                   "meta": {"z": "last", "a": "first"}}]}}],
            "audio": [{"id": "t-audio", "url": "media/a.mp3", "lrc": "a.lrc",
                       "subtitles": [{"id": "main", "file": "a.lrc",
                                      "version": 1, "sha256": "def",
                                      "segmentation": {"z": 1, "a": {"y": 2, "b": 3}}}]}],
        }
        content = {"words": [{"word": "alpha", "meanings": [{
            "meaning": "甲", "definition_en": "first"}]}],
            "nested": {"z": 1, "a": {"y": 2, "b": 3}}}
        series = {"id": "s001", "title": "Series", "units": [{"id": "u001", "rev": "abc"}],
                  "groups": [{"id": "all", "options": {"z": 1, "a": 2}}],
                  "media": {"z": {"y": 2, "b": 3}, "a": 1},
                  "source": {"z": 1, "a": {"y": 2, "b": 3}}}

        self.assertEqual(store.unit_rev(unit, content), store.unit_rev(reorder(unit), reorder(content)))
        self.assertEqual(store.series_rev(series), store.series_rev(reorder(series)))

    def test_unit_rev_streams_content_json_chunks(self):
        content = {"text": [{"text": "hello"}]}
        chunks = ['{"text":', '[{"text":"hello"}]', '}']
        encoder = mock.Mock()
        encoder.iterencode.return_value = iter(chunks)
        digest = mock.Mock()
        digest.hexdigest.return_value = "0123456789abcdef0123456789abcdef01234567"

        with mock.patch.object(store.json, "JSONEncoder", return_value=encoder) as encoder_class, \
                mock.patch.object(store.hashlib, "sha1", return_value=digest):
            revision = store.unit_rev({"id": "u001"}, content)

        content_encoder_call = mock.call(
            sort_keys=True, ensure_ascii=True, separators=(",", ":"))
        self.assertEqual(1, encoder_class.call_args_list.count(content_encoder_call))
        encoder.iterencode.assert_called_once_with(content)
        expected_updates = [mock.call(b"content=")] + [
            mock.call(chunk.encode("utf-8")) for chunk in chunks]
        self.assertEqual(expected_updates, digest.update.call_args_list[-len(expected_updates):])
        self.assertEqual("0123456789abcdef", revision)

    def test_save_content_and_library_snapshot_handle_lone_surrogates(self):
        series = store.create_series(self.cfg, "Surrogate")
        store.save_unit(self.cfg, series["id"], "u001", {
            "id": "u001", "index": 1, "title": "Lesson",
            "contentRef": "content/u001.json"})
        content = json.loads(r'{"text":"\ud800","nested":{"value":"\udfff"}}')

        saved = store.save_content(self.cfg, series["id"], "u001", content)
        first_unit = store.load_unit(self.cfg, series["id"], "u001")
        first_snapshot = store.library_snapshot(self.cfg, use_cache=False)
        store.save_content(self.cfg, series["id"], "u001", content)
        second_unit = store.load_unit(self.cfg, series["id"], "u001")
        second_snapshot = store.library_snapshot(self.cfg, use_cache=False)

        self.assertEqual("\ud800", saved["text"])
        self.assertEqual("\udfff", store.load_content(
            self.cfg, series["id"], second_unit)["nested"]["value"])
        self.assertEqual(first_unit["rev"], second_unit["rev"])
        self.assertEqual(first_snapshot["series"][0]["rev"],
                         second_snapshot["series"][0]["rev"])
        series_after = store.load_series(self.cfg, series["id"])
        self.assertEqual(second_unit["rev"], series_after["units"][0]["rev"])

    def test_save_content_updates_unit_and_series_revisions(self):
        series = store.create_series(self.cfg, "Content Rev")
        store.save_unit(self.cfg, series["id"], "u001", {
            "id": "u001", "index": 1, "title": "Lesson",
            "contentRef": "content/u001.json"})
        series = store.refresh_series(self.cfg, store.load_series(self.cfg, series["id"]))
        store.write_json(store.series_dir(self.cfg, series["id"]) / "series.json", series)
        before = {"words": [{"word": "alpha", "meanings": [{"meaning": "甲"}]}]}
        after = {"words": [{"word": "alpha", "meanings": [
            {"meaning": "甲", "definition_en": "first"}]}]}
        store.save_content(self.cfg, series["id"], "u001", before)
        unit_before = store.load_unit(self.cfg, series["id"], "u001")
        series_before = store.load_series(self.cfg, series["id"])
        revision_before = store.library_snapshot(self.cfg)["revision"]

        store.save_content(self.cfg, series["id"], "u001", after)
        unit_after = store.load_unit(self.cfg, series["id"], "u001")
        series_after = store.load_series(self.cfg, series["id"])

        self.assertNotEqual(unit_before["rev"], unit_after["rev"])
        self.assertNotEqual(series_before["units"][0]["rev"], series_after["units"][0]["rev"])
        self.assertEqual(unit_after["rev"], series_after["units"][0]["rev"])
        self.assertNotEqual(series_before["rev"], series_after["rev"])
        self.assertEqual(store.series_rev(series_after), series_after["rev"])
        self.assertNotEqual(revision_before, store.library_snapshot(self.cfg)["revision"])

    def test_save_content_reuses_content_and_updates_only_current_summary(self):
        sid = self._series_with_units(
            {"id": "u001", "index": 1, "title": "First"},
            {"id": "u002", "index": 2, "title": "Second"})
        store.save_content(self.cfg, sid, "u001", {"text": [{"text": "before"}]})
        store.save_content(self.cfg, sid, "u002", {"text": [{"text": "untouched"}]})
        series_before = store.load_series(self.cfg, sid)
        other_summary_before = next(
            unit for unit in series_before["units"] if unit["id"] == "u002")
        revision_before = store.manifest(self.cfg, sid)["rev"]
        content = {"text": [{"text": "after"}]}

        with mock.patch.object(store, "load_content", wraps=store.load_content) as load_content, \
                mock.patch.object(store, "refresh_series", wraps=store.refresh_series) as refresh_series:
            saved = store.save_content(self.cfg, sid, "u001", content)

        with self.subTest("content reads"):
            load_content.assert_not_called()
        with self.subTest("series refresh"):
            refresh_series.assert_not_called()
        self.assertEqual("u001", saved["unitId"])
        self.assertEqual("First", saved["title"])
        detail = store.load_unit(self.cfg, sid, "u001")
        series_after = store.load_series(self.cfg, sid)
        summary = next(unit for unit in series_after["units"] if unit["id"] == "u001")
        other_summary_after = next(
            unit for unit in series_after["units"] if unit["id"] == "u002")
        snapshot = next(item for item in store.library_snapshot(
            self.cfg, use_cache=False)["series"] if item["id"] == sid)
        self.assertEqual(saved, store.load_content(self.cfg, sid, detail))
        self.assertEqual(store.unit_rev(detail, saved), detail["rev"])
        self.assertEqual(detail["rev"], summary["rev"])
        self.assertEqual(other_summary_before, other_summary_after)
        self.assertEqual(store.series_rev(series_after), series_after["rev"])
        self.assertEqual(series_after["rev"], snapshot["rev"])
        self.assertEqual(series_after["rev"], store.manifest(self.cfg, sid)["rev"])
        self.assertNotEqual(revision_before, series_after["rev"])

    def test_save_unit_persists_series_revision(self):
        sid = self._series_with_units({
            "id": "u001", "index": 1, "title": "Before",
            "contentRef": "content/u001.json"})
        before = store.manifest(self.cfg, sid)["rev"]
        unit = store.load_unit(self.cfg, sid, "u001")
        unit["title"] = "After"

        summary = store.save_unit(self.cfg, sid, "u001", unit)

        self._assert_persisted_series_revision(
            sid, before, "2000-01-01T00:00:00")
        self.assertEqual(summary["rev"], store.load_unit(self.cfg, sid, "u001")["rev"])

    def test_save_content_persists_recomputed_series_media_kind(self):
        sid = self._series_with_units({
            "id": "u001", "index": 1, "title": "Lesson",
            "mediaKind": "audio", "contentRef": "content/u001.json"})
        revision_before = store.library_snapshot(self.cfg)["revision"]
        unit = store.load_unit(self.cfg, sid, "u001")
        unit["mediaKind"] = "video"
        store.save_unit(self.cfg, sid, "u001", unit)
        store.save_content(self.cfg, sid, "u001", {"text": [{"text": "hello"}]})

        series = store.load_series(self.cfg, sid)
        manifest = store.manifest(self.cfg, sid)
        snapshot = store.library_snapshot(self.cfg, use_cache=False)
        snapshot_series = next(item for item in snapshot["series"] if item["id"] == sid)

        with self.subTest("persisted media kind"):
            self.assertEqual("video", series["mediaKind"])
            self.assertEqual("video", series["units"][0]["mediaKind"])
        with self.subTest("revision chain"):
            self.assertEqual(store.series_rev(series), series["rev"])
            self.assertEqual(series["rev"], manifest["rev"])
            self.assertEqual(manifest["rev"], snapshot_series["rev"])
            self.assertNotEqual(revision_before, snapshot["revision"])

    def test_update_unit_persists_title_and_summary_revisions(self):
        for field, value in (("title", "Renamed"), ("summary", "Updated summary")):
            with self.subTest(field=field):
                sid = self._series_with_units({
                    "id": "u001", "index": 1, "title": "Lesson",
                    "summary": "Before", "contentRef": "content/u001.json"})
                unit_before = store.load_unit(self.cfg, sid, "u001")
                series_before = store.load_series(self.cfg, sid)
                manifest_before = store.manifest(self.cfg, sid)
                revision_before = store.library_snapshot(self.cfg)["revision"]

                updated = store.update_unit(self.cfg, sid, "u001", {field: value})

                unit = store.load_unit(self.cfg, sid, "u001")
                series = self._assert_persisted_series_revision(
                    sid, manifest_before["rev"], "2000-01-01T00:00:00")
                summary = series["units"][0]
                snapshot = store.library_snapshot(self.cfg, use_cache=False)
                snapshot_series = next(item for item in snapshot["series"] if item["id"] == sid)
                self.assertEqual(value, updated[field])
                self.assertEqual(value, unit[field])
                self.assertNotEqual(unit_before["rev"], unit["rev"])
                self.assertEqual(store.unit_rev(unit, store.load_content(
                    self.cfg, sid, unit)), unit["rev"])
                self.assertEqual(unit["rev"], summary["rev"])
                self.assertNotEqual(series_before["units"][0]["rev"], summary["rev"])
                self.assertEqual(series["rev"], snapshot_series["rev"])
                self.assertNotEqual(revision_before, snapshot["revision"])

    def test_save_subtitle_rows_persists_series_revision(self):
        series = store.create_series(self.cfg, "Subtitle Revision")
        audio, lrc = self._files()
        store.add_units_from_files(self.cfg, series["id"], [audio, lrc])
        sid = self._seed_series_revision(series["id"])
        before = store.manifest(self.cfg, sid)["rev"]
        rows = store.get_subtitle(self.cfg, sid, "u001")[3][:1]

        store.save_subtitle_rows(self.cfg, sid, "u001", rows)

        self._assert_persisted_series_revision(
            sid, before, "2000-01-01T00:00:00")

    def test_add_track_persists_series_revision(self):
        sid = self._series_with_units({
            "id": "u001", "index": 1, "title": "Track"})
        before = store.manifest(self.cfg, sid)["rev"]
        audio, _ = self._files()

        store.add_track(self.cfg, sid, "u001", audio, label="Extra")

        self._assert_persisted_series_revision(
            sid, before, "2000-01-01T00:00:00")

    def test_delete_track_persists_series_revision(self):
        sid = self._series_with_units({
            "id": "u001", "index": 1, "title": "Tracks",
            "audio": [
                {"id": "t-audio", "kind": "audio",
                 "url": "https://example.com/first.mp3"},
                {"id": "t-audio-2", "kind": "audio",
                 "url": "https://example.com/second.mp3"},
            ]})
        before = store.manifest(self.cfg, sid)["rev"]

        store.delete_track(self.cfg, sid, "u001", "t-audio-2")

        self._assert_persisted_series_revision(
            sid, before, "2000-01-01T00:00:00")

    def test_delete_unit_persists_series_revision(self):
        sid = self._series_with_units(
            {"id": "u001", "index": 1, "title": "First"},
            {"id": "u002", "index": 2, "title": "Second"})
        before = store.manifest(self.cfg, sid)["rev"]

        store.delete_unit(self.cfg, sid, "u001")

        self._assert_persisted_series_revision(
            sid, before, "2000-01-01T00:00:00")

    def test_add_units_from_files_persists_series_revision(self):
        series = store.create_series(self.cfg, "File Revision")
        sid = self._seed_series_revision(series["id"])
        before = store.manifest(self.cfg, sid)["rev"]
        audio, lrc = self._files()

        store.add_units_from_files(self.cfg, sid, [audio, lrc])

        self._assert_persisted_series_revision(
            sid, before, "2000-01-01T00:00:00")

    def _outside_reference(self, name, content, absolute):
        outside_dir = self.root / "outside"
        outside_dir.mkdir(exist_ok=True)
        outside = outside_dir / name
        outside.write_bytes(content)
        root = self.root / "package"
        root.mkdir(exist_ok=True)
        reference = str(outside) if absolute else "../outside/" + name
        return root, reference

    def _outside_symlink_reference(self, name, content):
        root = self.root / "symlink-package"
        root.mkdir(exist_ok=True)
        outside = self.root / "outside" / name
        outside.parent.mkdir(exist_ok=True)
        outside.write_bytes(content)
        link = root / name
        try:
            link.symlink_to(outside, target_is_directory=False)
        except OSError as exc:
            if isinstance(exc, PermissionError) or getattr(exc, "winerror", None) == 1314:
                self.skipTest(f"Symlink creation is not permitted: {exc}")
            raise
        self.assertTrue(link.is_symlink())
        self.assertTrue(link.is_file())
        self.assertTrue(link.samefile(outside))
        return root, link.name

    def _assert_secret_not_public(self, secret):
        for path in self.cfg.data.rglob("*"):
            if path.is_file():
                self.assertNotIn(secret, path.read_bytes(), str(path))

    def _series_with_subtitle_ref(self, ref):
        series = store.create_series(self.cfg, "Subtitle Boundary")
        sid = series["id"]
        store.save_unit(self.cfg, sid, "u001", {
            "id": "u001", "index": 1, "title": "Boundary",
            "audio": [{"id": "t-audio", "kind": "audio", "url": "",
                      "subtitles": [{"id": "main", "file": ref}]}],
        })
        return sid

    def _series_with_content_ref(self, ref, counts=None):
        series = store.create_series(self.cfg, "Content Boundary")
        sid = series["id"]
        store.save_unit(self.cfg, sid, "u001", {
            "id": "u001", "index": 1, "title": "Boundary",
            "contentRef": ref, "counts": counts or {"w": 3, "hasText": False},
        })
        return sid

    def _series_symlink(self, sid, name, target):
        link = store.series_dir(self.cfg, sid) / name
        try:
            link.symlink_to(target, target_is_directory=False)
        except OSError as exc:
            if isinstance(exc, PermissionError) or getattr(exc, "winerror", None) == 1314:
                self.skipTest(f"Symlink creation is not permitted: {exc}")
            raise
        self.assertTrue(link.is_symlink())
        self.assertTrue(link.samefile(target))
        return link.name

    def test_get_subtitle_rejects_absolute_and_traversal_outside_refs(self):
        secret = "OUTSIDE-SUBTITLE-BOUNDARY-SECRET"
        for kind in ("absolute", "traversal"):
            with self.subTest(kind=kind):
                outside = self.root / f"{kind}.lrc"
                outside.write_text(f"[00:00.00]{secret} | 你好\n", encoding="utf-8")
                ref = str(outside)
                if kind == "traversal":
                    ref = "../../../" + outside.name
                sid = self._series_with_subtitle_ref(ref)

                with mock.patch.object(store, "parse_any", wraps=store.parse_any) as parse:
                    _, _, _, rows, path = store.get_subtitle(self.cfg, sid, "u001")

                parse.assert_not_called()
                self.assertEqual([], rows)
                self.assertIsNone(path)

    def test_get_subtitle_rejects_symlink_outside_series_root(self):
        secret = "SYMLINK-SUBTITLE-BOUNDARY-SECRET"
        sid = self._series_with_subtitle_ref("linked.lrc")
        outside = self.root / "outside-subtitle.lrc"
        outside.write_text(f"[00:00.00]{secret} | 你好\n", encoding="utf-8")
        ref = self._series_symlink(sid, "linked.lrc", outside)
        unit = store.load_unit(self.cfg, sid, "u001")
        unit["audio"][0]["subtitles"][0]["file"] = ref
        store.write_json(store.episodes_dir(store.series_dir(self.cfg, sid)) / "u001.json", unit)

        with mock.patch.object(store, "parse_any", wraps=store.parse_any) as parse:
            _, _, _, rows, path = store.get_subtitle(self.cfg, sid, "u001")

        parse.assert_not_called()
        self.assertEqual([], rows)
        self.assertIsNone(path)

    def test_get_subtitle_rejects_handle_swapped_to_outside_file(self):
        sid = self._series_with_subtitle_ref("main.lrc")
        sd = store.series_dir(self.cfg, sid)
        (sd / "main.lrc").write_text("[00:00.00]inside | 包内\n", encoding="utf-8")
        outside = self.root / "outside-swapped.lrc"
        outside.write_text("[00:00.00]OUTSIDE-SWAPPED-SECRET | 包外\n", encoding="utf-8")
        real_open = store.os.open

        def swapped_open(path, *args, **kwargs):
            return real_open(outside, *args, **kwargs)

        with mock.patch.object(store.os, "open", side_effect=swapped_open), \
                mock.patch.object(store, "parse_any", wraps=store.parse_any) as parse:
            _, _, _, rows, path = store.get_subtitle(self.cfg, sid, "u001")

        parse.assert_not_called()
        self.assertEqual([], rows)
        self.assertIsNone(path)

    def test_get_subtitle_reads_relative_file_and_ignores_remote_ref(self):
        sid = self._series_with_subtitle_ref("subtitles/main.lrc")
        sd = store.series_dir(self.cfg, sid)
        (sd / "subtitles").mkdir(exist_ok=True)
        (sd / "subtitles/main.lrc").write_text(
            "[00:00.00]hello | 你好\n", encoding="utf-8")

        _, track, _, rows, path = store.get_subtitle(self.cfg, sid, "u001")

        self.assertEqual("t-audio", track["id"])
        self.assertEqual(["hello"], [row.en for row in rows])
        self.assertEqual(sd / "subtitles/main.lrc", path)
        remote_sid = self._series_with_subtitle_ref("https://example.com/remote.lrc")
        with mock.patch.object(store, "parse_any", wraps=store.parse_any) as parse:
            _, _, _, remote_rows, remote_path = store.get_subtitle(
                self.cfg, remote_sid, "u001")
        parse.assert_not_called()
        self.assertEqual([], remote_rows)
        self.assertIsNone(remote_path)

    def test_course_json_does_not_read_outside_content_ref(self):
        for kind in ("absolute", "traversal", "symlink"):
            with self.subTest(kind=kind):
                secret = f"OUTSIDE-COURSE-CONTENT-{kind}-SECRET"
                outside = self.root / f"{kind}.json"
                outside.write_text(json.dumps({
                    "text": [{"text": secret}],
                    "words": [{"word": f"secret-{i}"} for i in range(7)],
                }), encoding="utf-8")
                ref = str(outside)
                if kind == "traversal":
                    ref = "../../../" + outside.name
                sid = self._series_with_content_ref(ref)
                if kind == "symlink":
                    link = self._series_symlink(sid, "linked-content.json", outside)
                    unit = store.load_unit(self.cfg, sid, "u001")
                    unit["contentRef"] = link
                    store.write_json(
                        store.episodes_dir(store.series_dir(self.cfg, sid)) / "u001.json", unit)

                course = pack.course_json(self.cfg, sid)

                self.assertEqual({"w": 3, "hasText": False},
                                 course["units"][0]["counts"])
                self.assertNotIn(secret, json.dumps(course))

    def test_course_json_rejects_content_handle_swapped_to_outside_file(self):
        sid = self._series_with_content_ref("content/u001.json")
        sd = store.series_dir(self.cfg, sid)
        (sd / "content").mkdir(exist_ok=True)
        (sd / "content/u001.json").write_text(
            json.dumps({"words": [{"word": "inside"}]}), encoding="utf-8")
        outside = self.root / "outside-swapped-content.json"
        outside.write_text(json.dumps({
            "text": [{"text": "OUTSIDE-SWAPPED-CONTENT-SECRET"}],
            "words": [{"word": f"secret-{i}"} for i in range(7)],
        }), encoding="utf-8")
        real_open = store.os.open

        def swapped_open(path, *args, **kwargs):
            return real_open(outside, *args, **kwargs)

        with mock.patch.object(store.os, "open", side_effect=swapped_open):
            course = pack.course_json(self.cfg, sid)

        self.assertEqual({"w": 3, "hasText": False}, course["units"][0]["counts"])
        self.assertNotIn("OUTSIDE-SWAPPED-CONTENT-SECRET", json.dumps(course))

    def test_course_json_counts_relative_content_and_preserves_remote_ref(self):
        sid = self._series_with_content_ref("content/u001.json")
        sd = store.series_dir(self.cfg, sid)
        (sd / "content").mkdir(exist_ok=True)
        (sd / "content/u001.json").write_text(json.dumps({
            "text": [{"text": "inside"}],
            "words": [{"word": "alpha"}, {"word": "beta"}],
        }), encoding="utf-8")

        course = pack.course_json(self.cfg, sid, "https://example.com/library/")

        self.assertEqual(2, course["units"][0]["counts"]["w"])
        self.assertTrue(course["units"][0]["counts"]["hasText"])
        self.assertEqual("https://example.com/library/content/u001.json",
                         course["units"][0]["contentRef"])
        remote_sid = self._series_with_content_ref("https://example.com/content.json")
        with mock.patch.object(store, "_package_open", wraps=store._package_open) as package_open:
            remote = pack.course_json(self.cfg, remote_sid, "https://example.com/library/")
        package_open.assert_not_called()
        self.assertEqual({"w": 3, "hasText": False}, remote["units"][0]["counts"])
        self.assertEqual("https://example.com/content.json",
                         remote["units"][0]["contentRef"])

    def test_course_json_rewrites_unit_subtitles_without_audio(self):
        sid = self._series_with_units({
            "id": "u001", "index": 1, "title": "Subtitles only", "audio": [],
            "subtitles": [{"id": "shared", "file": "subtitles/shared.lrc"}],
        })

        published = pack.course_json(self.cfg, sid, "https://example.com/library/")
        relative = pack.course_json(self.cfg, sid, relative=True)

        self.assertEqual("https://example.com/library/subtitles/shared.lrc",
                         published["units"][0]["subtitles"][0]["file"])
        self.assertEqual("subtitles/shared.lrc",
                         relative["units"][0]["subtitles"][0]["file"])

    def test_course_json_preserves_mixed_case_https_refs(self):
        sid = self._series_with_units({
            "id": "u001", "index": 1, "title": "Remote publish",
            "contentRef": "hTtPs://example.com/content.json",
            "audio": [
                {"id": "remote", "kind": "audio", "url": "HTTPS://example.com/a.mp3",
                 "lrc": "hTtPs://example.com/a.lrc", "poster": "HTTPS://example.com/a.jpg",
                 "subtitles": [{"id": "main", "file": "HtTpS://example.com/a.lrc"}]},
                {"id": "idb", "kind": "audio", "url": "idb://lesson.mp3",
                 "lrc": "idb://lesson.lrc"},
                {"id": "windows", "kind": "audio", "url": r"C:\media\lesson.mp3",
                 "lrc": r"C:\media\lesson.lrc"},
            ],
            "subtitles": [{"id": "shared", "file": "HTTPS://example.com/shared.lrc"}],
        })

        published = pack.course_json(self.cfg, sid, "https://hub.example.com/library/")

        unit = published["units"][0]
        self.assertEqual("hTtPs://example.com/content.json", unit["contentRef"])
        self.assertEqual("HTTPS://example.com/a.mp3", unit["audio"][0]["url"])
        self.assertEqual("hTtPs://example.com/a.lrc", unit["audio"][0]["lrc"])
        self.assertEqual("HTTPS://example.com/a.jpg", unit["audio"][0]["poster"])
        self.assertEqual("HtTpS://example.com/a.lrc",
                         unit["audio"][0]["subtitles"][0]["file"])
        self.assertEqual("HTTPS://example.com/shared.lrc", unit["subtitles"][0]["file"])
        self.assertEqual("idb://lesson.mp3", unit["audio"][1]["url"])
        self.assertEqual("idb://lesson.lrc", unit["audio"][1]["lrc"])
        self.assertEqual("https://hub.example.com/library/C:\\media\\lesson.mp3",
                         unit["audio"][2]["url"])
        self.assertEqual("https://hub.example.com/library/C:\\media\\lesson.lrc",
                         unit["audio"][2]["lrc"])

    def test_package_file_rejects_symlink_to_outside_file(self):
        root, reference = self._outside_symlink_reference(
            "outside-link.json", b'{"text": "not package content"}')

        self.assertIsNone(store._package_file(root, reference))

    def test_package_open_rejects_file_swapped_after_path_validation(self):
        root = self.root / "swapped-package"
        root.mkdir()
        inside = root / "media.mp3"
        inside.write_bytes(b"PACKAGE-AUDIO")
        outside = self.root / "outside.mp3"
        outside.write_bytes(b"OUTSIDE-SECRET")
        real_open = store.os.open

        def swapped_open(path, *args, **kwargs):
            return real_open(outside, *args, **kwargs)

        with mock.patch.object(store.os, "open", side_effect=swapped_open):
            with self.assertRaises(ValueError):
                with store._package_open(root, inside.name) as source:
                    source.read()

    def test_package_open_fallback_validates_opened_file_identity(self):
        real_open = store.os.open
        for scenario in ("unsupported", "volume-guid", "swapped"):
            with self.subTest(scenario=scenario):
                root = self.root / f"fallback-{scenario}"
                root.mkdir()
                inside = root / "media.mp3"
                inside.write_bytes(b"PACKAGE-AUDIO")
                outside = self.root / f"outside-{scenario}.mp3"
                outside.write_bytes(b"OUTSIDE-SECRET")
                swapped = scenario == "swapped"

                def open_file(path, *args, **kwargs):
                    return real_open(outside if swapped else path, *args, **kwargs)

                if scenario == "volume-guid":
                    opened_path = mock.patch.object(
                        store, "_opened_path",
                        return_value=Path(r"\\?\Volume{12345678-1234-1234-1234-123456789abc}\media.mp3"))
                else:
                    opened_path = mock.patch.object(
                        store, "_opened_path", side_effect=OSError("unsupported handle path"))

                with mock.patch.object(store.os, "open", side_effect=open_file), opened_path:
                    if swapped:
                        with self.assertRaises(ValueError):
                            with store._package_open(root, inside.name) as (source, _):
                                source.read()
                    else:
                        with store._package_open(root, inside.name) as (source, _):
                            self.assertEqual(b"PACKAGE-AUDIO", source.read())

    def test_package_open_reads_package_relative_file(self):
        root = self.root / "open-package"
        root.mkdir()
        (root / "main.lrc").write_text("[00:00.00]hello | 你好\n", encoding="utf-8")

        with store._package_open(root, "main.lrc") as (source, _):
            self.assertEqual("[00:00.00]hello | 你好\n",
                             source.read().decode("utf-8-sig").replace("\r\n", "\n"))

    def test_import_package_preserves_mixed_case_https_refs(self):
        root = self.root / "remote-package"
        root.mkdir()
        audio_url = "HTTPS://cdn.example.com/audio.mp3"
        lrc_url = "hTtPs://cdn.example.com/audio.lrc"
        shared_url = "HtTpS://cdn.example.com/shared.lrc"
        video_url = "hTTps://cdn.example.com/video.mp4"

        with mock.patch.object(store, "_package_open", wraps=store._package_open) as package_open:
            imported = store.import_package(self.cfg, root, {
                "id": "remote-refs", "title": "Remote Refs", "schemaVersion": 2,
                "units": [{
                    "id": "u001", "title": "Remote",
                    "audio": [{"id": "t-audio", "url": audio_url, "lrc": lrc_url,
                               "subtitles": [{"id": "main", "file": lrc_url, "version": 2}]}],
                    "subtitles": [{"id": "shared", "file": shared_url, "version": 2}],
                    "video": {"url": video_url},
                    "contentRef": "HTTPS://cdn.example.com/content.json",
                }],
            })

        opened_refs = {call.args[1] for call in package_open.call_args_list}
        self.assertFalse(opened_refs & {audio_url, lrc_url, shared_url, video_url,
                                       "HTTPS://cdn.example.com/content.json"})
        unit = store.load_unit(self.cfg, imported["id"], "u001")
        self.assertEqual(audio_url, unit["audio"][0]["url"])
        self.assertEqual(lrc_url, unit["audio"][0]["lrc"])
        self.assertEqual(lrc_url, unit["audio"][0]["subtitles"][0]["file"])
        self.assertEqual(shared_url, unit["subtitles"][0]["file"])
        self.assertEqual(video_url, unit["video"]["url"])

    def test_ingest_package_media_hashes_the_bytes_it_stores(self):
        first = b"ORIGINAL-PACKAGE-AUDIO"
        changed = b"MUTATED-AFTER-FIRST-READ"

        class ChangingSource(io.BytesIO):
            def __init__(self):
                super().__init__(first)
                self.seek_calls = 0
                self.changed_pending = False

            def seek(self, *args):
                self.seek_calls += 1
                self.changed_pending = True
                return super().seek(*args)

            def read(self, size=-1):
                if self.changed_pending:
                    self.changed_pending = False
                    return changed
                return super().read(size)

        root = self.root / "mutable-package"
        root.mkdir()
        sd = store.series_dir(self.cfg, "mutable")
        store.ensure_layout(sd)
        source = ChangingSource()
        with mock.patch.object(store, "_package_open") as package_open:
            package_open.return_value.__enter__.return_value = (source, root / "lesson.mp3")
            dst, rel = store._ingest_package_media(sd, root, "lesson.mp3", "t-audio")

        stored = dst.read_bytes()
        self.assertEqual(first, stored)
        self.assertEqual(hashlib.sha256(stored).hexdigest()[:8], dst.name.split(".")[1])
        self.assertEqual(f"media/{dst.name}", rel)
        self.assertEqual(0, source.seek_calls)
        self.assertEqual([dst], list(store.media_dir(sd).iterdir()))

    def test_package_file_rejects_sibling_directory_with_same_prefix(self):
        root = self.root / "prefix-package"
        root.mkdir()
        sibling = self.root / "prefix-package-evil"
        sibling.mkdir()
        (sibling / "secret.mp3").write_bytes(b"OUTSIDE-SECRET")

        self.assertIsNone(store._package_file(root, "../prefix-package-evil/secret.mp3"))

    def test_import_package_does_not_ingest_local_refs_via_symlink_outside_root(self):
        audio_secret = b"SYMLINK-OUTSIDE-AUDIO-SECRET"
        content_secret = "SYMLINK-OUTSIDE-CONTENT-SECRET"
        subtitle_secret = "SYMLINK-OUTSIDE-SUBTITLE-SECRET"
        root, audio_ref = self._outside_symlink_reference("outside-link.mp3", audio_secret)
        _, content_ref = self._outside_symlink_reference(
            "outside-content.json", json.dumps({"text": [{"text": content_secret}]}).encode("utf-8"))
        _, subtitle_ref = self._outside_symlink_reference(
            "outside-subtitle.lrc", f"[00:00.00]{subtitle_secret} | 你好\n".encode("utf-8"))

        with mock.patch.object(store, "_ingest_package_media", wraps=store._ingest_package_media) as ingest, \
                mock.patch.object(store, "parse_any", wraps=store.parse_any) as parse, \
                mock.patch.object(store, "read_json", wraps=store.read_json) as read_json:
            imported = store.import_package(self.cfg, root, {
                "id": "unsafe-symlink", "title": "Unsafe Symlink",
                "units": [{"id": "u001", "audio": [{"url": audio_ref, "lrc": subtitle_ref}],
                           "contentRef": content_ref}]})

        ingest.assert_called_once()
        parse.assert_not_called()
        outside_content = root / content_ref
        self.assertFalse(any(call.args[0].samefile(outside_content)
                             for call in read_json.call_args_list))
        unit = store.load_unit(self.cfg, imported["id"], "u001")
        self.assertEqual("", unit["audio"][0]["url"])
        self.assertEqual([], unit["audio"][0].get("subtitles", []))
        self.assertEqual(0, unit["sentenceCount"])
        self.assertEqual([], store.load_content(self.cfg, imported["id"], unit)["text"])
        for secret in (audio_secret, content_secret.encode("utf-8"),
                       subtitle_secret.encode("utf-8")):
            self._assert_secret_not_public(secret)

    def test_import_package_does_not_ingest_audio_outside_package_root(self):
        secret = b"OUTSIDE-AUDIO-SECRET"
        for absolute in (False, True):
            with self.subTest(absolute=absolute):
                root, reference = self._outside_reference("outside.mp3", secret, absolute)
                with mock.patch.object(store, "_ingest_package_media", wraps=store._ingest_package_media) as ingest:
                    imported = store.import_package(self.cfg, root, {
                        "id": f"unsafe-audio-{absolute}", "title": "Unsafe Audio",
                        "units": [{"id": "u001", "audio": [{"url": reference}]}]})

                ingest.assert_called_once()
                self.assertEqual([], list((store.series_dir(self.cfg, imported["id"]) / "media").iterdir()))
                unit = store.load_unit(self.cfg, imported["id"], "u001")
                self.assertEqual("", unit["audio"][0]["url"])
                self._assert_secret_not_public(secret)

    def test_import_package_does_not_ingest_video_outside_package_root(self):
        secret = b"OUTSIDE-VIDEO-SECRET"
        for absolute in (False, True):
            with self.subTest(absolute=absolute):
                root, reference = self._outside_reference("outside.mp4", secret, absolute)
                with mock.patch.object(store, "_ingest_package_media", wraps=store._ingest_package_media) as ingest:
                    imported = store.import_package(self.cfg, root, {
                        "id": f"unsafe-video-{absolute}", "title": "Unsafe Video",
                        "units": [{"id": "u001", "video": {"url": reference}}]})

                ingest.assert_called_once()
                self.assertEqual([], list((store.series_dir(self.cfg, imported["id"]) / "media").iterdir()))
                unit = store.load_unit(self.cfg, imported["id"], "u001")
                self.assertFalse(any(t.get("kind") == "video" for t in unit["audio"]))
                self.assertNotIn("video", unit)
                self._assert_secret_not_public(secret)

    def test_import_package_does_not_load_content_ref_outside_package_root(self):
        secret = "OUTSIDE-CONTENT-SECRET"
        for absolute in (False, True):
            with self.subTest(absolute=absolute):
                content = json.dumps({"text": [{"text": secret}]}).encode("utf-8")
                root, reference = self._outside_reference("outside.json", content, absolute)
                imported = store.import_package(self.cfg, root, {
                    "id": f"unsafe-content-{absolute}", "title": "Unsafe Content",
                    "units": [{"id": "u001", "contentRef": reference}]})

                unit = store.load_unit(self.cfg, imported["id"], "u001")
                loaded = store.load_content(self.cfg, imported["id"], unit)
                self.assertEqual([], loaded["text"])
                self._assert_secret_not_public(secret.encode("utf-8"))

    def test_import_package_does_not_parse_subtitle_outside_package_root(self):
        secret = "OUTSIDE-SUBTITLE-SECRET"
        for absolute in (False, True):
            with self.subTest(absolute=absolute):
                root, reference = self._outside_reference(
                    "outside.lrc", f"[00:00.00]{secret} | 你好\n".encode("utf-8"), absolute)
                with mock.patch.object(store, "parse_any", wraps=store.parse_any) as parse:
                    imported = store.import_package(self.cfg, root, {
                        "id": f"unsafe-subtitle-{absolute}", "title": "Unsafe Subtitle",
                        "units": [{"id": "u001", "audio": [{"lrc": reference}]}]})

                parse.assert_not_called()
                unit = store.load_unit(self.cfg, imported["id"], "u001")
                self.assertEqual([], unit["audio"][0].get("subtitles", []))
                self.assertEqual(0, unit["sentenceCount"])
                self._assert_secret_not_public(secret.encode("utf-8"))

    def test_import_package_keeps_package_relative_media_content_and_subtitles(self):
        root = self.root / "relative-package"
        root.mkdir()
        (root / "a.mp3").write_bytes(b"ID3relative-audio")
        (root / "v.mp4").write_bytes(b"relative-video")
        (root / "a.lrc").write_text("[00:00.00]hello | 你好\n", encoding="utf-8")
        (root / "content.json").write_text(
            json.dumps({"text": [{"text": "relative content"}]}), encoding="utf-8")
        course = {
            "id": "relative-package", "title": "Relative Package",
            "units": [
                {"id": "u001", "audio": [{"url": "a.mp3", "lrc": "a.lrc"}],
                 "contentRef": "content.json"},
                {"id": "u002", "video": {"url": "v.mp4"}},
            ],
        }
        with mock.patch.object(store, "probe_duration", return_value=1.0), \
                mock.patch.object(store, "poster_of", return_value=False):
            imported = store.import_package(self.cfg, root, course)

        first = store.load_unit(self.cfg, imported["id"], "u001")
        second = store.load_unit(self.cfg, imported["id"], "u002")
        audio = first["audio"][0]
        self.assertTrue(audio["url"].startswith("media/"))
        self.assertEqual(b"ID3relative-audio",
                         (store.series_dir(self.cfg, imported["id"]) / audio["url"]).read_bytes())
        self.assertEqual(1, audio["subtitles"][0]["segments"])
        self.assertEqual("relative content", store.load_content(
            self.cfg, imported["id"], first)["text"][0]["text"])
        self.assertTrue(second["audio"][0]["url"].startswith("media/"))
        self.assertEqual("video", second["audio"][0]["kind"])

    def test_import_package_keeps_remote_media_subtitle_and_content_refs(self):
        course = {
            "id": "remote-package", "title": "Remote Package",
            "units": [{"id": "u001", "audio": [{
                "url": "https://example.com/a.mp3",
                "subtitles": [{"file": "https://example.com/a.lrc"}],
            }], "video": {"url": "https://example.com/v.mp4"},
            "contentRef": "https://example.com/content.json"}],
        }

        imported = store.import_package(self.cfg, self.root, course)

        unit = store.load_unit(self.cfg, imported["id"], "u001")
        self.assertEqual("https://example.com/a.mp3", unit["audio"][0]["url"])
        self.assertEqual("https://example.com/a.lrc", unit["audio"][0]["subtitles"][0]["file"])
        self.assertEqual("https://example.com/v.mp4", unit["video"]["url"])
        self.assertEqual([], store.load_content(self.cfg, imported["id"], unit)["text"])
        self.assertEqual("external", imported["delivery"])

    def test_delivery_of_units_classifies_media(self):
        self.assertEqual("none", store.delivery_of_units([]))
        self.assertEqual("local", store.delivery_of_units([
            {"audio": [{"url": "media/a.mp3"}]}]))
        self.assertEqual("external", store.delivery_of_units([
            {"audio": [{"url": "https://example.com/a.mp3"}]}]))
        self.assertEqual("mixed", store.delivery_of_units([
            {"audio": [{"url": "media/a.mp3"},
                       {"url": "https://example.com/b.mp3"}]}]))
        self.assertEqual("external", store.delivery_of_units([
            {"audio": [], "video": {"provider": "youtube"}}]))

    def test_import_package_rolls_back_when_course_has_no_units(self):
        root = self.root / "empty-pack"
        root.mkdir()
        with self.assertRaises(ValueError):
            store.import_package(self.cfg, root, {"title": "空课程包", "units": []})
        self.assertEqual([], store.list_series_dirs(self.cfg))

    def test_import_package_persists_series_revision(self):
        imported = store.import_package(self.cfg, self.root, {
            "id": "revision-pack", "title": "Revision Pack",
            "units": [{"id": "u001", "index": 1, "title": "Lesson",
                       "content": {"text": [{"text": "hello"}]}}]})

        series = self._assert_persisted_series_revision(imported["id"])
        self.assertTrue(series["updatedAt"])

    def test_subtitle_version_increments(self):
        s = store.create_series(self.cfg, "Sub")
        audio, lrc = self._files()
        store.add_units_from_files(self.cfg, s["id"], [audio, lrc])
        rows = store.get_subtitle(self.cfg, s["id"], "u001")[3]
        p2 = store.save_subtitle_rows(self.cfg, s["id"], "u001", rows, pid="main")
        self.assertEqual(p2["version"], 2)
        p3 = store.save_subtitle_rows(self.cfg, s["id"], "u001", rows, pid="main")
        self.assertEqual(p3["version"], 3)

    def test_subtitle_rows_can_record_origin_and_reset_segmentation(self):
        s = store.create_series(self.cfg, "Origin")
        audio, lrc = self._files()
        store.add_units_from_files(self.cfg, s["id"], [audio, lrc])
        before = store.load_unit(self.cfg, s["id"], "u001")["audio"][0]["subtitles"][0]
        rows = store.get_subtitle(self.cfg, s["id"], "u001")[3][:1]
        saved = store.save_subtitle_rows(
            self.cfg, s["id"], "u001", rows, pid="main", source="ai-merge",
            metadata={"asrOriginal": {"file": before["file"], "version": before["version"]},
                      "merge": {"groups": [[0, 1]]}},
            preserve_segmentation=False)

        self.assertEqual(2, saved["version"])
        self.assertEqual(before["file"], saved["asrOriginal"]["file"])
        self.assertEqual([[0, 1]], saved["merge"]["groups"])
        self.assertNotIn("segmentation", saved)
        self.assertTrue((store.series_dir(self.cfg, s["id"]) / before["file"]).is_file())

    def test_segmentation_update_keeps_lrc_file_and_sentences(self):
        s = store.create_series(self.cfg, "Paragraphs")
        audio, lrc = self._files()
        store.add_units_from_files(self.cfg, s["id"], [audio, lrc])
        sid = self._seed_series_revision(s["id"])
        before = store.load_unit(self.cfg, sid, "u001")["audio"][0]["subtitles"][0]
        revision_before = store.manifest(self.cfg, sid)["rev"]
        library_revision_before = store.library_snapshot(self.cfg)["revision"]
        rows_before = [row.to_dict() for row in store.get_subtitle(self.cfg, sid, "u001")[3]]
        segmentation = {"mode": "explicit", "paragraphs": [{"start": 0, "end": 2}]}

        saved = store.save_subtitle_segmentation(
            self.cfg, sid, "u001", "main", segmentation, note="AI 语义分段")
        rows_after = [row.to_dict() for row in store.get_subtitle(self.cfg, sid, "u001")[3]]

        self.assertEqual(before["file"], saved["file"])
        self.assertEqual(before["sha256"], saved["sha256"])
        self.assertEqual(before["version"] + 1, saved["version"])
        self.assertEqual(segmentation, saved["segmentation"])
        self.assertEqual(rows_before, rows_after)
        series = self._assert_persisted_series_revision(
            sid, revision_before, "2000-01-01T00:00:00")
        snapshot = store.library_snapshot(self.cfg, use_cache=False)
        self.assertEqual(series["rev"], snapshot["series"][0]["rev"])
        self.assertNotEqual(library_revision_before, snapshot["revision"])

    def test_subtitle_edit_targets_the_selected_track(self):
        root = self.root / "multi-track"
        root.mkdir()
        for name in ("first", "second"):
            (root / f"{name}.mp3").write_bytes(b"ID3fake")
            (root / f"{name}.lrc").write_text(
                f"[00:00.00]{name} | 中文\n", encoding="utf-8")
        course = {
            "id": "multi-track", "title": "Multi Track", "kind": "single",
            "units": [{"id": "u001", "index": 1, "title": "Lesson 1",
                       "audio": [
                           {"id": "t-first", "variant": "main", "url": "first.mp3",
                            "lrc": "first.lrc", "subtitles": [{
                                "id": "main", "file": "first.lrc", "version": 2,
                                "segmentation": {"mode": "explicit",
                                                 "paragraphs": [{"start": 0, "end": 1}]}}]},
                           {"id": "t-second", "variant": "explained", "url": "second.mp3",
                            "lrc": "second.lrc", "subtitles": [{
                                "id": "main", "file": "second.lrc", "version": 5,
                                "segmentation": {"mode": "auto",
                                                 "maxSentences": 2}}]},
                       ]}]
        }
        imported = store.import_package(self.cfg, root, course)
        before = store.load_unit(self.cfg, imported["id"], "u001")
        edited = store.save_subtitle_rows(
            self.cfg, imported["id"], "u001",
            store.get_subtitle(self.cfg, imported["id"], "u001",
                               track_id="t-second")[3],
            pid="main", track_id="t-second")
        after = store.load_unit(self.cfg, imported["id"], "u001")
        first, second = after["audio"]

        self.assertEqual(before["audio"][0], first)
        self.assertEqual(6, edited["version"])
        self.assertEqual(6, second["subtitles"][0]["version"])
        self.assertEqual({"mode": "auto", "maxSentences": 2},
                         second["subtitles"][0]["segmentation"])
        self.assertEqual(second["subtitles"][0]["file"], second["lrc"])
        self.assertNotEqual(first["lrc"], second["lrc"])

    def test_course_and_index_are_langstu_shaped(self):
        s = store.create_series(self.cfg, "Course")
        audio, lrc = self._files()
        store.add_units_from_files(self.cfg, s["id"], [audio, lrc])
        course = pack.course_json(self.cfg, s["id"], "http://h/library/x/")
        self.assertEqual(course["kind"], "single")
        self.assertEqual(course["schemaVersion"], 2)
        self.assertTrue(course["units"][0]["contentRef"].startswith("http://h/library/x/"))
        self.assertTrue(course["units"][0]["audio"][0]["url"].startswith("http://h/library/x/"))
        rel = pack.course_json(self.cfg, s["id"], relative=True)
        self.assertTrue(rel["units"][0]["audio"][0]["url"].startswith("media/"))
        # 绝对 URL 改写后仍要按原始相对地址判断交付形态，否则本地课会被标成外链
        self.assertEqual("local", course["delivery"])
        self.assertEqual("local", rel["delivery"])
        idx = pack.index_json(self.cfg)
        self.assertEqual(idx["courses"][0]["kind"], "json")
        self.assertEqual(idx["courses"][0]["units"], 1)
        self.assertEqual("local", idx["courses"][0]["delivery"])

    def test_zip_roundtrip(self):
        s = store.create_series(self.cfg, "Zip")
        audio, lrc = self._files()
        store.add_units_from_files(self.cfg, s["id"], [audio, lrc])
        z = pack.export_zip(self.cfg, s["id"])
        self.assertTrue(z.is_file())

        cfg2 = Config(data=self.root / "dst", legacy_roots=[])
        import zipfile
        with tempfile.TemporaryDirectory() as td:
            with zipfile.ZipFile(z) as zf:
                zf.extractall(td)
            from lrcstudio.engine.pack import verify_pack
            report = verify_pack(Path(td))
            self.assertTrue(report["ok"], report["errors"])
            course = store.read_json(Path(td) / "course.json")
            imported = store.import_package(cfg2, Path(td), course)
            self.assertEqual(imported["title"], "Zip")
            unit = store.load_unit(cfg2, imported["id"], "u001")
            self.assertEqual(unit["mediaKind"], "audio")
            self.assertEqual(unit["sentenceCount"], 2)
            self.assertTrue((store.series_dir(cfg2, imported["id"]) /
                             unit["audio"][0]["url"]).is_file())

    def test_zip_uses_exact_audio_and_drops_shadowed_mp3(self):
        s = store.create_series(self.cfg, "Exact")
        audio, lrc = self._files()
        store.add_units_from_files(self.cfg, s["id"], [audio, lrc])
        sd = store.series_dir(self.cfg, s["id"])
        unit = store.load_unit(self.cfg, s["id"], "u001")
        mp3 = sd / unit["audio"][0]["url"]
        exact = mp3.with_name(mp3.stem + ".exact.m4a")
        exact.write_bytes(b"\0" * 8192)

        course = pack.course_json(self.cfg, s["id"], relative=True)
        track = course["units"][0]["audio"][0]
        self.assertTrue(track["url"].endswith(".exact.m4a"))
        self.assertEqual(track["mime"], "audio/mp4")

        z = pack.export_zip(self.cfg, s["id"])
        import zipfile
        with zipfile.ZipFile(z) as zf:
            names = zf.namelist()
        self.assertTrue(any(n.endswith(".exact.m4a") for n in names))
        self.assertFalse(any(n.endswith(".mp3") for n in names), names)

    def test_import_normalizes_first_subtitle_pack_to_main(self):
        root = self.root / "pack"
        root.mkdir()
        (root / "a.mp3").write_bytes(b"ID3fake")
        (root / "a.lrc").write_text("[00:00.00]hello | 你好\n", encoding="utf-8")
        course = {
            "id": "legacy-pack", "title": "Legacy", "kind": "single",
            "units": [{"id": "u001", "index": 1, "title": "Lesson 1",
                       "audio": [{"variant": "main", "url": "a.mp3", "lrc": "a.lrc",
                                  "subtitles": [{"id": "p1", "label": "双语", "file": "a.lrc"}]}]}]
        }
        imported = store.import_package(self.cfg, root, course)
        unit = store.load_unit(self.cfg, imported["id"], "u001")
        self.assertEqual(unit["audio"][0]["subtitles"][0]["id"], "main")
        self.assertEqual(unit["sentenceCount"], 1)

    def test_v2_import_preserves_subtitle_identity_metadata_and_track_ownership(self):
        root = self.root / "v2-packs"
        root.mkdir()
        for name in ("first", "second"):
            (root / f"{name}.mp3").write_bytes(b"ID3fake")
            (root / f"{name}.lrc").write_text(
                f"[00:00.00]{name} | 中文\n", encoding="utf-8")
        segmentation = {"mode": "explicit", "paragraphs": [{"start": 0, "end": 1}]}
        course = {
            "schemaVersion": 2, "id": "v2-packs", "title": "V2", "kind": "single",
            "units": [{"id": "u001", "index": 1, "title": "Lesson 1", "audio": [
                {"id": "t-first", "variant": "main", "url": "first.mp3",
                 "lrc": "first.lrc", "subtitles": [
                     {"id": "p1", "label": "双语", "file": "first.lrc", "version": 3,
                      "sha256": "source-sha", "segmentation": segmentation},
                     {"id": "remote", "label": "远程", "version": 5,
                      "sha256": "remote-sha", "segmentation": segmentation,
                      "file": "https://example.com/remote.lrc"},
                 ]},
                {"id": "t-second", "variant": "explained", "url": "second.mp3",
                 "lrc": "second.lrc", "subtitles": [
                     {"id": "p1", "label": "讲解", "lrc": "second.lrc", "version": 7,
                      "sha256": "second-sha", "segmentation": segmentation},
                 ]},
            ]}],
        }
        imported = store.import_package(self.cfg, root, course)
        unit = store.load_unit(self.cfg, imported["id"], "u001")
        first, second = unit["audio"]

        self.assertEqual(["p1", "remote"], [p["id"] for p in first["subtitles"]])
        self.assertEqual(["p1"], [p["id"] for p in second["subtitles"]])
        local, remote = first["subtitles"]
        self.assertEqual(3, local["version"])
        self.assertEqual("source-sha", local["sha256"])
        self.assertEqual(segmentation, local["segmentation"])
        self.assertEqual(local["file"], first["lrc"])
        self.assertTrue((store.series_dir(self.cfg, imported["id"]) / local["file"]).is_file())
        self.assertEqual("https://example.com/remote.lrc", remote["file"])
        self.assertEqual(5, remote["version"])
        self.assertEqual("remote-sha", remote["sha256"])
        self.assertEqual(segmentation, remote["segmentation"])
        self.assertEqual(7, second["subtitles"][0]["version"])
        self.assertEqual("second-sha", second["subtitles"][0]["sha256"])
        self.assertEqual(second["subtitles"][0]["file"], second["lrc"])

    def test_langstu_import_does_not_replace_v2_pack_with_lrc_fallback(self):
        from backend.hub import langstu

        root = self.root / "langstu-v2"
        root.mkdir()
        (root / "a.mp3").write_bytes(b"ID3fake")
        (root / "a.lrc").write_text("[00:00.00]hello | 你好\n", encoding="utf-8")
        segmentation = {"mode": "explicit", "paragraphs": [{"start": 0, "end": 1}]}
        course = {
            "schemaVersion": 2, "id": "langstu-v2", "title": "Langstu V2",
            "kind": "single", "units": [{
                "id": "u001", "index": 1, "title": "Lesson 1",
                "audio": [{"id": "t-audio", "url": "a.mp3", "lrc": "a.lrc",
                           "subtitles": [{"id": "main", "file": "a.lrc", "version": 3,
                                          "sha256": "source-sha",
                                          "segmentation": segmentation}]}],
            }],
        }
        (root / "course.json").write_text(json.dumps(course), encoding="utf-8")
        result = langstu.import_source(self.cfg, root / "course.json")
        self.assertEqual([], result["errors"])
        imported = result["imported"][0]
        unit = store.load_unit(self.cfg, imported["id"], "u001")
        packs = unit["audio"][0]["subtitles"]
        self.assertEqual(1, len(packs))
        self.assertEqual(3, packs[0]["version"])
        self.assertEqual("source-sha", packs[0]["sha256"])
        self.assertEqual(segmentation, packs[0]["segmentation"])

    def test_v2_import_preserves_unit_subtitle_ownership(self):
        root = self.root / "unit-packs"
        root.mkdir()
        for name in ("first", "second", "shared"):
            (root / f"{name}.mp3").write_bytes(b"ID3fake")
            (root / f"{name}.lrc").write_text(
                f"[00:00.00]{name} | 中文\n", encoding="utf-8")
        segmentation = {"mode": "auto", "maxSentences": 2}
        course = {
            "schemaVersion": 2, "id": "unit-packs", "title": "Unit", "kind": "single",
            "units": [{"id": "u001", "index": 1, "title": "Lesson 1",
                       "audio": [
                           {"id": "t-first", "url": "first.mp3"},
                           {"id": "t-second", "url": "second.mp3"},
                       ],
                       "subtitles": [
                           {"id": "shared", "file": "shared.lrc", "version": 2,
                            "sha256": "shared-sha", "segmentation": segmentation},
                           {"id": "owned", "lrc": "second.lrc", "version": 4,
                            "sha256": "owned-sha", "segmentation": segmentation,
                            "audioIndex": 1},
                       ]}],
        }
        imported = store.import_package(self.cfg, root, course)
        unit = store.load_unit(self.cfg, imported["id"], "u001")

        self.assertEqual(["shared"], [p["id"] for p in unit["subtitles"]])
        shared = unit["subtitles"][0]
        self.assertEqual(2, shared["version"])
        self.assertEqual("shared-sha", shared["sha256"])
        self.assertEqual(segmentation, shared["segmentation"])
        self.assertTrue((store.series_dir(self.cfg, imported["id"]) / shared["file"]).is_file())
        changed = json.loads(json.dumps(unit))
        changed["subtitles"][0]["segmentation"]["maxSentences"] = 1
        self.assertNotEqual(store.unit_rev(unit), store.unit_rev(changed))
        self.assertFalse(unit["audio"][0].get("subtitles"))
        self.assertEqual(["owned"], [p["id"] for p in unit["audio"][1]["subtitles"]])
        self.assertEqual(4, unit["audio"][1]["subtitles"][0]["version"])
        self.assertEqual("owned-sha", unit["audio"][1]["subtitles"][0]["sha256"])
        self.assertEqual(2, unit["sentenceCount"])
        published = pack.course_json(self.cfg, imported["id"], "http://hub/library/demo/")
        self.assertEqual(2, published["schemaVersion"])
        self.assertEqual("http://hub/library/demo/" + shared["file"],
                         published["units"][0]["subtitles"][0]["file"])
        self.assertEqual(segmentation, published["units"][0]["subtitles"][0]["segmentation"])
        unit["audio"][1].pop("subtitles")
        store.write_json(store.episodes_dir(store.series_dir(self.cfg, imported["id"])) / "u001.json", unit)
        self.assertEqual(2, pack.course_json(self.cfg, imported["id"])["schemaVersion"])

    def test_v2_segmentation_survives_import_publish_and_zip_roundtrip(self):
        import copy
        import zipfile

        root = self.root / "segmented"
        root.mkdir()
        (root / "a.mp3").write_bytes(b"ID3fake")
        (root / "a.lrc").write_text(
            "[00:00.00]hello | 你好\n[00:01.00]bye | 再见\n", encoding="utf-8")
        segmentation = {"mode": "explicit", "paragraphs": [{"start": 0, "end": 2}]}
        course = {
            "schemaVersion": 2, "id": "segmented", "title": "Segmented", "kind": "single",
            "units": [{"id": "u001", "index": 1, "title": "Lesson 1",
                       "audio": [{"variant": "main", "url": "a.mp3", "lrc": "a.lrc",
                                  "subtitles": [{"id": "main", "label": "英中", "file": "a.lrc",
                                                 "version": 3, "sha256": "source-sha",
                                                 "segmentation": segmentation}]}]}]
        }
        imported = store.import_package(self.cfg, root, course)
        unit = store.load_unit(self.cfg, imported["id"], "u001")
        track = unit["audio"][0]
        self.assertTrue(track["lrc"])
        self.assertEqual(segmentation, track["subtitles"][0]["segmentation"])
        self.assertEqual(3, track["subtitles"][0]["version"])
        self.assertEqual("source-sha", track["subtitles"][0]["sha256"])

        published = pack.course_json(self.cfg, imported["id"], relative=True)
        self.assertEqual(2, published["schemaVersion"])
        published_track = published["units"][0]["audio"][0]
        self.assertEqual(segmentation, published_track["subtitles"][0]["segmentation"])
        self.assertTrue(published_track["lrc"])

        changed = copy.deepcopy(unit)
        changed["audio"][0]["subtitles"][0]["segmentation"]["paragraphs"] = [
            {"start": 0, "end": 1}, {"start": 1, "end": 2}]
        self.assertNotEqual(store.unit_rev(unit), store.unit_rev(changed))

        rows = store.get_subtitle(self.cfg, imported["id"], "u001")[3]
        edited = store.save_subtitle_rows(self.cfg, imported["id"], "u001", rows, pid="main")
        self.assertEqual(4, edited["version"])
        self.assertEqual(segmentation, edited["segmentation"])

        archive = pack.export_zip(self.cfg, imported["id"])
        cfg2 = Config(data=self.root / "segmented-dst", legacy_roots=[])
        with tempfile.TemporaryDirectory() as td, zipfile.ZipFile(archive) as zf:
            zf.extractall(td)
            roundtrip_course = store.read_json(Path(td) / "course.json")
            roundtrip = store.import_package(cfg2, Path(td), roundtrip_course)
        roundtrip_track = store.load_unit(cfg2, roundtrip["id"], "u001")["audio"][0]
        self.assertEqual(segmentation, roundtrip_track["subtitles"][0]["segmentation"])

    def test_delete_moves_to_trash(self):
        s = store.create_series(self.cfg, "Trash")
        store.delete_series(self.cfg, s["id"])
        self.assertFalse(store.series_dir(self.cfg, s["id"]).exists())
        self.assertTrue(any(self.cfg.trash.iterdir()))
        self.assertIn(s["id"], store.library_snapshot(self.cfg)["deleted"])


if __name__ == "__main__":
    unittest.main()
