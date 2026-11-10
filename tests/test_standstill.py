"""Standstill transitions as a second synchronisation clue."""

from __future__ import annotations

import unittest

import numpy as np

from packparser.sync import (
    STANDSTILL_TOLERANCE_S,
    _anchor_on_standstill,
    standstill_check,
    standstill_edges,
)


def drive(t, stop_at=8.0, start_at=12.0, cruise=30.0):
    """Cruise, brake to a stop, wait, move off again (km/h)."""
    v = np.full_like(t, cruise)
    braking = (t >= stop_at - 3) & (t < stop_at)
    v[braking] = cruise * (stop_at - t[braking]) / 3
    v[(t >= stop_at) & (t < start_at)] = 0.0
    moving_off = t >= start_at
    v[moving_off] = np.minimum(cruise, 10.0 * (t[moving_off] - start_at))
    return v


class StandstillTests(unittest.TestCase):
    def test_edges_are_interpolated_at_half_a_kmh(self):
        t = np.arange(0, 20, 0.04)
        edges = standstill_edges(t, drive(t))
        self.assertEqual(["stop", "start"], [kind for kind, _ in edges])
        self.assertAlmostEqual(edges[0][1], 8.0 - 0.5 / 10.0, delta=0.02)   # 10 km/h per s braking
        self.assertAlmostEqual(edges[1][1], 12.05, delta=0.02)

    def test_noise_around_zero_is_ignored(self):
        t = np.arange(0, 10, 0.04)
        v = np.where(t < 5, 30.0, 0.0) + np.where(t >= 5, 0.4 * np.sin(t * 20), 0.0)
        self.assertEqual(1, len(standstill_edges(t, np.abs(v))))

    def test_check_confirms_and_rejects(self):
        t = np.arange(0, 20, 0.04)
        pack = standstill_edges(t, drive(t))
        mf4 = standstill_edges(t + 5.0, drive(t))  # MF4 clock 5 s ahead
        ok = standstill_check(pack, mf4, 5.0)
        self.assertEqual("confirmed", ok["status"])
        self.assertEqual(2, len(ok["matched"]))
        self.assertAlmostEqual(ok["bias_free_residual_s"], 0.0, places=2)
        off = standstill_check(pack, mf4, 5.0 + STANDSTILL_TOLERANCE_S + 0.3)
        self.assertEqual("disagree", off["status"])
        self.assertEqual("unavailable", standstill_check([], mf4, 5.0)["status"])

    def test_anchor_picks_the_offset_supported_by_transitions(self):
        t = np.arange(0, 20, 0.04)
        pv = drive(t)
        mt = np.arange(0, 40, 0.05)
        mv = drive(mt - 9.0)
        result = _anchor_on_standstill(
            t, pv, mt, mv, standstill_edges(t, pv), standstill_edges(mt, mv), 5.0
        )
        self.assertIsNotNone(result)
        self.assertAlmostEqual(result["offset"], 9.0, delta=0.05)


if __name__ == "__main__":
    unittest.main()
