import os
import struct
import tempfile
import unittest
from pathlib import Path

from packparser import container, open_pack

REAL_PACK = Path(os.environ.get("PACK_SAMPLE", r"D:\ADAS_20260908-084810_942_0.pack"))

JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 64 + b"\xff\xd9"
PROTO = b"\x08\x01\x12\x04name\x18\x02"


def record(tag: int, payload: bytes) -> bytes:
    return struct.pack("<II", tag, len(payload)) + payload


def build_pack() -> bytes:
    return b"".join([
        record(786, PROTO),            # recording header
        record(61000, JPEG),           # frame 0 image
        record(61100, PROTO),          # frame 1 message
        record(61101, b"\xde\xad\xbe\xef" * 4),  # opaque block (no valid record)
        record(61102, JPEG),           # frame 1 image
    ])


class SyntheticPackTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = Path(self.dir.name) / "sample.pack"
        self.path.write_bytes(build_pack())

    def tearDown(self):
        self.dir.cleanup()

    def test_scan_finds_images_messages_and_gap(self):
        data = container.read_pack(self.path)
        kinds = [r.kind for r in data.records]
        self.assertEqual(kinds.count(container.KIND_JPEG), 2)
        self.assertEqual(kinds.count(container.KIND_PROTO), 2)
        self.assertGreaterEqual(kinds.count(container.KIND_GAP), 1)

    def test_images_are_exact(self):
        data = container.read_pack(self.path)
        for img in data.images:
            self.assertTrue(img.payload.startswith(b"\xff\xd8\xff"))
            self.assertTrue(img.payload.endswith(b"\xff\xd9"))
            self.assertEqual(len(img.payload), img.length)

    def test_pack_pairs_frames(self):
        pack = open_pack(self.path)
        self.assertEqual(len(pack.frames), 2)
        self.assertIsNotNone(pack.frames[0].image)
        self.assertIsNotNone(pack.frames[1].message)
        self.assertIsNotNone(pack.frames[1].image)
        self.assertIsNone(pack.image_size(0))  # synthetic header has no SOF segment

    def test_summary_and_channels(self):
        pack = open_pack(self.path)
        s = pack.summary()
        self.assertEqual(s["frames"], 2)
        self.assertEqual(s["magic"], 786)
        names = [c.name for c in pack.channels()]
        self.assertIn("name", names)

    def test_export_writes_files(self):
        from packparser import export as exporter

        pack = open_pack(self.path)
        out = Path(self.dir.name) / "out"
        manifest = exporter.export(pack, out, ["camera", "messages"])
        self.assertTrue((out / "camera" / "frame_00000.jpg").exists())
        self.assertTrue((out / "manifest.json").exists())
        self.assertEqual(manifest["written"]["frames"], 2)

    def test_search(self):
        pack = open_pack(self.path)
        hits = pack.search("name")
        self.assertTrue(hits)

    def test_validation_accepts_a_clean_synthetic_pack(self):
        pack = open_pack(self.path)
        report = pack.validation()
        self.assertTrue(report["ok"], report["problems"])
        self.assertEqual(2, report["frames"])
        self.assertEqual(report["jpeg_records"], 2)
        self.assertIn("fps", report)

    def test_validation_flags_a_broken_jpeg(self):
        payload = b"\xff\xd8\xff" + b"\x00" * 20  # no EOI marker
        data = container.PackData(path=self.path, size=8 + len(payload), magic=0)
        data.records.append(
            container.Record(0, 61000, len(payload), container.KIND_JPEG, payload)
        )
        report = data.validate()
        self.assertFalse(report["ok"])
        self.assertTrue(
            any("SOI/EOI" in problem for problem in report["problems"]),
            report["problems"],
        )


@unittest.skipUnless(REAL_PACK.exists(), f"sample pack not found: {REAL_PACK}")
class RealPackTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pack = open_pack(REAL_PACK)

    def test_recovers_hundreds_of_camera_frames(self):
        self.assertGreater(len(self.pack.frames), 300)
        self.assertGreater(len(self.pack.data.images), 300)

    def test_every_image_is_a_complete_jpeg(self):
        for img in self.pack.data.images:
            self.assertTrue(img.payload.startswith(b"\xff\xd8\xff"))
            self.assertTrue(img.payload.endswith(b"\xff\xd9"))

    def test_image_resolution_is_stable(self):
        sizes = {self.pack.image_size(i) for i in range(0, len(self.pack.frames), 25)}
        self.assertEqual(len(sizes), 1)
        w, h = sizes.pop()
        self.assertGreater(w, 100)
        self.assertGreater(h, 100)

    def test_channel_names_are_present(self):
        names = {c.name for c in self.pack.channels()}
        for expected in ("camera_runtime", "vehicle_result", "boxes_3d_raw"):
            self.assertIn(expected, names)

    def test_frame_has_message_and_image(self):
        frame = self.pack.frame(10)
        self.assertIsNotNone(frame.image)
        self.assertIsNotNone(frame.message)


if __name__ == "__main__":
    unittest.main()
