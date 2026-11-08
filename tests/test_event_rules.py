"""Event rules: only real interventions, no single-sample spikes or level flags."""

import unittest

import numpy as np

from packparser.mf4 import (
    EVENT_RULES,
    EVENT_SIGNALS,
    _active_mask,
    _runs,
)


class EventSignalChoiceTests(unittest.TestCase):
    def test_only_decision_signals_are_used(self):
        names = {name for candidates in EVENT_SIGNALS.values() for name in candidates}
        # Camera status words stay at a level for the whole recording; treating
        # them as triggers is what produced dozens of false activations.
        self.assertNotIn("sm_pro_state_machine_can_out.cam2_st_fcwstatus", names)
        self.assertNotIn("sm_pro_state_machine_can_out.cam2_st_ldwstatus", names)
        self.assertNotIn("sm_pro_state_machine_can_out.camera_ldw_lamp", names)
        self.assertNotIn("sm_pro_state_machine_can_out.aeb_pre_fill", names)
        self.assertIn("sm_req_safety_decision.warning_decision", names)
        self.assertIn("sm_pro_state_machine_can_out.aeb_aeb_act", names)
        self.assertIn("sm_req_lateral_decision.ldw_trigger_side", names)

    def test_every_default_signal_has_a_rule(self):
        for candidates in EVENT_SIGNALS.values():
            for name in candidates:
                self.assertIn(name, EVENT_RULES)


class ActiveMaskTests(unittest.TestCase):
    def test_greater_equal(self):
        samples = np.array([0, 1, 2, 3], dtype=np.uint8)
        self.assertEqual(
            _active_mask(samples, (">=", 1)).tolist(),
            [False, True, True, True],
        )

    def test_not_equal_handles_negative_sides(self):
        samples = np.array([-1, 0, 1], dtype=np.int8)
        self.assertEqual(
            _active_mask(samples, ("!=", 0)).tolist(),
            [True, False, True],
        )

    def test_float_default_is_half(self):
        samples = np.array([0.0, 0.4, 0.6], dtype=float)
        self.assertEqual(_active_mask(samples).tolist(), [False, False, True])

    def test_integer_default_is_non_zero(self):
        samples = np.array([0, 2], dtype=np.uint8)
        self.assertEqual(_active_mask(samples).tolist(), [False, True])


class RunWindowTests(unittest.TestCase):
    def setUp(self):
        self.ts = np.round(np.arange(0.0, 3.01, 0.1), 3)

    def mask(self, active):
        samples = np.zeros(len(self.ts), dtype=np.uint8)
        for index in active:
            samples[index] = 1
        return samples, _active_mask(samples, (">=", 1))

    def test_single_sample_spike_is_dropped(self):
        samples, mask = self.mask([5])
        self.assertEqual(_runs("AEB", "sig", self.ts, samples, mask, 0.5, 0.2, 2), [])

    def test_blip_shorter_than_min_duration_is_dropped(self):
        samples, mask = self.mask([10, 11])  # 0.1 s
        self.assertEqual(_runs("AEB", "sig", self.ts, samples, mask, 0.5, 0.2, 2), [])

    def test_short_window_is_kept(self):
        samples, mask = self.mask([10, 11, 12])  # exactly 0.2 s
        events = _runs("AEB", "sig", self.ts, samples, mask, 0.5, 0.2, 2)
        self.assertEqual(len(events), 1)
        self.assertAlmostEqual(events[0].start, 1.0, places=3)
        self.assertAlmostEqual(events[0].end, 1.2, places=3)
        self.assertEqual(events[0].samples, 3)
        self.assertEqual(events[0].source, "sig")

    def test_close_runs_are_joined(self):
        samples, mask = self.mask([0, 1, 2, 6, 7, 8])  # gap 0.4 s
        events = _runs("AEB", "sig", self.ts, samples, mask, 0.5, 0.2, 2)
        self.assertEqual(len(events), 1)
        self.assertAlmostEqual(events[0].start, 0.0, places=3)
        self.assertAlmostEqual(events[0].end, 0.8, places=3)
        self.assertEqual(events[0].samples, 6)

    def test_far_runs_stay_separate(self):
        samples, mask = self.mask([0, 1, 2, 12, 13, 14])  # gap 1.0 s
        events = _runs("AEB", "sig", self.ts, samples, mask, 0.5, 0.2, 2)
        self.assertEqual(len(events), 2)
        self.assertAlmostEqual(events[0].start, 0.0, places=3)
        self.assertAlmostEqual(events[1].start, 1.2, places=3)

    def test_payload_includes_samples(self):
        samples, mask = self.mask([10, 11, 12])
        event = _runs("FCW", "sm.warning", self.ts, samples, mask, 0.5, 0.2, 2)[0]
        data = event.to_dict()
        self.assertEqual(data["samples"], 3)
        self.assertEqual(data["source"], "sm.warning")
        self.assertEqual(data["kind"], "FCW")


if __name__ == "__main__":
    unittest.main()
