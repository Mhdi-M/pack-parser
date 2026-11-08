"""Plot data helpers and the plots tab."""

from __future__ import annotations

import math
import os
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from packparser.plot_data import (  # noqa: E402
    PACK_METRICS,
    decimate,
    finite_series,
    pack_metric_series,
)

try:
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication

    from packparser.ui.plots_panel import MAX_PLOTS, PlotsPanel
except ImportError:  # pragma: no cover - optional dependency
    QApplication = None
    QTest = None
    PlotsPanel = None
    MAX_PLOTS = 6


class FakePack:
    def __init__(self):
        self.path = Path("fake.pack")
        self.times = [0.0, 0.5, 1.0, 1.5, 2.0]
        self.speeds = [0.0, 10.0, 20.0, 15.0, 5.0]
        self.frames = [object() for _ in self.times]

    def frame_times(self):
        return self.times

    def ego_at(self, index):
        return {
            "speed_kph": self.speeds[index],
            "yaw": 0.01 * index,
            "yaw_rate": 0.02 * index,
        }

    def objects_at(self, index):
        return [object()] * (index % 3)


class FakeMF4:
    def __init__(self):
        self.path = Path("fake.MF4")
        self._signals = {
            "aeb.flag": ([0.0, 1.0, 2.5], [0.0, 1.0, 0.0]),
            "sm_req_ego_motion.velocity.x.value": (
                [0.0, 1.0, 2.0, 3.0],
                [1.0, 2.0, math.nan, 4.0],
            ),
        }

    def signal_names(self):
        return sorted(self._signals)

    def signal(self, name):
        return self._signals[name]

    def unit(self, name):
        return "m/s" if "velocity" in name else ""


class PlotDataTests(unittest.TestCase):
    def test_finite_series_skips_gaps(self):
        times, values = finite_series(
            [0.0, "1.0", None, 2.0, 3.0],
            [1.0, 2.0, 3.0, math.nan, 5.0],
        )
        self.assertEqual(times, [0.0, 1.0, 3.0])
        self.assertEqual(values, [1.0, 2.0, 5.0])

    def test_pack_metric_series_uses_offset(self):
        pack = FakePack()
        times, values = pack_metric_series(pack, "speed_kph", offset=10.0)
        self.assertEqual(times, [10.0, 10.5, 11.0, 11.5, 12.0])
        self.assertEqual(values, pack.speeds)
        counts = pack_metric_series(pack, "object_count")
        self.assertEqual(counts[1], [0, 1, 2, 0, 1])
        self.assertIn("speed_kph", PACK_METRICS)

    def test_pack_metric_series_unknown_key(self):
        self.assertEqual(pack_metric_series(FakePack(), "nope"), ([], []))

    def test_decimate_keeps_first_and_last(self):
        times = [float(i) for i in range(100)]
        values = [float(i * 2) for i in range(100)]
        out_t, out_v = decimate(times, values, max_points=10)
        self.assertEqual(out_t[0], 0.0)
        self.assertEqual(out_t[-1], 99.0)
        self.assertEqual(out_v[-1], 198.0)
        self.assertLessEqual(len(out_t), 11)
        self.assertEqual(decimate([1.0], [2.0]), ([1.0], [2.0]))


@unittest.skipIf(QApplication is None, "PySide6 is not installed")
class PlotsPanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.panel = PlotsPanel()
        self.panel.resize(1000, 640)
        self.panel.show()

    def tearDown(self):
        self.panel.stop_plotting()
        self.panel.deleteLater()
        QTest.qWait(20)

    @staticmethod
    def _wait_for_plot(panel, expected=None, timeout_ms=5000):
        elapsed = 0
        while elapsed < timeout_ms:
            QTest.qWait(50)
            elapsed += 50
            if panel._timer.isActive() or panel.worker is not None:
                continue
            labels = [entry["label"] for entry in panel.canvas.series]
            if expected is None:
                if labels:
                    return True
            elif all(label in labels for label in expected):
                return True
        return False

    def test_pack_speed_is_plotted_by_default(self):
        self.panel.set_pack(FakePack())
        self.assertTrue(self._wait_for_plot(self.panel))
        self.assertEqual(self.panel._checked_specs(), [("pack", "speed_kph")])
        self.assertEqual(len(self.panel.canvas.series), 1)
        self.assertEqual(self.panel.canvas.series[0]["values"], FakePack().speeds)
        self.assertTrue(self.panel.btn_png.isEnabled())

    def test_mf4_signal_loading_and_playhead(self):
        self.panel.set_pack(FakePack())
        self.assertTrue(self._wait_for_plot(self.panel))
        self.panel.set_context(FakeMF4(), 1.0)
        QTest.qWait(300)
        for item in self.panel._items():
            spec = item.data(Qt.ItemDataRole.UserRole)
            if spec and spec[0] == "mf4":
                item.setCheckState(Qt.CheckState.Checked)
        self.assertTrue(self._wait_for_plot(
            self.panel,
            expected=("aeb.flag", "sm_req_ego_motion.velocity.x.value"),
        ))
        labels = [entry["label"] for entry in self.panel.canvas.series]
        self.assertIn("aeb.flag", labels)
        self.assertIn("sm_req_ego_motion.velocity.x.value", labels)
        self.assertEqual(len(labels), 3)  # pack speed + two MF4 signals
        # NaN samples and the pack offset are both handled.
        pack_entry = next(
            entry for entry in self.panel.canvas.series
            if entry["source"] == "pack"
        )
        self.assertEqual(pack_entry["times"][0], 1.0)
        velocity = next(
            entry for entry in self.panel.canvas.series
            if entry["label"].endswith("velocity.x.value")
        )
        self.assertEqual(velocity["values"], [1.0, 2.0, 4.0])
        self.panel.set_time(2.25)
        self.assertEqual(self.panel.canvas.playhead, 2.25)

    def test_selection_and_time_signal(self):
        self.panel.set_pack(FakePack())
        self.assertTrue(self._wait_for_plot(self.panel))
        self.panel.set_context(FakeMF4(), 0.0)
        QTest.qWait(300)
        self.panel.select_signals(
            ["aeb.flag", "sm_req_ego_motion.velocity.x.value"]
        )
        self.assertTrue(self._wait_for_plot(self.panel))
        labels = [entry["label"] for entry in self.panel.canvas.series]
        self.assertEqual(
            labels, ["aeb.flag", "sm_req_ego_motion.velocity.x.value"]
        )
        self.assertLessEqual(len(self.panel.canvas.series), MAX_PLOTS)
        received = []
        self.panel.timeRequested.connect(received.append)
        self.panel.canvas.seekRequested.emit(1.25)
        self.assertEqual(received, [1.25])


if __name__ == "__main__":
    unittest.main()
