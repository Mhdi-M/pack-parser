"""Desktop app: start screen, pack viewer, agent panel, export dock."""

from __future__ import annotations

import os
import sys
from pathlib import Path

from PySide6.QtCore import QSettings, Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import QAction, QDesktopServices, QDragEnterEvent, QDropEvent
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QDockWidget,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QMessageBox,
    QProgressDialog,
    QPushButton,
    QSizePolicy,
    QStackedWidget,
    QTabWidget,
    QTextBrowser,
    QToolButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..align import auto_align, match_events, offset_bounds
from ..event_export import export_events
from ..mf4 import MdfRecording
from ..pack import Pack, open_pack
from ..paths import guide_path
from ..report import export_html_report as write_html_report
from ..session import (
    Session,
    load_reviews,
    load_session,
    review_key,
    save_reviews,
    save_session,
)
from . import theme
from .agent import AgentPanel
from .code_panel import CodePanel
from .events_panel import EventsPanel
from .explain_panel import ExplainPanel
from .export_panel import ExportPanel
from .mf4_panel import Mf4Panel
from .note_panel import NotePanel
from .viewer import Viewer
from .widgets import (
    BusyOverlay,
    NewsPanel,
    install_message_routing,
    show_code_snippet,
)


class LoadWorker(QThread):
    progress = Signal(int, int)   # bytes done, bytes total
    loaded = Signal(object)
    failed = Signal(str)

    def __init__(self, path: str, parent=None):
        super().__init__(parent)
        self.path = path
        self._cancel = False

    def cancel(self) -> None:
        self._cancel = True

    def run(self) -> None:
        try:
            pack = open_pack(
                self.path,
                progress=lambda done, total: self.progress.emit(done, total),
                cancelled=lambda: self._cancel,
            )
            self.loaded.emit(pack)
        except Exception as exc:  # noqa: BLE001
            self.failed.emit(f"{type(exc).__name__}: {exc}")


class CompareLoadWorker(QThread):
    loaded = Signal(object)
    failed = Signal(str)

    def __init__(self, path: str, parent=None):
        super().__init__(parent)
        self.path = path

    def run(self) -> None:
        try:
            self.loaded.emit(open_pack(self.path))
        except Exception as exc:  # noqa: BLE001
            self.failed.emit(f"{type(exc).__name__}: {exc}")


class Mf4LoadWorker(QThread):
    loaded = Signal(object)
    failed = Signal(str)

    def __init__(self, path: str, parent=None):
        super().__init__(parent)
        self.path = path

    def run(self) -> None:
        try:
            self.loaded.emit(MdfRecording(self.path))
        except Exception as exc:  # noqa: BLE001
            self.failed.emit(f"{type(exc).__name__}: {exc}")


class EventExportWorker(QThread):
    progress = Signal(int, int)
    done = Signal(dict)
    failed = Signal(str)

    def __init__(self, pack: Pack, mdf: MdfRecording, events: list, folder: str,
                 offset: float, pre: float, post: float,
                 signals: list[str] | None, parent=None):
        super().__init__(parent)
        self.pack = pack
        self.mdf = mdf
        self.events = events
        self.folder = folder
        self.offset = offset
        self.pre = pre
        self.post = post
        self.signals = signals

    def run(self) -> None:
        try:
            manifest = export_events(
                self.pack, self.mdf, self.events, self.folder,
                offset=self.offset, pre=self.pre, post=self.post,
                signals=self.signals,
                progress=lambda done, total: self.progress.emit(done, total),
            )
            self.done.emit(manifest)
        except Exception as exc:  # noqa: BLE001
            self.failed.emit(f"{type(exc).__name__}: {exc}")


class StartPage(QWidget):
    openFileRequested = Signal()
    openFolderRequested = Signal()
    recentRequested = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAcceptDrops(True)
        self.settings = QSettings("pack-parser", "pack-parser")

        title = QLabel("pack-parser")
        title.setObjectName("title")
        subtitle = QLabel("Open a Matrix Client .pack recording to browse camera frames, "
                          "decoded messages and channel names.")
        subtitle.setObjectName("subtitle")
        subtitle.setWordWrap(True)

        drop = QFrame()
        drop.setObjectName("drop")
        drop.setStyleSheet(
            f"QFrame#drop {{ border: 2px dashed {theme.BORDER}; border-radius: 12px; }}"
        )
        drop.setMinimumHeight(220)
        dlay = QVBoxLayout(drop)
        dlay.setSpacing(10)
        hint = QLabel("Drop a .pack file here")
        hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        hint.setStyleSheet("font-size: 16px;")
        hint.setObjectName("muted")
        btn_file = QPushButton("Select pack file...")
        btn_file.setObjectName("primary")
        btn_file.setToolTip("Choose one .pack recording from disk")
        btn_file.clicked.connect(self.openFileRequested)
        btn_folder = QPushButton("Select folder...")
        btn_folder.setToolTip("Choose a folder and open the first .pack recording in it")
        btn_folder.clicked.connect(self.openFolderRequested)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(btn_file)
        row.addWidget(btn_folder)
        row.addStretch(1)
        dlay.addStretch(1)
        dlay.addWidget(hint)
        dlay.addLayout(row)
        dlay.addStretch(1)

        self.recent = QListWidget()
        self.recent.setMaximumHeight(160)
        self.recent.setToolTip("Double-click a recent recording to open it")
        self.recent.itemDoubleClicked.connect(
            lambda item: self.recentRequested.emit(item.data(Qt.ItemDataRole.UserRole))
        )
        recent_title = QLabel("Recent")
        recent_title.setObjectName("sectionTitle")
        recent_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._fill_recent()

        notes = QLabel(
            "Tip: an agent can read the same data through the MCP server "
            "(Tools -> MCP setup)."
        )
        notes.setObjectName("muted")
        notes.setWordWrap(True)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(48, 40, 48, 32)
        lay.setSpacing(14)
        lay.addWidget(title)
        lay.addWidget(subtitle)
        lay.addWidget(drop)
        lay.addWidget(recent_title)
        lay.addWidget(self.recent)
        lay.addStretch(1)
        lay.addWidget(notes)

    def _fill_recent(self) -> None:
        self.recent.clear()
        paths = self.settings.value("recent", [], type=list) or []
        for p in paths[:8]:
            if Path(p).exists():
                item = QListWidgetItem(p)
                item.setData(Qt.ItemDataRole.UserRole, p)
                self.recent.addItem(item)
        self.recent.setVisible(self.recent.count() > 0)

    def add_recent(self, path: str) -> None:
        paths = self.settings.value("recent", [], type=list) or []
        paths = [path] + [p for p in paths if p != path]
        self.settings.setValue("recent", paths[:8])
        self._fill_recent()

    # -- drag & drop -------------------------------------------------------

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:  # noqa: N802
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event: QDropEvent) -> None:  # noqa: N802
        for url in event.mimeData().urls():
            p = url.toLocalFile()
            if p.lower().endswith(".pack"):
                self.recentRequested.emit(p)
                break


class LeftPanel(QWidget):
    frameSelected = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumWidth(210)
        self.tabs = QTabWidget()
        self.channels = QTreeWidget()
        self.channels.setHeaderLabels(["channel", "frames"])
        self.channels.setAlternatingRowColors(True)
        self.channels.setRootIsDecorated(False)
        self.channels.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.channels.header().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.frames = QListWidget()
        self.mf4 = Mf4Panel()
        self.tabs.addTab(self.channels, "Channels")
        self.tabs.addTab(self.frames, "Frames")
        self.tabs.addTab(self.mf4, "MF4")
        self.tabs.setTabToolTip(0, "Every channel named in the recording header and how "
                                   "many frames carry it")
        self.tabs.setTabToolTip(1, "Every frame with its camera-image and message byte sizes")
        self.tabs.setTabToolTip(2, "Signals of the attached MF4 measurement")
        self.channels.setToolTip("Channels advertised by the recording header")
        self.frames.setToolTip("Frames in recording order; click to show one")
        self.frames.currentRowChanged.connect(self.frameSelected)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.tabs)

    def set_pack(self, pack: Pack) -> None:
        self.channels.clear()
        for c in pack.channels():
            item = QTreeWidgetItem([c.name, str(c.count)])
            self.channels.addTopLevelItem(item)
        self.channels.sortItems(1, Qt.SortOrder.DescendingOrder)
        self.frames.clear()
        for f in pack.frames:
            d = f.to_dict()
            text = f"{d['index']:04d}   {d['image_bytes'] / 1024:6.1f} KB img   " \
                   f"{d['message_bytes'] / 1024:6.1f} KB msg"
            item = QListWidgetItem(text)
            item.setData(Qt.ItemDataRole.UserRole, d["index"])
            self.frames.addItem(item)

    def select_frame(self, index: int) -> None:
        if 0 <= index < self.frames.count():
            self.frames.blockSignals(True)
            self.frames.setCurrentRow(index)
            self.frames.blockSignals(False)


class McpDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("MCP setup")
        self.resize(720, 420)
        text = QTextBrowser()
        text.setHtml(
            "<h3>Let an agent read packs</h3>"
            "<p>Start the stdio server, then register it with your agent:</p>"
            "<pre>py -3.12 -m packparser mcp</pre>"
            "<p>OpenCode configuration (<code>opencode.jsonc</code>):</p>"
            "<pre>{\n  \"mcp\": {\n    \"pack-parser\": {\n"
            "      \"type\": \"local\",\n"
            "      \"command\": [\"py\", \"-3.12\", \"-m\", \"packparser\", \"mcp\"],\n"
            "      \"enabled\": true\n    }\n  }\n}</pre>"
            "<p>Tools exposed: <code>pack_open</code>, <code>pack_info</code>, "
            "<code>list_channels</code>, <code>pack_channel</code>, "
            "<code>pack_objects</code>, <code>pack_lanes</code>, <code>pack_ego</code>, "
            "<code>pack_events</code>, <code>list_frames</code>, <code>get_frame</code>, "
            "<code>get_message</code>, <code>get_image</code>, <code>save_image</code>, "
            "<code>search</code>, <code>export</code>, <code>mf4_open</code>, "
            "<code>mf4_info</code>, <code>mf4_signals</code>, <code>mf4_objects</code>, "
            "<code>mf4_events</code>, <code>mf4_export_events</code>.</p>"
        )
        ok = QPushButton("Close")
        ok.clicked.connect(self.accept)
        lay = QVBoxLayout(self)
        lay.addWidget(text, 1)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(ok)
        lay.addLayout(row)


class MainWindow(QMainWindow):
    def __init__(self, pack_path: str | None = None):
        super().__init__()
        from ..paths import app_icon

        self.setWindowIcon(app_icon())
        self.setWindowTitle("Pack Parser")
        self.resize(1560, 960)
        self.setMinimumSize(1180, 740)
        self.pack: Pack | None = None
        self.mf4: MdfRecording | None = None
        self.compare_pack: Pack | None = None
        self.compare_mf4: MdfRecording | None = None
        self.events: list = []
        self.reviews: dict = {}
        self.offset = 0.0
        self.code = None
        self.worker: LoadWorker | None = None
        self.mf4_worker: Mf4LoadWorker | None = None
        self.compare_worker: CompareLoadWorker | None = None
        self.compare_mf4_worker: Mf4LoadWorker | None = None
        self.events_worker: EventExportWorker | None = None
        self.progress: QProgressDialog | None = None
        self.settings = QSettings("pack-parser", "pack-parser")
        self._closing = False
        self._restore_after_load: dict | None = None
        self._busy_pending = 0
        self._busy_message = "Loading..."
        self._layout_snapshot: dict | None = None
        self._tab_actions: dict[tuple[str, QWidget], QAction] = {}
        self._panel_actions: dict[str, QAction] = {}
        self._move_actions: dict[str, QAction] = {}
        self._pending_restore: dict | None = None

        self.start = StartPage()
        self.viewer = Viewer()
        self.agent = AgentPanel()
        self.left = LeftPanel()
        self.left.setMinimumWidth(230)
        self.viewer.setMinimumWidth(560)
        self.agent.setMinimumWidth(360)
        self.export_panel = ExportPanel()
        self.events_panel = EventsPanel()
        self.explain_panel = ExplainPanel()
        self.code_panel = CodePanel()
        self.note_panel = NotePanel()
        self.news_panel = NewsPanel()
        self.bottom = QTabWidget()
        self.bottom.addTab(self.export_panel, "Save data")
        self.bottom.addTab(self.events_panel, "Events")
        self.bottom.addTab(self.explain_panel, "Explain")
        self.bottom.addTab(self.code_panel, "Code")
        self.bottom.addTab(self.note_panel, "Note")
        self.bottom.addTab(self.news_panel, "News")
        self.bottom.setTabToolTip(0, "Save objects, lanes, ego, channels, the message tree "
                                    "or a frame image to CSV/JSON/PNG")
        self.bottom.setTabToolTip(1, "AEB/FCW/LDW windows detected from the MF4 safety-decision "
                                    "signals, with jump-to-frame and review columns")
        self.bottom.setTabToolTip(2, "Why a window was flagged: decision signal, ego motion, "
                                    "lead object, lane margins and the reviewer note")
        self.bottom.setTabToolTip(3, "Connect a local checkout or GitLab project, choose a "
                                    "branch/tag/commit and inspect AEB/FCW/LDW trigger "
                                    "and inhibit logic")
        self.bottom.setTabToolTip(4, "Write a free-form note, choose a path and save it")
        self.bottom.setTabToolTip(5, "All warnings, errors and notices. They stay in this "
                                    "scrollable box instead of covering the camera or tables.")
        # The workbench is a real dock: drag its title bar to float it or move it
        # to the left/right/top/bottom, resize it from any edge, and use Bars ->
        # Minimize/Maximize for the extremes.
        self.bottom.setMinimumHeight(170)
        self.bottom.setMaximumHeight(16777215)
        # The tab contents have a large minimum-width hint (the Code tab is
        # about 1150 px).  Ignore that hint horizontally so the Workbench can
        # still be docked on a side and dragged narrower; the panels already
        # switch to their compact/overflow layout when space is tight.
        self.bottom.setMinimumWidth(0)
        self.bottom.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding
        )
        self._bottom_minimized = False
        self.bottom.tabBar().tabBarClicked.connect(self._bottom_tab_clicked)
        self.bottom.currentChanged.connect(self._bottom_tab_changed)

        # Every large section is a real dock.  The viewer stays central, while
        # the left panel, agent and workbench can be dragged to any edge,
        # nested, tabified together or floated as separate windows.  This is
        # what makes the layout free-form instead of a single left/right
        # splitter that snaps panels to one of two positions.
        self.setDockNestingEnabled(True)
        self.setDockOptions(
            QMainWindow.DockOption.AnimatedDocks
            | QMainWindow.DockOption.AllowNestedDocks
            | QMainWindow.DockOption.AllowTabbedDocks
            | QMainWindow.DockOption.GroupedDragging
        )
        dock_features = (
            QDockWidget.DockWidgetFeature.DockWidgetMovable
            | QDockWidget.DockWidgetFeature.DockWidgetFloatable
            | QDockWidget.DockWidgetFeature.DockWidgetClosable
        )
        self.left_dock = QDockWidget("Sections", self)
        self.left_dock.setObjectName("leftDock")
        self.left_dock.setAllowedAreas(Qt.DockWidgetArea.AllDockWidgetAreas)
        self.left_dock.setFeatures(dock_features)
        self.left_dock.setWidget(self.left)
        self.left_dock.setToolTip(
            "Drag the title bar to move the section panel anywhere: dock it on "
            "any side, nest it, tabify it with another panel, or float it."
        )
        self.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, self.left_dock)

        self.agent_dock = QDockWidget("Agent", self)
        self.agent_dock.setObjectName("agentDock")
        self.agent_dock.setAllowedAreas(Qt.DockWidgetArea.AllDockWidgetAreas)
        self.agent_dock.setFeatures(dock_features)
        self.agent_dock.setWidget(self.agent)
        self.agent_dock.setToolTip(
            "Drag the title bar to move the agent panel anywhere: dock it on "
            "any side, nest it, tabify it with another panel, or float it."
        )
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.agent_dock)

        self.bottom_dock = QDockWidget("Workbench", self)
        self.bottom_dock.setObjectName("workbenchDock")
        self.bottom_dock.setAllowedAreas(Qt.DockWidgetArea.AllDockWidgetAreas)
        self.bottom_dock.setFeatures(dock_features)
        self.bottom_dock.setWidget(self.bottom)
        self.bottom_dock.setToolTip(
            "Drag the title bar to float or move this workbench anywhere; drag "
            "an edge to resize it. Dock it on the left or right to drag the "
            "splitter and change its width. Use the Bars menu to minimize or "
            "maximize it."
        )
        self.addDockWidget(Qt.DockWidgetArea.BottomDockWidgetArea, self.bottom_dock)
        self.bottom_dock.hide()
        for dock in (self.left_dock, self.agent_dock, self.bottom_dock):
            dock.visibilityChanged.connect(self._dock_visibility_changed)
            dock.topLevelChanged.connect(self._dock_visibility_changed)
        self._dock_height = int(self.settings.value("dock_height", 360) or 360)
        self._dock_height = max(180, min(1000, self._dock_height))
        self._dock_width = int(self.settings.value("dock_width", 700) or 700)
        self._dock_width = max(240, min(1200, self._dock_width))
        self._dock_sizes = self._saved_sizes(
            self.settings.value("dock_sizes"), [250, 430]
        )
        self._user_hidden: set[str] = set()
        self._sizes_applied = False

        self.viewer_page = QWidget()
        vlay = QVBoxLayout(self.viewer_page)
        vlay.setContentsMargins(8, 8, 8, 8)
        vlay.setSpacing(8)
        vlay.addWidget(self.viewer, 1)

        self.stack = QStackedWidget()
        self.stack.addWidget(self.start)
        self.stack.addWidget(self.viewer_page)
        self.setCentralWidget(self.stack)
        self.stack.currentChanged.connect(self._stack_changed)
        self.notifications = self.news_panel
        self.news_panel.unreadChanged.connect(self._news_unread_changed)
        install_message_routing(self)
        self.busy = BusyOverlay(self)
        self.busy.setGeometry(self.centralWidget().geometry())
        self.busy.hide()

        self.start.openFileRequested.connect(self.pick_file)
        self.start.openFolderRequested.connect(self.pick_folder)
        self.start.recentRequested.connect(self.load_pack)
        self.left.frameSelected.connect(self.on_frame_selected)
        self.viewer.frameChanged.connect(self.export_panel.set_current_frame)
        self.viewer.frameChanged.connect(self._on_frame_changed)
        self.viewer.frameChanged.connect(self.agent.set_current_frame)
        self.agent.context.on_show_frame = self.viewer.set_frame
        self.agent.context.on_set_offset = self.set_offset
        self.agent.context.on_show_event = self.viewer._jump_event
        self.agent.context.on_event_frames = self.viewer._event_frames
        self.agent.context.on_open_path = self._agent_open_path
        self.agent.context.on_action = self._agent_action
        self.agent.context.on_show_code = self._show_code_snippet
        self.viewer.mf4Requested.connect(self.pick_mf4)
        self.left.mf4.loadRequested.connect(self.pick_mf4)
        self.events_panel.loadRequested.connect(self.pick_mf4)
        self.events_panel.detectRequested.connect(self.detect_events)
        self.events_panel.exportRequested.connect(self.export_events)
        self.events_panel.frameActivated.connect(self._jump_to_frame)
        self.events_panel.offsetEdited.connect(self.set_offset)
        self.events_panel.centerRequested.connect(self.center_events)
        self.events_panel.alignFrameRequested.connect(self.align_to_frame)
        self.events_panel.autoAlignRequested.connect(self.auto_align_clocks)
        self.events_panel.reviewToggled.connect(self._toggle_review)
        self.viewer.compareRequested.connect(self.pick_compare_pack)
        self.viewer.compare_panel.mf4Requested.connect(self.pick_compare_mf4)
        self.viewer.compare_panel.codeRequested.connect(
            lambda: self.bottom.setCurrentWidget(self.code_panel)
        )
        self.viewer.compare_panel.busyChanged.connect(self._external_busy_changed)
        self.viewer.signals.timeRequested.connect(self._jump_mf4_time)
        self.viewer.plots.timeRequested.connect(self._jump_mf4_time)
        self.explain_panel.frameActivated.connect(self._jump_to_frame)
        self.explain_panel.reviewsChanged.connect(self._reviews_changed)
        self.explain_panel.reportRequested.connect(self.export_html_report)
        self.code_panel.codeChanged.connect(self._code_changed)
        self.code_panel.busyChanged.connect(self._external_busy_changed)
        if self.code_panel.project is not None:
            self._code_changed(self.code_panel.project)
        self.viewer.speedHudChanged.connect(self._save_speed_hud)
        self._restore_speed_hud()

        self._build_menu()
        self._install_layout_controls()
        self._stack_changed(self.stack.currentIndex())
        self.statusBar().showMessage("ready")

        # Start on the start screen.  The last pack is remembered as a recent
        # file, but it is never opened automatically: the user chooses a pack.
        if pack_path:
            self.load_pack(pack_path)

    # -- menu --------------------------------------------------------------

    @staticmethod
    def _saved_sizes(value, fallback: list[int]) -> list[int]:
        """Restore splitter sizes from QSettings, falling back to sane defaults."""
        try:
            sizes = [int(v) for v in value]
        except (TypeError, ValueError):
            return list(fallback)
        if len(sizes) != len(fallback) or min(sizes) <= 0:
            return list(fallback)
        return sizes

    def _apply_split_sizes(self, tries: int = 0) -> None:
        """Apply the saved panel sizes once the window has a real geometry."""
        if self._sizes_applied:
            return
        if self.width() < 600:
            if tries < 40:
                QTimer.singleShot(50, lambda: self._apply_split_sizes(tries + 1))
            return
        docks = [
            dock for dock in (self.left_dock, self.agent_dock)
            if not dock.isFloating()
        ]
        if len(docks) == 2:
            self.resizeDocks(
                docks, self._dock_sizes, Qt.Orientation.Horizontal
            )
        elif len(docks) == 1:
            size = self._dock_sizes[0 if docks[0] is self.left_dock else 1]
            self.resizeDocks([docks[0]], [size], Qt.Orientation.Horizontal)
        if self.bottom_dock.isVisible() and not self._bottom_minimized:
            area = self.dockWidgetArea(self.bottom_dock)
            if area in (
                Qt.DockWidgetArea.LeftDockWidgetArea,
                Qt.DockWidgetArea.RightDockWidgetArea,
            ):
                self.resizeDocks(
                    [self.bottom_dock],
                    [self._dock_width],
                    Qt.Orientation.Horizontal,
                )
            else:
                self.resizeDocks(
                    [self.bottom_dock],
                    [self._dock_height],
                    Qt.Orientation.Vertical,
                )
        self._sizes_applied = True

    # -- busy overlay -------------------------------------------------------

    def _show_busy(self, message: str) -> None:
        """Show the rotating SWM card; nested operations are reference-counted."""
        self._busy_pending += 1
        self._busy_message = str(message or "Loading...")
        if not self.busy.isVisible():
            QTimer.singleShot(80, self._show_busy_if_pending)

    def _show_busy_if_pending(self) -> None:
        if self._busy_pending > 0 and not self._closing:
            self.busy.show_busy(self._busy_message)

    def _hide_busy(self) -> None:
        self._busy_pending = max(0, self._busy_pending - 1)
        if self._busy_pending == 0:
            self.busy.hide_busy()

    def _external_busy_changed(self, busy: bool, message: str) -> None:
        if busy:
            self._show_busy(message or "Working...")
        else:
            self._hide_busy()

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        if hasattr(self, "busy"):
            central = self.centralWidget()
            self.busy.setGeometry(
                central.geometry() if central is not None else self.rect()
            )
            if self.busy.isVisible():
                self.busy.raise_()
        # News lives in the workbench dock now; nothing floats over the UI.

    # -- bar / tab layout ---------------------------------------------------

    def _build_layout_menu(self, menu: QMenu) -> None:
        for key, label in (
            ("left", "Left panel"),
            ("viewer", "Viewer"),
            ("agent", "Agent panel"),
            ("bottom", "Bottom panel"),
        ):
            action = QAction(label, self)
            action.setCheckable(True)
            action.setChecked(True)
            action.toggled.connect(
                lambda checked, k=key: self._set_panel_visible(k, checked)
            )
            menu.addAction(action)
            self._panel_actions[key] = action

        menu.addSeparator()
        self.act_restore_layout = QAction("Restore layout", self)
        self.act_restore_layout.setToolTip("Show every bar at its previous size")
        self.act_restore_layout.triggered.connect(self._restore_layout)
        menu.addAction(self.act_restore_layout)
        self.act_min_bottom = QAction("Minimize workbench", self)
        self.act_min_bottom.setToolTip(
            "Leave only the Workbench tab bar visible; click a tab to reopen it. "
            "A side-docked Workbench collapses horizontally."
        )
        self.act_min_bottom.triggered.connect(self._minimize_bottom)
        menu.addAction(self.act_min_bottom)
        self.act_max_bottom = QAction("Maximize workbench", self)
        self.act_max_bottom.setToolTip(
            "Fill the window with the Workbench in its current dock position. "
            "A side-docked Workbench maximizes horizontally; a bottom or top "
            "Workbench maximizes vertically."
        )
        self.act_max_bottom.triggered.connect(lambda: self._maximize_panel("bottom"))
        menu.addAction(self.act_max_bottom)

        self._add_move_actions(menu)

        menu.addSeparator()
        for tabs, kind, label in (
            (self.bottom, "bottom", "Bottom tabs"),
            (self.viewer.tabs, "viewer", "Viewer tabs"),
            (self.left.tabs, "left", "Left tabs"),
        ):
            submenu = menu.addMenu(label)
            for index in range(tabs.count()):
                widget = tabs.widget(index)
                action = QAction(tabs.tabText(index), self)
                action.setCheckable(True)
                action.setChecked(True)
                action.toggled.connect(
                    lambda checked, t=kind, w=widget: self._set_tab_visible(
                        t, w, checked
                    )
                )
                submenu.addAction(action)
                self._tab_actions[(kind, widget)] = action

        menu.addSeparator()
        for kind, label in (
            ("left", "Move left panel"),
            ("agent", "Move agent panel"),
        ):
            self._add_panel_move_menu(menu, kind, label)

    def _add_panel_move_menu(self, menu: QMenu, kind: str, label: str) -> None:
        submenu = menu.addMenu(label)
        for where, action_label in (
            ("left", "Dock at left"),
            ("right", "Dock at right"),
            ("top", "Dock at top"),
            ("bottom", "Dock at bottom"),
            ("float", "Float as separate window"),
        ):
            action = QAction(action_label, submenu)
            action.triggered.connect(
                lambda _checked=False, k=kind, w=where: self._move_panel(k, w)
            )
            submenu.addAction(action)
        tabify = submenu.addMenu("Tabify with")
        for other, other_label in (
            ("left", "Left panel"),
            ("agent", "Agent panel"),
            ("bottom", "Workbench"),
        ):
            if other == kind:
                continue
            action = QAction(other_label, tabify)
            action.triggered.connect(
                lambda _checked=False, k=kind, o=other: self._move_panel(
                    k, f"tabify:{o}"
                )
            )
            tabify.addAction(action)

    def _add_move_actions(self, menu: QMenu) -> None:
        submenu = menu.addMenu("Move workbench")
        for key, label in (
            ("bottom", "Dock at bottom"),
            ("left", "Dock at left"),
            ("right", "Dock at right"),
            ("top", "Dock at top"),
            ("float", "Float as separate window"),
        ):
            action = self._move_actions.get(key)
            if action is None:
                action = QAction(label, self)
                action.triggered.connect(
                    lambda _checked=False, where=key: self._move_bottom(where)
                )
                self._move_actions[key] = action
            if key in ("left", "right"):
                action.setToolTip(
                    "Dock the Workbench on this side and drag the splitter to "
                    "change its width"
                )
            submenu.addAction(action)

    def _install_layout_controls(self) -> None:
        for tabs, kind in (
            (self.bottom, "bottom"),
            (self.viewer.tabs, "viewer"),
            (self.left.tabs, "left"),
        ):
            tabs.setMovable(True)
            bar = tabs.tabBar()
            bar.setElideMode(Qt.TextElideMode.ElideRight)
            bar.setUsesScrollButtons(True)
            bar.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            bar.customContextMenuRequested.connect(
                lambda pos, t=kind: self._tab_context_menu(t, pos)
            )
            bar.setToolTip(
                "Drag tabs to reorder them; right-click a tab to hide it; use "
                "the Bars menu to minimize, maximize or move this bar"
            )
        self.bottom.setCornerWidget(
            self._corner_bar_button("bottom"), Qt.Corner.TopRightCorner
        )
        self.viewer.tabs.setCornerWidget(
            self._corner_bar_button("viewer"), Qt.Corner.TopRightCorner
        )
        self.left.tabs.setCornerWidget(
            self._corner_bar_button("left"), Qt.Corner.TopRightCorner
        )
        self._sync_layout_actions()

    def _corner_bar_button(self, kind: str) -> QToolButton:
        button = QToolButton()
        button.setText("Bars")
        button.setToolTip("Hide, minimize, maximize or restore this bar")
        button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        menu = QMenu(button)
        panel_action = self._panel_actions.get(kind)
        if panel_action is not None:
            menu.addAction(panel_action)
        menu.addSeparator()
        if kind == "bottom":
            menu.addAction(self.act_min_bottom)
            menu.addAction(self.act_max_bottom)
            self._add_move_actions(menu)
        else:
            minimize = QAction("Minimize this bar", menu)
            minimize.triggered.connect(
                lambda: self._set_panel_visible(kind, False)
            )
            menu.addAction(minimize)
            maximize = QAction("Maximize this bar", menu)
            maximize.triggered.connect(lambda: self._maximize_panel(kind))
            menu.addAction(maximize)
            if kind in ("left", "agent"):
                self._add_panel_move_menu(menu, kind, f"Move {kind} panel")
        menu.addAction(self.act_restore_layout)
        tabs = self._tabs_for(kind)
        if tabs is not None and tabs.count():
            menu.addSeparator()
            for index in range(tabs.count()):
                widget = tabs.widget(index)
                action = self._tab_actions.get((kind, widget))
                if action is not None:
                    menu.addAction(action)
        button.setMenu(menu)
        return button

    def _tabs_for(self, kind: str):
        return {
            "bottom": self.bottom,
            "viewer": self.viewer.tabs,
            "left": self.left.tabs,
        }.get(kind)

    def _set_panel_visible(self, key: str, visible: bool) -> None:
        docks = {
            "left": self.left_dock,
            "agent": self.agent_dock,
            "bottom": self.bottom_dock,
        }
        if key == "viewer":
            self.stack.setVisible(bool(visible))
            if visible:
                self.stack.setCurrentIndex(1)
        elif key in docks:
            if visible:
                self._user_hidden.discard(key)
            else:
                self._user_hidden.add(key)
            docks[key].setVisible(bool(visible))
        else:
            return
        action = self._panel_actions.get(key)
        if action is not None:
            action.blockSignals(True)
            action.setChecked(bool(visible))
            action.blockSignals(False)
        self._sync_layout_actions()

    def _set_tab_visible(self, kind: str, target, visible: bool) -> None:
        """Hide/show a tab by index or by widget.

        Tabs can be reordered, so the index alone is not a stable identity.
        Menus keep the widget, while older callers (and the agent) may still
        pass an index; both are accepted.
        """
        tabs = self._tabs_for(kind)
        if tabs is None:
            return
        if isinstance(target, int):
            if not (0 <= target < tabs.count()):
                return
            widget = tabs.widget(target)
            index = target
        else:
            widget = target
            index = tabs.indexOf(widget)
        if index < 0:
            return
        tabs.tabBar().setTabVisible(index, bool(visible))
        action = self._tab_actions.get((kind, widget))
        if action is not None:
            action.blockSignals(True)
            action.setChecked(bool(visible))
            action.blockSignals(False)
        if visible:
            tabs.setCurrentIndex(index)
        self._sync_layout_actions()

    def _snapshot_layout(self) -> dict:
        return {
            "dock_state": self.saveState(),
            "bottom_height": max(120, self.bottom_dock.height()),
            "bottom_width": max(120, self.bottom_dock.width()),
            "dock_area": self.dockWidgetArea(self.bottom_dock).value,
            "dock_floating": self.bottom_dock.isFloating(),
            "dock_geometry": self.bottom_dock.saveGeometry(),
            "left_area": self.dockWidgetArea(self.left_dock).value,
            "left_floating": self.left_dock.isFloating(),
            "left_geometry": self.left_dock.saveGeometry(),
            "agent_area": self.dockWidgetArea(self.agent_dock).value,
            "agent_floating": self.agent_dock.isFloating(),
            "agent_geometry": self.agent_dock.saveGeometry(),
            "left": self.left_dock.isVisible(),
            "viewer": self.stack.isVisible() and self.stack.currentIndex() == 1,
            "agent": self.agent_dock.isVisible(),
            "bottom": self.bottom_dock.isVisible(),
            "stack_index": self.stack.currentIndex(),
        }

    def _fill_with_panel_dock(self, dock: QDockWidget) -> None:
        if dock.isVisible() and not self.stack.isVisible():
            horizontal = self.dockWidgetArea(dock) in (
                Qt.DockWidgetArea.LeftDockWidgetArea,
                Qt.DockWidgetArea.RightDockWidgetArea,
            )
            self.resizeDocks(
                [dock],
                [max(400, self.width() if horizontal else self.height())],
                Qt.Orientation.Horizontal if horizontal else Qt.Orientation.Vertical,
            )

    def _maximize_panel(self, kind: str) -> None:
        if kind not in ("left", "viewer", "agent", "bottom"):
            return
        if self._layout_snapshot is None:
            self._layout_snapshot = self._snapshot_layout()
        self.bottom.setMinimumHeight(0)
        self.bottom.setMaximumHeight(16777215)
        self.bottom.setMinimumWidth(0)
        self.bottom.setMaximumWidth(16777215)
        self._bottom_minimized = False
        if kind == "viewer":
            self.stack.setVisible(True)
            for dock in (self.left_dock, self.agent_dock, self.bottom_dock):
                dock.setVisible(False)
        else:
            target = {
                "left": self.left_dock,
                "agent": self.agent_dock,
                "bottom": self.bottom_dock,
            }[kind]
            if target.isFloating():
                target.setFloating(False)
                if kind == "bottom":
                    # A floating panel has no dock area to preserve; bring it
                    # back as a bottom dock like before.
                    self.addDockWidget(
                        Qt.DockWidgetArea.BottomDockWidgetArea, target
                    )
            if kind == "bottom":
                # Maximize in place.  A Workbench docked on the left or right
                # must stay there so maximizing fills its full width instead
                # of jumping back to the bottom area.
                if (
                    self.dockWidgetArea(target)
                    == Qt.DockWidgetArea.NoDockWidgetArea
                ):
                    self.addDockWidget(
                        Qt.DockWidgetArea.BottomDockWidgetArea, target
                    )
            elif self.dockWidgetArea(target) == Qt.DockWidgetArea.NoDockWidgetArea:
                self.addDockWidget(
                    Qt.DockWidgetArea.LeftDockWidgetArea
                    if kind == "left" else Qt.DockWidgetArea.RightDockWidgetArea,
                    target,
                )
            target.setVisible(True)
            # A dock cannot cover a visible central widget; hide the viewer
            # while the chosen section is maximized, then restore it.
            self.stack.setVisible(False)
            for dock in (self.left_dock, self.agent_dock, self.bottom_dock):
                dock.setVisible(dock is target)
            QTimer.singleShot(0, lambda d=target: self._fill_with_panel_dock(d))
        self._sync_layout_actions()

    def _fill_with_bottom_dock(self) -> None:
        if self.bottom_dock.isVisible() and not self.stack.isVisible():
            self.resizeDocks(
                [self.bottom_dock], [max(240, self.height())],
                Qt.Orientation.Vertical,
            )

    def _minimize_bottom(self) -> None:
        if self._layout_snapshot is None:
            self._layout_snapshot = self._snapshot_layout()
        self.stack.setVisible(True)
        self.bottom_dock.setVisible(True)
        area = self.dockWidgetArea(self.bottom_dock)
        if area in (
            Qt.DockWidgetArea.LeftDockWidgetArea,
            Qt.DockWidgetArea.RightDockWidgetArea,
        ):
            # A side Workbench is minimized horizontally: leave a thin strip
            # that can be dragged or reopened, just like the vertical strip
            # used when it is docked at the bottom or top.
            self.bottom.setMinimumWidth(0)
            self.bottom.setMaximumWidth(
                max(70, self.bottom.tabBar().sizeHint().height())
            )
            self.bottom.setMaximumHeight(16777215)
            self.resizeDocks(
                [self.bottom_dock],
                [max(70, self.bottom.tabBar().sizeHint().height())],
                Qt.Orientation.Horizontal,
            )
        else:
            self.bottom.setMinimumHeight(0)
            height = max(30, self.bottom.tabBar().sizeHint().height() + 28)
            self.bottom.setMaximumHeight(height)
            self.bottom.setMaximumWidth(16777215)
            self.resizeDocks(
                [self.bottom_dock], [height], Qt.Orientation.Vertical
            )
        self._bottom_minimized = True
        self._sync_layout_actions()

    def _bottom_tab_clicked(self, _index: int) -> None:
        """Clicking a bottom tab reopens the bar after Bars -> Minimize."""
        if self._bottom_minimized:
            self._restore_layout()

    def _show_workbench_tab(self, index: int) -> None:
        """Reveal a workbench tab even after it was hidden or minimized."""
        if self._bottom_minimized:
            self._restore_layout()
        self.bottom_dock.setVisible(True)
        self.bottom.setCurrentIndex(index)
        self._sync_layout_actions()

    def _stack_changed(self, index: int) -> None:
        if index == 1:
            self.left_dock.setVisible("left" not in self._user_hidden)
            self.agent_dock.setVisible("agent" not in self._user_hidden)
            self.bottom_dock.setVisible(
                not self._bottom_minimized and "bottom" not in self._user_hidden
            )
        else:
            self.left_dock.setVisible(False)
            self.agent_dock.setVisible(False)
            self.bottom_dock.setVisible(False)
        self._sync_layout_actions()

    def _dock_visibility_changed(self, _visible: bool) -> None:
        self._sync_layout_actions()

    def _bottom_tab_changed(self, _index: int) -> None:
        if self.bottom.currentWidget() is self.news_panel:
            self.news_panel.mark_read()

    def _news_unread_changed(self, count: int) -> None:
        index = self.bottom.indexOf(self.news_panel)
        if index < 0:
            return
        self.bottom.setTabText(
            index, f"News ({count})" if count else "News"
        )
        if count:
            self.statusBar().showMessage(
                f"{count} new message{'s' if count != 1 else ''} in the News tab",
                5000,
            )
            if self.bottom.currentWidget() is self.news_panel:
                QTimer.singleShot(0, self.news_panel.mark_read)
        else:
            self.statusBar().clearMessage()

    def _save_speed_hud(self, nx: float, ny: float) -> None:
        self.settings.setValue("speed_hud", f"{float(nx):.5f},{float(ny):.5f}")

    def _restore_speed_hud(self) -> None:
        value = self.settings.value("speed_hud")
        try:
            if isinstance(value, str):
                nx, ny = (float(part) for part in value.split(",", 1))
            else:
                nx, ny = (float(v) for v in value)
        except (TypeError, ValueError):
            nx, ny = 0.5, 0.5
        self.viewer.set_speed_hud(nx, ny)

    def _move_bottom(self, where: str) -> None:
        self._move_panel("bottom", where)

    def _move_panel(self, kind: str, where: str) -> None:
        """Move a section dock anywhere: any edge, float it or tabify it."""
        if kind not in ("left", "agent", "bottom"):
            return
        dock = {
            "left": self.left_dock,
            "agent": self.agent_dock,
            "bottom": self.bottom_dock,
        }[kind]
        self._layout_snapshot = None
        self._user_hidden.discard(kind)
        if kind == "bottom":
            self._bottom_minimized = False
            self.bottom.setMinimumHeight(170)
            self.bottom.setMaximumHeight(16777215)
            self.bottom.setMinimumWidth(0)
            self.bottom.setMaximumWidth(16777215)
        self.stack.setVisible(True)
        if where.startswith("tabify:"):
            other = where.split(":", 1)[1]
            self._tabify_docks(kind, other)
            self._sync_layout_actions()
            return
        areas = {
            "bottom": Qt.DockWidgetArea.BottomDockWidgetArea,
            "left": Qt.DockWidgetArea.LeftDockWidgetArea,
            "right": Qt.DockWidgetArea.RightDockWidgetArea,
            "top": Qt.DockWidgetArea.TopDockWidgetArea,
        }
        if where == "float":
            dock.setFloating(True)
            dock.resize(1000, 460)
            dock.show()
            dock.raise_()
        elif where in areas:
            dock.setFloating(False)
            self.addDockWidget(areas[where], dock)
            dock.show()
            side = areas[where] in (
                Qt.DockWidgetArea.LeftDockWidgetArea,
                Qt.DockWidgetArea.RightDockWidgetArea,
            )
            if kind == "bottom" and side:
                # A bottom/top dock always spans the full window width, so the
                # only way to give the Workbench a real horizontal resize is
                # to split it beside the existing side dock.  Qt then creates
                # a splitter handle that can be dragged to any width.
                if areas[where] == Qt.DockWidgetArea.LeftDockWidgetArea:
                    if (
                        self.left_dock.isVisible()
                        and not self.left_dock.isFloating()
                        and self.left_dock is not dock
                    ):
                        self.splitDockWidget(
                            dock, self.left_dock, Qt.Orientation.Horizontal
                        )
                elif (
                    self.agent_dock.isVisible()
                    and not self.agent_dock.isFloating()
                    and self.agent_dock is not dock
                ):
                    self.splitDockWidget(
                        self.agent_dock, dock, Qt.Orientation.Horizontal
                    )
                self.resizeDocks(
                    [dock], [self._dock_width], Qt.Orientation.Horizontal
                )
            elif side:
                self.resizeDocks(
                    [dock], [max(300, self.width() // 3)],
                    Qt.Orientation.Horizontal,
                )
            else:
                self.resizeDocks(
                    [dock], [self._dock_height], Qt.Orientation.Vertical
                )
        self._sync_layout_actions()

    def _tabify_docks(self, first: str, second: str) -> None:
        if first not in ("left", "agent", "bottom") or second not in (
            "left", "agent", "bottom"
        ) or first == second:
            return
        a = {
            "left": self.left_dock,
            "agent": self.agent_dock,
            "bottom": self.bottom_dock,
        }[first]
        b = {
            "left": self.left_dock,
            "agent": self.agent_dock,
            "bottom": self.bottom_dock,
        }[second]
        a.setFloating(False)
        b.setFloating(False)
        area = self.dockWidgetArea(a)
        if area == Qt.DockWidgetArea.NoDockWidgetArea:
            area = Qt.DockWidgetArea.LeftDockWidgetArea
        self.addDockWidget(area, b)
        self.tabifyDockWidget(a, b)
        a.show()
        b.show()
        a.raise_()

    def _reset_layout(self) -> None:
        self._layout_snapshot = None
        self._user_hidden.clear()
        self._bottom_minimized = False
        self.bottom.setMinimumHeight(170)
        self.bottom.setMaximumHeight(16777215)
        self.bottom.setMinimumWidth(0)
        self.bottom.setMaximumWidth(16777215)
        self.stack.setVisible(True)
        for dock, area in (
            (self.left_dock, Qt.DockWidgetArea.LeftDockWidgetArea),
            (self.agent_dock, Qt.DockWidgetArea.RightDockWidgetArea),
            (self.bottom_dock, Qt.DockWidgetArea.BottomDockWidgetArea),
        ):
            dock.setFloating(False)
            self.addDockWidget(area, dock)
            dock.show()
        if self.stack.currentIndex() != 1:
            self.left_dock.hide()
            self.agent_dock.hide()
            self.bottom_dock.hide()
        self._sizes_applied = False
        self._apply_split_sizes()

    def _restore_layout(self) -> None:
        snapshot = self._layout_snapshot
        self._layout_snapshot = None
        self._bottom_minimized = False
        self.bottom.setMinimumHeight(170)
        self.bottom.setMaximumHeight(16777215)
        self.bottom.setMinimumWidth(0)
        self.bottom.setMaximumWidth(16777215)
        self.stack.setVisible(True)
        if snapshot is not None:
            state = snapshot.get("dock_state")
            if state is not None:
                self.restoreState(state)
            self.stack.setCurrentIndex(int(snapshot.get("stack_index", 1)))
            self.stack.setVisible(bool(snapshot.get("viewer", True)))
            self.left_dock.setVisible(bool(snapshot.get("left", True)))
            self.agent_dock.setVisible(bool(snapshot.get("agent", True)))
            self.bottom_dock.setVisible(bool(snapshot.get("bottom", True)))
            self._user_hidden = {
                key for key in ("left", "agent", "bottom")
                if not snapshot.get(key, True)
            }
            if not self.bottom_dock.isFloating() and self.bottom_dock.isVisible():
                area = self.dockWidgetArea(self.bottom_dock)
                if area in (
                    Qt.DockWidgetArea.LeftDockWidgetArea,
                    Qt.DockWidgetArea.RightDockWidgetArea,
                ):
                    self.resizeDocks(
                        [self.bottom_dock],
                        [max(240, int(snapshot.get("bottom_width")
                                      or self._dock_width))],
                        Qt.Orientation.Horizontal,
                    )
                else:
                    self.resizeDocks(
                        [self.bottom_dock],
                        [max(170, int(snapshot.get("bottom_height")
                                      or self._dock_height))],
                        Qt.Orientation.Vertical,
                    )
        else:
            self._reset_layout()
        if self.stack.currentIndex() != 1:
            self.left_dock.hide()
            self.agent_dock.hide()
            self.bottom_dock.hide()
        self._sync_layout_actions()

    def _sync_layout_actions(self) -> None:
        if not self._panel_actions:
            return
        states = {
            "left": self.left_dock.isVisible(),
            "viewer": self.stack.isVisible() and self.stack.currentIndex() == 1,
            "agent": self.agent_dock.isVisible(),
            "bottom": self.bottom_dock.isVisible(),
        }
        for key, action in self._panel_actions.items():
            action.blockSignals(True)
            action.setChecked(bool(states.get(key, True)))
            action.blockSignals(False)
        for (kind, widget), action in self._tab_actions.items():
            tabs = self._tabs_for(kind)
            if tabs is None:
                continue
            index = tabs.indexOf(widget)
            if index < 0:
                continue
            action.blockSignals(True)
            action.setChecked(bool(tabs.tabBar().isTabVisible(index)))
            action.blockSignals(False)

    def _tab_context_menu(self, kind: str, pos) -> None:
        tabs = self._tabs_for(kind)
        if tabs is None:
            return
        index = tabs.tabBar().tabAt(pos)
        if index < 0:
            return
        widget = tabs.widget(index)
        menu = QMenu(self)
        hide = menu.addAction(f"Hide “{tabs.tabText(index)}”")
        hide.triggered.connect(
            lambda: self._set_tab_visible(kind, widget, False)
        )
        menu.addSeparator()
        if kind == "bottom":
            menu.addAction(self.act_min_bottom)
            menu.addAction(self.act_max_bottom)
            self._add_move_actions(menu)
        else:
            minimize = menu.addAction("Minimize this bar")
            minimize.triggered.connect(
                lambda: self._set_panel_visible(kind, False)
            )
            maximize = menu.addAction("Maximize this bar")
            maximize.triggered.connect(lambda: self._maximize_panel(kind))
            if kind in ("left", "agent"):
                self._add_panel_move_menu(menu, kind, f"Move {kind} panel")
        menu.addAction(self.act_restore_layout)
        menu.exec(tabs.tabBar().mapToGlobal(pos))

    def _build_menu(self) -> None:
        file_menu = self.menuBar().addMenu("&File")
        act_open = QAction("Open pack...", self)
        act_open.setShortcut("Ctrl+O")
        act_open.triggered.connect(self.pick_file)
        file_menu.addAction(act_open)
        act_folder = QAction("Open folder...", self)
        act_folder.triggered.connect(self.pick_folder)
        file_menu.addAction(act_folder)
        file_menu.addSeparator()
        act_open_view = QAction("Open view/session...", self)
        act_open_view.setShortcut("Ctrl+Shift+O")
        act_open_view.triggered.connect(self.load_view_dialog)
        file_menu.addAction(act_open_view)
        act_save_view = QAction("Save view/session...", self)
        act_save_view.setShortcut("Ctrl+Shift+S")
        act_save_view.triggered.connect(self.save_view_dialog)
        file_menu.addAction(act_save_view)
        file_menu.addSeparator()
        act_mf4 = QAction("Load MF4...", self)
        act_mf4.setShortcut("Ctrl+M")
        act_mf4.triggered.connect(self.pick_mf4)
        file_menu.addAction(act_mf4)
        file_menu.addSeparator()
        act_home = QAction("Start screen", self)
        act_home.triggered.connect(lambda: self.stack.setCurrentIndex(0))
        file_menu.addAction(act_home)
        file_menu.addSeparator()
        act_quit = QAction("Quit", self)
        act_quit.setShortcut("Ctrl+Q")
        act_quit.triggered.connect(self.close)
        file_menu.addAction(act_quit)

        tools_menu = self.menuBar().addMenu("&Tools")
        act_mcp = QAction("MCP setup...", self)
        act_mcp.triggered.connect(lambda: McpDialog(self).exec())
        tools_menu.addAction(act_mcp)
        act_export = QAction("Export...", self)
        act_export.setShortcut("Ctrl+E")
        act_export.triggered.connect(self._export_current)
        tools_menu.addAction(act_export)
        act_detect = QAction("Detect events (AEB/FCW/LDW)", self)
        act_detect.triggered.connect(lambda: self.detect_events(["AEB", "FCW", "LDW"]))
        tools_menu.addAction(act_detect)
        act_auto = QAction("Auto-align pack and MF4 clocks", self)
        act_auto.setShortcut("Ctrl+Shift+A")
        act_auto.triggered.connect(self.auto_align_clocks)
        tools_menu.addAction(act_auto)
        act_report = QAction("Export HTML event report...", self)
        act_report.setShortcut("Ctrl+Shift+E")
        act_report.triggered.connect(self.export_html_report)
        tools_menu.addAction(act_report)
        act_prev = QAction("Previous event", self)
        act_prev.setShortcut("Alt+Left")
        act_prev.triggered.connect(lambda: self.events_panel._step_event(-1))
        tools_menu.addAction(act_prev)
        act_next = QAction("Next event", self)
        act_next.setShortcut("Alt+Right")
        act_next.triggered.connect(lambda: self.events_panel._step_event(1))
        tools_menu.addAction(act_next)
        act_events = QAction("Export events...", self)
        act_events.triggered.connect(
            lambda: self.events_panel._export() if self.mf4 else self.pick_mf4()
        )
        tools_menu.addAction(act_events)

        self.act_guide = QAction("&Guide", self)
        self.act_guide.setToolTip("Open the bundled guide.txt help file")
        self.act_guide.setStatusTip("Open guide.txt in the default text viewer")
        self.act_guide.triggered.connect(self.open_guide)
        self.menuBar().addAction(self.act_guide)

        bars_menu = self.menuBar().addMenu("&Bars")
        bars_menu.setToolTip("Hide, minimize, maximize or reopen every bar and tab")
        self._build_layout_menu(bars_menu)

        help_menu = self.menuBar().addMenu("&Help")
        act_about = QAction("About", self)
        act_about.triggered.connect(self._about)
        help_menu.addAction(act_about)

    def open_guide(self) -> None:
        """Open guide.txt from the source tree or from the one-file build."""
        path = guide_path()
        if not path.exists():
            QMessageBox.warning(
                self,
                "Guide",
                f"guide.txt was not found.\n\nExpected:\n{path}",
            )
            return
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))):
            QMessageBox.warning(
                self,
                "Guide",
                f"Could not open guide.txt with the default text viewer.\n\n{path}",
            )
            return
        self.statusBar().showMessage(f"Opened {path.name}", 4000)

    def _about(self) -> None:
        QMessageBox.information(
            self,
            "pack-parser",
            "pack-parser 0.10.2\n\n"
            "Reads Matrix Client .pack recordings: camera JPEGs, per-frame channel "
            "payloads and the protobuf schema recovered from the Matrix Client "
            "binaries. Bounding boxes (pixel rectangles, pixel sizes and 3D boxes), "
            "lanes, ego motion and AEB/FCW flags are decoded from the pack itself.\n\n"
            "0.10.2: detector-space camera lanes, a draggable live speed badge, "
            "0.25x-4x timestamp-based replay, a movable Workbench dock, a "
            "scrollable News box for every warning, and only-visible-tab refresh "
            "for smooth split view. Also includes Odometry and Split views, "
            "explicit BEV/3D zoom, and readable exports for "
            "objects, lanes, odometry, channels, events, plots and MF4 data. Clock alignment "
            "uses several shared motion signals "
            "and event timing, allows negative offsets, and shows confidence, "
            "evidence and warnings. Events display a Pack evidence column so an "
            "MF4-only AEB/FCW/LDW window is never treated as pack-confirmed. "
            "Compare includes a side-by-side 3D/BEV tab and an A/B MF4 plot; Plots "
            "can filter by source, shade event windows and maximize; narrow tables "
            "show the full signal name on hover.\n\n"
            "0.9.1: every bar and tab can be hidden, reopened, minimized or "
            "maximized from the Bars menu or a right-click; Compare covers "
            "packs, a second MF4, a side-by-side scene and two code versions; the "
            "Note tab saves anywhere; reads and downloads show the rotating SWM "
            "card; the Code tab opens the SWM GitLab login and states plainly when "
            "there is not enough data to conclude why an event triggered or was "
            "inhibited.\n\n"
            "An ASAM MDF4 measurement is optional (Ctrl+M): load one for the decoded "
            "signal browser, lane-departure events and event export. Those views stay "
            "disabled until an MF4 is loaded.\n\n"
            "New in 0.8: a read-only Code tab for the ADAS source tree (working tree, "
            "branch, tag or commit) with AEB/FCW/LDW trigger and inhibit evidence "
            "compared against the MF4, plus stop distance in cm when the ego reaches "
            "zero speed. No API address is built in any more: every user enters their "
            "own endpoint. The start screen always appears first.\n\n"
            "New in 0.7: a Plots tab for pack metrics and MF4 signals, speed timeline "
            "with event windows, automatic clock "
            "alignment, event review notes, per-event HTML reports, derived "
            "signals, two-pack compare, a joined pack/CAN/MF4 table, stable track "
            "ages and motion trails, a \"why flagged?\" panel, shareable session "
            "files and a cached pack index for near-instant reopen.\n\n"
            "The agent panel connects to your own OpenAI-compatible endpoint, shows "
            "a green dot and Hello <name>@SWMotion, and can operate the app: jump to "
            "frames by event, speed, distance or any "
            "channel value, switch views, select or hide objects, open files, inspect "
            "connected source code, calculate "
            "statistics and write exports.\n\n"
            "Events export as folders with frame pictures, all signal values and the "
            "bounding boxes at that moment.",
        )

    # -- loading -----------------------------------------------------------

    def pick_file(self) -> None:
        start = self.settings.value("last_dir", str(Path.home()), type=str)
        path, _ = QFileDialog.getOpenFileName(self, "Open pack", start, "Pack files (*.pack);;All files (*)")
        if path:
            self.settings.setValue("last_dir", str(Path(path).parent))
            self.load_pack(path)

    def pick_folder(self) -> None:
        start = self.settings.value("last_dir", str(Path.home()), type=str)
        folder = QFileDialog.getExistingDirectory(self, "Folder with .pack files", start)
        if not folder:
            return
        packs = sorted(Path(folder).glob("*.pack"))
        if not packs:
            QMessageBox.information(self, "pack-parser", "No .pack files in that folder.")
            return
        if len(packs) == 1:
            self.settings.setValue("last_dir", folder)
            self.load_pack(str(packs[0]))
            return
        picker = QDialog(self)
        picker.setWindowTitle("Choose a pack")
        picker.resize(720, 420)
        lst = QListWidget()
        for p in packs:
            item = QListWidgetItem(f"{p.name}    ({p.stat().st_size / 1048576:.1f} MB)")
            item.setData(Qt.ItemDataRole.UserRole, str(p))
            lst.addItem(item)
        lst.setCurrentRow(0)
        open_btn = QPushButton("Open")
        open_btn.setObjectName("primary")
        lay = QVBoxLayout(picker)
        lay.addWidget(lst, 1)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(open_btn)
        lay.addLayout(row)

        def chosen():
            item = lst.currentItem()
            if item is not None:
                picker.accept()
                self.settings.setValue("last_dir", folder)
                self.load_pack(item.data(Qt.ItemDataRole.UserRole))

        open_btn.clicked.connect(chosen)
        lst.itemDoubleClicked.connect(lambda _: chosen())
        picker.exec()

    def load_pack(self, path: str) -> None:
        if self.worker is not None:
            return
        self.statusBar().showMessage(f"scanning {path} ...")
        self._show_busy(f"Reading {Path(path).name}...")
        self.progress = QProgressDialog("SWM — scanning pack...", "Cancel", 0, 100, self)
        self.progress.setWindowTitle("SWM")
        self.progress.setWindowModality(Qt.WindowModality.NonModal)
        self.progress.setMinimumDuration(0)
        self.progress.setValue(0)
        QTimer.singleShot(0, self._position_progress)
        self.worker = LoadWorker(path, self)
        self.worker.progress.connect(self._on_progress)
        self.worker.loaded.connect(self._on_loaded)
        self.worker.failed.connect(self._on_failed)
        self.progress.canceled.connect(self.worker.cancel)
        self.worker.start()

    def _on_progress(self, done: int, total: int) -> None:
        if self.progress is not None and total:
            self.progress.setValue(int(done * 100 / total))
            percent = int(done * 100 / total)
            self._busy_message = f"Reading pack... {percent}%"
            if self.busy.is_busy():
                self.busy.set_message(self._busy_message)

    def _position_progress(self) -> None:
        """Keep the small progress dialog out of the SWM card's way."""
        if self.progress is None:
            return
        rect = self.geometry()
        size = self.progress.sizeHint()
        self.progress.move(
            max(rect.left() + 20, rect.right() - size.width() - 30),
            max(rect.top() + 20, rect.bottom() - size.height() - 60),
        )

    def _on_failed(self, message: str) -> None:
        self._close_progress()
        self._hide_busy()
        if self._closing:
            return
        self.statusBar().showMessage("load failed")
        QMessageBox.critical(self, "pack-parser", f"Could not read pack:\n{message}")

    def _on_loaded(self, pack: Pack) -> None:
        if self._closing:
            return
        self._close_progress()
        self._hide_busy()
        self.pack = pack
        self.start.add_recent(str(pack.path))
        self.left.set_pack(pack)
        self.viewer.set_pack(pack)
        self.agent.set_pack(pack)
        self.export_panel.set_pack(pack)
        self.export_panel.set_context(self.mf4, self.offset)
        self.events_panel.set_pack(pack)
        self.code_panel.set_pack(pack)
        self.events_panel.set_fps(pack.fps())
        self.explain_panel.set_pack(pack)
        self.viewer.compare_panel.set_pack(pack)
        self.note_panel.set_context(
            pack=pack, mf4=self.mf4, code=self.code_panel.project
        )
        self.reviews = load_reviews(pack.path)
        self._apply_reviews(self.reviews)
        self._bottom_minimized = False
        self.bottom.setMinimumHeight(170)
        self.bottom.setMaximumHeight(16777215)
        self.bottom.setMinimumWidth(0)
        self.bottom.setMaximumWidth(16777215)
        self.stack.setCurrentIndex(1)
        QTimer.singleShot(0, self._apply_split_sizes)
        s = pack.summary()
        self.setWindowTitle(f"pack-parser - {pack.path.name}")
        self.statusBar().showMessage(
            f"{pack.path.name}  |  {s['frames']} frames  |  {s['channels']} channels  |  "
            f"{s['size'] / 1048576:.1f} MB  |  {s['opaque_bytes'] / 1048576:.1f} MB opaque"
        )
        if self.mf4 is not None:
            self._apply_offset_bounds()
            self.statusBar().showMessage("aligning pack and MF4 clocks ...")
            self._show_busy("Aligning pack and MF4 clocks from shared signals...")
            QApplication.processEvents()
            result = self._auto_align_result(quiet=True)
            if not result or not result.get("ok"):
                self.offset = self._default_offset(self.mf4)
            self._hide_busy()
            self.events_panel.set_offset(self.offset)
            self.viewer.set_context(self.mf4, self.offset)
            self.agent.set_mf4(self.mf4, self.offset)
            self.explain_panel.set_mf4(self.mf4)
            self.explain_panel.set_offset(self.offset)
            self.detect_events(
                [k for k, b in self.events_panel.kind_boxes.items() if b.isChecked()]
            )

        restore = self._restore_after_load
        self._restore_after_load = None
        if restore:
            self._pending_restore = restore
            mf4_path = restore.get("mf4") or ""
            if mf4_path and Path(mf4_path).exists():
                self.load_mf4(mf4_path)
            else:
                self._apply_restore(restore)
                self._pending_restore = None

    # -- MF4 / events ------------------------------------------------------

    def pick_mf4(self) -> None:
        start = self.settings.value("last_mf4_dir", str(Path.home()), type=str)
        path, _ = QFileDialog.getOpenFileName(
            self, "Load MF4", start,
            "MDF files (*.mf4 *.MF4 *.mdf *.MDF);;All files (*)",
        )
        if path:
            self.settings.setValue("last_mf4_dir", str(Path(path).parent))
            self.load_mf4(path)

    def load_mf4(self, path: str) -> None:
        if self.mf4_worker is not None:
            return
        self.statusBar().showMessage(f"reading {path} ...")
        self._show_busy(f"Reading {Path(path).name}...")
        self.left.mf4.set_loading(True, f"reading {Path(path).name} ...")
        self.events_panel.set_busy(True, "reading MF4 ...")
        self.mf4_worker = Mf4LoadWorker(path, self)
        self.mf4_worker.loaded.connect(self._on_mf4_loaded)
        self.mf4_worker.failed.connect(self._on_mf4_failed)
        self.mf4_worker.start()

    def _on_mf4_failed(self, message: str) -> None:
        self.mf4_worker = None
        self._hide_busy()
        self.left.mf4.set_loading(False, "no MF4 loaded")
        self.events_panel.set_busy(False)
        QMessageBox.critical(self, "pack-parser", f"Could not read MF4:\n{message}")

    def _on_mf4_loaded(self, mdf: MdfRecording) -> None:
        self.mf4_worker = None
        self._hide_busy()
        if self.mf4 is not None:
            self.mf4.close()
        self.mf4 = mdf
        self.left.mf4.set_recording(mdf)
        self.events_panel.set_recording(mdf)
        self.events_panel.set_busy(False)
        self._apply_offset_bounds()
        self.statusBar().showMessage("aligning pack and MF4 clocks ...")
        self._show_busy("Aligning pack and MF4 clocks from shared signals...")
        QApplication.processEvents()
        result = self._auto_align_result(quiet=True)
        if not result or not result.get("ok"):
            self.offset = self._default_offset(mdf)
        self._hide_busy()
        self.events_panel.set_offset(self.offset)
        self.viewer.set_context(mdf, self.offset)
        self.export_panel.set_context(mdf, self.offset)
        self.agent.set_mf4(mdf, self.offset)
        self.explain_panel.set_mf4(mdf)
        self.explain_panel.set_offset(self.offset)
        self.code_panel.set_mf4(mdf)
        self.viewer.compare_panel.set_mf4(mdf)
        self.viewer.compare_panel.set_code(self.code_panel.project)
        self.note_panel.set_context(
            pack=self.pack, mf4=mdf, code=self.code_panel.project
        )
        self.settings.setValue("last_mf4", str(mdf.path))
        self.statusBar().showMessage(
            f"{mdf.path.name}  |  {len(mdf.signal_names())} channels  |  "
            f"{mdf.duration():.1f} s"
        )
        self.detect_events(
            [k for k, b in self.events_panel.kind_boxes.items() if b.isChecked()]
        )
        restore = self._pending_restore
        if restore:
            self._pending_restore = None
            self._apply_restore(restore)

    def _offset_bounds(self) -> tuple[float, float]:
        if self.mf4 is None or self.pack is None:
            return -10000.0, 10000.0
        return offset_bounds(self.pack.duration(), self.mf4.duration())

    def _apply_offset_bounds(self) -> None:
        if self.mf4 is None or self.pack is None:
            return
        low, high = self._offset_bounds()
        self.events_panel.set_offset_range(low, high)

    def _default_offset(self, mdf: MdfRecording) -> float:
        if self.pack is None:
            return 0.0
        low, high = self._offset_bounds()
        try:
            events = mdf.detect_events()
        except Exception:  # noqa: BLE001
            events = []
        if events:
            # Put the first event in the middle of the pack; this is only a
            # starting point.  The shared-signal auto-align is preferred when it
            # can produce a result.
            return max(low, min(high, events[0].start - self.pack.duration() / 2))
        return max(low, min(high, (high + low) / 2))

    def _auto_align_result(self, quiet: bool = False) -> dict | None:
        """Run the multi-signal alignment and publish its evidence."""
        if self.pack is None or self.mf4 is None:
            return None
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            result = auto_align(self.pack, self.mf4)
        except Exception as exc:  # noqa: BLE001
            QApplication.restoreOverrideCursor()
            if not quiet:
                QMessageBox.critical(self, "Auto-align", f"Alignment failed:\n{exc}")
            return None
        finally:
            if QApplication.overrideCursor() is not None:
                QApplication.restoreOverrideCursor()
        self.events_panel.set_sync(result)
        if result.get("ok"):
            offset = float(result.get("offset", 0.0))
            bounds = result.get("offset_range") or {}
            low = float(bounds.get("min", self._offset_bounds()[0]))
            high = float(bounds.get("max", self._offset_bounds()[1]))
            offset = max(low, min(high, offset))
            self.events_panel.spin_offset.blockSignals(True)
            self.events_panel.spin_offset.setValue(offset)
            self.events_panel.spin_offset.blockSignals(False)
            self.set_offset(offset)
        elif not quiet:
            QMessageBox.information(
                self, "Auto-align",
                "The clocks could not be matched automatically.\n\n"
                + str(result.get("reason", "No usable shared signal.")),
            )
        return result

    def detect_events(self, kinds: list) -> None:
        if self.mf4 is None:
            self.pick_mf4()
            return
        try:
            self.events = self.mf4.detect_events(kinds)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.critical(self, "pack-parser", f"Event detection failed:\n{exc}")
            return
        matches = []
        if self.pack is not None and self.mf4 is not None:
            try:
                matches = match_events(
                    self.pack, self.mf4, self.offset, events=self.events
                )
            except Exception:  # noqa: BLE001 - evidence is optional
                matches = []
        self.events_panel.set_events(
            self.events,
            self.pack.fps() if self.pack else 25.0,
            sync=None,
            matches=matches,
        )
        self.events_panel.set_reviews(self.reviews)
        self.viewer.set_events(self.events, self.offset)
        self.explain_panel.set_events(self.events)
        self.explain_panel.set_offset(self.offset)
        if self.events:
            summary = ", ".join(f"{e.kind} {e.start:.1f}s" for e in self.events[:6])
            self.statusBar().showMessage(f"{len(self.events)} event(s): {summary}")
        else:
            self.statusBar().showMessage("no events found for the selected kinds")

    def set_offset(self, value: float) -> None:
        self.offset = float(value)
        if self.mf4 is None:
            return
        self.viewer.set_context(self.mf4, self.offset)
        self.viewer.set_events(self.events, self.offset)
        self.export_panel.set_context(self.mf4, self.offset)
        self.agent.set_offset(self.offset)
        self.explain_panel.set_offset(self.offset)
        self.events_panel.set_offset(self.offset)
        self.events_panel.set_fps(self.pack.fps() if self.pack else 25.0)
        self._sync_align_value()

    def center_events(self) -> None:
        if self.mf4 is None or self.pack is None or not self.events:
            return
        low, high = self._offset_bounds()
        target = max(low, min(high, self.events[0].start - self.pack.duration() / 2))
        self.events_panel.spin_offset.setValue(target)
        self.set_offset(target)

    def align_to_frame(self, mf4_time: float) -> None:
        if self.pack is None or self.mf4 is None:
            return
        times = self.pack.frame_times()
        idx = self.viewer.frame_index
        if not (0 <= idx < len(times)) or times[idx] is None:
            return
        low, high = self._offset_bounds()
        target = max(low, min(high, mf4_time - times[idx]))
        self.events_panel.spin_offset.setValue(target)
        self.set_offset(target)
        self.statusBar().showMessage(
            f"synced: frame {idx} ↔ MF4 {mf4_time:.2f} s (offset {target:+.2f} s)"
        )

    def _on_frame_changed(self, index: int) -> None:
        self._sync_align_value()

    def _sync_align_value(self) -> None:
        if self.pack is None or self.mf4 is None:
            return
        spin = self.events_panel.spin_align
        if spin.hasFocus():
            return
        times = self.pack.frame_times()
        idx = self.viewer.frame_index
        if 0 <= idx < len(times) and times[idx] is not None:
            spin.blockSignals(True)
            spin.setValue(self.offset + times[idx])
            spin.blockSignals(False)

    def _jump_to_frame(self, frame: int) -> None:
        if self.pack is None:
            return
        frame = max(0, min(len(self.pack.frames) - 1, frame))
        self.viewer.set_frame(frame)
        self.left.select_frame(frame)

    def _jump_mf4_time(self, mf4_time: float) -> None:
        if self.pack is None:
            return
        self.viewer._seek_time(float(mf4_time) - self.offset)
        self.left.select_frame(self.viewer.frame_index)

    # -- automatic clock alignment -----------------------------------------

    def auto_align_clocks(self) -> None:
        if self.pack is None or self.mf4 is None:
            QMessageBox.information(
                self, "Auto-align", "Open a pack and load its MF4 recording first."
            )
            return
        self._show_busy("Comparing shared motion signals and event timing...")
        QApplication.processEvents()
        result = self._auto_align_result(quiet=False)
        self._hide_busy()
        if not result:
            return
        if not result.get("ok"):
            self.statusBar().showMessage(
                "auto-align could not confirm the offset; set it by hand"
            )
            return
        confidence = result.get("confidence")
        warnings = result.get("warnings") or []
        self.statusBar().showMessage(
            f"auto-align: offset {self.offset:+.2f} s · "
            f"{result.get('method', '')} · confidence "
            f"{confidence if confidence is not None else 'n/a'}"
            + (f" · {len(warnings)} warning(s)" if warnings else "")
        )

    def export_html_report(self) -> None:
        if self.pack is None:
            QMessageBox.information(self, "HTML report", "Open a pack first.")
            return
        if not self.events and self.mf4 is not None:
            self.detect_events(
                [k for k, b in self.events_panel.kind_boxes.items() if b.isChecked()]
            )
        default = str(self.pack.path.with_name(self.pack.path.stem + "-events.html"))
        path, _ = QFileDialog.getSaveFileName(
            self, "Export HTML report", default, "HTML (*.html)"
        )
        if not path:
            return
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            manifest = write_html_report(
                self.pack,
                self.mf4,
                self.events,
                path,
                offset=self.offset,
                reviews=self.reviews,
            )
        except Exception as exc:  # noqa: BLE001
            QApplication.restoreOverrideCursor()
            QMessageBox.critical(self, "HTML report", f"Could not write the report:\n{exc}")
            return
        QApplication.restoreOverrideCursor()
        self.statusBar().showMessage(
            f"HTML report: {manifest.get('events', 0)} event(s), "
            f"{manifest.get('bytes', 0) / 1024:.0f} KB"
        )
        QMessageBox.information(
            self, "HTML report",
            f"Wrote {manifest.get('events', 0)} event(s) to\n{path}",
        )

    # -- compare ------------------------------------------------------------

    def pick_compare_pack(self) -> None:
        start = self.settings.value("last_dir", str(Path.home()), type=str)
        path, _ = QFileDialog.getOpenFileName(
            self, "Open pack B", start, "Pack files (*.pack);;All files (*)"
        )
        if path:
            self.settings.setValue("last_dir", str(Path(path).parent))
            self.load_compare_pack(path)

    def load_compare_pack(self, path: str) -> None:
        if self.compare_worker is not None:
            return
        self.statusBar().showMessage(f"opening comparison pack {Path(path).name} ...")
        self._show_busy(f"Reading comparison pack {Path(path).name}...")
        self.compare_worker = CompareLoadWorker(path, self)
        self.compare_worker.loaded.connect(self._on_compare_loaded)
        self.compare_worker.failed.connect(self._on_compare_failed)
        self.compare_worker.start()

    def _on_compare_loaded(self, pack: Pack) -> None:
        self.compare_worker = None
        self._hide_busy()
        self.compare_pack = pack
        self.viewer.compare_panel.set_compare_pack(pack)
        self.viewer.set_tab(8)
        self.statusBar().showMessage(
            f"comparing {self.pack.path.name if self.pack else 'A'} with {pack.path.name}"
        )

    def _on_compare_failed(self, message: str) -> None:
        self.compare_worker = None
        self._hide_busy()
        QMessageBox.critical(self, "Compare", f"Could not open pack B:\n{message}")

    # -- compare MF4 --------------------------------------------------------

    def pick_compare_mf4(self) -> None:
        start = self.settings.value("last_mf4_dir", str(Path.home()), type=str)
        path, _ = QFileDialog.getOpenFileName(
            self, "Open MF4 B", start,
            "MDF files (*.mf4 *.MF4 *.mdf *.MDF);;All files (*)",
        )
        if path:
            self.settings.setValue("last_mf4_dir", str(Path(path).parent))
            self.load_compare_mf4(path)

    def load_compare_mf4(self, path: str) -> None:
        if self.compare_mf4_worker is not None:
            return
        self.statusBar().showMessage(f"reading comparison MF4 {Path(path).name} ...")
        self._show_busy(f"Reading comparison MF4 {Path(path).name}...")
        self.compare_mf4_worker = Mf4LoadWorker(path, self)
        self.compare_mf4_worker.loaded.connect(self._on_compare_mf4_loaded)
        self.compare_mf4_worker.failed.connect(self._on_compare_mf4_failed)
        self.compare_mf4_worker.start()

    def _on_compare_mf4_loaded(self, mdf: MdfRecording) -> None:
        self.compare_mf4_worker = None
        self._hide_busy()
        if self.compare_mf4 is not None:
            self.compare_mf4.close()
        self.compare_mf4 = mdf
        # Counting channels and detecting events can take a moment on a large
        # recording; keep the SWM card visible while the comparison is built.
        self._busy_message = "Comparing MF4 recordings..."
        self._busy_pending += 1
        self.busy.show_busy(self._busy_message)
        QApplication.processEvents()
        self.viewer.compare_panel.set_mf4_b(mdf)
        self._hide_busy()
        self.viewer.set_tab(8)
        self.statusBar().showMessage(
            f"comparing MF4 A with {mdf.path.name}  |  {mdf.duration():.1f} s"
        )

    def _on_compare_mf4_failed(self, message: str) -> None:
        self.compare_mf4_worker = None
        self._hide_busy()
        QMessageBox.critical(self, "Compare", f"Could not open MF4 B:\n{message}")

    # -- reviews ------------------------------------------------------------

    def _apply_reviews(self, reviews: dict) -> None:
        self.reviews = dict(reviews or {})
        self.events_panel.set_reviews(self.reviews)
        self.explain_panel.set_reviews(self.reviews)
        self.viewer.set_reviews(self.reviews)

    def _toggle_review(self, row: int, reviewed: bool) -> None:
        if self.pack is None or not (0 <= row < len(self.events)):
            return
        from datetime import datetime

        event = self.events[row]
        key = review_key(event)
        entry = dict(self.reviews.get(key, {}))
        entry.update({
            "reviewed": bool(reviewed),
            "note": str(entry.get("note", "")),
            "kind": event.kind,
            "start": float(event.start),
            "end": float(event.end),
            "updated": datetime.now().isoformat(timespec="seconds"),
        })
        if not entry["reviewed"] and not entry["note"]:
            self.reviews.pop(key, None)
        else:
            self.reviews[key] = entry
        try:
            save_reviews(self.pack.path, self.reviews)
        except OSError as exc:
            QMessageBox.warning(self, "Review", f"Could not save the review:\n{exc}")
        self._apply_reviews(self.reviews)
        self.statusBar().showMessage(
            f"{'reviewed' if reviewed else 'unreviewed'} {event.kind} "
            f"{event.start:.2f}–{event.end:.2f} s"
        )

    def _reviews_changed(self, reviews: dict) -> None:
        self._apply_reviews(reviews)

    def _code_changed(self, project) -> None:
        """Share the connected source version with Explain and the agent."""
        self.code = project
        self.explain_panel.set_code(project)
        self.agent.set_code(project)
        self.viewer.compare_panel.set_code(project)
        self.note_panel.set_context(
            pack=self.pack, mf4=self.mf4, code=project
        )
        if project is None:
            self.statusBar().showMessage("project code link disconnected")
        else:
            self.statusBar().showMessage(
                f"code link: {project.display_name}"
            )

    # -- session files and last-state restore ------------------------------

    def _session_state(self) -> dict:
        return {
            "pack": str(self.pack.path) if self.pack is not None else "",
            "mf4": str(self.mf4.path) if self.mf4 is not None else "",
            "offset": float(self.offset),
            "frame": int(self.viewer.frame_index),
            "viewer_tab": int(self.viewer.tabs.currentIndex()),
            "bottom_tab": int(self.bottom.currentIndex()),
            "compare_pack": (
                str(self.compare_pack.path) if self.compare_pack is not None else ""
            ),
            "favorites": sorted(self.viewer.signals.favorites),
            "kinds": [
                k for k, b in self.events_panel.kind_boxes.items() if b.isChecked()
            ],
        }

    def save_view(self, path: str) -> str:
        session = Session.from_dict(self._session_state())
        save_session(path, session)
        return str(path)

    def save_view_dialog(self) -> None:
        if self.pack is None:
            QMessageBox.information(self, "Save view", "Open a pack first.")
            return
        default = str(self.pack.path) + ".view.json"
        path, _ = QFileDialog.getSaveFileName(
            self, "Save view/session", default, "JSON (*.json)"
        )
        if not path:
            return
        try:
            self.save_view(path)
            self.statusBar().showMessage(f"saved view {Path(path).name}")
        except OSError as exc:
            QMessageBox.warning(self, "Save view", f"Could not write the file:\n{exc}")

    def load_view(self, path: str) -> str:
        session = load_session(path)
        state = session.to_dict()
        target = Path(session.pack)
        if not target.exists():
            raise FileNotFoundError(f"pack not found: {target}")
        if self.pack is None or Path(self.pack.path) != target:
            self._restore_after_load = state
            self.load_pack(str(target))
            return f"opening {target.name}"
        mf4_path = session.mf4
        if mf4_path and Path(mf4_path).exists():
            if self.mf4 is None or Path(self.mf4.path) != Path(mf4_path):
                self._pending_restore = state
                self.load_mf4(mf4_path)
                return f"opening {Path(mf4_path).name}"
        self._apply_restore(state)
        return f"applied view {Path(path).name}"

    def load_view_dialog(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Open view/session", str(Path.home()), "JSON (*.json)"
        )
        if not path:
            return
        try:
            message = self.load_view(path)
            self.statusBar().showMessage(message)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Open view", f"Could not open the session:\n{exc}")

    def _apply_restore(self, state: dict) -> None:
        if self.pack is None:
            return
        try:
            offset = float(state.get("offset", 0.0) or 0.0)
        except (TypeError, ValueError):
            offset = 0.0
        if self.mf4 is not None:
            low, high = self._offset_bounds()
            offset = max(low, min(high, offset))
            self.events_panel.spin_offset.blockSignals(True)
            self.events_panel.spin_offset.setValue(offset)
            self.events_panel.spin_offset.blockSignals(False)
            self.set_offset(offset)
            if not self.events:
                self.detect_events(
                    [k for k, b in self.events_panel.kind_boxes.items() if b.isChecked()]
                )
        favorites = state.get("favorites") or []
        if favorites:
            self.viewer.signals.favorites = {str(name) for name in favorites}
            self.viewer.signals.model.set_favorites(self.viewer.signals.favorites)
        try:
            tab = int(state.get("viewer_tab", 0) or 0)
            self.viewer.set_tab(tab)
            bottom = int(state.get("bottom_tab", 0) or 0)
            self.bottom.setCurrentIndex(max(0, min(self.bottom.count() - 1, bottom)))
        except (TypeError, ValueError):
            pass
        try:
            frame = int(state.get("frame", 0) or 0)
        except (TypeError, ValueError):
            frame = 0
        self._jump_to_frame(frame)
        compare_path = state.get("compare_pack") or ""
        if compare_path and Path(compare_path).exists():
            if self.compare_pack is None or str(self.compare_pack.path) != compare_path:
                self.load_compare_pack(compare_path)

    def _restore_last_session(self) -> None:
        if os.environ.get("PACK_PARSER_NO_RESTORE"):
            return
        last_pack = self.settings.value("last_pack", "", type=str)
        if not last_pack or not Path(last_pack).exists():
            return
        state = {
            "pack": last_pack,
            "mf4": self.settings.value("last_mf4", "", type=str),
            "offset": self.settings.value("last_offset", 0.0, type=float),
            "frame": self.settings.value("last_frame", 0, type=int),
            "viewer_tab": self.settings.value("last_viewer_tab", 0, type=int),
            "bottom_tab": self.settings.value("last_bottom_tab", 0, type=int),
            "compare_pack": self.settings.value("last_compare_pack", "", type=str),
            "favorites": sorted(self.viewer.signals.favorites),
        }
        self._restore_after_load = state
        self.load_pack(last_pack)

    def export_events(self, options: dict) -> None:
        if self.pack is None or self.mf4 is None or self.events_worker is not None:
            return
        events = options.get("events") or self.events
        if not events:
            QMessageBox.information(self, "pack-parser", "Detect events first.")
            return
        signals = None
        if not options.get("all_signals", True):
            signals = self.left.mf4.selected_signals()
            if not signals:
                QMessageBox.information(
                    self, "pack-parser",
                    "Tick the signals to export in the MF4 tab on the left, "
                    "or choose “all MF4 signals”.",
                )
                return
        start = str(Path(self.pack.path).parent)
        folder = QFileDialog.getExistingDirectory(self, "Export events to folder", start)
        if not folder:
            return
        self.events_panel.set_busy(True, "reading signals — this can take ~30 s ...")
        self.events_panel.set_progress(0, len(events))
        self.events_worker = EventExportWorker(
            self.pack, self.mf4, events, folder, self.offset,
            options.get("pre", 1.5), options.get("post", 1.5), signals, self,
        )
        self.events_worker.progress.connect(self.events_panel.set_progress)
        self.events_worker.done.connect(self._events_exported)
        self.events_worker.failed.connect(self._events_export_failed)
        self.events_worker.start()

    def _events_exported(self, manifest: dict) -> None:
        self.events_worker = None
        self.events_panel.set_busy(False)
        self.events_panel.export_finished(manifest)
        total = sum(e.get("frames", 0) for e in manifest.get("events", []))
        self.statusBar().showMessage(
            f"exported {len(manifest.get('events', []))} event(s), {total} frames"
        )
        if manifest.get("events") and total == 0:
            QMessageBox.warning(
                self, "pack-parser",
                "The event windows contain no pack frames.\n\n"
                "Pack and MF4 use different clocks: set “MF4 time at frame 0” "
                "(or use Align to frame) so the event window overlaps the pack.",
            )

    def _events_export_failed(self, message: str) -> None:
        self.events_worker = None
        self.events_panel.set_busy(False)
        self.events_panel.export_failed(message)
        self.statusBar().showMessage("event export failed")

    def _close_progress(self) -> None:
        if self.worker is not None:
            self.worker.wait(100)
            self.worker = None
        if self.progress is not None:
            self.progress.close()
            self.progress = None

    # -- actions -----------------------------------------------------------

    def on_frame_selected(self, row: int) -> None:
        if self.pack is not None and row >= 0:
            self.viewer.set_frame(row)

    def _export_current(self) -> None:
        if self.pack is None:
            return
        self.export_panel.choose_and_export()

    # -- agent control -----------------------------------------------------

    def _agent_open_path(self, path: str) -> str:
        """Open a pack/MF4/folder on the agent's request."""
        target = Path(path).expanduser()
        if not target.exists():
            return f"not found: {target}"
        if target.is_dir():
            packs = sorted(target.glob("*.pack"))
            if not packs:
                return f"no .pack files in {target}"
            self.settings.setValue("last_dir", str(target))
            self.load_pack(str(packs[0]))
            return f"opening {packs[0].name} — {len(packs)} pack(s) in that folder"
        self.settings.setValue("last_dir", str(target.parent))
        suffix = target.suffix.lower()
        if suffix == ".pack":
            self.load_pack(str(target))
            return f"opening pack {target.name}"
        if suffix in (".mf4", ".mdf", ".dat"):
            self.load_mf4(str(target))
            return f"opening MF4 {target.name}"
        return f"unsupported file type: {suffix or 'none'}"

    def _agent_action(self, action: str, value=None) -> str:
        """UI actions the agent can perform (tabs, replay, selection, panels)."""
        viewer = self.viewer
        tabs = {
            "camera": viewer.canvas,
            "can": viewer.can_panel,
            "objects": viewer.objects,
            "bev": viewer.bev,
            "3d": viewer.scene3d,
            "signals": viewer.signals,
            "message": viewer.tree,
            "pack": viewer.overview,
            "compare": viewer.compare_panel,
            "join": viewer.join_panel,
            "plots": viewer.plots,
            "odometry": viewer.odometry,
            "split": viewer.split_view,
        }
        action = str(action or "").strip().lower()
        if action in tabs:
            page = tabs[action]
            index = viewer.tabs.indexOf(page)
            if action == "signals" and self.mf4 is None:
                return "the Signals tab needs an MF4; none is loaded"
            viewer.tabs.setCurrentIndex(index)
            return f"switched to {viewer.tabs.tabText(index)}"
        left_tabs = {
            "left_channels": self.left.channels,
            "left_frames": self.left.frames,
            "left_mf4": self.left.mf4,
        }
        if action in left_tabs:
            page = left_tabs[action]
            index = self.left.tabs.indexOf(page)
            if action == "left_mf4" and self.mf4 is None:
                return "the MF4 panel needs an MF4; none is loaded"
            self.left.tabs.setCurrentIndex(index)
            return f"switched the left panel to {self.left.tabs.tabText(index)}"
        if action == "play":
            viewer.btn_play.setChecked(True)
            return "replay playing"
        if action == "pause":
            viewer.btn_play.setChecked(False)
            return "replay paused"
        if action == "toggle_play":
            viewer.toggle_play()
            return f"replay {'playing' if viewer.btn_play.isChecked() else 'paused'}"
        if action == "select_object":
            try:
                uid = int(value)
            except (TypeError, ValueError):
                return "select_object needs the uid from objects_at"
            viewer._select_object(uid)
            return f"selected uid {uid}"
        if action == "clear_selection":
            viewer._select_object(None)
            return "selection cleared"
        if action in ("hide_object", "show_object"):
            try:
                uid = int(value)
            except (TypeError, ValueError):
                return f"{action} needs the uid from objects_at"
            hidden = viewer.objects.hidden_ids()
            if action == "hide_object":
                hidden.add(uid)
            else:
                hidden.discard(uid)
            viewer.objects.set_hidden(hidden)
            viewer._objects_hidden_changed(uid, action == "show_object")
            return f"{'hid' if action == 'hide_object' else 'showed'} uid {uid}"
        if action == "show_all_boxes":
            viewer.set_boxes_visible(True)
            return "all boxes visible"
        if action == "hide_all_boxes":
            viewer.set_boxes_visible(False)
            return "all boxes hidden"
        if action == "home":
            self.stack.setCurrentIndex(0)
            return "showing the start screen"
        if action == "open_export":
            self._show_workbench_tab(0)
            return "showing the export dock"
        if action == "reviews_changed":
            self._apply_reviews(value or {})
            return "reviews refreshed"
        if action == "open_events":
            self._show_workbench_tab(1)
            return "showing the events dock"
        if action == "open_explain":
            self._show_workbench_tab(2)
            return "showing the explain dock"
        if action == "open_code":
            self._show_workbench_tab(3)
            return "showing the project code dock"
        if action == "auto_align":
            self.auto_align_clocks()
            return "ran automatic clock alignment"
        if action == "export_report":
            self.export_html_report()
            return "opened the HTML report path picker"
        if action == "save_view":
            if not value:
                return "save_view needs a file path"
            try:
                path = self.save_view(str(value))
            except OSError as exc:
                return f"could not save the view: {exc}"
            return f"saved view {path}"
        if action == "load_view":
            if not value:
                return "load_view needs a file path"
            try:
                return self.load_view(str(value))
            except (OSError, ValueError) as exc:
                return f"could not load the view: {exc}"
        if action == "open_compare":
            self.pick_compare_pack()
            return "opened the comparison pack picker"
        if action == "load_mf4":
            self.pick_mf4()
            return "opened the MF4 file picker"
        return f"unknown app action: {action}"

    def _show_code_snippet(
        self, path: str, text: str, start: int | None = None,
        end: int | None = None, note: str = "",
    ) -> str:
        """Open the agent-requested code block as a focused subpage."""
        show_code_snippet(
            self, str(path), str(text), start=start, end=end, note=note
        )
        return f"opened code subpage: {path}"

    def closeEvent(self, event) -> None:  # noqa: N802
        self._closing = True
        if self._sizes_applied:
            self.settings.setValue(
                "dock_sizes",
                [max(180, self.left_dock.width()), max(220, self.agent_dock.width())],
            )
            if not self.bottom_dock.isFloating() and self.bottom_dock.isVisible():
                area = self.dockWidgetArea(self.bottom_dock)
                if area in (
                    Qt.DockWidgetArea.LeftDockWidgetArea,
                    Qt.DockWidgetArea.RightDockWidgetArea,
                ):
                    self.settings.setValue("dock_width", self.bottom_dock.width())
                else:
                    self.settings.setValue("dock_height", self.bottom_dock.height())
        if self.pack is not None:
            self.settings.setValue("last_pack", str(self.pack.path))
            self.settings.setValue(
                "last_mf4", str(self.mf4.path) if self.mf4 is not None else ""
            )
            self.settings.setValue("last_offset", float(self.offset))
            self.settings.setValue("last_frame", int(self.viewer.frame_index))
            self.settings.setValue("last_viewer_tab", int(self.viewer.tabs.currentIndex()))
            self.settings.setValue("last_bottom_tab", int(self.bottom.currentIndex()))
            self.settings.setValue(
                "last_compare_pack",
                str(self.compare_pack.path) if self.compare_pack is not None else "",
            )
        self.code_panel.stop()
        self.viewer.compare_panel.stop()
        for thread in (self.worker, self.mf4_worker, self.compare_worker,
                       self.compare_mf4_worker, self.events_worker,
                       getattr(self.agent, "connector", None),
                       getattr(self.agent, "worker", None)):
            if thread is None or not thread.isRunning():
                continue
            thread.requestInterruption()
            cancel = getattr(thread, "cancel", None)
            if callable(cancel):
                cancel()
            if not thread.wait(5000):
                thread.terminate()
                thread.wait(1500)
        self.busy.hide_busy()
        self.viewer.signals.stop_loading()
        self.viewer.plots.stop_plotting()
        if self.mf4 is not None:
            self.mf4.close()
            self.mf4 = None
        if self.compare_mf4 is not None:
            self.compare_mf4.close()
            self.compare_mf4 = None
        super().closeEvent(event)


def main(pack_path: str | None = None) -> int:
    app = QApplication.instance() or QApplication(sys.argv)
    app.setApplicationName("pack-parser")
    app.setApplicationDisplayName("Pack Parser")
    from ..paths import app_icon

    app.setWindowIcon(app_icon())
    theme.apply(app)
    win = MainWindow(pack_path)
    win.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
