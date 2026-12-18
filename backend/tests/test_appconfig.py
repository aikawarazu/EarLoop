import json
import tempfile
import unittest
from pathlib import Path

from backend.hub import appconfig


class TestAppConfig(unittest.TestCase):
    def test_defaults_without_file(self):
        with tempfile.TemporaryDirectory() as td:
            conf = appconfig.load(Path(td) / "missing.json")
            self.assertEqual(conf["profile"], "dev")
            self.assertTrue(conf["features"]["admin"])
            self.assertEqual(appconfig.validate(conf), [])

    def test_profile_override(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "c.json"
            path.write_text(json.dumps({
                "profile": "public",
                "site": {"name": "X"},
                "profiles": {"public": {"site": {"resourceBase": "https://cdn.example"},
                                        "features": {"admin": False}}}
            }), encoding="utf-8")
            conf = appconfig.load(path)
            self.assertEqual(conf["profile"], "public")
            self.assertEqual(conf["site"]["name"], "X")
            self.assertEqual(conf["site"]["resourceBase"], "https://cdn.example")
            self.assertEqual(conf["site"]["personalBase"], "http://langsync.local:31366")
            self.assertFalse(conf["features"]["admin"])
            dev = appconfig.load(path, "dev")
            self.assertEqual(dev["site"]["resourceBase"], "http://langsync.local:31366")
            self.assertTrue(dev["features"]["admin"])

    def test_validate_rejects_bad_base(self):
        with tempfile.TemporaryDirectory() as td:
            conf = appconfig.load(Path(td) / "none")
            conf["site"]["resourceBase"] = "http://x:8080/"
            errors = appconfig.validate(conf)
            self.assertTrue(any("8080" in e for e in errors))
            conf["site"]["resourceBase"] = ""
            self.assertTrue(any("resourceBase" in e for e in errors))
            conf["profile"] = "unknown"
            self.assertTrue(any("profile" in e for e in appconfig.validate(conf)))

    def test_write_default_does_not_overwrite(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "c.json"
            self.assertEqual(appconfig.write_default(path), path)
            with self.assertRaises(FileExistsError):
                appconfig.write_default(path)
            self.assertTrue(appconfig.write_default(path, force=True).is_file())


if __name__ == "__main__":
    unittest.main()
