import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from lrcstudio.engine.align import align_subtitle
from lrcstudio.engine.lrc import check_timeline


class AlignSubtitleTest(unittest.TestCase):
    def test_lrc_rows_get_end_times(self):
        text = (
            "[00:00.35]Hello and welcome to Lingua.\n"
            "[00:03.30]Today we practice listening.\n"
            "[00:08.14]Listen first, then repeat."
        )
        rows = align_subtitle(text, "demo.lrc")
        self.assertEqual([r.start for r in rows], [0.35, 3.30, 8.14])
        for row in rows:
            self.assertGreater(row.end, row.start)
        issues = [x for x in check_timeline(rows) if x["level"] == "error"]
        self.assertEqual(issues, [])


if __name__ == "__main__":
    unittest.main()
