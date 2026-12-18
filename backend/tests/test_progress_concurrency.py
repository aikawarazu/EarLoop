"""进度合并并发回归：40 个并发上报必须全部落盘、文件保持完整。

修复前 merge_save 既没有锁、临时文件名又是固定的 ``progress.json.tmp``：
并发时请求互相覆盖旧快照，还会因为 os.replace 找不到临时文件而 500。
"""
from __future__ import annotations

import json
import shutil
import tempfile
import threading
import unittest
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from backend.hub import progress
from backend.hub.config import Config
from backend.hub.http import Handler, HubServer


class ProgressConcurrencyTest(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.mkdtemp()
        self.cfg = Config(data=Path(self.td) / "data", legacy_roots=[],
                          host="127.0.0.1", port=0)
        self.srv = HubServer(("127.0.0.1", 0), Handler, self.cfg)
        self.base = f"http://127.0.0.1:{self.srv.server_address[1]}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        shutil.rmtree(self.td, ignore_errors=True)

    def _post(self, index: int) -> tuple[int, dict]:
        body = {
            "device": {"id": f"dev-{index:02d}", "name": f"设备 {index:02d}"},
            "doc": {
                "units": {
                    f"course|unit-{index:02d}": {
                        "seg": index,
                        "posMs": index * 100,
                        "posAt": 1_000 + index,
                    }
                }
            },
        }
        req = urllib.request.Request(
            self.base + "/api/v1/progress",
            data=json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.status, json.loads(resp.read())

    def test_40_concurrent_reports_all_persist(self):
        with ThreadPoolExecutor(max_workers=20) as pool:
            results = list(pool.map(self._post, range(40)))

        self.assertEqual([status for status, _ in results], [200] * 40)

        doc = progress.load(self.cfg)
        for index in range(40):
            key = f"course|unit-{index:02d}"
            self.assertIn(key, doc["units"])
            self.assertEqual(doc["units"][key]["seg"], index)
        self.assertEqual(len(doc["units"]), 40)
        self.assertEqual(len(doc["devices"]), 40)

        path = progress.path_of(self.cfg)
        on_disk = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(len(on_disk["units"]), 40)
        leftovers = [p.name for p in path.parent.iterdir()
                     if p.name.startswith(f".{path.name}.") or p.name == path.name + ".tmp"]
        self.assertEqual(leftovers, [])


if __name__ == "__main__":
    unittest.main()
