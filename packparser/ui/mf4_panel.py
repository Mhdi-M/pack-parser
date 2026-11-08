"""Left-panel MF4 tab: load a recording and choose the signals to export."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..mf4 import EVENT_SIGNALS, MdfRecording


class Mf4Panel(QWidget):
    loadRequested = Signal()
    selectionChanged = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.recording: MdfRecording | None = None
        self._items: list[QTreeWidgetItem] = []

        self.btn_load = QPushButton("Load MF4...")
        self.btn_load.setObjectName("primary")
        self.btn_load.setToolTip(
            "Attach the .MF4 measurement recorded next to this pack"
        )
        self.btn_load.clicked.connect(self.loadRequested)
        self.lbl_file = QLabel("no MF4 loaded")
        self.lbl_file.setObjectName("muted")
        self.lbl_file.setWordWrap(True)

        self.filter = QLineEdit()
        self.filter.setPlaceholderText("filter signals (e.g. aeb, lane, speed)")
        self.filter.setClearButtonEnabled(True)
        self.filter.textChanged.connect(self._apply_filter)

        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["signal", "unit"])
        self.tree.setAlternatingRowColors(True)
        self.tree.setRootIsDecorated(False)
        self.tree.setUniformRowHeights(True)
        self.tree.itemChanged.connect(lambda *_: self._selection_changed())

        btn_events = QPushButton("Event signals")
        btn_events.setToolTip("Tick the signals used to detect AEB / FCW / LDW")
        btn_events.clicked.connect(self.check_event_signals)
        btn_clear = QPushButton("Clear")
        btn_clear.setToolTip("Untick every signal")
        btn_clear.clicked.connect(self.clear_selection)
        self.lbl_count = QLabel("0 selected")
        self.lbl_count.setObjectName("muted")

        row = QHBoxLayout()
        row.setSpacing(6)
        row.addWidget(btn_events)
        row.addWidget(btn_clear)
        row.addStretch(1)
        row.addWidget(self.lbl_count)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.setSpacing(6)
        lay.addWidget(self.btn_load)
        lay.addWidget(self.lbl_file)
        lay.addWidget(self.filter)
        lay.addWidget(self.tree, 1)
        lay.addLayout(row)

    # -- api ---------------------------------------------------------------

    def set_recording(self, recording: MdfRecording | None) -> None:
        self.recording = recording
        self.tree.setUpdatesEnabled(False)
        self.tree.clear()
        self._items = []
        if recording is not None:
            names = recording.signal_names()
            items = []
            for name in names:
                item = QTreeWidgetItem([name, ""])
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                item.setCheckState(0, Qt.CheckState.Unchecked)
                item.setData(0, Qt.ItemDataRole.UserRole, name)
                items.append(item)
            self.tree.addTopLevelItems(items)
            self._items = items
            start = recording.start_time
            self.lbl_file.setText(
                f"{recording.path.name}\n{len(names)} channels · "
                f"{recording.duration():.1f} s"
                + (f"\nstart {start:%Y-%m-%d %H:%M:%S}" if start else "")
            )
        else:
            self.lbl_file.setText("no MF4 loaded")
        self.tree.setUpdatesEnabled(True)
        self.btn_load.setEnabled(True)
        self._selection_changed()

    def set_loading(self, loading: bool, text: str = "") -> None:
        self.btn_load.setEnabled(not loading)
        if text:
            self.lbl_file.setText(text)

    def selected_signals(self) -> list[str]:
        out = []
        for item in self._items:
            if item.checkState(0) == Qt.CheckState.Checked and not item.isHidden():
                out.append(item.data(0, Qt.ItemDataRole.UserRole))
        return out

    def checked_signals(self) -> list[str]:
        return [
            item.data(0, Qt.ItemDataRole.UserRole)
            for item in self._items
            if item.checkState(0) == Qt.CheckState.Checked
        ]

    def check_event_signals(self) -> None:
        if self.recording is None:
            return
        wanted = set()
        for candidates in EVENT_SIGNALS.values():
            for name in candidates:
                if name in self.recording.signal_names():
                    wanted.add(name)
        self.tree.blockSignals(True)
        for item in self._items:
            if item.data(0, Qt.ItemDataRole.UserRole) in wanted:
                item.setCheckState(0, Qt.CheckState.Checked)
        self.tree.blockSignals(False)
        self._selection_changed()

    def clear_selection(self) -> None:
        self.tree.blockSignals(True)
        for item in self._items:
            item.setCheckState(0, Qt.CheckState.Unchecked)
        self.tree.blockSignals(False)
        self._selection_changed()

    # -- internals ---------------------------------------------------------

    def _apply_filter(self, text: str) -> None:
        q = text.strip().lower()
        self.tree.setUpdatesEnabled(False)
        for item in self._items:
            item.setHidden(bool(q) and q not in item.text(0).lower())
        self.tree.setUpdatesEnabled(True)
        self._selection_changed()

    def _selection_changed(self) -> None:
        self.lbl_count.setText(f"{len(self.checked_signals())} selected")
        self.selectionChanged.emit()
