"""Tests for export presets, size estimation and label density."""

from __future__ import annotations

import os
import unittest
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from packparser.export import estimate_export_size, preset_channels
from packparser.ui.bev import label_ids_for_mode


class ExportPresetTests(unittest.TestCase):
    def test_presets_select_expected_groups(self):
        self.assertIn("camera", preset_channels("review"))
        self.assertIn("mf4_signals", preset_channels("mf4"))
        self.assertEqual(["objects"], preset_channels("objects"))
        self.assertEqual([], preset_channels("custom"))

    def test_new_presets_include_sync_and_summary(self):
        from packparser.export import CHANNELS, preset_info

        for group in ("synced", "summary", "mdf"):
            self.assertIn(group, CHANNELS)
        self.assertIn("synced", preset_channels("review"))
        self.assertIn("summary", preset_channels("analysis"))
        self.assertIn("mdf", preset_channels("asammdf"))
        complete = set(preset_channels("complete"))
        self.assertTrue({"camera", "synced", "summary", "mdf"} <= complete)
        ids = [entry["id"] for entry in preset_info()]
        self.assertEqual("custom", ids[0])
        self.assertTrue(all(entry["description"] for entry in preset_info()))

    def test_size_estimate_samples_without_writing(self):
        image = SimpleNamespace(length=1000)
        message = SimpleNamespace(length=500)
        opaque = SimpleNamespace(length=2000)
        frame = SimpleNamespace(image=image, message=message, opaque=opaque)
        boxes = [SimpleNamespace(uid=1), SimpleNamespace(uid=2)]
        lanes = [{"points": [(1.0, 2.0), (3.0, 4.0), (5.0, 6.0)]}]
        pack = SimpleNamespace(
            frames=[frame] * 10,
            frame=lambda index: frame,
            frame_times=lambda: [float(index) for index in range(10)],
            objects_at=lambda index: boxes,
            lanes_at=lambda index: lanes,
        )
        estimate = estimate_export_size(
            pack, ["camera", "objects", "lanes", "ego", "events", "plots", "raw"]
        )
        self.assertEqual(10, estimate["frames"])
        for key in ("camera", "objects", "lanes", "ego", "events", "plots", "raw"):
            self.assertIn(key, estimate["groups"])
            self.assertGreater(estimate["groups"][key], 0)
        self.assertEqual(sum(estimate["groups"].values()), estimate["bytes"])


class LabelDensityTests(unittest.TestCase):
    def test_modes_limit_labels_not_boxes(self):
        boxes = [
            SimpleNamespace(uid=index, object_id=index, distance=float(index))
            for index in range(10)
        ]
        self.assertEqual(10, len(label_ids_for_mode(boxes, "all")))
        nearest = label_ids_for_mode(boxes, "nearest", selected=9)
        self.assertEqual(9, len(nearest))
        self.assertIn(9, nearest)
        self.assertEqual({9}, label_ids_for_mode(boxes, "selected", selected=9))

    def test_hidden_objects_never_get_labels(self):
        boxes = [
            SimpleNamespace(uid=index, object_id=index, distance=float(index))
            for index in range(3)
        ]
        self.assertEqual({0, 2}, label_ids_for_mode(boxes, "all", hidden={1}))


if __name__ == "__main__":
    unittest.main()
