"""The camera clock shared by pack frames and MF4 as a third sync clue."""

from __future__ import annotations

import unittest

import numpy as np

from packparser.sync import (
    CAMERA_CLOCK_CHANNEL,
    CAMERA_PIPELINE_S,
    camera_clock,
)


class FakePack:
    """Frames every 40 ms whose camera clock starts at ``start_s``."""

    def __init__(self, start_s: float, frames: int = 500):
        self._clocks = [int(round((start_s + 0.04 * i) * 1e6)) for i in range(frames)]

    def frame_clocks(self):
        return self._clocks


class FakeMdf:
    """Logs the camera clock (ms) of the image fusion used, ``lag_s`` after
    capture; MF4 time zero is camera time ``mf4_zero_s``."""

    def __init__(self, mf4_zero_s: float, lag_s: float = 0.15, span_s: float = 40.0):
        self.t = np.arange(0.05, span_s, 0.05)
        self.v = (self.t + mf4_zero_s - lag_s) * 1000.0

    def signal_names(self):
        return [CAMERA_CLOCK_CHANNEL]

    def signal(self, name):
        assert name == CAMERA_CLOCK_CHANNEL
        return self.t, self.v


class CameraClockTests(unittest.TestCase):
    def test_offset_from_shared_clock(self):
        # pack starts at camera 105 s, MF4 time 0 = camera 100 s, fusion logs
        # the image 0.15 s after capture -> image offset 5.15 s
        result = camera_clock(FakePack(105.0), FakeMdf(100.0))
        self.assertEqual("overlap", result["status"])
        self.assertAlmostEqual(result["image_offset_s"], 5.15, delta=0.01)
        self.assertAlmostEqual(result["expected_offset_s"], 5.15 + CAMERA_PIPELINE_S, delta=0.01)
        self.assertEqual(result["frames"], result["frames_matched"])

    def test_camera_restart_proves_different_recordings(self):
        # the reference mismatch: pack frames at 104-145 s, MF4 at 819-843 s
        result = camera_clock(FakePack(104.1, frames=1000), FakeMdf(819.0, span_s=24.0))
        self.assertEqual("no-overlap", result["status"])
        self.assertNotIn("image_offset_s", result)

    def test_missing_channel_gives_none(self):
        mdf = FakeMdf(100.0)
        mdf.signal_names = lambda: []
        self.assertIsNone(camera_clock(FakePack(105.0), mdf))


if __name__ == "__main__":
    unittest.main()
