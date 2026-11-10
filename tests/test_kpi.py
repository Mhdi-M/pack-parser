"""Event KPIs and delays, lane/LDW review, compare and batch helpers."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

import numpy as np

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from packparser import kpi


class FakePack:
    def __init__(self, n=500, dt=0.04):
        self.path = Path("run/ADAS_20260101-000000_000_0.pack")
        self.times = [i * dt for i in range(n)]
        self.frames = [SimpleNamespace() for _ in range(n)]

    def frame_times(self):
        return self.times

    def duration(self):
        return self.times[-1]

    def ego_at(self, index):
        return {"speed_kph": 30.0, "speed_abs_kph": 30.0, "ax": 0.0}

    def events_at(self, index):
        return {"AEB": False, "FCW": False}

    def lanes_at(self, index):
        return []

    def stop_distance(self):
        return {"distance_cm": 450}

    def validation(self, deep=True):
        return {"ok": True, "warnings": []}


class FakeMF4:
    def __init__(self, signals, events):
        self.signals = signals
        self.events = events
        self.path = Path("run/Recorder.MF4")

    def signal_names(self):
        return list(self.signals)

    def signal(self, name):
        return self.signals.get(name, (None, None))

    def unit(self, name):
        return "m/s" if "velocity" in name else ""

    def detect_events(self, kinds=("AEB", "FCW", "LDW")):
        return [e for e in self.events if e.kind in kinds]


def event(kind, start, end):
    return SimpleNamespace(kind=kind, start=start, end=end, source="test")


def aeb_recording():
    t = np.round(np.arange(0, 20, 0.05), 3)
    speed = np.where(t < 10.8, 30 / 3.6, np.maximum(0.0, 30 / 3.6 - 5.0 * (t - 10.8)))
    accel = np.where((t >= 10.8) & (speed > 0), -5.0, 0.0)
    aeb = ((t >= 10.0) & (t <= 13.0)).astype(float)
    fcw = ((t >= 9.4) & (t <= 11.0)).astype(float)
    can = ((t >= 10.05) & (t <= 13.0)).astype(float)
    request = np.where(aeb > 0, -9.8, 0.0)
    dist = np.maximum(4.5, 20.0 - 8.3 * np.clip(t - 8.0, 0, None))
    signals = {
        "sm_req_ego_motion.velocity.x.value": (t, speed),
        "sm_req_ego_motion.acceleration.x.value": (t, accel),
        "sm_req_safety_decision.intervention_decision.aeb_activate": (t, aeb),
        "sm_req_safety_decision.warning_decision.fcw_activate": (t, fcw),
        "sm_pro_state_machine_can_out.aeb_aeb_act": (t, can),
        "sm_req_safety_decision.intervention_decision.aeb_deceleration": (t, request),
        "sm_req_emergency_target.kinematic.frenet_dist_front_to_near_x": (t, dist),
    }
    return FakeMF4(signals, [event("FCW", 9.4, 11.0), event("AEB", 10.0, 13.0)])


class EventKpiTests(unittest.TestCase):
    def test_delays_and_verdict(self):
        pack = FakePack()
        mf4 = aeb_recording()
        result = kpi.event_kpis(pack, mf4, offset=2.0)
        aeb = next(e for e in result["events"] if e["kind"] == "AEB")
        self.assertAlmostEqual(aeb["fcw_lead_s"], 0.6, places=2)
        self.assertAlmostEqual(aeb["can_output_delay_s"], 0.05, places=2)
        self.assertAlmostEqual(aeb["brake_onset_delay_s"], 0.8, places=2)
        self.assertAlmostEqual(aeb["requested_decel_mps2"], -9.8, places=2)
        self.assertAlmostEqual(aeb["peak_decel_mps2"], -5.0, places=2)
        self.assertAlmostEqual(aeb["speed_kph"], 30.0, places=1)
        self.assertTrue(aeb["stopped"])
        self.assertAlmostEqual(aeb["min_gap_m"], 4.5, places=2)
        self.assertEqual(200, aeb["frame"])  # pack time 8.0 s at 25 fps
        # default verdict: warning before brake + collision avoided only
        self.assertTrue(aeb["checks"]["verdict"])
        self.assertNotIn("brake_response_ok", aeb["checks"])

    def test_optional_timing_criteria(self):
        result = kpi.event_kpis(FakePack(), aeb_recording(), 2.0,
                                {"max_brake_delay_s": 0.5, "min_fcw_lead_s": 0.5})
        aeb = next(e for e in result["events"] if e["kind"] == "AEB")
        self.assertFalse(aeb["checks"]["brake_response_ok"])
        self.assertTrue(aeb["checks"]["warning_lead_ok"])
        self.assertFalse(aeb["checks"]["verdict"])

    def test_no_mf4(self):
        self.assertIn("reason", kpi.event_kpis(FakePack(), None, 0.0))


class LaneReviewTests(unittest.TestCase):
    def _lanes(self, left_c0, left_conf):
        t = np.round(np.arange(0, 20, 0.05), 3)
        signals = {
            "sm_req_ldw_lane_model.left_boundary.poly_line.c0": (t, left_c0(t)),
            "sm_req_ldw_lane_model.left_boundary.confidence": (t, left_conf(t)),
            "sm_req_ldw_lane_model.right_boundary.poly_line.c0": (t, np.full_like(t, -1.8)),
            "sm_req_ldw_lane_model.right_boundary.confidence": (t, np.full_like(t, 98.0)),
        }
        return signals

    def test_ldw_lead_and_crossing(self):
        signals = self._lanes(lambda t: np.clip(1.8 - 0.4 * np.clip(t - 5, 0, None), -1, 3),
                              lambda t: np.full_like(t, 98.0))
        mf4 = FakeMF4(signals, [event("LDW", 7.0, 8.0)])
        result = kpi.lane_review(FakePack(), mf4, offset=0.0)
        self.assertEqual(1, len(result["ldw"]))
        entry = result["ldw"][0]
        self.assertEqual("left", entry["side"])
        self.assertAlmostEqual(entry["dlc_m"], 0.05, places=2)  # 1.8-0.8-0.95
        self.assertAlmostEqual(entry["warning_lead_s"], 0.15, delta=0.06)
        self.assertGreater(entry["lateral_speed_mps"], 0.3)
        self.assertEqual([], result["crossings"])  # the crossing had a warning

    def test_lost_lane_is_not_a_crossing(self):
        def c0(t):
            return np.where((t > 10) & (t < 11), 0.0, 1.8)

        def conf(t):
            return np.where((t > 10) & (t < 11), 0.0, 98.0)

        mf4 = FakeMF4(self._lanes(c0, conf), [])
        result = kpi.lane_review(FakePack(), mf4, offset=0.0)
        self.assertEqual([], result["crossings"])

    def test_unwarned_crossing_is_listed(self):
        mf4 = FakeMF4(self._lanes(lambda t: np.where(t > 12, 0.5, 1.8),
                                  lambda t: np.full_like(t, 98.0)), [])
        result = kpi.lane_review(FakePack(), mf4, offset=0.0)
        self.assertEqual(1, len(result["crossings"]))
        self.assertEqual("left", result["crossings"][0]["side"])


class SummaryTests(unittest.TestCase):
    def test_compare_rows_have_deltas(self):
        rows = kpi.compare_summaries({"aeb_speed_kph": 40.0, "verdict": "pass"},
                                     {"aeb_speed_kph": 20.0, "verdict": "fail"})
        by_key = {row["key"]: row for row in rows}
        self.assertEqual(-20.0, by_key["aeb_speed_kph"]["delta"])
        self.assertIsNone(by_key["verdict"]["delta"])

    def test_find_pairs_one_pack_and_mf4_per_folder(self):
        with tempfile.TemporaryDirectory() as root:
            for name, files in (("run1", ["a.pack", "r.MF4"]), ("run2", ["b.pack"]),
                                ("run3", ["c.pack", "d.pack", "x.mf4"])):
                folder = Path(root) / name
                folder.mkdir()
                for file in files:
                    (folder / file).write_bytes(b"")
            pairs = {p.name: (m.name if m else None) for p, m in kpi.find_pairs(root)}
        self.assertEqual("r.MF4", pairs["a.pack"])
        self.assertIsNone(pairs["b.pack"])
        self.assertIsNone(pairs["c.pack"])  # ambiguous: two packs share one MF4

    def test_batch_writers(self):
        rows = [{"run": "r1", "verdict": "pass", "aeb_speed_kph": 40.0, "pack": "p", "mf4": "m"}]
        with tempfile.TemporaryDirectory() as root:
            csv_path = kpi.write_batch_csv(rows, Path(root) / "b.csv")
            html_path = kpi.write_batch_html(rows, Path(root) / "b.html")
            self.assertIn("r1", csv_path.read_text(encoding="utf-8"))
            self.assertIn("1 pass", html_path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
