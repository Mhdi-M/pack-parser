"""Traffic signs from the raw detector: side and grouping into sightings."""

from __future__ import annotations

import unittest

from packparser.signs import sign_side, traffic_sign_review


class FakePack:
    def __init__(self, per_frame: dict[int, list[dict]], frames: int = 60):
        self.frames = [None] * frames
        self._signs = per_frame

    def frame_times(self):
        return [i * 0.04 for i in range(len(self.frames))]

    def signs_at(self, index):
        return self._signs.get(index, [])


def _sign(kind, left, top, right, bottom):
    norm = (left, top, right, bottom)
    return {"kind": kind, "norm_rect": norm, "side": sign_side(norm),
            "width_px": (right - left) * 1824, "height_px": (bottom - top) * 936,
            "x_pct": 50 * (left + right), "y_pct": 50 * (top + bottom)}


class SignTests(unittest.TestCase):
    def test_side(self):
        self.assertEqual("top", sign_side((0.60, 0.10, 0.66, 0.18)))   # overhead gantry
        self.assertEqual("right", sign_side((0.68, 0.35, 0.72, 0.43)))
        self.assertEqual("left", sign_side((0.30, 0.40, 0.36, 0.48)))

    def test_detections_group_into_sightings(self):
        frames = {i: [_sign("Traffic sign", 0.68 + 0.002 * i, 0.38, 0.70 + 0.002 * i, 0.42)]
                  for i in range(10, 20)}
        frames[40] = [_sign("Traffic sign", 0.30, 0.40, 0.33, 0.45)]  # a second sign, left
        frames[15].append(_sign("Traffic light", 0.50, 0.10, 0.51, 0.14))
        result = traffic_sign_review(FakePack(frames))
        self.assertEqual(12, result["detections"])
        kinds = [(s["kind"], s["side"], s["first_frame"], s["last_frame"]) for s in result["sightings"]]
        self.assertIn(("Traffic sign", "right", 10, 19), kinds)
        self.assertIn(("Traffic sign", "left", 40, 40), kinds)
        self.assertIn(("Traffic light", "top", 15, 15), kinds)
        self.assertEqual({"left": 1, "right": 1, "top": 1}, result["by_side"])


if __name__ == "__main__":
    unittest.main()
