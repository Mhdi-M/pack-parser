"""MF4 support: signals, object boxes, event detection and event export."""

import os
import sys
import tempfile
import unittest
from pathlib import Path

from packparser.pack import open_pack

try:
    from test_container import build_pack
except ImportError:  # when run as tests.test_mf4 rather than via discovery
    sys.path.insert(0, str(Path(__file__).parent))
    from test_container import build_pack

try:
    import numpy as np
    import asammdf
except ImportError:  # pragma: no cover - optional dependency
    asammdf = None
    np = None

REAL_MF4 = Path(os.environ.get("MF4_SAMPLE", r"D:\Recorder_2026-09-08_08-40-37.MF4"))
REAL_PACK = Path(os.environ.get("PACK_SAMPLE", r"D:\ADAS_20260908-084810_942_0.pack"))


def build_mf4(path: Path) -> None:
    """A 4 s recording with one car box and an AEB pulse from 1.0 s to 2.0 s."""
    t = np.round(np.arange(0.0, 4.01, 0.1), 3)
    mdf = asammdf.MDF(version="4.10")
    signals = []

    def add(name, values, unit=""):
        signals.append(
            asammdf.Signal(np.asarray(values), t, name=name, unit=unit)
        )

    add("fusion_int_time.system_timestamp", (t * 1e6).astype("uint64"), "us")
    add("sm_pro_state_machine_can_out.aeb_aeb_act",
        (np.logical_and(t >= 1.0, t <= 2.0)).astype("uint8"))
    add("fusion_pro_object_list.objects._0_.attribute.classification",
        np.full(len(t), 1, dtype="uint8"))
    add("fusion_pro_object_list.objects._0_.geometry.length", np.full(len(t), 4.6))
    add("fusion_pro_object_list.objects._0_.geometry.width", np.full(len(t), 1.82))
    add("fusion_pro_object_list.objects._0_.kinematic.dist_x.value", np.full(len(t), 17.0))
    add("fusion_pro_object_list.objects._0_.kinematic.dist_y.value", np.full(len(t), 0.5))
    add("fusion_pro_object_list.objects._0_.kinematic.heading.value", np.zeros(len(t)))
    add("fusion_pro_object_list.objects._0_.general.id", np.full(len(t), 11, dtype="uint16"))
    for k, (px, py) in enumerate([(2.3, 0.91), (2.3, -0.91), (-2.3, -0.91), (-2.3, 0.91)]):
        add(f"fusion_pro_object_list.objects._0_.geometry.shape_points._{k}_.pos_x",
            np.full(len(t), px))
        add(f"fusion_pro_object_list.objects._0_.geometry.shape_points._{k}_.pos_y",
            np.full(len(t), py))

    # ego motion
    add("sm_req_ego_motion.velocity.x.value", np.full(len(t), 5.0), "m/s")
    # lane boundaries: left at +1.75 m, right at -1.75 m, both with a little curvature
    for side, c0, conf, end in (("left_boundary", 1.75, 90.0, 40.0),
                                ("right_boundary", -1.75, 80.0, 30.0)):
        root = f"sm_req_ldw_lane_model.{side}"
        add(f"{root}.poly_line.c0", np.full(len(t), c0), "m")
        add(f"{root}.poly_line.c1", np.full(len(t), 0.01))
        add(f"{root}.poly_line.c2", np.full(len(t), 1e-4))
        add(f"{root}.poly_line.c3", np.zeros(len(t)))
        add(f"{root}.confidence", np.full(len(t), conf))
        add(f"{root}.general.long_start_dist", np.zeros(len(t)))
        add(f"{root}.general.long_end_dist", np.full(len(t), end))

    mdf.append(signals, common_timebase=True)
    mdf.save(str(path), overwrite=True)
    mdf.close()


@unittest.skipIf(asammdf is None, "asammdf is not installed")
class SyntheticMf4Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.TemporaryDirectory()
        cls.path = Path(cls.dir.name) / "sample.mf4"
        build_mf4(cls.path)
        from packparser.mf4 import MdfRecording

        cls.mf4 = MdfRecording(cls.path)

    @classmethod
    def tearDownClass(cls):
        cls.mf4.close()
        cls.dir.cleanup()

    def test_summary(self):
        s = self.mf4.summary()
        self.assertIn("sample.mf4", s["path"])
        self.assertGreaterEqual(s["channels"], 15)
        self.assertAlmostEqual(s["duration"], 4.0, places=3)

    def test_signal_search(self):
        self.assertEqual(self.mf4.signal_names("aeb"), [
            "sm_pro_state_machine_can_out.aeb_aeb_act"
        ])
        self.assertGreaterEqual(len(self.mf4.signal_names()), 15)

    def test_objects_at(self):
        boxes = self.mf4.objects_at(1.5)
        self.assertEqual(len(boxes), 1)
        box = boxes[0]
        self.assertEqual(box.object_id, 11)
        self.assertEqual(box.label, "car #11")
        self.assertAlmostEqual(box.length, 4.6, places=3)
        self.assertAlmostEqual(box.width, 1.82, places=3)
        self.assertAlmostEqual(box.distance, 17.007, places=2)
        outline = box.outline()
        self.assertEqual(len(outline), 4)
        xs = sorted(x for x, _ in outline)
        self.assertAlmostEqual(xs[0], 17.0 - 2.3, places=3)
        self.assertAlmostEqual(xs[-1], 17.0 + 2.3, places=3)

    def test_detect_events(self):
        events = self.mf4.detect_events(["AEB"])
        self.assertEqual(len(events), 1)
        event = events[0]
        self.assertEqual(event.kind, "AEB")
        self.assertAlmostEqual(event.start, 1.0, places=2)
        self.assertAlmostEqual(event.end, 2.0, places=2)
        self.assertAlmostEqual(event.duration, 1.0, places=2)

    def test_snapshot(self):
        snap = self.mf4.snapshot(1.5)
        self.assertEqual(snap["sm_pro_state_machine_can_out.aeb_aeb_act"], 1)
        self.assertAlmostEqual(
            snap["fusion_pro_object_list.objects._0_.geometry.length"], 4.6
        )

    def test_ego_at(self):
        ego = self.mf4.ego_at(1.5)
        self.assertAlmostEqual(ego["speed_mps"], 5.0, places=3)
        self.assertAlmostEqual(ego["speed_kph"], 18.0, places=1)

    def test_lanes_at_and_margins(self):
        lanes = self.mf4.lanes_at(1.5)
        self.assertEqual({lane["side"] for lane in lanes}, {"left", "right"})
        for lane in lanes:
            self.assertGreaterEqual(len(lane["points"]), 2)
            # sampled points follow the polynomial
            x, y = lane["points"][1]
            expected = lane["c0"] + 0.01 * x + 1e-4 * x * x
            self.assertAlmostEqual(y, expected, places=6)
        right = next(lane for lane in lanes if lane["side"] == "right")
        self.assertLessEqual(right["points"][-1][0], 30.0)
        margins = self.mf4.lane_margins(lanes)
        self.assertAlmostEqual(margins["left_m"], 0.85, places=2)
        self.assertAlmostEqual(margins["right_m"], 0.85, places=2)

    def test_active_events(self):
        self.assertTrue(self.mf4.active_events(1.5)["AEB"])
        self.assertFalse(self.mf4.active_events(3.0)["AEB"])
        windows = self.mf4.event_windows()
        self.assertEqual(len(windows["AEB"]), 1)
        self.assertEqual(windows["FCW"], [])

    def test_units_are_captured(self):
        self.assertAlmostEqual(
            self.mf4.value_at("sm_req_ego_motion.velocity.x.value", 1.5), 5.0
        )
        self.assertEqual(
            self.mf4.unit("sm_req_ego_motion.velocity.x.value"), "m/s"
        )


@unittest.skipIf(asammdf is None, "asammdf is not installed")
class EventExportTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        root = Path(self.dir.name)
        self.pack_path = root / "sample.pack"
        self.pack_path.write_bytes(build_pack())
        self.mf4_path = root / "sample.mf4"
        build_mf4(self.mf4_path)
        self.out = root / "events"

    def tearDown(self):
        self.dir.cleanup()

    def test_export_writes_frames_signals_and_objects(self):
        from packparser.event_export import export_events
        from packparser.mf4 import MdfRecording

        pack = open_pack(self.pack_path)
        mf4 = MdfRecording(self.mf4_path)
        try:
            events = mf4.detect_events(["AEB"])
            manifest = export_events(
                pack, mf4, events, self.out, offset=0.9, pre=1.0, post=0.5
            )
            self.assertEqual(len(manifest["events"]), 1)
            entry = manifest["events"][0]
            self.assertEqual(entry["kind"], "AEB")
            self.assertEqual(entry["frames"], 2)
            folder = Path(entry["folder"])
            self.assertTrue((folder / "frames" / "frame_00000.jpg").exists())
            self.assertTrue((folder / "frames" / "frame_00001.jpg").exists())
            self.assertTrue((folder / "signals.csv").exists())
            self.assertTrue((folder / "objects.csv").exists())
            self.assertTrue((folder / "frames.csv").exists())
            self.assertTrue((folder / "event.json").exists())
            self.assertTrue((self.out / "events_manifest.json").exists())

            objects = (folder / "objects.csv").read_text(encoding="utf-8").splitlines()
            self.assertIn("car #11", objects[1])
            signals = (folder / "signals.csv").read_text(encoding="utf-8")
            self.assertIn("sm_pro_state_machine_can_out.aeb_aeb_act", signals)
        finally:
            mf4.close()

    def test_window_without_frames_is_reported(self):
        from packparser.event_export import export_events
        from packparser.mf4 import MdfRecording

        pack = open_pack(self.pack_path)
        mf4 = MdfRecording(self.mf4_path)
        try:
            events = mf4.detect_events(["AEB"])
            manifest = export_events(
                pack, mf4, events, self.out, offset=50.0, pre=0.1, post=0.1
            )
            self.assertEqual(manifest["events"][0]["frames"], 0)
        finally:
            mf4.close()


class PackTimingTests(unittest.TestCase):
    def test_synthetic_pack_falls_back_to_assumed_rate(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "sample.pack"
            path.write_bytes(build_pack())
            pack = open_pack(path)
            times = pack.frame_times()
            self.assertEqual(times, [0.0, 0.04])
            self.assertAlmostEqual(pack.fps(), 25.0, places=2)

    @unittest.skipUnless(REAL_PACK.exists(), f"sample pack not found: {REAL_PACK}")
    def test_real_pack_timing(self):
        pack = open_pack(REAL_PACK)
        times = pack.frame_times()
        self.assertEqual(len(times), len(pack.frames))
        self.assertEqual(times[0], 0.0)      # the header bundle doubles as frame 0
        self.assertAlmostEqual(pack.fps(), 25.0, delta=0.5)
        self.assertAlmostEqual(pack.duration(), 12.49, delta=0.15)

        # Everything below is decoded from the pack itself, no MF4 involved.
        self.assertIn("vehicle_result", pack.channel_names())
        boxes = pack.objects_at(0)
        self.assertTrue(boxes)
        self.assertTrue(any(box.pixel_size for box in boxes))
        self.assertTrue(pack.lanes_at(0))
        self.assertGreater(pack.ego_at(0).get("speed_kph", 0.0), 0.0)
        self.assertGreater(pack.event_counts()["AEB"], 0)


@unittest.skipUnless(
    asammdf is not None and REAL_MF4.exists() and REAL_PACK.exists(),
    "reference MF4/pack not available",
)
class RealMf4Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from packparser.mf4 import MdfRecording

        cls.mf4 = MdfRecording(REAL_MF4)

    @classmethod
    def tearDownClass(cls):
        cls.mf4.close()

    def test_reads_the_full_recording(self):
        self.assertGreater(len(self.mf4.signal_names()), 5000)
        self.assertGreater(self.mf4.duration(), 80)

    def test_known_object(self):
        boxes = self.mf4.objects_at(26.7)
        labels = {b.label for b in boxes}
        self.assertIn("car #11", labels)
        for box in boxes:
            self.assertGreater(box.length, 0)
            self.assertGreater(box.width, 0)

    def test_reference_events(self):
        events = self.mf4.detect_events(["AEB", "FCW"])
        kinds = {e.kind for e in events}
        self.assertIn("AEB", kinds)
        self.assertIn("FCW", kinds)


if __name__ == "__main__":
    unittest.main()
