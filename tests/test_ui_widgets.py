"""UI controls that keep sections and switches from fighting each other."""

from __future__ import annotations

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtWidgets import QApplication

    from packparser.ui.timeline import TimelineStrip
    from packparser.ui.widgets import CollapsibleBox, SwitchButton
except ImportError:  # pragma: no cover - optional dependency
    QApplication = None
    TimelineStrip = None
    CollapsibleBox = None
    SwitchButton = None


@unittest.skipIf(QApplication is None, "PySide6 is not installed")
class WidgetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_switch_text_is_unambiguous(self):
        switch = SwitchButton("Boxes", checked=True)
        self.assertEqual("Boxes ON", switch.text())
        switch.setChecked(False)
        self.assertEqual("Boxes OFF", switch.text())
        # Starting off must still show a label, not an empty button.
        off = SwitchButton("Events", checked=False)
        self.assertEqual("Events OFF", off.text())

    def test_collapsible_box_only_toggles_from_its_switch(self):
        box = CollapsibleBox("Repository", "folder and version", expanded=True)
        box.resize(400, 300)
        self.assertTrue(box.is_expanded())
        self.assertTrue(box.body.isVisibleTo(box))
        self.assertEqual("▲ Hide", box.toggle.text())
        box.toggle.setChecked(False)
        self.assertFalse(box.is_expanded())
        self.assertFalse(box.body.isVisibleTo(box))
        self.assertEqual("▼ Show", box.toggle.text())
        box.set_expanded(True)
        self.assertTrue(box.is_expanded())

    def test_timeline_layers_can_be_switched_independently(self):
        strip = TimelineStrip()
        self.assertTrue(strip.show_speed)
        self.assertTrue(strip.show_events)
        strip.set_speed_visible(False)
        strip.set_events_visible(False)
        self.assertFalse(strip.show_speed)
        self.assertFalse(strip.show_events)
        # Hiding the event lanes gives the speed plot the labels' space back.
        hidden = strip._plot_rect()
        strip.set_events_visible(True)
        shown = strip._plot_rect()
        self.assertGreaterEqual(hidden.height(), shown.height())


if __name__ == "__main__":
    unittest.main()
