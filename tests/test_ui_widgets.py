"""UI controls that keep sections and switches from fighting each other."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication, QPushButton

    from packparser.ui.app import MainWindow
    from packparser.ui.note_panel import NotePanel
    from packparser.ui.timeline import TimelineStrip
    from packparser.ui.widgets import (
        BusyOverlay,
        CollapsibleBox,
        ElidingLabel,
        OverflowBar,
        SwitchButton,
    )
except ImportError:  # pragma: no cover - optional dependency
    QApplication = None
    Qt = None
    QPushButton = None
    MainWindow = None
    NotePanel = None
    TimelineStrip = None
    BusyOverlay = None
    CollapsibleBox = None
    ElidingLabel = None
    OverflowBar = None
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
            "warning", "Test warning", "This must stay inside the Logs tab"
        )
        self.assertEqual(1, window.news_panel.count())
        index = window.bottom.indexOf(window.news_panel)
        self.assertEqual("Logs (1)", window.bottom.tabText(index))
        window.bottom.setCurrentWidget(window.news_panel)
        self.app.processEvents()
        self.assertEqual("Logs", window.bottom.tabText(index))
        window.news_panel.clear_all()
        self.assertEqual(0, window.news_panel.count())
        window.close()

    def test_app_api_documents_and_runs_every_method(self):
        window = MainWindow()
        api = window.api
        catalogue = api.call("help")
        names = {entry["method"] for entry in catalogue}
        for method in ("state", "app.open", "mf4.open", "sync.auto", "sync.status",
                       "frame.set", "frame.synced", "view.show", "panel.show",
                       "export.presets", "export.run", "export.status"):
            self.assertIn(method, names)
        self.assertTrue(all(entry["description"] for entry in catalogue))
        state = api.call("state")
        self.assertEqual("start", state["screen"])
        self.assertIn("busy", state)
        self.assertEqual("no-mf4", state["sync"]["state"])
        with self.assertRaises(ValueError):
            api.call("no.such.method")
        with self.assertRaises(ValueError):
            api.call("frame.objects")  # no pack open
        presets = api.call("export.presets")
        self.assertIn("review", [entry["id"] for entry in presets["presets"]])
        window.close()

    def test_guide_button_is_visible_and_opens_the_guide(self):
        window = MainWindow()
        self.assertTrue(hasattr(window, "act_guide"))
        labels = [
            action.text() for action in window.main_toolbar.actions()
            if action.text()
        ]
        self.assertIn("Guide", labels)
        menu_labels = []
        for action in window.menuBar().actions():
            if action.menu() is not None:
                menu_labels.extend(a.text() for a in action.menu().actions())
        self.assertIn("Guide", menu_labels)
        window.show_guide()
        self.app.processEvents()
        self.assertIsNotNone(window.guide_dialog)
        self.assertIn("PACK PARSER", window.guide_dialog.text.upper())
        self.assertTrue(window.guide_dialog.contents.count() > 3)
        window.guide_dialog.close()
        window.close()

    def test_camera_views_and_toolbars_menu_replace_the_corner_box(self):
        window = MainWindow()
        viewer = window.viewer
        # Scene views across the top of the camera.
        for page in (viewer.objects, viewer.bev, viewer.scene3d,
                     viewer.overview, viewer.odometry):
            self.assertIn(page, viewer.view_buttons)
            self.assertTrue(
                viewer.camera_views.isAncestorOf(viewer.view_buttons[page])
            )
        # The separate CAN/Message/Logs camera box is gone.
        self.assertFalse(hasattr(viewer, "toolbar_bar"))
        self.assertFalse(hasattr(viewer, "btn_logs"))
        self.assertFalse(hasattr(viewer, "view_toolbar"))
        # CAN and Message are checkable entries in the View menu.
        toolbars_menu = next(
            action.menu()
            for action in window.menuBar().actions()
            if action.text().replace("&", "") == "View"
        )
        for page in (viewer.can_panel, viewer.tree):
            action = window._tab_actions[("left", page)]
            self.assertTrue(action.isCheckable())
            self.assertIn(action, toolbars_menu.actions())

        window.stack.setCurrentIndex(1)
        window.show()
        self.app.processEvents()
        # CAN and Message sit in the Browser panel after Channels/Frames/MF4.
        left = window.left.tabs
        self.assertEqual(["Channels", "Frames", "MF4", "CAN", "Message"],
                         [left.tabText(i) for i in range(left.count())])
        self.assertEqual(-1, viewer.tabs.indexOf(viewer.can_panel))
        viewer.show_page(viewer.can_panel)
        self.app.processEvents()
        self.assertIs(left.currentWidget(), viewer.can_panel)
        self.assertFalse(viewer.view_pane.isVisible())
        viewer.show_key("message")
        self.app.processEvents()
        self.assertIs(left.currentWidget(), viewer.tree)

        # The taller scrubbing timeline is enforced by the viewer.
        self.assertGreaterEqual(viewer.timeline.minimumHeight(), 120)

        # The theme is one toggle in the toolbar, before the Guide.
        actions = window.main_toolbar.actions()
        self.assertLess(actions.index(window.act_theme), actions.index(window.act_guide))
        before = window.theme_mode
        window.toggle_theme()
        self.assertNotEqual(before, window.theme_mode)
        window.set_theme(before)

        # No agent connection light anywhere: agents are optional.
        self.assertFalse(hasattr(window, "ipc_light"))
        self.assertFalse(hasattr(window, "ipc_light_top"))
        # The sync chip reports the state of the pack/MF4 clocks.
        self.assertIn("MF4", window.sync_chip.text())
        # Save data stacks the data groups above the frame choice.
        panel = window.export_panel
        self.assertIs(panel.step1_box.parent(), panel.step2_box.parent())
        layout = panel.step1_box.parent().layout()
        self.assertLess(
            layout.indexOf(panel.step1_box), layout.indexOf(panel.step2_box)
        )
        window.close()

    def test_workbench_dock_moves_floats_and_minimizes(self):
        window = MainWindow()
        window.stack.setCurrentIndex(1)
        window.show()
        self.app.processEvents()
        # The Workbench is closed by default; open it like the toolbar does.
        window._set_panel_visible("bottom", True)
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

    def test_workbench_resizes_horizontally_when_docked_on_a_side(self):
        window = MainWindow()
        window.stack.setCurrentIndex(1)
        window.resize(1600, 1000)
        window.show()
        self.app.processEvents()

        for where, area_name in (
            ("left", "LeftDockWidgetArea"),
            ("right", "RightDockWidgetArea"),
        ):
            window._move_panel("bottom", where)
            self.app.processEvents()
            self.assertEqual(
                area_name, window.dockWidgetArea(window.bottom_dock).name
            )

            # The side Workbench must be shrinkable below its content hint
            # (the Code tab alone asks for about 1150 px).
            window.resizeDocks(
                [window.bottom_dock], [240], Qt.Orientation.Horizontal
            )
            self.app.processEvents()
            self.assertLess(window.bottom_dock.width(), 400)
            self.assertGreaterEqual(window.bottom_dock.width(), 100)

            # Maximize must stay in the current side area and fill the width.
            window._maximize_panel("bottom")
            self.app.processEvents()
            self.app.processEvents()
            self.assertFalse(window.stack.isVisible())
            self.assertEqual(
                area_name, window.dockWidgetArea(window.bottom_dock).name
            )
            self.assertGreater(window.bottom_dock.width(), window.width() - 50)

            window._restore_layout()
            self.app.processEvents()
            self.app.processEvents()
            self.assertTrue(window.stack.isVisible())
            self.assertEqual(
                area_name, window.dockWidgetArea(window.bottom_dock).name
            )
            self.assertLess(window.bottom_dock.width(), window.width() // 2)

            # Side minimize collapses the width, not the height.
            window._minimize_bottom()
            self.app.processEvents()
            self.assertLessEqual(window.bottom.maximumWidth(), 100)
            window._restore_layout()
            self.app.processEvents()
            self.assertGreater(window.bottom.maximumWidth(), 1000)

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
        # The Workbench is closed by default; open it like the toolbar does.
        window._set_panel_visible("bottom", True)
        self.app.processEvents()
        self.assertTrue(window.bottom.isVisible())

        window._set_panel_visible("bottom", False)
        self.assertFalse(window.bottom.isVisible())
        self.assertFalse(window._panel_actions["bottom"].isChecked())
        window._set_panel_visible("bottom", True)
        self.assertTrue(window.bottom.isVisible())
        self.assertEqual(
            "RightDockWidgetArea",
            window.dockWidgetArea(window.bottom_dock).name,
        )

        window._minimize_bottom()
        self.app.processEvents()
        area = window.dockWidgetArea(window.bottom_dock)
        if area in (
            Qt.DockWidgetArea.LeftDockWidgetArea,
            Qt.DockWidgetArea.RightDockWidgetArea,
        ):
            self.assertLessEqual(window.bottom.maximumWidth(), 80)
        else:
            self.assertLessEqual(window.bottom.maximumHeight(), 60)

        window._maximize_panel("bottom")
        self.app.processEvents()
        self.assertFalse(window.stack.isVisible())
        self.assertGreater(window.bottom.maximumHeight(), 1000)

        window._restore_layout()
        self.app.processEvents()
        self.assertTrue(window.stack.isVisible())
        # The bottom bar is freely resizable now; only the minimum is fixed.
        self.assertGreater(window.bottom.maximumHeight(), 1000)
        self.assertEqual(170, window.bottom.minimumHeight())

        window._set_tab_visible("bottom", 2, False)
        self.assertFalse(window.bottom.tabBar().isTabVisible(2))
        window._set_tab_visible("bottom", 2, True)
        self.assertTrue(window.bottom.tabBar().isTabVisible(2))
        window.close()

    def test_sections_are_real_docks_and_can_move_anywhere(self):
        window = MainWindow()
        window.stack.setCurrentIndex(1)
        window.show()
        self.app.processEvents()
        self.assertFalse(window.left_dock.isVisible())
        self.assertFalse(window.agent_dock.isVisible())
        window._set_panel_visible("left", True)
        window._set_panel_visible("agent", True)
        self.app.processEvents()
        self.assertTrue(window.left_dock.isVisible())
        self.assertTrue(window.agent_dock.isVisible())
        self.assertEqual(
            Qt.DockWidgetArea.AllDockWidgetAreas,
            window.left_dock.allowedAreas(),
        )
        self.assertTrue(
            window.dockOptions() & type(window).DockOption.AllowTabbedDocks
        )

        window._move_panel("left", "right")
        self.app.processEvents()
        self.assertEqual(
            "RightDockWidgetArea",
            window.dockWidgetArea(window.left_dock).name,
        )
        window._move_panel("agent", "top")
        self.app.processEvents()
        self.assertEqual(
            "TopDockWidgetArea",
            window.dockWidgetArea(window.agent_dock).name,
        )
        window._move_panel("agent", "float")
        self.app.processEvents()
        self.assertTrue(window.agent_dock.isFloating())
        window._move_panel("agent", "tabify:left")
        self.app.processEvents()
        self.assertFalse(window.agent_dock.isFloating())
        self.assertIn(
            window.agent_dock,
            window.tabifiedDockWidgets(window.left_dock),
        )
        window.close()

    def test_narrow_labels_elide_and_controls_move_to_overflow(self):
        label = ElidingLabel("a very long section title that cannot fit")
        label.resize(70, 26)
        label.show()
        self.app.processEvents()
        self.assertIn("…", label.text())
        self.assertEqual(
            "a very long section title that cannot fit", label.fullText()
        )

        bar = OverflowBar()
        for text in ("Zoom in", "Zoom out", "Fit", "Reset", "Load MF4"):
            bar.addWidget(QPushButton(text), priority=10)
        bar.resize(120, 42)
        bar.show()
        self.app.processEvents()
        self.app.processEvents()
        self.assertTrue(bar.overflow_button().isVisible())
        self.assertTrue(bar.hidden_widgets())
        self.assertTrue(bar.overflow_button().menu().actions())
        bar.resize(900, 42)
        self.app.processEvents()
        self.app.processEvents()
        self.assertFalse(bar.hidden_widgets())

    def test_start_screen_hides_docks_and_viewer_keeps_only_the_workbench(self):
        window = MainWindow()
        window.show()
        self.app.processEvents()
        self.assertFalse(window.left_dock.isVisible())
        self.assertFalse(window.agent_dock.isVisible())
        self.assertFalse(window.mf4_dock.isVisible())
        self.assertFalse(window.bottom_dock.isVisible())

        window.stack.setCurrentIndex(1)
        self.app.processEvents()
        # Default view: camera + timeline only; every panel opens on demand.
        self.assertFalse(window.left_dock.isVisible())
        self.assertFalse(window.agent_dock.isVisible())
        self.assertFalse(window.mf4_dock.isVisible())
        self.assertFalse(window.bottom_dock.isVisible())
        window.open_save_data()
        self.app.processEvents()
        self.assertTrue(window.bottom_dock.isVisible())
        self.assertIs(window.bottom.currentWidget(), window.export_panel)

        # A panel hidden by the user stays hidden when coming back from the
        # start screen; the start screen itself must not overwrite that choice.
        window._set_panel_visible("bottom", False)
        window.stack.setCurrentIndex(0)
        self.app.processEvents()
        window.stack.setCurrentIndex(1)
        self.app.processEvents()
        self.assertFalse(window.bottom_dock.isVisible())
        self.assertFalse(window.left_dock.isVisible())
        window.close()

    def test_every_tab_strip_can_reorder_without_losing_buttons(self):
        window = MainWindow()
        for tabs in (window.bottom, window.viewer.tabs, window.left.tabs):
            self.assertTrue(tabs.isMovable())
            self.assertEqual(
                Qt.TextElideMode.ElideRight,
                tabs.tabBar().elideMode(),
            )
            self.assertTrue(tabs.tabBar().usesScrollButtons())
        # Tab visibility actions follow the widget, not its original index.
        news = window.news_panel
        window._set_tab_visible("bottom", news, False)
        self.assertFalse(window.bottom.tabBar().isTabVisible(
            window.bottom.indexOf(news)
        ))
        window._set_tab_visible("bottom", news, True)
        self.assertTrue(window.bottom.tabBar().isTabVisible(
            window.bottom.indexOf(news)
        ))
        window.close()


if __name__ == "__main__":
    unittest.main()
