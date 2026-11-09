"""CAN parser view: every decoded pack channel value for the current frame.

The Matrix client is a CAN/ethernet recorder, so the pack carries decoded
messages such as ``odometry`` (speed, yaw, yaw rate), ``can``, ``aeb_flag`` and
the perception results.  This panel flattens the selected frame's channels into
``channel / field / value`` rows, supports a filter, and writes the selected
rows to CSV.
"""

from __future__ import annotations

import csv

from PySide6.QtCore import Qt
from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .. import channels as channel_data
from .widgets import ElidingLabel, OverflowBar

#: Keep the table snappy on frames with large object arrays.  The per-channel
#: cap matters most: without it a single object channel can consume the whole
#: budget and hide every channel that sorts after it.
PER_CHANNEL_ROWS = 120
MAX_ROWS = 12000

EGO_FIELDS = ("speed_kph", "speed_mps", "yaw", "yaw_rate", "ax", "ay", "x", "y")


class CanPanel(QWidget):
    """Decoded pack channels for one frame, with filter and CSV export."""

    COLUMNS = ["channel", "field", "value"]

    def __init__(self, parent=None):
        super().__init__(parent)
        self.pack = None
        self.mf4 = None
        self.offset = 0.0
        self.index = 0
        self._rows: list[tuple[str, str, str]] = []

        self.filter = QLineEdit()
        self.filter.setPlaceholderText("filter channels and fieldsâ€¦")
        self.filter.setClearButtonEnabled(True)
        self.filter.setToolTip(
            "Show only rows whose channel, field or value contains this text."
        )
        self.filter.textChanged.connect(self._apply_filter)

        self.btn_csv = QPushButton("Save CSVâ€¦")
        self.btn_csv.setToolTip(
            "Save the selected rows as CSV. With nothing selected, everything "
            "currently shown (after the filter) is written."
        )
        self.btn_csv.clicked.connect(self.save_csv)

        self.info = ElidingLabel("open a pack to see decoded CAN values")
        self.info.setObjectName("muted")
        self.info.setToolTip("Frame number and number of decoded channel rows.")

        self.can_controls = OverflowBar(spacing=6)
        self.can_controls.addWidget(self.btn_csv, priority=40)
        self.can_controls.addWidget(self.info, priority=10)

        bar = QHBoxLayout()
        bar.setContentsMargins(0, 0, 0, 0)
        bar.setSpacing(6)
        bar.addWidget(self.filter, 1)
        bar.addWidget(self.can_controls, 0)

        self.ego = QLabel("")
        self.ego.setWordWrap(True)
        self.ego.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.ego.setToolTip(
            "Ego motion from the pack odometry channel; the MF4 line appears when "
            "a recording is loaded and the times line up."
        )
        self.ego.setStyleSheet("font-weight: 600;")

        self.table = QTableWidget(0, len(self.COLUMNS))
        self.table.setHorizontalHeaderLabels(self.COLUMNS)
        self.table.verticalHeader().setVisible(False)
        self.table.setAlternatingRowColors(True)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setSortingEnabled(False)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        fixed = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
        self.table.setFont(fixed)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        lay.addLayout(bar)
        lay.addWidget(self.ego)
        lay.addWidget(self.table, 1)

    # -- api ---------------------------------------------------------------

    def set_pack(self, pack) -> None:
        self.pack = pack
        self.index = 0
        self._rows = []
        self.table.setRowCount(0)
        self.ego.setText("")
        self.info.setText("open a pack to see decoded CAN values")
        if pack is not None:
            self.set_frame(0)

    def set_context(self, mf4, offset: float) -> None:
        self.mf4 = mf4
        self.offset = float(offset or 0.0)
        self.set_frame(self.index)

    def set_frame(self, index: int) -> None:
        self.index = index
        self._rebuild()

    # -- content -----------------------------------------------------------

    def _ego_values(self) -> dict:
        if self.pack is None:
            return {}
        try:
            return self.pack.ego_at(self.index) or {}
        except Exception:  # noqa: BLE001 - a bad channel must not blank the tab
            return {}

    def _rebuild(self) -> None:
        if self.pack is None:
            return
        rows: list[tuple[str, str, str]] = []
        ego = self._ego_values()
        for key in EGO_FIELDS:
            if key in ego:
                rows.append(("ego", key, channel_data.format_scalar(ego[key])))
        for name in sorted(self.pack.channels_at(self.index)):
            sample = self.pack.channels_at(self.index).get(name)
            try:
                decoded = self.pack.decode_channel(self.index, name)
            except Exception:  # noqa: BLE001
                decoded = None
            if decoded:
                for field, value in channel_data.flatten_values(
                    decoded, limit=PER_CHANNEL_ROWS
                ):
                    rows.append((name, field, value))
                    if len(rows) >= MAX_ROWS:
                        break
            elif sample is not None:
                rows.append((name, "<undecoded>", f"{len(sample.payload)} bytes"))
            if len(rows) >= MAX_ROWS:
                rows.append(("...", "truncated", f"first {MAX_ROWS} rows shown"))
                break

        self._rows = rows
        self._fill_table(rows)
        self._apply_filter(self.filter.text())
        self._update_ego(ego)
        self.info.setText(
            f"frame {self.index} Â· {len(self.pack.channels_at(self.index))} channels Â· "
            f"{len(rows)} rows"
        )

    def _fill_table(self, rows: list[tuple[str, str, str]]) -> None:
        self.table.setUpdatesEnabled(False)
        self.table.clearContents()
        self.table.setRowCount(len(rows))
        for row, (channel, field, value) in enumerate(rows):
            for column, text in enumerate((channel, field, value)):
                item = QTableWidgetItem(text)
                if column == 2:
                    item.setTextAlignment(
                        Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
                    )
                item.setToolTip(f"{channel}.{field} = {value}")
                self.table.setItem(row, column, item)
        self.table.setUpdatesEnabled(True)

    def _apply_filter(self, text: str) -> None:
        needle = (text or "").strip().lower()
        for row, (channel, field, value) in enumerate(self._rows):
            if not needle:
                self.table.setRowHidden(row, False)
                continue
            haystack = f"{channel} {field} {value}".lower()
            self.table.setRowHidden(row, needle not in haystack)

    def _update_ego(self, ego: dict) -> None:
        parts = []
        if ego:
            speed_kph = ego.get("speed_kph")
            if speed_kph is not None:
                parts.append(f"speed {float(speed_kph):.1f} km/h")
            if "speed_mps" in ego:
                parts.append(f"{float(ego['speed_mps']):.2f} m/s")
            if "yaw" in ego:
                parts.append(f"yaw {float(ego['yaw']):.3f} rad")
            if "yaw_rate" in ego:
                parts.append(f"yaw rate {float(ego['yaw_rate']):.3f} rad/s")
        pack_line = "pack: " + (" Â· ".join(parts) if parts else "no odometry channel")
        mf4_line = ""
        if self.mf4 is not None:
            times = self.pack.frame_times()
            t = times[self.index] if 0 <= self.index < len(times) else None
            if t is not None:
                mf4_time = self.offset + t
                try:
                    m4 = self.mf4.ego_at(mf4_time)
                except Exception:  # noqa: BLE001
                    m4 = {}
                if m4:
                    mf4_line = (
                        f"   |   MF4 @ {mf4_time:.3f} s: "
                        f"{float(m4.get('speed_kph') or 0):.1f} km/h Â· "
                        f"yaw {float(m4.get('yaw') or 0):.3f} rad Â· "
                        f"yaw rate {float(m4.get('yaw_rate') or 0):.3f} rad/s"
                    )
        self.ego.setText(pack_line + mf4_line)

    # -- export ------------------------------------------------------------

    def save_csv(self) -> None:
        if not self._rows:
            QMessageBox.information(self, "Save CAN values", "No values to save yet.")
            return
        selected = sorted(
            {index.row() for index in self.table.selectionModel().selectedRows()}
        )
        if selected:
            rows = [self._rows[row] for row in selected if row < len(self._rows)]
            scope = f"{len(rows)} selected rows"
        else:
            rows = [
                self._rows[row]
                for row in range(len(self._rows))
                if not self.table.isRowHidden(row)
            ]
            scope = f"{len(rows)} shown rows"
        default = f"can_frame_{self.index}.csv"
        path, _ = QFileDialog.getSaveFileName(
            self, "Save CAN values", default, "CSV (*.csv)"
        )
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8", newline="") as handle:
                writer = csv.writer(handle)
                writer.writerow(["channel", "field", "value"])
                writer.writerows(rows)
        except OSError as exc:
            QMessageBox.warning(self, "Save CAN values", f"Could not write the file:\n{exc}")
            return
        QMessageBox.information(self, "Save CAN values", f"Saved {scope} to\n{path}")

