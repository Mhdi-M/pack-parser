"""Desktop app: start screen, pack viewer, agent panel, export dock."""

from __future__ import annotations

import base64
import json
import os
import sys
from pathlib import Path

from PySide6.QtCore import QSettings, Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import QAction, QDesktopServices, QDragEnterEvent, QDropEvent
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QCheckBox,
    QDialog,
    QDockWidget,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QMessageBox,
    QProgressDialog,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QStackedWidget,
    QTabWidget,
    QTextBrowser,
    QToolBar,
    QToolButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .. import __version__
from ..align import auto_align, match_events, offset_bounds
from ..event_export import export_events
from ..ipc import IpcServer
from ..mf4 import MdfRecording
from ..pack import Pack, open_pack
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
from .analysis_panel import AnalysisPanel
from .app_api import AppApi
from .code_panel import CodePanel
from .events_panel import EventsPanel
from .explain_panel import ExplainPanel
from .export_panel import ExportPanel
from .guide_panel import open_guide
from .mf4_panel import Mf4Panel
from .mf4_workspace import Mf4Workspace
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

        from PySide6.QtGui import QPixmap

        from ..paths import resource_path

        self._cover = QPixmap(str(resource_path("pack-parser-cover.png")))
        self.cover = QLabel()
        self.cover.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.cover.setMinimumHeight(140)
        self.cover.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        title = QLabel("Pack Parser")
        title.setObjectName("title")
        title.setVisible(self._cover.isNull())
        subtitle = QLabel(
            "Matrix Client .pack recordings with ASAM MDF4 measurements: camera, "
            "objects, lanes, ego motion, events and synchronised MF4 signals."
        )
        subtitle.setObjectName("muted")
        subtitle.setWordWrap(True)

        drop = QFrame()
        drop.setObjectName("drop")
        drop.setMinimumHeight(200)
        dlay = QVBoxLayout(drop)
        dlay.setSpacing(12)
        hint = QLabel("Drop a .pack file here, or")
        hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        hint.setObjectName("muted")
        btn_file = QPushButton("Open pack…")
        btn_file.setObjectName("primary")
        btn_file.setMinimumWidth(150)
        btn_file.setToolTip("Choose one .pack recording (Ctrl+O)")
        btn_file.clicked.connect(self.openFileRequested)
        btn_folder = QPushButton("Open folder…")
        btn_folder.setMinimumWidth(150)
        btn_folder.setToolTip("Choose a folder and pick one of its .pack recordings")
        btn_folder.clicked.connect(self.openFolderRequested)
        row = QHBoxLayout()
        row.setSpacing(10)
        row.addStretch(1)
        row.addWidget(btn_file)
        row.addWidget(btn_folder)
        row.addStretch(1)
        mf4_hint = QLabel(
            "An MF4 measurement is optional. Load it after the pack (Ctrl+M); "
            "the clocks are synchronised automatically."
        )
        mf4_hint.setObjectName("muted")
        mf4_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        mf4_hint.setWordWrap(True)
        dlay.addStretch(1)
        dlay.addWidget(hint)
        dlay.addLayout(row)
        dlay.addWidget(mf4_hint)
        dlay.addStretch(1)

        self.recent = QListWidget()
        self.recent.setMaximumHeight(200)
        self.recent.setToolTip("Double-click a recent recording to open it")
        self.recent.itemDoubleClicked.connect(
            lambda item: self.recentRequested.emit(item.data(Qt.ItemDataRole.UserRole))
        )
        self.recent_title = QLabel("Recent recordings")
        self.recent_title.setObjectName("sectionTitle")
        version = QLabel(f"Version {__version__}  ·  Designed and developed by MM")
        version.setObjectName("muted")
        self._fill_recent()

        column = QWidget()
        column.setMaximumWidth(860)
        lay = QVBoxLayout(column)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(12)
        lay.addWidget(self.cover)
        lay.addWidget(title)
        lay.addWidget(subtitle)
        lay.addSpacing(4)
        lay.addWidget(drop)
        lay.addSpacing(8)
        lay.addWidget(self.recent_title)
        lay.addWidget(self.recent)
        lay.addStretch(1)
        lay.addWidget(version)

        outer = QHBoxLayout(self)
        outer.setContentsMargins(48, 48, 48, 24)
        outer.addStretch(1)
        outer.addWidget(column, 6)
        outer.addStretch(1)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        if not self._cover.isNull():
            width = max(200, min(860, self.cover.width()))
            height = max(140, min(int(width * 9 / 16), int(self.height() * 0.38)))
            self.cover.setPixmap(self._cover.scaled(
                width, height, Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            ))

    def _fill_recent(self) -> None:
        self.recent.clear()
        paths = self.settings.value("recent", [], type=list) or []
        for p in paths[:8]:
            if Path(p).exists():
                item = QListWidgetItem(p)
                item.setData(Qt.ItemDataRole.UserRole, p)
                self.recent.addItem(item)
        self.recent.setVisible(self.recent.count() > 0)
        if hasattr(self, "recent_title"):
            self.recent_title.setVisible(self.recent.count() > 0)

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

    def add_frame_pages(self, can_panel, message_tree) -> None:
        """CAN and Message tables of the current frame, after Channels/Frames/MF4."""
        self.tabs.addTab(can_panel, "CAN")
        self.tabs.setTabToolTip(self.tabs.count() - 1,
                                "Every decoded channel value of the current frame")
        self.tabs.addTab(message_tree, "Message")
        self.tabs.setTabToolTip(self.tabs.count() - 1,
                                "Raw protobuf message tree of the current frame")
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
    """Agent access: this PC, other computers (token) and MCP."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Agent access")
        self.resize(820, 620)
        self.window_ref = parent
        server = getattr(parent, "_ipc", None)

        title = QLabel("Agent access")
        title.setObjectName("sectionTitle")
        intro = QLabel(
            "Agents and scripts can read every value and run every action of this "
            "window. On this PC no token is needed. Other computers need network "
            "access switched on and the access token."
        )
        intro.setWordWrap(True)
        intro.setObjectName("muted")

        self.network_box = QCheckBox("Allow access from other computers on the network")
        self.network_box.setChecked(bool(server and server.network))
        self.network_box.toggled.connect(self._network_toggled)

        self.token_edit = QLineEdit(server.token if server else "")
        self.token_edit.setReadOnly(True)
        self.token_edit.setMinimumWidth(260)
        copy_token = QPushButton("Copy token")
        copy_token.clicked.connect(
            lambda: QApplication.clipboard().setText(self.token_edit.text())
        )
        new_token = QPushButton("New token")
        new_token.setToolTip("Invalidate the old token for every remote agent")
        new_token.clicked.connect(self._new_token)
        token_row = QHBoxLayout()
        token_label = QLabel("Access token")
        token_label.setObjectName("fieldLabel")
        token_row.addWidget(token_label)
        token_row.addWidget(self.token_edit, 1)
        token_row.addWidget(copy_token)
        token_row.addWidget(new_token)

        self.address_label = QLabel("")
        self.address_label.setWordWrap(True)
        self.address_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )

        self.examples = QTextBrowser()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 16)
        lay.setSpacing(10)
        lay.addWidget(title)
        lay.addWidget(intro)
        lay.addWidget(self.network_box)
        lay.addLayout(token_row)
        lay.addWidget(self.address_label)
        lay.addWidget(self.examples, 1)
        row = QHBoxLayout()
        row.addStretch(1)
        ok = QPushButton("Close")
        ok.clicked.connect(self.accept)
        row.addWidget(ok)
        lay.addLayout(row)
        self._refresh()

    def _server(self):
        return getattr(self.window_ref, "_ipc", None)

    def _network_toggled(self, enabled: bool) -> None:
        window = self.window_ref
        if window is not None and hasattr(window, "set_network_access"):
            window.set_network_access(bool(enabled))
        self._refresh()

    def _new_token(self) -> None:
        window = self.window_ref
        if window is not None and hasattr(window, "renew_access_token"):
            window.renew_access_token()
        self._refresh()

    def _refresh(self) -> None:
        server = self._server()
        if server is None or not server.listening:
            self.address_label.setText("Agent access is not running.")
            self.examples.setHtml("")
            return
        from ..ipc import local_addresses

        port = server.port
        token = server.token
        self.token_edit.setText(token)
        addresses = local_addresses() if server.network else []
        if server.network:
            where = ", ".join(f"{a}:{port}" for a in addresses) or f"0.0.0.0:{port}"
            self.address_label.setText(
                f"Listening on this PC (127.0.0.1:{port}) and on the network: {where}. "
                "Windows may ask once to allow the app through the firewall."
            )
        else:
            self.address_label.setText(
                f"Listening on this PC only: 127.0.0.1:{port}"
            )
        remote = addresses[0] if addresses else "<this-pc-address>"
        self.examples.setHtml(
            "<h4>This PC</h4>"
            "<pre>py -3.12 -m packparser.ipc help\n"
            "py -3.12 -m packparser.ipc state\n"
            f"curl http://127.0.0.1:{port}/help</pre>"
            "<h4>Another computer (network access on)</h4>"
            f"<pre>curl -H \"Authorization: Bearer {token}\" http://{remote}:{port}/state\n"
            f"curl -X POST -H \"Authorization: Bearer {token}\" "
            f"-d \"{{\\\"method\\\": \\\"frame.set\\\", \\\"params\\\": {{\\\"frame\\\": 120}}}}\" "
            f"http://{remote}:{port}/call\n"
            f"py -3.12 -m packparser.ipc --host {remote} --port {port} --token {token} help</pre>"
            "<p>JSON lines on the same port: send "
            "<code>{\"method\": ..., \"params\": {...}, \"token\": ...}</code> per line.</p>"
            "<h4>MCP</h4>"
            "<pre>py -3.12 -m packparser mcp</pre>"
            "<p>The tools <code>app_help</code> and <code>app_call</code> reach this "
            "window. For a remote window set <code>PACK_PARSER_IPC_CLIENT_HOST</code>, "
            "<code>PACK_PARSER_IPC_PORT</code> and <code>PACK_PARSER_IPC_TOKEN</code> "
            "for the MCP server.</p>"
        )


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
        self.theme_mode = str(
            self.settings.value("theme", "dark") or "dark"
        ).strip().lower()
        if self.theme_mode not in ("dark", "light"):
            self.theme_mode = "dark"
        app = QApplication.instance()
        if app is not None:
            self.theme_mode = theme.apply(app, self.theme_mode)
        # The stylesheet lives on this window from now on (fast theme switch).
        theme.set_target(self)
        self._closing = False
        self._restore_after_load: dict | None = None
        self._busy_pending = 0
        self._busy_message = "Loading..."
        self._layout_snapshot: dict | None = None
        self._tab_actions: dict[tuple[str, QWidget], QAction] = {}
        self._panel_actions: dict[str, QAction] = {}
        self._move_actions: dict[str, QAction] = {}
        self._pending_restore: dict | None = None
        self.sync_result: dict | None = None
        self._pending_mf4: str | None = None
        self._pending_frame: int | None = None

        self.start = StartPage()
        self.viewer = Viewer()
        self.agent = AgentPanel()
        self.left = LeftPanel()
        self.left.add_frame_pages(self.viewer.can_panel, self.viewer.tree)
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
        self.bottom.addTab(self.note_panel, "Note")
        self.bottom.addTab(self.news_panel, "Logs")
        # The workbench is deliberately small: Save data, Note and Logs only.
        # Events/Explain/Code now live with the data they explain.
        self.bottom.setMinimumHeight(170)
        self.bottom.setMaximumHeight(16777215)
        self.bottom.setMinimumWidth(0)
        self.bottom.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding
        )
        self._bottom_minimized = False
        self.bottom.tabBar().tabBarClicked.connect(self._bottom_tab_clicked)
        self.bottom.currentChanged.connect(self._bottom_tab_changed)

        # Agent + Code share one page, opened from the Agent toolbar tick.
        self.agent_workspace = QWidget()
        agent_lay = QHBoxLayout(self.agent_workspace)
        agent_lay.setContentsMargins(0, 0, 0, 0)
        agent_lay.setSpacing(0)
        self.agent_splitter = QSplitter(Qt.Orientation.Horizontal)
        self.agent_splitter.setChildrenCollapsible(False)
        self.agent_splitter.addWidget(self.agent)
        self.agent_splitter.addWidget(self.code_panel)
        self.agent_splitter.setStretchFactor(0, 1)
        self.agent_splitter.setStretchFactor(1, 1)
        self.agent_splitter.setSizes([560, 620])
        agent_lay.addWidget(self.agent_splitter)

        # One page for every MF4 tool, including the synchronised pack table.
        self.mf4_workspace = Mf4Workspace(
            self.viewer.signals,
            self.viewer.plots,
            self.viewer.compare_panel,
            self.events_panel,
            self.explain_panel,
            self.viewer.join_panel,
        )
        self.mf4_workspace.loadRequested.connect(self.pick_mf4)
        self.mf4_workspace.autoAlignRequested.connect(self.auto_align_clocks)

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
        self.left_dock = QDockWidget("Browser", self)
        self.left_dock.setObjectName("leftDock")
        self.left_dock.setAllowedAreas(Qt.DockWidgetArea.AllDockWidgetAreas)
        self.left_dock.setFeatures(dock_features)
        self.left_dock.setWidget(self.left)
        self.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, self.left_dock)

        self.agent_dock = QDockWidget("Agent & Code", self)
        self.agent_dock.setObjectName("agentDock")
        self.agent_dock.setAllowedAreas(Qt.DockWidgetArea.AllDockWidgetAreas)
        self.agent_dock.setFeatures(dock_features)
        self.agent_dock.setWidget(self.agent_workspace)
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.agent_dock)

        self.mf4_dock = QDockWidget("MF4 & Sync", self)
        self.mf4_dock.setObjectName("mf4Dock")
        self.mf4_dock.setAllowedAreas(Qt.DockWidgetArea.AllDockWidgetAreas)
        self.mf4_dock.setFeatures(dock_features)
        # The MF4 tools have wide toolbars; a scroll area lets the panel open
        # at a comfortable width instead of forcing the camera to its minimum.
        self.mf4_scroll = QScrollArea()
        self.mf4_scroll.setWidgetResizable(True)
        self.mf4_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.mf4_scroll.setWidget(self.mf4_workspace)
        self.mf4_dock.setWidget(self.mf4_scroll)
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.mf4_dock)

        self.analysis_panel = AnalysisPanel()
        self.analysis_dock = QDockWidget("Analysis", self)
        self.analysis_dock.setObjectName("analysisDock")
        self.analysis_dock.setAllowedAreas(Qt.DockWidgetArea.AllDockWidgetAreas)
        self.analysis_dock.setFeatures(dock_features)
        self.analysis_dock.setWidget(self.analysis_panel)
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.analysis_dock)

        self.bottom_dock = QDockWidget("Workbench", self)
        self.bottom_dock.setObjectName("workbenchDock")
        self.bottom_dock.setAllowedAreas(Qt.DockWidgetArea.AllDockWidgetAreas)
        self.bottom_dock.setFeatures(dock_features)
        self.bottom_dock.setWidget(self.bottom)
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.bottom_dock)

        # Default view: camera + timeline only.  Browser, MF4 & Sync, Agent &
        # Code and the Workbench open from the toolbar or the View menu.
        self.left_dock.hide()
        self.agent_dock.hide()
        self.mf4_dock.hide()
        self.analysis_dock.hide()
        self.bottom_dock.hide()
        for dock in (self.left_dock, self.agent_dock, self.mf4_dock,
                     self.analysis_dock, self.bottom_dock):
            dock.visibilityChanged.connect(self._dock_visibility_changed)
            dock.topLevelChanged.connect(self._dock_visibility_changed)
        self._dock_height = int(self.settings.value("dock_height", 360) or 360)
        self._dock_height = max(180, min(1000, self._dock_height))
        self._dock_width = int(self.settings.value("dock_width", 430) or 430)
        self._dock_width = max(320, min(900, self._dock_width))
        self._dock_sizes = self._saved_sizes(
            self.settings.value("dock_sizes"), [250, 430]
        )
        self._user_hidden: set[str] = {"left", "agent", "mf4", "analysis", "bottom"}
        self._sizes_applied = False
        self._ipc: IpcServer | None = None

        self.viewer_page = QWidget()
        vlay = QVBoxLayout(self.viewer_page)
        vlay.setContentsMargins(10, 10, 10, 10)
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
        self.viewer.plotRequested.connect(self._show_plot_page)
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
            lambda: self._show_agent_page("code")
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
        self.viewer.viewsChanged.connect(self._sync_layout_actions)
        self.viewer.speedHudChanged.connect(self._save_speed_hud)
        self.analysis_panel.frameRequested.connect(self._jump_to_frame)
        self.analysis_panel.seekRequested.connect(
            lambda t: (self.viewer._seek_time(float(t)), self.left.select_frame(self.viewer.frame_index))
        )
        self.analysis_panel.openRunRequested.connect(self.open_run)
        self.analysis_panel.openFrameRequested.connect(
            lambda pack, mf4, frame: self.open_run(pack, mf4, frame)
        )
        self.viewer.frameChanged.connect(self.analysis_panel.set_frame)
        self._install_music_notch()
        self._restore_speed_hud()

        self._build_toolbar()
        self._build_menu()
        self._install_layout_controls()
        self.left.tabs.currentChanged.connect(self._sync_layout_actions)
        self.left.tabs.currentChanged.connect(
            lambda index: self.viewer.refresh_browser_page(self.left.tabs.widget(index))
        )
        self.viewer.browserPageRequested.connect(self._show_left_page)
        self.api = AppApi(self)
        self._build_status_bar()
        self._start_ipc()
        self._stack_changed(self.stack.currentIndex())
        self._update_sync_chip()
        self.statusBar().showMessage("Ready")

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

    def _install_music_notch(self) -> None:
        """Hidden extra: hold Ctrl and type M U S I C (see music_notch.py)."""
        from .music_notch import MusicNotch, MusicSequence

        self.music_notch = MusicNotch(self)
        self.music_sequence = MusicSequence(self.pick_mf4, self)
        self.music_sequence.triggered.connect(self.music_notch.play)
        app = QApplication.instance()
        if app is not None:
            app.installEventFilter(self.music_sequence)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        notch = getattr(self, "music_notch", None)
        if notch is not None and notch.isVisible():
            notch.reposition()
        if hasattr(self, "busy"):
            central = self.centralWidget()
            self.busy.setGeometry(
                central.geometry() if central is not None else self.rect()
            )
            if self.busy.isVisible():
                self.busy.raise_()
        # Logs live in the workbench dock now; nothing floats over the UI.

    # -- bar / tab layout ---------------------------------------------------

    def _build_layout_menu(self, menu: QMenu) -> None:
        for key, label in (
            ("viewer", "Viewer"),
            ("left", "Browser panel (channels, frames, MF4 signals)"),
            ("mf4", "MF4 && Sync panel"),
            ("analysis", "Analysis panel (delays, lanes, compare, batch)"),
            ("agent", "Agent && Code panel"),
            ("bottom", "Workbench (save data, notes, logs)"),
        ):
            action = QAction(label, self)
            action.setCheckable(True)
            action.setChecked(key == "viewer")
            action.toggled.connect(
                lambda checked, k=key: self._set_panel_visible(k, checked)
            )
            menu.addAction(action)
            self._panel_actions[key] = action

        menu.addSeparator()
        self.act_restore_layout = QAction("Restore layout", self)
        self.act_restore_layout.setToolTip("Show every panel at its previous size")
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
            (self.bottom, "bottom", "Workbench tabs"),
            (self.viewer.tabs, "viewer", "Viewer pages"),
            (self.left.tabs, "left", "Browser tabs"),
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

        # CAN and Message used to sit in a separate camera toolbar.  Keep
        # them one click away at the top of the View menu instead.
        first = menu.actions()[0] if menu.actions() else None
        for page in (self.viewer.can_panel, self.viewer.tree):
            action = self._tab_actions.get(("left", page))
            if action is None:
                continue
            if first is not None:
                menu.insertAction(first, action)
            else:
                menu.addAction(action)
        if first is not None:
            menu.insertSeparator(first)

        menu.addSeparator()
        for kind, label in (
            ("left", "Move Browser panel"),
            ("agent", "Move Agent && Code panel"),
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
                "Layout to hide, maximize or move this panel"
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
        button.setText("Layout")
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
            minimize = QAction("Hide this panel", menu)
            minimize.triggered.connect(
                lambda: self._set_panel_visible(kind, False)
            )
            menu.addAction(minimize)
            maximize = QAction("Maximize this panel", menu)
            maximize.triggered.connect(lambda: self._maximize_panel(kind))
            menu.addAction(maximize)
            if kind in ("left", "agent"):
                self._add_panel_move_menu(menu, kind, "Move this panel")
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
            "mf4": self.mf4_dock,
            "analysis": self.analysis_dock,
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
            was_visible = docks[key].isVisible()
            docks[key].setVisible(bool(visible))
            if visible and not was_visible:
                QTimer.singleShot(0, lambda k=key: self._fit_dock(k))
        else:
            return
        action = self._panel_actions.get(key)
        if action is not None:
            action.blockSignals(True)
            action.setChecked(bool(visible))
            action.blockSignals(False)
        self._sync_layout_actions()

    #: Comfortable widths for side-docked panels, as a share of the window
    #: with a pixel floor; the camera always keeps the larger part.
    _DOCK_WIDTH = {"left": (0.20, 280), "mf4": (0.46, 560), "agent": (0.36, 440),
                   "analysis": (0.50, 620), "bottom": (0.30, 420)}

    def _fit_dock(self, key: str) -> None:
        """Give a newly shown side panel a readable width without crushing
        the camera (never more than about half the window)."""
        dock = {
            "left": self.left_dock, "agent": self.agent_dock,
            "mf4": self.mf4_dock, "analysis": self.analysis_dock,
            "bottom": self.bottom_dock,
        }.get(key)
        if dock is None or dock.isFloating() or not dock.isVisible():
            return
        area = self.dockWidgetArea(dock)
        if area not in (
            Qt.DockWidgetArea.LeftDockWidgetArea,
            Qt.DockWidgetArea.RightDockWidgetArea,
        ):
            return
        share, floor = self._DOCK_WIDTH.get(key, (0.3, 360))
        target = int(self.width() * share)
        target = max(floor, min(target, int(self.width() * 0.52)))
        self.resizeDocks([dock], [target], Qt.Orientation.Horizontal)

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
        if kind == "viewer":
            if visible:
                self.viewer.show_page(widget)
            else:
                self.viewer._view_toggled(widget, False)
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
            "mf4": self.mf4_dock.isVisible(),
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
            for dock in (self.left_dock, self.agent_dock, self.mf4_dock, self.bottom_dock):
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
        """Clicking a bottom tab reopens the toolbar after Toolbars -> Minimize."""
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
            # Default view: viewer + workbench.  The three tool docks stay
            # exactly as the user left them.
            self.left_dock.setVisible("left" not in self._user_hidden)
            self.agent_dock.setVisible("agent" not in self._user_hidden)
            self.mf4_dock.setVisible("mf4" not in self._user_hidden)
            self.analysis_dock.setVisible("analysis" not in self._user_hidden)
            self.bottom_dock.setVisible(
                not self._bottom_minimized and "bottom" not in self._user_hidden
            )
            QTimer.singleShot(0, self._apply_split_sizes)
        else:
            self.left_dock.setVisible(False)
            self.agent_dock.setVisible(False)
            self.mf4_dock.setVisible(False)
            self.analysis_dock.setVisible(False)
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
            index, f"Logs ({count})" if count else "Logs"
        )
        if count:
            self.statusBar().showMessage(
                f"{count} new message{'s' if count != 1 else ''} in the Logs tab",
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
            (self.mf4_dock, Qt.DockWidgetArea.RightDockWidgetArea),
            (self.bottom_dock, Qt.DockWidgetArea.BottomDockWidgetArea),
        ):
            dock.setFloating(False)
            self.addDockWidget(area, dock)
            dock.show()
        if self.stack.currentIndex() != 1:
            self.left_dock.hide()
            self.agent_dock.hide()
            self.mf4_dock.hide()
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
            self.left_dock.setVisible(bool(snapshot.get("left", False)))
            self.agent_dock.setVisible(bool(snapshot.get("agent", False)))
            self.mf4_dock.setVisible(bool(snapshot.get("mf4", False)))
            self.bottom_dock.setVisible(bool(snapshot.get("bottom", True)))
            self._user_hidden = {
                key for key in ("left", "agent", "mf4", "bottom")
                if not snapshot.get(key, False)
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
            self.mf4_dock.hide()
            self.bottom_dock.hide()
        self._sync_layout_actions()

    def _sync_layout_actions(self) -> None:
        if not self._panel_actions:
            return
        states = {
            "left": self.left_dock.isVisible(),
            "viewer": self.stack.isVisible() and self.stack.currentIndex() == 1,
            "agent": self.agent_dock.isVisible(),
            "mf4": self.mf4_dock.isVisible(),
            "analysis": self.analysis_dock.isVisible(),
            "bottom": self.bottom_dock.isVisible(),
        }
        for key, action in self._panel_actions.items():
            action.blockSignals(True)
            action.setChecked(bool(states.get(key, True)))
            action.blockSignals(False)
        for key, name in (
            ("left", "act_tb_sections"),
            ("agent", "act_tb_agent"),
            ("mf4", "act_tb_mf4"),
            ("analysis", "act_tb_analysis"),
            ("bottom", "act_tb_workbench"),
        ):
            action = getattr(self, name, None)
            if action is not None:
                action.blockSignals(True)
                action.setChecked(bool(states.get(key, False)))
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
            minimize = menu.addAction("Hide this panel")
            minimize.triggered.connect(
                lambda: self._set_panel_visible(kind, False)
            )
            maximize = menu.addAction("Maximize this panel")
            maximize.triggered.connect(lambda: self._maximize_panel(kind))
            if kind in ("left", "agent"):
                self._add_panel_move_menu(menu, kind, "Move this panel")
        menu.addAction(self.act_restore_layout)
        menu.exec(tabs.tabBar().mapToGlobal(pos))

    def _build_toolbar(self) -> None:
        """Main toolbar: file actions, sync status, panels, save, theme, help.

        Grouped left to right in the order a reviewer works: open data, check
        the synchronisation, open the panels needed, save the results.
        """
        toolbar = QToolBar("Main toolbar", self)
        toolbar.setObjectName("mainToolbar")
        toolbar.setMovable(False)
        toolbar.setFloatable(False)
        toolbar.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        toolbar.setContextMenuPolicy(Qt.ContextMenuPolicy.PreventContextMenu)
        self.addToolBar(Qt.ToolBarArea.TopToolBarArea, toolbar)
        self.main_toolbar = toolbar

        def add(text, slot, checkable=False, checked=False, tip=""):
            action = QAction(text, self)
            action.setCheckable(bool(checkable))
            if tip:
                action.setToolTip(tip)
            if checkable:
                action.setChecked(bool(checked))
                action.toggled.connect(slot)
            else:
                action.triggered.connect(lambda _checked=False, s=slot: s())
            toolbar.addAction(action)
            return action

        self.act_tb_open = add("Open pack", self.pick_file, tip="Open a .pack recording (Ctrl+O)")
        self.act_tb_mf4_load = add(
            "Load MF4", self.pick_mf4,
            tip="Attach the MF4 measurement of the same run (Ctrl+M)",
        )
        toolbar.addSeparator()
        self.sync_chip = QToolButton()
        self.sync_chip.setObjectName("syncChip")
        self.sync_chip.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        self.sync_chip.clicked.connect(self._sync_chip_clicked)
        toolbar.addWidget(self.sync_chip)

        spacer = QWidget(self)
        spacer.setObjectName("toolbarSpacer")
        spacer.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        spacer.setStyleSheet("background: transparent;")
        spacer.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        toolbar.addWidget(spacer)

        self.act_tb_sections = add(
            "Browser", lambda checked: self._set_panel_visible("left", checked),
            True, False, "Channels, frames and MF4 signal list",
        )
        self.act_tb_mf4 = add(
            "MF4 && Sync", lambda checked: self._set_panel_visible("mf4", checked),
            True, False, "Signals, plots, events, explain, join and compare",
        )
        self.act_tb_analysis = add(
            "Analysis", lambda checked: self._set_panel_visible("analysis", checked),
            True, False, "Event delays & KPIs, lanes & LDW, compare runs, batch dashboard",
        )
        self.act_tb_agent = add(
            "Agent", lambda checked: self._set_panel_visible("agent", checked),
            True, False, "Agent chat and source-code evidence",
        )
        self.act_tb_workbench = add(
            "Workbench", lambda checked: self._set_panel_visible("bottom", checked),
            True, False, "Save data, notes and logs",
        )
        toolbar.addSeparator()
        self.act_tb_save = add(
            "Save data…", self.open_save_data,
            tip="Choose what to save and write it to a new folder (Ctrl+E)",
        )
        save_button = toolbar.widgetForAction(self.act_tb_save)
        if save_button is not None:
            save_button.setObjectName("primaryAction")
        toolbar.addSeparator()
        self.act_theme = add("Light mode", self.toggle_theme, tip="Switch the colour theme")
        self.act_guide = add("Guide", self.show_guide, tip="Open the user guide (F1)")
        self._update_theme_action()
        self._update_action_states()

    def _update_action_states(self) -> None:
        """Enable only the actions that make sense for what is open."""
        has_pack = self.pack is not None
        for name in ("act_tb_save",):
            action = getattr(self, name, None)
            if action is not None:
                action.setEnabled(has_pack)

    def _update_theme_action(self) -> None:
        action = getattr(self, "act_theme", None)
        if action is not None:
            action.setText("Light mode" if self.theme_mode == "dark" else "Dark mode")

    def toggle_theme(self) -> None:
        self.set_theme("light" if self.theme_mode == "dark" else "dark")

    def set_theme(self, mode: str) -> str:
        self.theme_mode = theme.apply(QApplication.instance(), str(mode))
        self.settings.setValue("theme", self.theme_mode)
        self.refresh_theme()
        return self.theme_mode

    def refresh_theme(self) -> None:
        """Repaint custom-painted widgets and refresh derived theme colours."""
        for widget in QApplication.allWidgets():
            if widget.isVisible():
                widget.update()
        self.news_panel.refresh_theme()
        self._update_theme_action()
        self._update_sync_chip()
        self._sync_layout_actions()
        self.statusBar().showMessage(f"{self.theme_mode.title()} theme", 2500)

    def open_save_data(self) -> None:
        """Show the Save data page of the Workbench."""
        if self.stack.currentIndex() != 1 and self.pack is not None:
            self.stack.setCurrentIndex(1)
        self._set_panel_visible("bottom", True)
        self._show_workbench_tab(self.bottom.indexOf(self.export_panel))

    # -- status bar & sync chip ---------------------------------------------

    def _build_status_bar(self) -> None:
        bar = self.statusBar()
        bar.setSizeGripEnabled(True)
        self.status_pack = QLabel("No pack")
        self.status_mf4 = QLabel("No MF4")
        self.status_frame = QLabel("")
        for label in (self.status_frame, self.status_mf4, self.status_pack):
            bar.addPermanentWidget(label)
        self.credit = QLabel("Designed and developed by MM")
        self.credit.setObjectName("credit")
        bar.addPermanentWidget(self.credit)
        self.viewer.frameChanged.connect(self._update_status_frame)

    def _update_status_frame(self, index: int) -> None:
        if self.pack is None:
            self.status_frame.setText("")
            return
        times = self.pack.frame_times()
        t = times[index] if 0 <= index < len(times) else None
        text = f"Frame {index} / {len(self.pack.frames) - 1}"
        if t is not None:
            text += f"  ·  {t:.3f} s"
            if self.mf4 is not None:
                text += f"  ·  MF4 {t + self.offset:.3f} s"
        self.status_frame.setText(text)

    def _update_status_files(self) -> None:
        if self.pack is not None:
            summary = self.pack.summary()
            self.status_pack.setText(
                f"{self.pack.path.name}  ·  {summary['frames']} frames  ·  "
                f"{self.pack.duration():.1f} s"
            )
        else:
            self.status_pack.setText("No pack")
        if self.mf4 is not None:
            self.status_mf4.setText(
                f"{Path(self.mf4.path).name}  ·  {len(self.mf4.signal_names()):,} signals"
            )
        else:
            self.status_mf4.setText("No MF4")

    def sync_summary(self) -> dict:
        """State of the pack/MF4 synchronisation for the chip, exports and agents."""
        result = self.sync_result or {}
        if self.mf4 is None:
            state = "no-mf4"
        elif not result:
            state = "manual"
        elif result.get("mismatch"):
            state = "mismatch"
        elif abs(float(result.get("offset") or 0.0) - float(self.offset)) > 0.005:
            state = "manual"
        else:
            state = str(result.get("quality") or "unknown")
        return {
            "state": state,
            "offset_s": float(self.offset),
            "auto_offset_s": result.get("offset"),
            "quality": result.get("quality"),
            "method": result.get("method"),
            "confidence": result.get("confidence"),
            "speed_rmse_kph": result.get("speed_rmse_kph"),
            "standstill": (result.get("standstill") or {}).get("summary"),
            "camera_clock": result.get("camera_clock"),
            "warnings": list(result.get("warnings") or []),
            "reason": result.get("reason"),
            "mismatch": bool(result.get("mismatch")),
        }

    def _update_sync_chip(self) -> None:
        chip = getattr(self, "sync_chip", None)
        if chip is None:
            return
        info = self.sync_summary()
        state = info["state"]
        colour = theme.MUTED
        if state == "no-mf4":
            text = "MF4: not loaded"
            tip = "Load the MF4 of the same run to synchronise it with the pack"
        elif state == "mismatch":
            colour = theme.DANGER
            text = "●  Pack and MF4 do not match"
            tip = info.get("reason") or "The files are from different runs"
        elif state == "good":
            colour = theme.OK
            text = f"●  Synced  {self.offset:+.3f} s"
            tip = (
                f"{info.get('method')}\nspeed residual "
                f"{info.get('speed_rmse_kph')} km/h · confidence {info.get('confidence')}"
            )
            camera = info.get("camera_clock") or {}
            if camera.get("residual_s") is not None:
                tip += f"\ncamera clock: {camera.get('check')} ({camera['residual_s']:+.3f} s)"
            if info.get("standstill"):
                tip += f"\nstop / move-off: {info['standstill']}"
        elif state in ("fair", "clock-only"):
            colour = theme.WARN
            label = "Synced (check)" if state == "fair" else "Synced by file clocks"
            text = f"●  {label}  {self.offset:+.3f} s"
            tip = info.get("method") or ""
        elif state == "manual":
            colour = theme.WARN
            text = f"●  Manual offset  {self.offset:+.3f} s"
            tip = "The offset was set by hand; run Data → Synchronise to measure it"
        else:
            colour = theme.DANGER
            text = f"●  Sync unverified  {self.offset:+.3f} s"
            tip = info.get("reason") or "Set the offset by hand or check the files"
        warnings = info.get("warnings") or []
        if warnings:
            tip += "\n\n" + "\n".join(f"• {w}" for w in warnings[:4])
        chip.setText(text)
        chip.setToolTip(tip + "\n\nClick to open the synchronisation controls.")
        chip.setStyleSheet(f"QToolButton#syncChip {{ color: {colour}; }}")

    def _sync_chip_clicked(self) -> None:
        if self.mf4 is None:
            self.pick_mf4()
            return
        self._show_mf4_page("events")

    def _show_left_page(self, widget) -> None:
        index = self.left.tabs.indexOf(widget)
        if index >= 0:
            self.left.tabs.setCurrentIndex(index)
        self._set_panel_visible("left", True)

    def _show_mf4_page(self, name: str = "signals") -> None:
        self.mf4_workspace.show_page(name)
        self._set_panel_visible("mf4", True)

    def _show_plot_page(self, names=None) -> None:
        self.mf4_workspace.show_page("plots")
        self._set_panel_visible("mf4", True)
        if names:
            self.viewer.plots.select_signals(list(names))

    def _show_agent_page(self, name: str = "agent") -> None:
        self._set_panel_visible("agent", True)
        if name == "code":
            self.code_panel.setFocus()
        else:
            self.agent.input.setFocus()

    def _build_menu(self) -> None:
        def action(menu, text, slot, shortcut=None, tip=""):
            act = QAction(text, self)
            if shortcut:
                act.setShortcut(shortcut)
            if tip:
                act.setToolTip(tip)
            act.triggered.connect(lambda _checked=False, s=slot: s())
            menu.addAction(act)
            return act

        file_menu = self.menuBar().addMenu("&File")
        action(file_menu, "Open pack…", self.pick_file, "Ctrl+O")
        action(file_menu, "Open folder…", self.pick_folder)
        action(file_menu, "Load MF4…", self.pick_mf4, "Ctrl+M")
        file_menu.addSeparator()
        action(file_menu, "Save data…", self.open_save_data, "Ctrl+E")
        action(file_menu, "Export HTML event report…", self.export_html_report, "Ctrl+Shift+E")
        action(
            file_menu, "Export event folders…",
            lambda: self.events_panel._export() if self.mf4 else self.pick_mf4(),
        )
        file_menu.addSeparator()
        action(file_menu, "Open session…", self.load_view_dialog, "Ctrl+Shift+O")
        action(file_menu, "Save session…", self.save_view_dialog, "Ctrl+Shift+S")
        file_menu.addSeparator()
        action(file_menu, "Start screen", lambda: self.stack.setCurrentIndex(0))
        action(file_menu, "Quit", self.close, "Ctrl+Q")

        view_menu = self.menuBar().addMenu("&View")
        self._build_layout_menu(view_menu)
        view_menu.addSeparator()
        action(view_menu, "Toggle light / dark theme", self.toggle_theme)
        act_full = QAction("Full screen", self)
        act_full.setShortcut("F11")
        act_full.triggered.connect(
            lambda: self.showNormal() if self.isFullScreen() else self.showFullScreen()
        )
        view_menu.addAction(act_full)

        data_menu = self.menuBar().addMenu("&Data")
        action(
            data_menu, "Synchronise pack and MF4", self.auto_align_clocks, "Ctrl+Shift+A",
            "Measure the offset from the file clocks and the ego speed",
        )
        action(data_menu, "Synchronisation controls…", lambda: self._show_mf4_page("events"))
        data_menu.addSeparator()
        action(
            data_menu, "Detect events (AEB / FCW / LDW)",
            lambda: self.detect_events(["AEB", "FCW", "LDW"]),
        )
        action(data_menu, "Previous event", lambda: self.events_panel._step_event(-1), "Alt+Left")
        action(data_menu, "Next event", lambda: self.events_panel._step_event(1), "Alt+Right")
        data_menu.addSeparator()
        action(data_menu, "Validate pack…", self.validate_pack)
        action(data_menu, "Compare with another pack…", self.pick_compare_pack)

        tools_menu = self.menuBar().addMenu("&Tools")
        action(tools_menu, "Agent access (IPC / MCP)…", lambda: McpDialog(self).exec())
        action(tools_menu, "Agent && Code panel", lambda: self._show_agent_page("agent"))
        action(tools_menu, "Logs", lambda: self._show_workbench_tab(self.bottom.indexOf(self.news_panel)))

        help_menu = self.menuBar().addMenu("&Help")
        act_guide = action(help_menu, "Guide", self.show_guide, "F1")
        act_guide.setToolTip("Open the user guide")
        help_menu.addSeparator()
        action(help_menu, "About Pack Parser", self._about)

    def show_guide(self) -> None:
        """Open the bundled user guide in its own searchable window."""
        self.guide_dialog = open_guide(self)

    def _about(self) -> None:
        QMessageBox.about(
            self,
            "About Pack Parser",
            f"<h3>Pack Parser {__version__}</h3>"
            "<p>Reads Matrix Client <code>.pack</code> recordings without the "
            "Matrix Client: camera frames, objects (2D and 3D), lanes, ego motion "
            "and AEB/FCW flags are decoded with the protobuf schema recovered "
            "from the client.</p>"
            "<p>An ASAM MDF4 measurement of the same run can be attached. Its "
            "clock is synchronised automatically from the file clocks and the "
            "ego speed, and files from different runs are detected.</p>"
            "<p>Everything in the window is available to outside agents over "
            "IPC and MCP (Tools → Agent access).</p>",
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

    def open_run(self, pack_path: str, mf4_path: str = "", frame: int | None = None) -> str:
        """Open a pack and, once it is loaded, its MF4 and a frame."""
        if not pack_path or not Path(pack_path).is_file():
            raise ValueError(f"not a pack file: {pack_path}")
        self._pending_mf4 = mf4_path if mf4_path and Path(mf4_path).is_file() else None
        self._pending_frame = int(frame) if frame not in (None, "") else None
        if self.pack is not None and Path(self.pack.path) == Path(pack_path):
            if self._pending_mf4 and (self.mf4 is None or Path(self.mf4.path) != Path(self._pending_mf4)):
                pending, self._pending_mf4 = self._pending_mf4, None
                self.load_mf4(pending)
            if self._pending_frame is not None:
                self._jump_to_frame(self._pending_frame)
                self._pending_frame = None
            self.raise_()
            self.activateWindow()
            return f"showing {Path(pack_path).name}"
        self.load_pack(str(pack_path))
        return f"opening {Path(pack_path).name}" + (" with its MF4" if self._pending_mf4 else "")

    def load_pack(self, path: str) -> None:
        if self.worker is not None:
            return
        self.statusBar().showMessage(f"scanning {path} ...")
        self._show_busy(f"Reading {Path(path).name}...")
        self.progress = QProgressDialog(f"Reading {Path(path).name}…", "Cancel", 0, 100, self)
        self.progress.setWindowTitle("Pack Parser")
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
        self.mf4_workspace.set_context(pack, self.mf4, self.offset)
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
        self.setWindowTitle(f"{pack.path.name} — Pack Parser")
        self.statusBar().showMessage(
            f"Opened {pack.path.name}: {s['frames']} frames, {s['channels']} channels",
            6000,
        )
        self._update_status_files()
        self._update_status_frame(self.viewer.frame_index)
        self._update_action_states()
        self.analysis_panel.set_context(self.pack, self.mf4, self.offset, self.sync_result)
        if self._pending_frame is not None:
            frame, self._pending_frame = self._pending_frame, None
            QTimer.singleShot(0, lambda f=frame: self._jump_to_frame(f))
        if self._pending_mf4:
            pending, self._pending_mf4 = self._pending_mf4, None
            if self.mf4 is None or Path(self.mf4.path) != Path(pending):
                QTimer.singleShot(0, lambda path=pending: self.load_mf4(path))
        if self.mf4 is not None:
            self._apply_offset_bounds()
            self.statusBar().showMessage("Synchronising pack and MF4 clocks…")
            self._show_busy("Synchronising pack and MF4 clocks…")
            QApplication.processEvents()
            result = self._auto_align_result(quiet=True)
            if not result or not result.get("ok"):
                self._apply_unsynced_offset(result, self.mf4)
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
        self.statusBar().showMessage("Synchronising pack and MF4 clocks…")
        self._show_busy("Synchronising pack and MF4 clocks…")
        QApplication.processEvents()
        result = self._auto_align_result(quiet=True)
        if not result or not result.get("ok"):
            self._apply_unsynced_offset(result, mdf)
        self._hide_busy()
        self.events_panel.set_offset(self.offset)
        self.viewer.set_context(mdf, self.offset)
        self.export_panel.set_context(mdf, self.offset, self.sync_result)
        self.mf4_workspace.set_context(self.pack, mdf, self.offset)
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
        self.analysis_panel.set_context(self.pack, mdf, self.offset, self.sync_result)
        self._update_status_files()
        self._update_sync_chip()
        self._update_status_frame(self.viewer.frame_index)
        sync = self.sync_summary()
        if sync["mismatch"]:
            self.statusBar().showMessage("The pack and the MF4 are from different runs", 10000)
            self.news_panel.show_message(
                "error", "Pack and MF4 do not match", str(sync.get("reason") or "")
            )
        else:
            self.statusBar().showMessage(
                f"Loaded {mdf.path.name}: {len(mdf.signal_names()):,} signals, "
                f"{mdf.duration():.1f} s · offset {self.offset:+.3f} s",
                8000,
            )
        self.detect_events(
            [k for k, b in self.events_panel.kind_boxes.items() if b.isChecked()]
        )
        restore = self._pending_restore
        if restore:
            self._pending_restore = None
            self._apply_restore(restore)

    def _apply_unsynced_offset(self, result: dict | None, mdf) -> None:
        """Offset to use when no valid synchronisation was found.

        Files from different runs keep their true clock relation (the MF4 then
        lies outside the pack, so none of its events are drawn on this pack's
        timeline).  Otherwise a starting guess is used and labelled manual.
        """
        if result and result.get("mismatch") and result.get("offset") is not None:
            offset = float(result["offset"])
            spin = self.events_panel.spin_offset
            low = min(spin.minimum(), offset - 1.0)
            high = max(spin.maximum(), offset + 1.0)
            self.events_panel.set_offset_range(low, high)
            spin.blockSignals(True)
            spin.setValue(offset)
            spin.blockSignals(False)
            self.set_offset(offset)
        else:
            self.offset = self._default_offset(mdf)
        self._update_sync_chip()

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
        self.sync_result = result
        self.events_panel.set_sync(result)
        self.export_panel.set_sync(result)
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
            QMessageBox.warning(
                self, "Synchronisation",
                ("The pack and the MF4 are from different runs.\n\n"
                 if result.get("mismatch") else
                 "The clocks could not be matched automatically.\n\n")
                + str(result.get("reason", "No usable shared signal.")),
            )
        self._update_sync_chip()
        return result

    def validate_pack(self) -> None:
        if self.pack is None:
            QMessageBox.information(self, "Validate pack", "Open a pack first.")
            return
        self.statusBar().showMessage("Validating the pack…")
        QApplication.processEvents()
        try:
            report = self.pack.validation(deep=True)
        except Exception as exc:  # noqa: BLE001 - report, do not crash
            QMessageBox.warning(self, "Validate pack", f"Validation failed: {exc}")
            return
        lines = [
            f"File: {report['path']}",
            f"Size: {report['size'] / 1048576:.1f} MB",
            f"Frames: {report.get('frames', 0)}  ·  "
            f"JPEG records: {report.get('jpeg_records', 0)}  ·  "
            f"Protobuf records: {report.get('proto_records', 0)}",
            f"Gaps (opaque blocks): {report.get('gap_records', 0)} "
            f"({report.get('gap_bytes', 0) / 1048576:.1f} MB)",
            f"Duration: {report.get('duration_s', 0):.2f} s  ·  "
            f"fps: {report.get('fps', 0):.2f}",
            "",
            "OK: all container and frame checks passed."
            if report.get("ok") else "Problems found:",
        ]
        lines += [f"  • {item}" for item in report.get("problems", [])]
        if report.get("warnings"):
            lines.append("")
            lines.append("Warnings:")
            lines += [f"  • {item}" for item in report["warnings"]]
        text = "\n".join(lines)
        self.news_panel.show_message(
            "success" if report.get("ok") else "warning",
            "Pack validation", text,
        )
        box = QMessageBox(self)
        box.setWindowTitle("Pack validation")
        box.setIcon(
            QMessageBox.Icon.Information if report.get("ok")
            else QMessageBox.Icon.Warning
        )
        box.setText(text)
        box.setDetailedText(json.dumps(report, indent=2))
        box.exec()
        self.statusBar().showMessage(
            "Pack validation passed" if report.get("ok")
            else f"Pack validation found {len(report.get('problems', []))} problem(s)",
            6000,
        )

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
        self.mf4_workspace.set_context(self.pack, self.mf4, self.offset)
        self._sync_align_value()
        self._update_sync_chip()
        self._update_status_frame(self.viewer.frame_index)
        self.analysis_panel.set_context(self.pack, self.mf4, self.offset, self.sync_result)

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
        self._show_busy("Synchronising pack and MF4 clocks…")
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
            f"Synchronised: offset {self.offset:+.3f} s · "
            f"{result.get('quality', '')} · {result.get('method', '')}"
            + (f" · {len(warnings)} note(s) in Logs" if warnings else ""),
            10000,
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
        self._show_mf4_page("compare")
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
        self._show_mf4_page("compare")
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
            "viewer_page": self.viewer.current_key(),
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
            page = state.get("viewer_page")
            if page:
                self.viewer.show_key(str(page))
            else:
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
            "viewer_page": self.settings.value("last_viewer_page", "camera", type=str),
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
            "can": viewer.can_panel,
            "objects": viewer.objects,
            "bev": viewer.bev,
            "3d": viewer.scene3d,
            "message": viewer.tree,
            "pack": viewer.overview,
            "odometry": viewer.odometry,
        }
        action = str(action or "").strip().lower()
        if action in ("camera", "viewer_camera"):
            viewer.show_camera()
            return "showing the camera"
        if action in tabs:
            page = tabs[action]
            viewer.show_page(page)
            if page in viewer.browser_pages:
                return f"switched the Browser panel to {self.left.tabs.tabText(self.left.tabs.indexOf(page))}"
            index = viewer.tabs.indexOf(page)
            return f"switched to {viewer.tabs.tabText(index)}"
        if action in ("signals", "plots", "compare", "join", "events", "explain"):
            if action in ("signals", "plots", "compare", "join") and self.mf4 is None:
                return f"the {action} view needs an MF4; none is loaded"
            self._show_mf4_page(action)
            return f"switched to the MF4 {action} view"
        left_tabs = {
            "left_channels": self.left.channels,
            "left_frames": self.left.frames,
            "left_mf4": self.left.mf4,
            "left_can": viewer.can_panel,
            "left_message": viewer.tree,
        }
        if action in left_tabs:
            page = left_tabs[action]
            if action == "left_mf4" and self.mf4 is None:
                return "the MF4 panel needs an MF4; none is loaded"
            self._show_left_page(page)
            return f"switched the Sections toolbar to {self.left.tabs.tabText(self.left.tabs.indexOf(page))}"
        if action in ("goto_frame", "frame"):
            try:
                target = int(value)
            except (TypeError, ValueError):
                return "goto_frame needs an integer frame number"
            self._jump_to_frame(target)
            return f"jumped to frame {self.viewer.frame_index}"
        if action in ("goto_time", "seek"):
            try:
                self.viewer._seek_time(float(value))
            except (TypeError, ValueError):
                return "goto_time needs a number of seconds"
            return f"seeked to {float(value):.3f} s"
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
        if action in ("mf4", "sync_mf4"):
            self._show_mf4_page("join")
            return "showing the Sync with MF4 toolbar"
        if action == "open_export":
            self._show_workbench_tab(self.bottom.indexOf(self.export_panel))
            return "showing the Save data tab"
        if action == "reviews_changed":
            self._apply_reviews(value or {})
            return "reviews refreshed"
        if action == "open_events":
            self._show_mf4_page("events")
            return "showing the MF4 events view"
        if action == "open_explain":
            self._show_mf4_page("explain")
            return "showing the MF4 explain view"
        if action == "open_code":
            self._show_agent_page("code")
            return "showing the Agent & Code toolbar"
        if action == "auto_align":
            self.auto_align_clocks()
            return "ran automatic clock alignment"
        if action == "export_report":
            if value:
                manifest = write_html_report(
                    self.pack, self.mf4, self.events, str(value),
                    offset=self.offset, reviews=self.reviews,
                )
                return f"wrote the HTML report ({manifest.get('events', 0)} events) to {value}"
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
            if value:
                self.load_compare_pack(str(value))
                return f"loading comparison pack {Path(str(value)).name}"
            self.pick_compare_pack()
            return "opened the comparison pack picker"
        if action == "load_mf4":
            if value:
                return self._agent_open_path(str(value))
            self.pick_mf4()
            return "opened the MF4 file picker"
        if action in ("open", "open_path"):
            if not value:
                return "open needs a file or folder path"
            return self._agent_open_path(str(value))
        if action == "save_data":
            self.open_save_data()
            return "showing Save data"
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

    # -- IPC ---------------------------------------------------------------

    def _start_ipc(self) -> None:
        """Advertise the live app to outside agents (IPC JSON lines).

        There is no connection indicator in the window: agents are optional
        and their presence does not change what the user sees.
        """
        token = str(self.settings.value("ipc_token", "") or "")
        if not token:
            from ..ipc import new_token

            token = new_token()
            self.settings.setValue("ipc_token", token)
        network = None
        if str(self.settings.value("ipc_network", "false")).lower() in ("true", "1"):
            network = True
        self._ipc = IpcServer(self._ipc_dispatch, self, token=token, network=network)
        port = self._ipc.start()
        if port:
            where = "network + this PC" if self._ipc.network else "this PC"
            self.statusBar().showMessage(f"Agent access on port {port} ({where})", 4000)
        else:
            self.news_panel.show_message(
                "warning", "Agent access unavailable", str(self._ipc.last_error)
            )

    def set_network_access(self, enabled: bool, defer: bool = False) -> dict:
        """Allow (token-protected) agent access from other computers.

        ``defer`` lets an agent switch the mode over the connection it is using:
        the listener restarts after the reply has been sent.
        """
        if self._ipc is None:
            raise ValueError("agent access is not running")
        if defer:
            QTimer.singleShot(150, lambda: self.set_network_access(enabled))
            info = self.access_info()
            info.update({"network": bool(enabled), "pending": True})
            return info
        port = self._ipc.set_network(bool(enabled))
        self.settings.setValue("ipc_network", "true" if enabled else "false")
        self.news_panel.show_message(
            "info", "Agent access",
            f"Network access {'on' if enabled else 'off'} (port {port})",
        )
        return self.access_info()

    def renew_access_token(self) -> str:
        if self._ipc is None:
            raise ValueError("agent access is not running")
        token = self._ipc.set_token()
        self.settings.setValue("ipc_token", token)
        return token

    def access_info(self) -> dict:
        info = self._ipc.describe() if self._ipc is not None else {"listening": False}
        info.pop("token", None)
        return info

    def _ipc_dispatch(self, method: str, params: dict):
        """Every IPC request goes through the documented app API."""
        return self.api.call(method, params or {})

    def closeEvent(self, event) -> None:  # noqa: N802
        self._closing = True
        sequence = getattr(self, "music_sequence", None)
        app = QApplication.instance()
        if sequence is not None and app is not None:
            app.removeEventFilter(sequence)
        notch = getattr(self, "music_notch", None)
        if notch is not None and notch.player is not None:
            notch.player.stop()
        if getattr(theme, "_TARGET", None) is self:
            theme._TARGET = None
        if self._sizes_applied:
            self.settings.setValue(
                "dock_sizes",
                [max(180, self.left_dock.width()), max(220, self.agent_dock.width())],
            )
            if (
                not self.bottom_dock.isFloating()
                and self.bottom_dock.isVisible()
                and not self._bottom_minimized
            ):
                area = self.dockWidgetArea(self.bottom_dock)
                if area in (
                    Qt.DockWidgetArea.LeftDockWidgetArea,
                    Qt.DockWidgetArea.RightDockWidgetArea,
                ):
                    self.settings.setValue(
                        "dock_width", max(320, self.bottom_dock.width())
                    )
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
            self.settings.setValue("last_viewer_page", self.viewer.current_key())
            self.settings.setValue("last_bottom_tab", int(self.bottom.currentIndex()))
            self.settings.setValue(
                "last_compare_pack",
                str(self.compare_pack.path) if self.compare_pack is not None else "",
            )
        self.code_panel.stop()
        self.viewer.compare_panel.stop()
        self.analysis_panel.stop()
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
        if self._ipc is not None:
            self._ipc.stop()
            self._ipc = None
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
