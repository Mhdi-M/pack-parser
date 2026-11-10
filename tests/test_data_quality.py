"""Regression checks for the data the viewer and exports rely on."""

from __future__ import annotations

import unittest

from packparser.channels import (
    _lanes_from_lane_lines,
    fit_homography,
    homography_residual,
    merge_ego_sources,
    project_ground,
)
from packparser.objects import PackBox, box_is_valid, dedupe_boxes


class DataQualityTests(unittest.TestCase):
    def test_invalid_placeholder_boxes_are_rejected(self):
        placeholder = PackBox(
            index=0, object_id=7, type_id=1,
            dist_x=0.0, dist_y=0.0, length=0.0, width=0.0, height=0.0,
            conf=10.0,
        )
        self.assertFalse(box_is_valid(placeholder))
        pixel_only = PackBox(
            index=0, object_id=8, type_id=6, conf=4.0,
            rect=(10.0, 10.0, 30.0, 30.0), dist_x=12.0, dist_y=0.0,
        )
        self.assertTrue(box_is_valid(pixel_only))

    def test_full_and_rear_pair_prefers_the_full_box(self):
        full = PackBox(
            index=0, object_id=11, type_id=1, channel="vehicle_result",
            conf=8.0, dist_x=20.0, length=4.8, width=1.8, height=1.5,
            rect=(100.0, 100.0, 180.0, 160.0),
        )
        rear = PackBox(
            index=0, object_id=11, type_id=0, channel="vehicle_result",
            conf=7.0, dist_x=20.0, length=4.8, width=1.8, height=1.5,
            rect=(110.0, 110.0, 190.0, 170.0),
        )
        out = dedupe_boxes([rear, full])
        self.assertEqual(1, len(out))
        self.assertEqual(1, out[0].type_id)

    def test_duplicate_lane_ids_are_drawn_once_and_extrapolation_stops(self):
        lines = [
            {"id": 1, "coeffs": [-2.0, 0.0, 0.0],
             "end_points": [{"x": 30.0, "y": -2.0}]},
            {"id": 1, "coeffs": [-2.05, 0.0, 0.0],
             "end_points": [{"x": 30.0, "y": -2.05}]},
            {"id": 2, "coeffs": [2.0, 0.0, 0.0],
             "end_points": [{"x": 24.0, "y": 2.0}]},
        ]
        lanes = _lanes_from_lane_lines(lines)
        self.assertEqual(2, len(lanes))
        self.assertEqual({"right", "left"}, {lane["side"] for lane in lanes})
        by_id = {lane["id"]: lane for lane in lanes}
        self.assertEqual(-2.0, by_id[1]["points"][0][1])
        self.assertLessEqual(max(x for x, _y in by_id[1]["points"]), 30.0)
        self.assertLessEqual(max(x for x, _y in by_id[2]["points"]), 24.0)

    def test_duplicate_lane_keeps_image_contour_for_camera_overlay(self):
        lines = [
            {
                "id": 9,
                "coeffs": [-7.3, 0.0, 0.0],
                "end_points": [{"x": 30.0, "y": -7.3}],
                "contours": [{"pts": [
                    {"x": 100.0, "y": 500.0},
                    {"x": 200.0, "y": 450.0},
                    {"x": 300.0, "y": 400.0},
                ]}],
            },
            {
                "id": 9,
                "coeffs": [-6.7, 0.0, 0.0],
                "end_points": [{"x": 30.0, "y": -6.7}],
                "contours": [],
            },
        ]
        lanes = _lanes_from_lane_lines(lines)
        self.assertEqual(1, len(lanes))
        self.assertEqual(3, len(lanes[0]["image_points"]))
        self.assertEqual((100.0, 500.0), lanes[0]["image_points"][0])

    def test_mf4_motion_keeps_pack_gear_and_speed_sign(self):
        pack_ego = {
            "speed_mps": -2.0, "speed_abs_mps": 2.0,
            "speed_kph": -7.2, "speed_abs_kph": 7.2,
            "gear": "R", "direction": "reverse", "x": 12.0, "y": -1.0,
        }
        mf4_ego = {
            "speed_mps": 2.0, "speed_abs_mps": 2.0,
            "speed_kph": 7.2, "speed_abs_kph": 7.2,
            "accel_mps2": 0.5, "yaw_rad": 0.2,
        }
        merged = merge_ego_sources(pack_ego, mf4_ego)
        self.assertEqual("R", merged["gear"])
        self.assertEqual(-2.0, merged["speed_mps"])
        self.assertEqual(2.0, merged["speed_abs_mps"])
        self.assertEqual("mf4", merged["motion_source"])
        self.assertEqual(12.0, merged["x"])

    def test_ground_homography_round_trips(self):
        world = [(10.0, -3.0), (10.0, 3.0), (20.0, -3.0),
                 (20.0, 3.0), (30.0, -3.0), (30.0, 3.0)]
        image = [(x * 20.0 + 500.0, 500.0 - y * 25.0) for x, y in world]
        h = fit_homography(world, image)
        self.assertIsNotNone(h)
        self.assertLess(homography_residual(h, world, image), 1e-6)
        u, v = project_ground(h, 20.0, 0.0)
        self.assertAlmostEqual(900.0, u, places=6)
        self.assertAlmostEqual(500.0, v, places=6)


class OdometryGearTests(unittest.TestCase):
    """The lever position (Odometry.gear) decides the direction, not the sign."""

    def _ego(self, speed, gear):
        from unittest.mock import patch

        from packparser import channels

        sample = channels.ChannelSample("odometry", b"x") if hasattr(channels, "ChannelSample") else None
        with patch.object(channels, "decode_payload",
                          lambda name, payload, *a: {"speed": speed, "gear": gear}):
            return channels.ego_from_channels({"odometry": sample})

    def test_negative_speed_in_drive_is_forward(self):
        ego = self._ego(-2.95, 4)  # GEAR_POSITION_DRIVE
        self.assertEqual("D", ego["gear"])
        self.assertEqual("forward", ego["direction"])
        self.assertAlmostEqual(2.95 * 3.6, ego["speed_kph"], places=3)
        self.assertTrue(ego["sign_corrected"])

    def test_reverse_gear_is_reverse(self):
        ego = self._ego(1.5, 2)  # GEAR_POSITION_REVERSE
        self.assertEqual("R", ego["gear"])
        self.assertLess(ego["speed_kph"], 0)

    def test_missing_gear_falls_back_to_the_sign(self):
        ego = self._ego(-1.0, None)
        self.assertEqual("R", ego["gear"])
        self.assertEqual("speed sign", ego["gear_source"])


if __name__ == "__main__":
    unittest.main()
