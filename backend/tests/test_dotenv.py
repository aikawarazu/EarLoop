""".env 加载器单测：解析语法、不覆盖已有环境变量、缺失文件安全。"""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backend.hub import dotenv


class DotenvTest(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.path = Path(self.td.name) / ".env"

    def tearDown(self):
        self.td.cleanup()

    def test_parse_quotes_export_comments(self):
        self.path.write_text(
            "# comment\n"
            "A=1\n"
            'B="two words"\n'
            "export C=three\n"
            "D='quoted'\n"
            "empty=\n"
            "bad line without equals\n",
            encoding="utf-8",
        )
        parsed = dotenv.parse_env_file(self.path)
        self.assertEqual(parsed, {"A": "1", "B": "two words", "C": "three",
                                  "D": "quoted", "empty": ""})

    def test_load_does_not_override_existing(self):
        self.path.write_text("OSS_ACCESS_KEY_ID=fromfile\nOSS_BUCKET=b1\n", encoding="utf-8")
        with patch.dict(os.environ, {"OSS_ACCESS_KEY_ID": "fromenv"}, clear=True):
            applied = dotenv.load_env(self.path)
            self.assertEqual(os.environ["OSS_ACCESS_KEY_ID"], "fromenv")
            self.assertEqual(os.environ["OSS_BUCKET"], "b1")
            self.assertEqual(applied, {"OSS_BUCKET": "b1"})

    def test_override_flag(self):
        self.path.write_text("K=v2\n", encoding="utf-8")
        with patch.dict(os.environ, {"K": "v1"}, clear=True):
            dotenv.load_env(self.path, override=True)
            self.assertEqual(os.environ["K"], "v2")

    def test_missing_file_is_noop(self):
        with patch.dict(os.environ, {}, clear=True):
            applied = dotenv.load_env(self.path)
            self.assertEqual(applied, {})


if __name__ == "__main__":
    unittest.main()
