"""Camera border for FCW / AEB and click-to-play on the camera image."""

from __future__ import annotations

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPointF, Qt  # noqa: E402
from PySide6.QtGui import QColor, QImage  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from packparser.ui.viewer import ALERT_COLORS, ImageCanvas  # noqa: E402


def _canvas() -> ImageCanvas:
    canvas = ImageCanvas()
    canvas.resize(640, 360)
    image = QImage(456, 234, QImage.Format.Format_RGB32)
    image.fill(QColor("#404040"))
    from PySide6.QtGui import QPixmap

    canvas._pix = QPixmap.fromImage(image)
    canvas.show()
    return canvas


class CameraAlertTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_aeb_is_a_steady_red_border(self):
        canvas = _canvas()
        canvas.set_alert("AEB")
        self.assertFalse(canvas._pulse_timer.isActive())
        image = canvas.grab().toImage()
        self.app.processEvents()
        x, y = int(canvas._ox), int(canvas._oy) + 60
        self.assertEqual(ALERT_COLORS["AEB"], image.pixelColor(x, y).name())
        self.assertNotEqual(ALERT_COLORS["AEB"], image.pixelColor(x + 2, y).name())  # 1 px

    def test_fcw_pulses_and_clears(self):
        canvas = _canvas()
        canvas.set_alert("fcw")
        self.assertEqual("FCW", canvas.alert)
        self.assertTrue(canvas._pulse_timer.isActive())
        canvas.set_alert(None)
        self.assertIsNone(canvas.alert)
        self.assertFalse(canvas._pulse_timer.isActive())
        canvas.set_alert("LDW")  # not a camera-border event
        self.assertIsNone(canvas.alert)

    def test_click_toggles_play_but_double_click_does_not(self):
        canvas = _canvas()
        canvas.grab()
        hits = []
        canvas.playToggleRequested.connect(lambda: hits.append(1))
        pos = QPointF(200, 120).toPoint()
        QTest.mouseClick(canvas, Qt.MouseButton.LeftButton, pos=pos)
        QTest.qWait(self.app.doubleClickInterval() + 80)
        self.assertEqual(1, len(hits))
        QTest.mouseDClick(canvas, Qt.MouseButton.LeftButton, pos=pos)
        QTest.qWait(self.app.doubleClickInterval() + 80)
        self.assertEqual(1, len(hits))


if __name__ == "__main__":
    unittest.main()
