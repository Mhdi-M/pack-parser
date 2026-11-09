"""Join tab: one row per frame, pack values + CAN channels + MF4 signals."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .widgets import ElidingLabel, OverflowBar

DEFAULT_SIGNALS = (
    "sm_req_ego_motion.velocity.x.value",
    "sm_req_ego_motion.acceleration.x.value",
    "sm_req_ego_motion.angular_velocity.z.value",
    "sm_req_safety_decision.warning_decision",
    "sm_req_safety_decision.intervention_decision",
)


class JoinPanel(QWidget):
    """Build a frame-aligned table from pack values, CAN and MF4 signals."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.pack = None
        self.mf4 = None
        self.offset = 0.0
        self.table_data: dict | None = None
        self._row_for_frame: dict[int, int] = {}

        self.filter = QLineEdit()
        self.filter.setPlaceholderText("filter MF4 signals…")
        self.filter.setToolTip("Substring filter over the MF4 channel list")
        self.filter.textChanged.connect(self._apply_filter)

        self.signal_list = QListWidget()
        self.signal_list.setToolTip(
            "Tick MF4 channels to add to the joined table; the search box filters them"
        )
        self.signal_list.setAlternatingRowColors(True)
        self.signal_list.setSelectionMode(
            QAbstractItemView.SelectionMode.ExtendedSelection
        )
        self.signal_list.itemChanged.connect(lambda _item: self._update_count())

        self.btn_clear = QPushButton("Clear")
        self.btn_clear.setToolTip("Untick every MF4 channel")
        self.btn_clear.clicked.connect(self.clear_selection)
        self.btn_build = QPushButton("Build table")
        self.btn_build.setObjectName("primary")
        self.btn_build.setToolTip(
            "Sample the selected MF4 channels at the pack frame times and fill the table"
        )
        self.btn_build.clicked.connect(self.build)
        self.btn_csv = QPushButton("Save CSV…")
        self.btn_csv.setToolTip("Write the visible joined table to a CSV file")
        self.btn_csv.clicked.connect(self.save_csv)
        self.btn_csv.setEnabled(False)

        self.channel = QComboBox()
        self.channel.setToolTip("Optional decoded pack channel to add as a column")
        self.channel.setMinimumWidth(150)
        self.field = QLineEdit()
        self.field.setPlaceholderText("field path (optional)")
        self.field.setToolTip(
            "Dot path inside the decoded channel, for example objects.0.dist_x"
        )
        self.field.setMaximumWidth(170)
        self.rows = QSpinBox()
        self.rows.setRange(20, 5000)
        self.rows.setValue(400)
        self.rows.setToolTip("Maximum number of rows to build")
        self.lbl_count = ElidingLabel("0 selected")
        self.lbl_count.setObjectName("muted")

        left = QWidget()
        left_lay = QVBoxLayout(left)
        left_lay.setContentsMargins(0, 0, 0, 0)
        left_lay.setSpacing(5)
        left_lay.addWidget(self.filter)
        left_lay.addWidget(self.signal_list, 1)
        self.left_controls = OverflowBar(spacing=6)
        self.left_controls.addWidget(self.lbl_count, priority=30)
        self.left_controls.addWidget(self.btn_clear, priority=40)
        left_bar = QHBoxLayout()
        left_bar.addWidget(self.left_controls, 1)
        left_lay.addLayout(left_bar)

        right = QWidget()
        right_lay = QVBoxLayout(right)
        right_lay.setContentsMargins(0, 0, 0, 0)
        right_lay.setSpacing(5)
        self.right_controls = OverflowBar(spacing=6)
        self.right_controls.addWidget(QLabel("pack channel"), priority=20)
        self.right_controls.addWidget(self.channel, priority=40)
        self.right_controls.addWidget(self.field, priority=30)
        self.right_controls.addWidget(QLabel("rows"), priority=20)
        self.right_controls.addWidget(self.rows, priority=30)
        self.right_controls.addWidget(self.btn_build, priority=50)
        self.right_controls.addWidget(self.btn_csv, priority=45)
        right_bar = QHBoxLayout()
        right_bar.addWidget(self.right_controls, 0)
        right_bar.addStretch(1)
        right_lay.addLayout(right_bar)
        self.table = QTableWidget(0, 0)
        self.table.setAlternatingRowColors(True)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.verticalHeader().setVisible(False)
        self.table.setToolTip("Joined rows; the current frame is highlighted")
        right_lay.addWidget(self.table, 1)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.addWidget(left)
        splitter.addWidget(right)
        splitter.setSizes([280, 900])
        splitter.setChildrenCollapsible(False)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.addWidget(splitter)

    # -- data ---------------------------------------------------------------

    def set_pack(self, pack) -> None:
        self.pack = pack
        self.table_data = None
        self.table.clear()
        self.table.setRowCount(0)
        self.table.setColumnCount(0)
        self._row_for_frame = {}
        self.channel.clear()
        self.btn_csv.setEnabled(False)
        if pack is None:
            return
        try:
            names = [channel.name for channel in pack.channels()]
        except Exception:  # noqa: BLE001
            names = []
        self.channel.addItem("")
        for name in names:
            self.channel.addItem(name)

    def set_context(self, mf4, offset: float = 0.0) -> None:
        changed = mf4 is not self.mf4
        self.mf4 = mf4
        self.offset = float(offset)
        if changed:
            self._populate_signals()
        self.table_data = None
        self.btn_csv.setEnabled(False)

    def set_offset(self, offset: float) -> None:
        self.offset = float(offset)

    def _populate_signals(self) -> None:
        self.signal_list.blockSignals(True)
        self.signal_list.clear()
        names: list[str] = []
        if self.mf4 is not None:
            try:
                names = list(self.mf4.signal_names())
            except Exception:  # noqa: BLE001
                names = []
        preferred = set(DEFAULT_SIGNALS)
        for name in names:
            item = QListWidgetItem(name)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(
                Qt.CheckState.Checked if name in preferred else Qt.CheckState.Unchecked
            )
            if name not in preferred:
                item.setForeground(QColor("#c9d3de"))
            self.signal_list.addItem(item)
        self.signal_list.blockSignals(False)
        self._update_count()
        self._apply_filter(self.filter.text())

    def _apply_filter(self, text: str) -> None:
        needle = (text or "").strip().lower()
        for row in range(self.signal_list.count()):
            item = self.signal_list.item(row)
            item.setHidden(bool(needle) and needle not in item.text().lower())

    def _checked_signals(self) -> list[str]:
        out = []
        for row in range(self.signal_list.count()):
            item = self.signal_list.item(row)
            if item.checkState() == Qt.CheckState.Checked:
                out.append(item.text())
        return out

    def _update_count(self) -> None:
        self.lbl_count.setText(f"{len(self._checked_signals())} selected")

    def clear_selection(self) -> None:
        self.signal_list.blockSignals(True)
        for row in range(self.signal_list.count()):
            self.signal_list.item(row).setCheckState(Qt.CheckState.Unchecked)
        self.signal_list.blockSignals(False)
        self._update_count()

    # -- table --------------------------------------------------------------

    def build(self) -> None:
        if self.pack is None:
            QMessageBox.information(self, "Join", "Open a pack first.")
            return
        signals = self._checked_signals()
        pack_channels = []
        if self.channel.currentText():
            pack_channels.append((self.channel.currentText(), self.field.text().strip()))
        try:
            from ..joined import join_table

            self.table_data = join_table(
                self.pack,
                self.mf4,
                self.offset,
                signals,
                pack_channels=pack_channels,
                limit=self.rows.value(),
            )
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "Join", f"Could not build the table:\n{exc}")
            return
        headers = self.table_data.get("headers", [])
        rows = self.table_data.get("rows", [])
        self.table.clear()
        self.table.setColumnCount(len(headers))
        self.table.setHorizontalHeaderLabels(headers)
        self.table.setRowCount(len(rows))
        for row, values in enumerate(rows):
            for column, value in enumerate(values):
                item = QTableWidgetItem(str(value))
                if column >= 3:
                    item.setTextAlignment(
                        Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
                    )
                self.table.setItem(row, column, item)
        self.table.resizeColumnsToContents()
        for column in range(len(headers)):
            if self.table.columnWidth(column) > 220:
                self.table.setColumnWidth(column, 220)
        self._row_for_frame = {
            int(frame): row
            for row, frame in enumerate(self.table_data.get("frames", []))
        }
        self.btn_csv.setEnabled(bool(rows))
        shown = len(rows)
        total = self.table_data.get("total_frames", 0)
        self.lbl_count.setText(
            f"{len(signals)} signal(s) · {shown} of {total} frames"
        )

    def set_current_frame(self, index: int) -> None:
        row = self._row_for_frame.get(int(index))
        if row is None or row >= self.table.rowCount():
            return
        self.table.selectRow(row)
        self.table.scrollToItem(
            self.table.item(row, 0),
            QAbstractItemView.ScrollHint.PositionAtCenter,
        )

    def save_csv(self) -> None:
        if not self.table_data:
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "Save joined table", "joined.csv", "CSV (*.csv)"
        )
        if not path:
            return
        try:
            from ..joined import write_csv

            write_csv(path, self.table_data)
            QMessageBox.information(self, "Join", f"Saved {Path(path).name}.")
        except OSError as exc:
            QMessageBox.warning(self, "Join", f"Could not write the file:\n{exc}")
