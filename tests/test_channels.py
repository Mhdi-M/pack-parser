"""Channel payload flattening used by the CAN tab and the agent tools."""

import unittest

from packparser.channels import flatten_values, format_scalar


class FormatScalarTests(unittest.TestCase):
    def test_numbers(self):
        self.assertEqual(format_scalar(0), "0")
        self.assertEqual(format_scalar(1.5), "1.5")
        self.assertEqual(format_scalar(0.0), "0")
        self.assertEqual(format_scalar(0.1234567), "0.123457")
        self.assertEqual(format_scalar(1e-7), "1e-07")

    def test_other_types(self):
        self.assertEqual(format_scalar(None), "-")
        self.assertEqual(format_scalar(True), "true")
        self.assertEqual(format_scalar(False), "false")
        self.assertEqual(format_scalar(b"abc\x00"), "abc")


class FlattenValuesTests(unittest.TestCase):
    def test_nested_dicts_become_dotted_paths(self):
        rows = dict(flatten_values({"world": {"position": {"x": 1.5, "y": -2}}}))
        self.assertEqual(rows["world.position.x"], "1.5")
        self.assertEqual(rows["world.position.y"], "-2")

    def test_arrays_of_objects_are_summarised_and_expanded(self):
        message = {"objects": [{"id": 3, "conf": 8}, {"id": 4, "conf": 9}]}
        rows = dict(flatten_values(message))
        self.assertEqual(rows["objects"], "[2 items]")
        self.assertEqual(rows["objects[0].id"], "3")
        self.assertEqual(rows["objects[1].conf"], "9")

    def test_scalar_arrays_are_joined(self):
        rows = dict(flatten_values({"vec": [1.0, 2.0, 3.0], "empty": []}))
        self.assertEqual(rows["vec"], "1, 2, 3")
        self.assertEqual(rows["empty"], "[]")

    def test_limit_adds_a_truncation_row(self):
        message = {f"k{index}": index for index in range(20)}
        rows = flatten_values(message, limit=5)
        self.assertEqual(len(rows), 6)
        self.assertEqual(rows[-1][0], "...")
        self.assertIn("truncated", rows[-1][1])

    def test_prefix_is_applied(self):
        rows = dict(flatten_values({"speed": 2.5}, prefix="odometry"))
        self.assertEqual(rows["odometry.speed"], "2.5")


if __name__ == "__main__":
    unittest.main()
