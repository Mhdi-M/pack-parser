"""Batch event extraction helpers: file scan, pairing, frame choice, page."""

from __future__ import annotations

import os
import tempfile
import time
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from packparser import event_extract as ex


class FakePack:
    def __init__(self, times):
        self.times = times

    def frame_times(self):
        return self.times


class ExtractTests(unittest.TestCase):
    def test_scan_and_pair_ticked_files(self):
        with tempfile.TemporaryDirectory() as root:
            for folder, files in (("run1", ["a.pack", "r1.MF4"]), ("run2", ["b.pack"]),
                                  ("run3", ["c.pack", "x.mf4", "y.mf4"])):
                path = Path(root) / folder
                path.mkdir()
                for name in files:
                    (path / name).write_bytes(b"0")
                    time.sleep(0.01)
            files = ex.scan_folder(root)
            self.assertEqual(6, len(files))
            self.assertEqual({"pack", "mf4"}, {f["kind"] for f in files})
            ticked = [f["path"] for f in files if not f["name"].startswith("r1")]
            pairs = {Path(p).name: (Path(m).name if m else None) for p, m in ex.pair_selection(ticked)}
            self.assertIsNone(pairs["a.pack"])        # its MF4 was not ticked
            self.assertIsNone(pairs["b.pack"])
            self.assertIn(pairs["c.pack"], ("x.mf4", "y.mf4"))  # nearest in time

    def test_first_frame_at_or_after_the_event(self):
        times = [i * 0.04 for i in range(100)]
        pack = FakePack(times)
        # nearest frame to 1.01 s is frame 25 (1.00 s), which is before the start
        self.assertEqual(26, ex._first_frame_from(pack, times, 1.01))
        self.assertEqual(25, ex._first_frame_from(pack, times, 1.00))
        self.assertIsNone(ex._first_frame_from(pack, times, 50.0))

    def test_results_page_lists_every_row_and_column(self):
        rows = [{"event_id": 1, "run": "r", "kind": "AEB", "frame": 5, "image": "images/a.png",
                 "aeb_active": 1}, {"event_id": 2, "run": "r", "kind": "LDW", "frame": "",
                                    "image": "", "note": "outside the pack recording"}]
        page = ex.results_html(rows, {"runs": [{"run": "r", "events": 2}], "kinds": ["AEB", "LDW"]})
        self.assertIn("images/a.png", page)
        self.assertIn("outside the pack recording", page)
        for name, _ in ex.COLUMNS:
            if name != "image":
                self.assertIn(f">{name}<", page)

    def test_columns_cover_the_requested_fields(self):
        for name in ("event_id", "frame", "run", "aeb_active", "fcw_active", "ldw_active",
                     "image", "speed_kph", "ttc_s", "sync_quality"):
            self.assertIn(name, ex.FIELDS)


if __name__ == "__main__":
    unittest.main()
