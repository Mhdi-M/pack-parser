"""Desktop app: start screen, pack viewer, agent panel, export dock."""

from __future__ import annotations

import os
import sys
from pathlib import Path

from PySide6.QtCore import QSettings, Qt, QThread, Signal
from PySide6.QtGui import QAction, QDragEnterEvent, QDropEvent, QIcon
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QProgressDialog,
    QPushButton,
    QSplitter,
    QStackedWidget,
    QTabWidget,
    QTextBrowser,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..pack import Pack, open_pack
from . import theme
from .agent import AgentPanel
from .export_panel import ExportPanel
from .viewer import Viewer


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
        btn_file.clicked.connect(self.openFileRequested)
        btn_folder = QPushButton("Select folder...")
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
        self.recent.itemDoubleClicked.connect(
            lambda item: self.recentRequested.emit(item.data(Qt.ItemDataRole.UserRole))
        )
        recent_title = QLabel("Recent")
        recent_title.setObjectName("sectionTitle")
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
        self.tabs.addTab(self.channels, "Channels")
        self.tabs.addTab(self.frames, "Frames")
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
            "<code>list_channels</code>, <code>list_frames</code>, <code>get_frame</code>, "
            "<code>get_message</code>, <code>get_image</code>, <code>save_image</code>, "
            "<code>search</code>, <code>export</code>.</p>"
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
        self.setWindowTitle("pack-parser")
        self.resize(1500, 940)
        self.pack: Pack | None = None
        self.worker: LoadWorker | None = None
        self.progress: QProgressDialog | None = None
        self.settings = QSettings("pack-parser", "pack-parser")

        self.start = StartPage()
        self.viewer = Viewer()
        self.agent = AgentPanel()
        self.agent.setMinimumWidth(330)
        self.left = LeftPanel()
        self.export_panel = ExportPanel()
        self.export_panel.setVisible(False)

        split = QSplitter(Qt.Orientation.Horizontal)
        split.addWidget(self.left)
        split.addWidget(self.viewer)
        split.addWidget(self.agent)
        split.setStretchFactor(1, 1)
        split.setSizes([240, 900, 380])
        self.split = split

        self.viewer_page = QWidget()
        vlay = QVBoxLayout(self.viewer_page)
        vlay.setContentsMargins(8, 8, 8, 8)
        vlay.setSpacing(8)
        vlay.addWidget(split, 1)
        vlay.addWidget(self.export_panel)

        self.stack = QStackedWidget()
        self.stack.addWidget(self.start)
        self.stack.addWidget(self.viewer_page)
        self.setCentralWidget(self.stack)

        self.start.openFileRequested.connect(self.pick_file)
        self.start.openFolderRequested.connect(self.pick_folder)
        self.start.recentRequested.connect(self.load_pack)
        self.left.frameSelected.connect(self.on_frame_selected)
        self.viewer.frameChanged.connect(self.export_panel.set_current_frame)

        self._build_menu()
        self.statusBar().showMessage("ready")

        if pack_path:
            self.load_pack(pack_path)

    # -- menu --------------------------------------------------------------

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

        help_menu = self.menuBar().addMenu("&Help")
        act_about = QAction("About", self)
        act_about.triggered.connect(self._about)
        help_menu.addAction(act_about)

    def _about(self) -> None:
        QMessageBox.information(
            self,
            "pack-parser",
            "pack-parser 0.1.0\n\n"
            "Reads Matrix Client .pack recordings: camera JPEGs, generic protobuf "
            "messages, channel names, and exports.\n\n"
            "The pack protobuf schema is not available yet, so messages are decoded "
            "as field numbers. The per-frame ~37 KB opaque block is reported, not decoded.",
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
        self.progress = QProgressDialog("Scanning pack...", "Cancel", 0, 100, self)
        self.progress.setWindowTitle("pack-parser")
        self.progress.setWindowModality(Qt.WindowModality.WindowModal)
        self.progress.setMinimumDuration(0)
        self.progress.setValue(0)
        self.worker = LoadWorker(path, self)
        self.worker.progress.connect(self._on_progress)
        self.worker.loaded.connect(self._on_loaded)
        self.worker.failed.connect(self._on_failed)
        self.progress.canceled.connect(self.worker.cancel)
        self.worker.start()

    def _on_progress(self, done: int, total: int) -> None:
        if self.progress is not None and total:
            self.progress.setValue(int(done * 100 / total))

    def _on_failed(self, message: str) -> None:
        self._close_progress()
        self.statusBar().showMessage("load failed")
        QMessageBox.critical(self, "pack-parser", f"Could not read pack:\n{message}")

    def _on_loaded(self, pack: Pack) -> None:
        self._close_progress()
        self.pack = pack
        self.start.add_recent(str(pack.path))
        self.left.set_pack(pack)
        self.viewer.set_pack(pack)
        self.agent.set_pack(pack)
        self.export_panel.set_pack(pack)
        self.export_panel.setVisible(True)
        self.stack.setCurrentIndex(1)
        s = pack.summary()
        self.setWindowTitle(f"pack-parser - {pack.path.name}")
        self.statusBar().showMessage(
            f"{pack.path.name}  |  {s['frames']} frames  |  {s['channels']} channels  |  "
            f"{s['size'] / 1048576:.1f} MB  |  {s['opaque_bytes'] / 1048576:.1f} MB opaque"
        )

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


def main(pack_path: str | None = None) -> int:
    app = QApplication.instance() or QApplication(sys.argv)
    app.setApplicationName("pack-parser")
    theme.apply(app)
    win = MainWindow(pack_path)
    win.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
