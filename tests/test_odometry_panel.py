"""Odometry geometry and the readable metric strip."""

from __future__ import annotations

import math
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtWidgets import QApplication

    from packparser.ui.odometry_panel import (
        OdometryPanel,
        map_point,
        path_bounds,
        path_metrics,
    )
except ImportError:  # pragma: no cover - optional dependency
    QApplication = None
    OdometryPanel = None
    map_point = None
    path_bounds = None
    path_metrics = None


def sample(x, y, *, t=0.0, yaw=0.0, speed=0.0, gear="N", extra=None):
    ego = {
        "x": x,
        "y": y,
        "yaw": yaw,
        "speed_abs_kph": speed,
        "speed_kph": speed,
        "gear": gear,
        "direction": "forward" if gear == "D" else (
            "reverse" if gear == "R" else "standstill"
        ),
    }
    ego.update(extra or {})
    return {"frame": int(t * 10), "time": t, "ego": ego}


class PathGeometryTests(unittest.TestCase):
    def test_distance_displacement_and_recent_points(self):
        samples = [
            sample(0.0, 0.0),
            sample(3.0, 4.0),
            sample(3.0, 4.0),
        ]
        metrics = path_metrics(samples, 2)
        self.assertTrue(metrics.has_position)
        self.assertAlmostEqual(metrics.total_m, 5.0)
        self.assertAlmostEqual(metrics.displacement_m, 5.0)
        self.assertEqual((3.0, 4.0), metrics.current)
        self.assertEqual((0.0, 0.0), metrics.start)
        self.assertEqual(3, len(metrics.recent))

    def test_missing_pose_splits_the_line(self):
        samples = [
            sample(0.0, 0.0),
            sample(1.0, 0.0),
            {"frame": 2, "time": 2.0, "ego": {"speed_abs_kph": 8.0}},
            sample(3.0, 0.0, t=3.0),
        ]
        metrics = path_metrics(samples, 3)
        self.assertEqual(2, len(metrics.segments))
        self.assertAlmostEqual(metrics.total_m, 1.0)

    def test_large_pose_jump_is_treated_as_a_reset(self):
        samples = [
            sample(0.0, 0.0),
            sample(1.0, 0.0),
            sample(100.0, 0.0),
            sample(101.0, 0.0),
        ]
        metrics = path_metrics(samples, 3)
        self.assertEqual(2, len(metrics.segments))
        self.assertAlmostEqual(metrics.total_m, 2.0)

    def test_map_uses_x_right_and_y_up(self):
        bounds = (0.0, 10.0, 0.0, 10.0)
        origin = map_point(0.0, 0.0, bounds, 200.0, 200.0, pad=0.0)
        right = map_point(10.0, 0.0, bounds, 200.0, 200.0, pad=0.0)
        up = map_point(0.0, 10.0, bounds, 200.0, 200.0, pad=0.0)
        self.assertGreater(right.x(), origin.x())
        self.assertAlmostEqual(right.y(), origin.y())
        self.assertLess(up.y(), origin.y())
        self.assertAlmostEqual(up.x(), origin.x())

    def test_bounds_keep_a_minimum_view(self):
        self.assertEqual((0.0, 8.0, 0.0, 8.0), path_bounds([(4.0, 4.0)]))


class FakePack:
    def __init__(self, egos):
        self.egos = egos
        self.frames = [None] * len(egos)
        self.times = [float(i) for i in range(len(egos))]

    def frame_times(self):
        return self.times

    def ego_at(self, index):
        return dict(self.egos[index])


@unittest.skipIf(QApplication is None, "PySide6 is not installed")
class OdometryPanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_tiles_show_speed_distance_and_heading(self):
        pack = FakePack([
            {"x": 0.0, "y": 0.0, "yaw": 0.0, "speed_abs_kph": 0.0,
             "speed_kph": 0.0, "gear": "N", "direction": "standstill"},
            {"x": 3.0, "y": 4.0, "yaw": math.pi / 2.0, "speed_abs_kph": 36.0,
             "speed_kph": 36.0, "gear": "D", "direction": "forward"},
        ])
        panel = OdometryPanel()
        panel.set_pack(pack)
        panel.set_frame(1)
        self.assertEqual("36.0", panel.speed_tile.value_label.text())
        self.assertIn("D", panel.speed_tile.detail_label.text())
        self.assertEqual("5.0 m", panel.distance_tile.value_label.text())
        self.assertEqual("5.0 m", panel.displacement_tile.value_label.text())
        self.assertEqual("90°", panel.heading_tile.value_label.text())
        self.assertIn("x 3.0 m", panel.caption.text())
        panel.deleteLater()

    def test_speed_only_odometry_keeps_the_readout_but_no_map(self):
        pack = FakePack([
            {"x": 0.0, "y": 0.0, "speed_abs_kph": 12.0, "speed_kph": 12.0,
             "gear": "D", "direction": "forward"},
        ])
        # Remove x/y as an old or partial odometry message would.
        pack.egos[0].pop("x")
        pack.egos[0].pop("y")
        panel = OdometryPanel()
        panel.set_pack(pack)
        self.assertEqual("12.0", panel.speed_tile.value_label.text())
        self.assertEqual("—", panel.distance_tile.value_label.text())
        self.assertIn("No X/Y position", panel.canvas.empty_text)
        panel.deleteLater()


if __name__ == "__main__":
    unittest.main()
