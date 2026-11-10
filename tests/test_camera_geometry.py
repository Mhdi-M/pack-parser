"""Camera overlay geometry: the preview is the perception crop scaled 1/4.

The recorded JPEG is 464 px wide, but the ``image`` channel reports a 456 px
image with a 464 px stride; the last 8 columns are padding.  Boxes must be
mapped with one uniform scale onto the 456 x 234 valid region.
"""

from __future__ import annotations

import os
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from packparser.objects import boxes_from_obstacles
from packparser.pack import Pack


class FakeGeometryPack:
    """Just enough of :class:`Pack` for the geometry methods."""

    _source_size = None

    def __init__(self, image=None, runtime=None):
        self.frames = [object()]
        self._image = image
        self._runtime = runtime

    def decode_channel(self, index, name):
        if name == "image":
            return self._image
        if name == "runtime_env":
            return self._runtime
        return None

    preview_valid_size = Pack.preview_valid_size
    source_image_size = Pack.source_image_size


class CameraGeometryTests(unittest.TestCase):
    def test_valid_preview_and_uniform_quarter_scale(self):
        pack = FakeGeometryPack(
            image={"width": 456, "height": 234, "step": 464},
            runtime={"crop_area": {"st_w": 0, "st_h": 0, "ed_w": 1824, "ed_h": 940}},
        )
        self.assertEqual((456, 234), pack.preview_valid_size())
        self.assertEqual((1824.0, 936.0), pack.source_image_size())

    def test_without_image_channel_the_crop_is_used(self):
        pack = FakeGeometryPack(
            image=None,
            runtime={"crop_area": {"st_w": 0, "st_h": 0, "ed_w": 1824, "ed_h": 940}},
        )
        self.assertIsNone(pack.preview_valid_size())
        self.assertEqual((1824.0, 940.0), pack.source_image_size())

    def test_box_maps_to_quarter_scale_preview_pixels(self):
        message = {"obstacle": [{
            "id": 5, "type": 1, "conf": 9.0,
            "img_info": {"rect": {"left": 800.0, "top": 400.0,
                                  "right": 1000.0, "bottom": 560.0}},
            "world_info": {"position": {"x": 20.0, "y": 0.0},
                           "length": 4.5, "width": 1.8, "height": 1.5},
        }]}
        box = boxes_from_obstacles(message, "vehicle_result", source_size=(1824.0, 936.0))[0]
        left, top, right, bottom = box.norm_rect
        # In the 456 x 234 preview the box is exactly the source rect / 4.
        self.assertAlmostEqual(left * 456, 200.0)
        self.assertAlmostEqual(right * 456, 250.0)
        self.assertAlmostEqual(top * 234, 100.0)
        self.assertAlmostEqual(bottom * 234, 140.0)

    def test_canvas_hides_the_padding_columns(self):
        from PySide6.QtCore import QBuffer, QByteArray, QIODevice
        from PySide6.QtGui import QColor, QImage
        from PySide6.QtWidgets import QApplication

        from packparser.ui.viewer import ImageCanvas

        QApplication.instance() or QApplication([])
        image = QImage(464, 234, QImage.Format.Format_RGB32)
        image.fill(QColor("#808080"))
        data = QByteArray()
        buffer = QBuffer(data)
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        image.save(buffer, "JPG")
        canvas = ImageCanvas()
        canvas.set_valid_size((456, 234))
        self.assertTrue(canvas.set_jpeg(bytes(data)))
        self.assertEqual(456, canvas._pix.width())
        self.assertEqual(234, canvas._pix.height())

    @unittest.skipUnless(
        Path(os.environ.get("PACK_SAMPLE", r"D:\Pack MF4s files\20260910-110008-CCRS-veh2-2ton-40kph\ADAS_20260910-110103_209_0.pack")).exists(),
        "reference pack not available",
    )
    def test_reference_pack_geometry(self):
        from packparser.pack import open_pack

        path = os.environ.get(
            "PACK_SAMPLE",
            r"D:\Pack MF4s files\20260910-110008-CCRS-veh2-2ton-40kph\ADAS_20260910-110103_209_0.pack",
        )
        pack = open_pack(path)
        self.assertEqual((456, 234), pack.preview_valid_size())
        self.assertEqual((1824.0, 936.0), pack.source_image_size())
        boxes = [b for b in pack.objects_at(680) if b.object_id == 569]
        self.assertTrue(boxes)
        left, top, right, bottom = boxes[0].rect
        nl, nt, nr, nb = boxes[0].norm_rect
        self.assertAlmostEqual(nl * 456, left / 4.0, places=3)
        self.assertAlmostEqual(nb * 234, bottom / 4.0, places=3)


if __name__ == "__main__":
    unittest.main()
