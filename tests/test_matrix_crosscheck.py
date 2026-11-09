"""Tests for the Matrix Client cross-check harness."""

from __future__ import annotations

import unittest

from packparser.matrix_crosscheck import (
    compare_snapshots,
    normalise_frames,
    probe_matrix_client,
)


class MatrixCrosscheckTests(unittest.TestCase):
    def test_normalises_common_matrix_field_names(self):
        frames = normalise_frames({
            "frames": [{
                "index": 4,
                "objects": [{"id": 7, "x_m": 12.0, "y_m": -1.5,
                             "type": 1, "distance_m": 12.1}],
                "lanes": [{"track_id": 3, "side": "left",
                           "points": [{"x": 1, "y": 2}, {"x": 3, "y": 4}]}],
                "odometry": {"speed_mps": -2.0, "gear": "R"},
            }]
        })
        self.assertEqual(4, frames[0]["frame"])
        self.assertEqual(7, frames[0]["objects"][0]["object_id"])
        self.assertAlmostEqual(7.2, frames[0]["ego"]["speed_kph"])
        self.assertEqual("R", frames[0]["ego"]["gear"])
        self.assertEqual((3.0, 4.0), frames[0]["lanes"][0]["points"][1])

    def test_matching_snapshots_report_ok(self):
        expected = [{
            "frame": 0,
            "ego": {"speed_kph": 10.0, "gear": "D"},
            "objects": [{"object_id": 1, "class": 1, "x": 12.0, "y": 0.5}],
            "lanes": [{"side": "left", "points": [(1.0, 2.0), (2.0, 3.0)]}],
        }]
        actual = [{
            "frame": 0,
            "ego": {"speed_kph": 10.2, "gear": "D"},
            "objects": [{"object_id": 1, "class": 1, "x": 12.1, "y": 0.6}],
            "lanes": [{"side": "left", "points": [(1.1, 2.0), (2.1, 3.0)]}],
        }]
        report = compare_snapshots(expected, actual)
        self.assertTrue(report["ok"], report)
        self.assertEqual(1, report["frames_compared"])

    def test_mismatches_are_reported(self):
        expected = [{
            "frame": 0,
            "ego": {"speed_kph": 10.0, "gear": "R"},
            "objects": [{"object_id": 1, "class": 1, "x": 12.0, "y": 0.5}],
            "lanes": [],
        }]
        actual = [{
            "frame": 0,
            "ego": {"speed_kph": 20.0, "gear": "D"},
            "objects": [{"object_id": 2, "class": 2, "x": 20.0, "y": 0.5}],
            "lanes": [],
        }]
        report = compare_snapshots(expected, actual)
        self.assertFalse(report["ok"])
        kinds = {item["kind"] for item in report["differences"]}
        self.assertIn("ego_speed", kinds)
        self.assertIn("ego_gear", kinds)
        self.assertIn("object_ids", kinds)

    def test_probe_reports_missing_executable(self):
        result = probe_matrix_client("Z:/does/not/exist/matrix-client.exe")
        self.assertEqual("blocked", result.status)


if __name__ == "__main__":
    unittest.main()
