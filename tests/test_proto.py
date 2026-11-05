import unittest

from packparser import proto


class VarintTests(unittest.TestCase):
    def test_parse_simple_message(self):
        # field 1 varint 150, field 2 string "hi", field 3 fixed32 1.5
        buf = b"\x08\x96\x01" + b"\x12\x05hello" + b"\x1d\x00\x00\xc0\x3f"
        fields = proto.parse(buf)
        self.assertEqual([f.number for f in fields], [1, 2, 3])
        self.assertEqual(fields[0].value, 150)
        self.assertEqual(fields[1].as_text(), "hello")
        self.assertAlmostEqual(fields[2].value, 1.5)

    def test_validate_accepts_good_and_rejects_bad(self):
        self.assertTrue(proto.validate(b"\x08\x96\x01"))
        self.assertFalse(proto.validate(b""))
        self.assertFalse(proto.validate(b"\x08"))          # truncated varint
        self.assertFalse(proto.validate(b"\x12\x05ab"))    # length overruns
        self.assertFalse(proto.validate(b"\x0b"))          # wire type 3 is invalid
        self.assertFalse(proto.validate(b"\x00\x00"))      # field number 0

    def test_validate_ignores_trailing_byte(self):
        self.assertFalse(proto.validate(b"\x08\x01\x00"))

    def test_nested_message_is_decoded(self):
        inner = b"\x08\x07"
        buf = b"\x0a" + bytes([len(inner)]) + inner
        fields = proto.parse(buf)
        self.assertIsInstance(fields[0].value, list)
        self.assertEqual(fields[0].value[0].value, 7)

    def test_bytes_that_are_not_a_message_stay_bytes(self):
        buf = b"\x0a\x03\xff\xff\xff"
        fields = proto.parse(buf)
        self.assertIsInstance(fields[0].value, bytes)

    def test_identifiers_filter(self):
        got = proto.identifiers(["camera_runtime", "Camera", "x", "boxes_3d_raw", "2bad"])
        self.assertEqual(got, ["camera_runtime", "boxes_3d_raw"])

    def test_summarise_counts_strings(self):
        fields = proto.parse(b"\x0a\x04name" + b"\x08\x01")
        s = proto.summarise(fields)
        self.assertIn("name", s.strings)
        self.assertEqual(s.fields, 2)


if __name__ == "__main__":
    unittest.main()
