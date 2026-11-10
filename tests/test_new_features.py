"""Tests for the feature modules added on top of the original pack reader."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from packparser import container, pack_index
from packparser.align import (
    auto_align,
    match_events,
    offset_bounds,
    pack_event_windows,
    pack_speed_series,
)
from packparser.batch import batch_detect, find_mf4_for_pack
from packparser.compare import (
    code_evidence_rows,
    compare_mf4,
    compare_packs,
    event_windows,
    mf4_stats,
    pack_stats,
    write_csv,
)
from packparser.derived import DerivedError, derived_series, evaluate
from packparser.explain import event_frame, explain_event, summary_text
from packparser.joined import field_at, join_table, write_csv as write_join_csv
from packparser.report import export_html_report, render_html_report
from packparser.session import (
    Session,
    load_reviews,
    load_session,
    review_for,
    review_key,
    reviews_path,
    save_reviews,
    save_session,
)
from packparser.signal_tools import crossings, nearest_index, resample, stats
from packparser.tracks import TrackIndex


class FakeBox:
    def __init__(self, uid=1, dist_x=10.0, dist_y=0.0, distance=None,
                 label="VehicleFull #1", cls=0):
        self.uid = uid
        self.object_id = uid
        self.dist_x = dist_x
        self.dist_y = dist_y
        self.distance = distance if distance is not None else abs(dist_x)
        self.length = 4.4
        self.width = 1.9
        self.heading = 0.0
        self.speed = 0.0
        self.label = label
        self.cls = cls
        self.channel = "vehicle_result"


class FakeFrame:
    def __init__(self, payload=None):
        self.image = None if payload is None else SimpleNamespace(payload=payload)


class FakePack:
    def __init__(self, times=None, speeds=None, aeb=None, lanes=None):
        self.path = Path("fake.pack")
        self.times = list(times or [0.0, 0.2, 0.4, 0.6, 0.8])
        self.speeds = list(speeds or [0.0, 10.0, 20.0, 15.0, 5.0])
        self.aeb = list(aeb or [False, False, True, True, False])
        self.lanes = lanes or []
        self.frames = [FakeFrame() for _ in self.times]

    def frame_times(self):
        return self.times

    def frame(self, index):
        return self.frames[index]

    def duration(self):
        return self.times[-1] - self.times[0]

    def fps(self):
        return 1.0 / (self.times[1] - self.times[0])

    def ego_at(self, index):
        return {
            "speed_kph": self.speeds[index],
            "speed_mps": self.speeds[index] / 3.6,
            "yaw": 0.0,
            "yaw_rate": 0.01 * index,
            "x": 0.0,
            "y": 0.0,
        }

    def objects_at(self, index):
        return [FakeBox(1, 20.0 - index)]

    def lanes_at(self, index):
        return list(self.lanes)

    def events_at(self, index):
        return {"AEB": self.aeb[index], "FCW": False, "LDW": False}

    def event_counts(self):
        return {"AEB": sum(1 for on in self.aeb if on), "FCW": 0, "LDW": 0}

    def decode_channel(self, index, name):
        if name != "odometry":
            return None
        return {"speed": self.speeds[index], "nested": {"x": index}}


class FakeMF4:
    def __init__(self, signals=None, units=None, events=None):
        self.path = Path("fake.MF4")
        self._signals = signals or {}
        self._units = units or {}
        self._events = list(events or [])
        self.start_time = None
        self._duration = max(
            (max(ts) for ts, _samples in self._signals.values() if ts),
            default=0.0,
        )

    def signal_names(self):
        return sorted(self._signals)

    def signal(self, name):
        if name not in self._signals:
            return None, None
        return self._signals[name]

    def unit(self, name):
        return self._units.get(name, "")

    def value_at(self, name, t):
        ts, samples = self.signal(name)
        if not ts:
            return None
        index = nearest_index(ts, t)
        return samples[index] if index is not None else None

    def duration(self):
        return self._duration

    def summary(self):
        return {
            "path": str(self.path),
            "duration": self._duration,
            "channels": len(self._signals),
            "start_time": "",
        }

    def detect_events(self, kinds=("AEB", "FCW", "LDW")):
        wanted = {str(kind).upper() for kind in kinds}
        return [event for event in self._events if event.kind in wanted]

    def objects_at(self, t):
        return []

    def lanes_at(self, t):
        return []

    def lane_margins(self, lanes):
        return {"left_m": None, "right_m": None}

    def close(self):
        pass


def make_event(kind="AEB", start=1.0, end=1.6, samples=3,
               source="sm_req_safety_decision.intervention_decision"):
    return SimpleNamespace(
        kind=kind, start=start, end=end, samples=samples,
        source=source, peak=1, duration=end - start,
    )


class DerivedTests(unittest.TestCase):
    def test_arithmetic_and_helpers(self):
        self.assertAlmostEqual(evaluate("a * 3 + 1", {"a": 2}), 7.0)
        self.assertAlmostEqual(evaluate("clamp(a, 0, 5)", {"a": 9}), 5.0)
        self.assertEqual(evaluate("where(a > 1, 10, 20)", {"a": 2}), 10.0)
        self.assertAlmostEqual(evaluate("sqrt(a)", {"a": 9}), 3.0)

    def test_missing_name(self):
        with self.assertRaises(DerivedError):
            evaluate("missing + 1", {})
        self.assertIsNone(evaluate("missing + 1", {}, strict=False))

    def test_unsafe_syntax_is_rejected(self):
        with self.assertRaises(DerivedError):
            evaluate("a.__class__", {"a": 1})
        with self.assertRaises(DerivedError):
            evaluate("__import__('os')", {})

    def test_zero_division(self):
        with self.assertRaises(DerivedError):
            evaluate("a / 0", {"a": 1})
        self.assertIsNone(evaluate("a / 0", {"a": 1}, strict=False))

    def test_series_with_mapping(self):
        mf4 = FakeMF4({"sig.a": ([0.0, 1.0, 2.0], [1.0, 2.0, 3.0])})
        result = derived_series(
            mf4, "a * 2", {"a": "sig.a"}, start=0.0, end=2.0, step=1.0
        )
        self.assertEqual(result["samples"], 3)
        self.assertEqual(result["v"], [2.0, 4.0, 6.0])

    def test_builtin_by_name(self):
        mf4 = FakeMF4({
            "sm_req_ego_motion.velocity.x.value": (
                [0.0, 1.0, 2.0], [1.0, 2.0, 3.0]
            )
        })
        result = derived_series(mf4, "speed_kph", start=0.0, end=2.0, step=1.0)
        self.assertEqual(result["name"], "speed_kph")
        self.assertAlmostEqual(result["v"][0], 3.6)

    def test_unknown_mapping_is_an_error(self):
        mf4 = FakeMF4({})
        with self.assertRaises(DerivedError):
            derived_series(mf4, "a + 1", start=0.0, end=1.0)


class SignalToolTests(unittest.TestCase):
    def test_stats(self):
        result = stats([0.0, 1.0, 2.0, 3.0], [-1.0, 1.0, -1.0, 1.0])
        self.assertEqual(result["count"], 4)
        self.assertEqual(result["min"], -1.0)
        self.assertEqual(result["max"], 1.0)
        self.assertAlmostEqual(result["mean"], 0.0)
        self.assertEqual(result["min_time"], 0.0)

    def test_crossings(self):
        result = crossings([0.0, 1.0, 2.0, 3.0], [-1.0, 1.0, -1.0, 1.0], 0.0)
        self.assertEqual(len(result), 3)
        self.assertEqual([entry["direction"] for entry in result],
                         ["up", "down", "up"])
        self.assertAlmostEqual(result[0]["time"], 0.5)
        self.assertAlmostEqual(result[1]["time"], 1.5)

    def test_crossing_limit(self):
        result = crossings([0.0, 1.0, 2.0, 3.0], [-1.0, 1.0, -1.0, 1.0], 0.0,
                           limit=1)
        self.assertEqual(len(result), 1)

    def test_resample_and_nearest(self):
        self.assertEqual(resample([0.0, 1.0], [5.0, 9.0], [0.1, 0.9]),
                         [5.0, 9.0])
        self.assertEqual(nearest_index([0.0, 1.0, 2.0], 0.6), 1)
        self.assertEqual(nearest_index([], 1.0), None)


class SessionTests(unittest.TestCase):
    def test_session_round_trip(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "view.json"
            session = Session(pack="a.pack", mf4="a.MF4", offset=12.5,
                              frame=42, viewer_tab=3, bottom_tab=2,
                              favorites=["sig.a"], kinds=["FCW", "BOGUS"])
            save_session(path, session)
            loaded = load_session(path)
            self.assertEqual(loaded.pack, "a.pack")
            self.assertEqual(loaded.frame, 42)
            self.assertEqual(loaded.kinds, ["FCW"])
            self.assertEqual(loaded.favorites, ["sig.a"])

    def test_wrapped_session(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "view.json"
            path.write_text(json.dumps({"session": {"pack": "b.pack"}}))
            self.assertEqual(load_session(path).pack, "b.pack")

    def test_reviews_round_trip_and_removal(self):
        with tempfile.TemporaryDirectory() as tmp:
            pack = Path(tmp) / "rec.pack"
            event = make_event(start=1.0, end=2.0)
            key = review_key(event)
            self.assertEqual(key, "AEB:1.00:2.00")
            reviews = {key: {"reviewed": True, "note": "checked",
                             "kind": "AEB", "start": 1.0, "end": 2.0}}
            save_reviews(pack, reviews)
            self.assertEqual(reviews_path(pack).name, "rec.pack.review.json")
            loaded = load_reviews(pack)
            self.assertTrue(loaded[key]["reviewed"])
            self.assertEqual(loaded[key]["note"], "checked")
            self.assertTrue(review_for(loaded, event)["reviewed"])

            save_reviews(pack, {})
            self.assertFalse(reviews_path(pack).exists())


class AlignTests(unittest.TestCase):
    def _speed_pack(self, offset_frames=0):
        times = [round(i * 0.1, 3) for i in range(301)]
        pack = FakePack(times=times, speeds=[
            40.0 + 20.0 * (1 + __import__("math").sin(t / 3.0)) / 2 for t in times
        ])
        return pack

    def test_speed_series_and_auto_align(self):
        import math

        pack = self._speed_pack()
        times = [round(i * 0.1, 3) for i in range(601)]
        mf4_times = times
        # MF4 starts 12.3 s before the pack; the signal is m/s.
        values = [
            (40.0 + 20.0 * (1 + math.sin((t - 12.3) / 3.0)) / 2) / 3.6
            for t in mf4_times
        ]
        mf4 = FakeMF4(
            {"sm_req_ego_motion.velocity.x.value": (mf4_times, values)},
            units={"sm_req_ego_motion.velocity.x.value": "m/s"},
        )
        self.assertGreater(len(pack_speed_series(pack)), 100)
        result = auto_align(pack, mf4)
        self.assertTrue(result["ok"])
        self.assertAlmostEqual(result["offset"], 12.3, delta=0.2)
        self.assertGreater(result["confidence"], 0.5)

    def test_negative_offset_uses_multiple_shared_signals(self):
        import math

        pack = self._speed_pack()
        mf4_times = [round(i * 0.1, 3) for i in range(201)]
        shift = -8.0            # mf4_time = offset + pack_time
        speeds = []
        yaw_rates = []
        for t in mf4_times:
            pack_t = t - shift
            speeds.append(
                (40.0 + 20.0 * (1 + math.sin(pack_t / 3.0)) / 2) / 3.6
            )
            yaw_rates.append(0.01 * (pack_t / 0.1))
        mf4 = FakeMF4(
            {
                "sm_req_ego_motion.velocity.x.value": (mf4_times, speeds),
                "sm_req_ego_motion.angular_velocity.z.value": (mf4_times, yaw_rates),
            },
            units={"sm_req_ego_motion.velocity.x.value": "m/s"},
        )
        result = auto_align(pack, mf4)
        self.assertTrue(result["ok"])
        self.assertLess(result["offset"], -7.0)
        self.assertAlmostEqual(result["offset"], -8.0, delta=0.25)
        self.assertIn("speed", result["mf4_signals"])
        self.assertGreater(result["confidence"], 0.35)
        self.assertIn("speed-magnitude", result["method"])

    def test_match_events_marks_mf4_only_ldw(self):
        pack = FakePack()
        mf4 = FakeMF4(events=[
            make_event("AEB", start=7.4, end=7.6),
            make_event("LDW", start=8.0, end=8.2),
        ])
        matches = match_events(pack, mf4, offset=7.0)
        by_kind = {item["kind"]: item for item in matches}
        self.assertTrue(by_kind["AEB"]["in_pack"])
        self.assertEqual(by_kind["AEB"]["frame"], 2)
        self.assertFalse(by_kind["LDW"]["in_pack"])
        self.assertFalse(by_kind["LDW"]["pack_flag_available"])

    def test_event_fallback(self):
        pack = FakePack(times=[0.0, 0.2], aeb=[True, True])
        mf4 = FakeMF4(events=[make_event(start=7.0)])
        result = auto_align(pack, mf4)
        self.assertTrue(result["ok"])
        self.assertAlmostEqual(result["offset"], 7.0)
        self.assertIn("event match", result["method"])

    def _clock_pair(self, pack_name, mf4_start, shift):
        """Pack + MF4 whose speed profiles are ``shift`` s apart."""
        import math
        from datetime import datetime, timezone, timedelta

        pack = self._speed_pack()
        pack.path = Path(pack_name)
        mf4_times = [round(i * 0.05, 3) for i in range(1201)]
        values = [
            (40.0 + 20.0 * (1 + math.sin((t - shift) / 3.0)) / 2) / 3.6
            for t in mf4_times
        ]
        mf4 = FakeMF4(
            {"sm_req_ego_motion.velocity.x.value": (mf4_times, values)},
            units={"sm_req_ego_motion.velocity.x.value": "m/s"},
        )
        zone = timezone(timedelta(hours=3, minutes=30))
        mf4.start_time = datetime.strptime(mf4_start, "%Y-%m-%d %H:%M:%S").replace(tzinfo=zone)
        return pack, mf4

    def test_file_clock_prior_is_refined_by_speed(self):
        # The file clocks say 10.209 s; the speed profiles are really 10.5 s apart.
        pack, mf4 = self._clock_pair(
            "ADAS_20260910-110010_209_0.pack", "2026-09-10 11:00:00", 10.5
        )
        result = auto_align(pack, mf4)
        self.assertTrue(result["ok"])
        self.assertFalse(result["mismatch"])
        self.assertAlmostEqual(result["offset"], 10.5, delta=0.05)
        self.assertEqual(result["quality"], "good")
        self.assertIn("file-clock prior", result["method"])
        self.assertAlmostEqual(result["prior"]["offset"], 10.209, places=3)

    def test_speed_evidence_wins_when_file_clocks_are_off(self):
        """Measured case: PC and logger clocks 4.6 s apart (AEB-FP 40 km/h run)."""
        from datetime import datetime, timedelta, timezone

        def profile(t):
            # accelerate, cruise with gentle variation, brake: not periodic
            if t < 4:
                return 10 + 7.5 * t
            if t < 20:
                return 40 + 2.0 * __import__("math").sin(t * 0.7) + 0.15 * (t - 4)
            return max(0.0, 42.4 - 6.0 * (t - 20))

        times = [round(i * 0.04, 3) for i in range(700)]
        pack = FakePack(times=times, speeds=[profile(t) for t in times])
        pack.path = Path("ADAS_20260802-101111_557_0.pack")
        true_offset = 7.16
        mf4_times = [round(i * 0.05, 3) for i in range(760)]
        mf4 = FakeMF4(
            {"sm_req_ego_motion.velocity.x.value": (
                mf4_times, [profile(t - true_offset) / 3.6 if t >= true_offset else 0.0
                            for t in mf4_times])},
            units={"sm_req_ego_motion.velocity.x.value": "m/s"},
        )
        zone = timezone(timedelta(hours=3, minutes=30))
        mf4.start_time = datetime(2026, 8, 2, 10, 11, 9, tzinfo=zone)  # prior 2.557 s
        result = auto_align(pack, mf4)
        self.assertTrue(result["ok"])
        self.assertAlmostEqual(result["offset"], true_offset, delta=0.05)
        self.assertTrue(any("clocks disagree" in w for w in result["warnings"]))

    def test_unrelated_files_are_reported_as_mismatch(self):
        # The pack starts 4 minutes after the 60 s MF4 ends.
        pack, mf4 = self._clock_pair(
            "ADAS_20260910-110500_000_0.pack", "2026-09-10 11:00:00", 10.5
        )
        # A different drive: steady acceleration, nothing like the pack profile.
        ts = mf4._signals["sm_req_ego_motion.velocity.x.value"][0]
        mf4._signals["sm_req_ego_motion.velocity.x.value"] = (
            ts, [min(60.0, 2.0 * t) / 3.6 for t in ts]
        )
        result = auto_align(pack, mf4)
        self.assertFalse(result["ok"])
        self.assertTrue(result["mismatch"])
        self.assertIn("do not overlap", result["reason"])

    def test_direction_flip_while_moving_is_reported(self):
        from packparser.sync import direction_issues

        pack = FakePack(times=[0.0, 0.04, 0.08, 0.12], speeds=[-9.0, -8.9, 8.9, 8.5])
        issues = direction_issues(pack)
        self.assertEqual(len(issues), 1)
        self.assertAlmostEqual(issues[0]["time_s"], 0.08)

    def test_offset_bounds_follow_mf4_start(self):
        low, high = offset_bounds(10.0, 20.0, mf4_start=100.0, min_overlap=1.0)
        self.assertAlmostEqual(low, 91.0)
        self.assertAlmostEqual(high, 119.0)


class TrackTests(unittest.TestCase):
    def test_history_age_and_trail(self):
        times = [round(i * 0.5, 3) for i in range(11)]
        pack = FakePack(times=times, speeds=[0.0] * 11)
        index = TrackIndex(pack)
        history = index.history(10, seconds=10.0)
        self.assertIn(1, history)
        self.assertEqual(len(history[1]), 11)
        self.assertEqual(history[1][0][1], 20.0)  # frame 0: 20 - 0
        self.assertEqual(history[1][-1][1], 10.0)  # frame 10: 20 - 10
        self.assertEqual(index.age_seconds(10, 1, max_seconds=10.0), 5.0)
        trail = index.trail(10, 1, seconds=10.0, step=1)
        self.assertEqual(len(trail), 11)
        self.assertEqual(trail[-1], (10.0, 0.0))
        self.assertIsNone(index.age_seconds(0, 99))


class CompareTests(unittest.TestCase):
    def test_compare_and_csv(self):
        a = FakePack()
        b = FakePack(speeds=[0.0, 5.0, 10.0, 5.0, 0.0])
        result = compare_packs(a, b)
        self.assertEqual(result["a"]["frames"], 5)
        self.assertGreater(result["a"]["speed_max_kph"], result["b"]["speed_max_kph"])
        self.assertTrue(any(row["key"] == "frames" for row in result["rows"]))
        self.assertIn("AEB", result["events"]["a"])
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "compare.csv"
            write_csv(path, result)
            self.assertTrue(path.exists())
            self.assertIn("metric,a,b,delta,unit", path.read_text())

    def test_pack_stats_and_event_windows(self):
        pack = FakePack()
        stats = pack_stats(pack)
        self.assertEqual(stats["frames"], 5)
        self.assertEqual(stats["event_count"], 2)
        windows = event_windows(pack)
        self.assertEqual(windows["AEB"][0]["samples"], 2)

    def test_mf4_stats_and_recording_comparison(self):
        event = make_event("AEB", 1.0, 1.5)
        a = FakeMF4(
            {"sig.a": ([0.0, 1.0, 2.0], [1.0, 2.0, 3.0]),
             "sig.b": ([0.0, 1.0], [0.0, 1.0])},
            events=[event],
        )
        b = FakeMF4({"sig.a": ([0.0, 2.0], [1.0, 3.0])})
        stats = mf4_stats(a)
        self.assertEqual(2, stats["channels"])
        self.assertEqual(1, stats["events"]["AEB"])
        result = compare_mf4(a, b)
        self.assertIn("sig.a", result["common"])
        self.assertIn("sig.b", result["only_a"])
        self.assertTrue(any(row["metric"] == "Duration" for row in result["rows"]))
        self.assertEqual(1, result["a"]["event_count"])

    def test_code_evidence_rows_compare_two_versions(self):
        a = {
            "ref": "main",
            "commit": "abc",
            "files": ["aeb.c"],
            "hits": [1, 2],
            "thresholds": [1],
            "conditions": [1, 2],
            "matched_signals": [1, 2, 3],
            "active_triggers": ["aeb_trigger"],
            "active_inhibits": [],
            "conclusion": {
                "status": "triggered",
                "headline": "AEB triggered: aeb_trigger active.",
            },
        }
        b = {
            "ref": "v1.0",
            "commit": "def",
            "files": [],
            "hits": [],
            "thresholds": [],
            "conditions": [],
            "matched_signals": [],
            "active_triggers": [],
            "active_inhibits": [],
            "conclusion": {
                "status": "inconclusive",
                "headline": "Not enough data to conclude.",
            },
        }
        rows = code_evidence_rows(a, b)
        values = {row["metric"]: (row["a"], row["b"]) for row in rows}
        self.assertEqual(("main", "v1.0"), values["Version"])
        self.assertEqual((2, 0), values["Reference lines"])
        self.assertEqual(("triggered", "inconclusive"), values["Conclusion"])


class ComparePanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])

    def test_panel_has_packs_mf4_scene_code_and_data_tabs(self):
        from packparser.ui.compare_panel import ComparePanel

        panel = ComparePanel()
        self.assertEqual(5, panel.tabs.count())
        self.assertEqual("3D / BEV", panel.tabs.tabText(2))
        a = FakePack()
        b = FakePack(speeds=[0.0, 5.0, 10.0, 5.0, 0.0])
        panel.set_pack(a)
        panel.set_compare_pack(b)
        self.assertGreater(panel.table.rowCount(), 0)
        self.assertIn("A:", panel.lbl_a.text())

        mf4_a = FakeMF4({"sig.a": ([0.0, 1.0], [1.0, 2.0])})
        mf4_b = FakeMF4({"sig.a": ([0.0, 1.0], [2.0, 3.0])})
        panel.set_mf4(mf4_a)
        panel.set_mf4_b(mf4_b)
        self.assertGreater(panel.mf4_table.rowCount(), 0)
        self.assertIn("common channel names", panel.mf4_note.text())
        self.assertEqual(3, panel.data_table.rowCount())
        self.assertEqual("fake.pack", panel.data_table.item(0, 1).text())
        panel.close()

    def test_scene_and_mf4_plot_are_wired(self):
        from packparser.ui.compare_panel import ComparePanel

        panel = ComparePanel()
        a = FakePack()
        b = FakePack(speeds=[0.0, 1.0, 2.0, 3.0, 4.0])
        panel.set_pack(a)
        panel.set_compare_pack(b)
        self.assertIn("A:", panel.scene_lbl_a.text())
        self.assertIn("B:", panel.scene_lbl_b.text())
        self.assertEqual(4, panel.scene_slider.maximum())
        panel.scene_slider.setValue(2)
        self.assertIn("A frame 2", panel.scene_time.text())
        self.assertIn("B frame 2", panel.scene_time.text())

        mf4_a = FakeMF4({"sig.a": ([0.0, 1.0, 2.0], [1.0, 2.0, 3.0])})
        mf4_b = FakeMF4({"sig.a": ([0.0, 1.0, 2.0], [3.0, 2.0, 1.0])})
        panel.set_mf4(mf4_a)
        panel.set_mf4_b(mf4_b)
        self.assertGreaterEqual(panel.mf4_plot_signal.count(), 1)
        panel._plot_mf4_signal()
        self.assertEqual(2, len(panel.mf4_plot.series))
        self.assertIn("sig.a", panel.mf4_plot.series[0]["label"])
        panel.close()


class EventsAndPlotsPanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])

    def test_events_panel_shows_pack_evidence_and_negative_range(self):
        from packparser.ui.events_panel import EventsPanel

        panel = EventsPanel()
        panel.set_pack(FakePack())
        panel.set_recording(FakeMF4({"sig.a": ([0.0, 1.0], [1.0, 2.0])}))
        panel.set_offset_range(-4.0, 9.0)
        self.assertEqual(-4.0, panel.spin_offset.minimum())
        self.assertEqual(9.0, panel.spin_offset.maximum())
        panel.set_offset(0.0)
        panel.set_sync({
            "ok": True,
            "offset": 0.0,
            "confidence": 0.8,
            "method": "multi-signal cross-correlation",
            "offset_range": {"min": -4.0, "max": 9.0},
            "event_checks": {},
            "warnings": [],
        })
        self.assertIn("strong", panel.sync_status.text())
        events = [
            make_event("AEB", start=0.4, end=0.6),
            make_event("LDW", start=1.0, end=1.2),
        ]
        panel.set_events(events, 5.0)
        self.assertEqual("pack flag ×2", panel.table.item(0, 2).text())
        self.assertEqual("MF4 only · no pack flag", panel.table.item(1, 2).text())
        self.assertEqual("2", panel.table.item(0, 7).text())
        panel.close()

    def test_plots_panel_source_filter_and_maximize(self):
        from PySide6.QtCore import Qt

        from packparser.ui.plots_panel import PlotsPanel

        panel = PlotsPanel()
        panel.set_pack(FakePack())
        panel.set_context(FakeMF4({"sig.a": ([0.0, 1.0], [1.0, 2.0])}), 0.0)
        panel.source.setCurrentIndex(panel.source.findData("pack"))
        panel._apply_filter()
        for item in panel._items():
            spec = item.data(Qt.ItemDataRole.UserRole)
            if spec[0] == "mf4":
                self.assertTrue(item.isHidden())
            else:
                self.assertFalse(item.isHidden())
        panel.set_maximized(True)
        self.assertTrue(panel.is_maximized())
        self.assertEqual("Restore plot", panel.btn_max.text())
        panel.set_maximized(False)
        self.assertFalse(panel.is_maximized())
        self.assertEqual("Maximize plot", panel.btn_max.text())
        panel.select_signals(["sig.a"])
        checked = [
            item.data(Qt.ItemDataRole.UserRole)
            for item in panel._items()
            if item.checkState() == Qt.CheckState.Checked
        ]
        self.assertIn(("mf4", "sig.a"), checked)
        panel.close()


class JoinedTests(unittest.TestCase):
    def test_field_at(self):
        message = {"a": {"b": [{"c": 7}, {"c": 8}]}, "x": 1}
        self.assertEqual(field_at(message, "a.b[0].c"), 7)
        self.assertEqual(field_at(message, "a.b.1.c"), 8)
        self.assertIsNone(field_at(message, "a.missing.c"))

    def test_join_table_and_csv(self):
        pack = FakePack(times=[0.0, 1.0, 2.0], speeds=[10.0, 20.0, 30.0])
        mf4 = FakeMF4({"sig.a": ([0.0, 1.0, 2.0, 3.0], [1.0, 2.0, 3.0, 4.0])})
        table = join_table(
            pack, mf4, offset=1.0, signals=["sig.a"],
            pack_channels=[("odometry", "speed")], limit=10,
        )
        self.assertEqual(table["headers"][0], "frame")
        self.assertIn("sig.a", table["headers"])
        self.assertIn("pack odometry.speed", table["headers"])
        self.assertEqual(table["rows"][0][0], "0")
        self.assertEqual(table["rows"][0][2], "1")       # mf4 time
        self.assertEqual(table["rows"][0][3], "10")      # pack speed
        self.assertEqual(table["rows"][0][6], "10")      # decoded channel speed
        self.assertEqual(table["rows"][0][-1], "2")      # MF4 signal at t=1
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "join.csv"
            write_join_csv(path, table)
            self.assertIn("sig.a", path.read_text())


class ExplainTests(unittest.TestCase):
    def test_frame_mapping_and_explanation(self):
        pack = FakePack(times=[0.0, 1.0, 2.0], speeds=[10.0, 20.0, 30.0])
        event = make_event(start=1.0, end=1.2)
        self.assertEqual(event_frame(pack, event, 0.0), 1)
        decision = "sm_req_safety_decision.intervention_decision"
        mf4 = FakeMF4({decision: ([0.0, 1.0, 2.0], [0.0, 1.0, 1.0])})
        result = explain_event(pack, mf4, event, 0.0,
                               {"AEB:1.00:1.20": {"reviewed": True,
                                                  "note": "verified"}})
        self.assertEqual(result["kind"], "AEB")
        self.assertEqual(result["frame"], 1)
        self.assertEqual(result["evidence"]["active_samples"], 1)
        self.assertIsNotNone(result["lead"])
        self.assertTrue(any("verified" in line for line in result["why"]))
        self.assertIn("why flagged", summary_text(result))

    def test_no_pack_or_signal(self):
        event = make_event()
        result = explain_event(None, None, event)
        self.assertEqual(result["kind"], "AEB")
        self.assertEqual(result["frame"], None)
        self.assertTrue(result["why"])


class ReportTests(unittest.TestCase):
    def test_render_and_export(self):
        pack = FakePack(times=[0.0, 1.0, 2.0], speeds=[10.0, 20.0, 30.0])
        pack.frames = [FakeFrame(b"\xff\xd8jpeg"), FakeFrame(b"\xff\xd8jpeg"),
                       FakeFrame(b"\xff\xd8jpeg")]
        event = make_event(start=1.0, end=1.2)
        html = render_html_report(pack, None, [event], max_images=1)
        self.assertIn("Event report", html)
        self.assertIn("data:image/jpeg;base64,", html)
        self.assertIn("AEB", html)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "report.html"
            manifest = export_html_report(pack, None, [event], path)
            self.assertEqual(manifest["events"], 1)
            self.assertTrue(path.exists())
            self.assertGreater(manifest["bytes"], 100)


class PackIndexTests(unittest.TestCase):
    def test_save_load_and_invalidate(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp) / "cache"
            pack = Path(tmp) / "one.pack"
            pack.write_bytes(b"DATA" * 32)
            records = [
                container.Record(8, 1, 4, container.KIND_JPEG),
                container.Record(12, 2, 8, container.KIND_PROTO),
            ]
            data = container.PackData(path=pack, size=pack.stat().st_size,
                                      magic=0x1234, records=records)
            target = pack_index.save(pack, data, directory=directory)
            self.assertIsNotNone(target)
            self.assertTrue(target.exists())
            loaded = pack_index.load(pack, directory=directory)
            self.assertIsNotNone(loaded)
            self.assertEqual(len(loaded.records), 2)
            self.assertEqual(loaded.magic, 0x1234)
            self.assertEqual(loaded.records[0].payload, b"")

            pack.write_bytes(b"MORE" * 32)
            os.utime(pack, ns=(pack.stat().st_atime_ns,
                               pack.stat().st_mtime_ns + 10_000_000))
            self.assertIsNone(pack_index.load(pack, directory=directory))
            self.assertEqual(pack_index.clear(directory=directory), 1)


class BatchTests(unittest.TestCase):
    def test_batch_detect_and_csv(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "a.pack").write_bytes(b"x")
            (folder / "b.pack").write_bytes(b"x")
            out = folder / "events.csv"
            with patch("packparser.batch.open_pack", return_value=FakePack()):
                result = batch_detect(folder, mf4=None, out_csv=out, limit=10)
            self.assertEqual(result["packs"], 2)
            self.assertEqual(result["events"], 2)
            self.assertTrue(out.exists())
            text = out.read_text()
            self.assertIn("pack,kind,start", text)
            self.assertIn("AEB", text)

    def test_find_mf4_for_pack(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "record.MF4").write_bytes(b"x")
            (folder / "other.MF4").write_bytes(b"x")
            pack = folder / "record.pack"
            pack.write_bytes(b"x")
            self.assertEqual(find_mf4_for_pack(pack).name, "record.MF4")
            self.assertIsNone(find_mf4_for_pack(folder / "missing.pack",
                                               folder / "no-such-dir"))


if __name__ == "__main__":
    unittest.main()
