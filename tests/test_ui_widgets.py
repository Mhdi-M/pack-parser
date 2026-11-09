"""UI controls that keep sections and switches from fighting each other."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtWidgets import QApplication

    from packparser.ui.app import MainWindow
    from packparser.ui.note_panel import NotePanel
    from packparser.ui.timeline import TimelineStrip
    from packparser.ui.widgets import BusyOverlay, CollapsibleBox, SwitchButton
except ImportError:  # pragma: no cover - optional dependency
    QApplication = None
    MainWindow = None
    NotePanel = None
    TimelineStrip = None
    BusyOverlay = None
    CollapsibleBox = None
    SwitchButton = None


class FakeTimelinePack:
    def __init__(self):
        self.times = [0.0, 1.0, 2.0, 3.0, 4.0]

    def frame_times(self):
        return self.times

    def ego_at(self, index):
        return {"speed_kph": 10.0 + index}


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
        self.assertEqual("▲ Collapse", box.toggle.text())
        box.toggle.setChecked(False)
        self.assertFalse(box.is_expanded())
        self.assertFalse(box.body.isVisibleTo(box))
        self.assertEqual("▼ Expand", box.toggle.text())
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

    def test_timeline_colors_event_edges_when_outside_window(self):
        strip = TimelineStrip()
        strip.resize(420, 120)
        strip.set_pack(FakeTimelinePack())
        event = SimpleNamespace(kind="AEB", start=10.0, end=11.0, source="")
        # Offset 0 puts the event after the 4 s pack; the edge marker must
        # still paint the AEB red lane instead of silently dropping it.
        strip.set_events([event], offset=0.0)
        strip.set_frame(0)
        image = strip.grab().toImage()
        red = 0
        for y in range(image.height()):
            for x in range(image.width()):
                colour = image.pixelColor(x, y)
                if colour.red() > 180 and colour.green() < 120:
                    red += 1
        self.assertGreater(red, 10)

    def test_busy_overlay_spins_and_hides(self):
        overlay = BusyOverlay()
        overlay.resize(500, 320)
        overlay.show_busy("Reading test.mf4...")
        self.app.processEvents()
        self.assertTrue(overlay.is_busy())
        self.assertEqual("Reading test.mf4...", overlay.message())
        self.assertFalse(overlay.grab().isNull())
        overlay.hide_busy()
        self.assertFalse(overlay.is_busy())

    def test_note_panel_saves_to_a_chosen_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            note = NotePanel()
            pack = SimpleNamespace(path=Path(tmp) / "recording.pack")
            note.set_context(pack=pack)
            self.assertTrue(note.path_edit.text().endswith("recording.notes.md"))
            note.set_note_text("AEB triggered at 64.3 s")
            target = Path(tmp) / "reports" / "review.md"
            self.assertTrue(note.save_note(str(target)))
            self.assertEqual("AEB triggered at 64.3 s", target.read_text())
            self.assertIn("Saved", note.status.text())

    def test_news_box_collects_messages_without_floating_overlay(self):
        window = MainWindow()
        window.stack.setCurrentIndex(1)
        window.show()
        self.app.processEvents()
        window.news_panel.show_message(
            "warning", "Test warning", "This must stay inside the News tab"
        )
        self.assertEqual(1, window.news_panel.count())
        self.assertEqual("News (1)", window.bottom.tabText(5))
        window.bottom.setCurrentWidget(window.news_panel)
        self.app.processEvents()
        self.assertEqual("News", window.bottom.tabText(5))
        window.news_panel.clear_all()
        self.assertEqual(0, window.news_panel.count())
        window.close()

    def test_workbench_dock_moves_floats_and_minimizes(self):
        window = MainWindow()
        window.stack.setCurrentIndex(1)
        window.show()
        self.app.processEvents()
        self.assertTrue(window.bottom_dock.isVisible())
        window._move_bottom("left")
        self.app.processEvents()
        self.assertEqual(
            "LeftDockWidgetArea",
            window.dockWidgetArea(window.bottom_dock).name,
        )
        window._move_bottom("float")
        self.app.processEvents()
        self.assertTrue(window.bottom_dock.isFloating())
        window._move_bottom("bottom")
        self.app.processEvents()
        self.assertFalse(window.bottom_dock.isFloating())
        self.assertEqual(
            "BottomDockWidgetArea",
            window.dockWidgetArea(window.bottom_dock).name,
        )
        window._minimize_bottom()
        self.app.processEvents()
        self.assertLessEqual(window.bottom.maximumHeight(), 60)
        window._restore_layout()
        self.app.processEvents()
        self.assertEqual(170, window.bottom.minimumHeight())
        window.close()

    def test_playback_rate_and_speed_hud_position(self):
        window = MainWindow()
        self.assertEqual(1.0, window.viewer.playback_rate())
        window.viewer.set_playback_rate(2.0)
        self.assertEqual(2.0, window.viewer.playback_rate())
        self.assertEqual(20, window.viewer._playback_interval_ms())
        window.viewer.set_speed_hud(0.2, 0.8)
        self.assertAlmostEqual(0.2, window.viewer.canvas.speed_hud.x(), places=3)
        self.assertAlmostEqual(0.8, window.viewer.canvas.speed_hud.y(), places=3)
        window.viewer.canvas.set_speed_hud(-4, 9)
        self.assertAlmostEqual(0.03, window.viewer.canvas.speed_hud.x(), places=3)
        self.assertAlmostEqual(0.97, window.viewer.canvas.speed_hud.y(), places=3)
        window.close()

    def test_main_window_bars_hide_minimize_maximize_and_reopen(self):
        window = MainWindow()
        window.stack.setCurrentIndex(1)
        window.show()
        self.app.processEvents()
        self.assertTrue(window.bottom.isVisible())

        window._set_panel_visible("bottom", False)
        self.assertFalse(window.bottom.isVisible())
        self.assertFalse(window._panel_actions["bottom"].isChecked())
        window._set_panel_visible("bottom", True)
        self.assertTrue(window.bottom.isVisible())

        window._minimize_bottom()
        self.app.processEvents()
        self.assertLessEqual(window.bottom.maximumHeight(), 60)

        window._maximize_panel("bottom")
        self.app.processEvents()
        self.assertFalse(window.split.isVisible())
        self.assertGreater(window.bottom.maximumHeight(), 1000)

        window._restore_layout()
        self.app.processEvents()
        self.assertTrue(window.split.isVisible())
        # The bottom bar is freely resizable now; only the minimum is fixed.
        self.assertGreater(window.bottom.maximumHeight(), 1000)
        self.assertEqual(170, window.bottom.minimumHeight())

        window._set_tab_visible("bottom", 4, False)
        self.assertFalse(window.bottom.tabBar().isTabVisible(4))
        window._set_tab_visible("bottom", 4, True)
        self.assertTrue(window.bottom.tabBar().isTabVisible(4))
        window.close()


if __name__ == "__main__":
    unittest.main()
