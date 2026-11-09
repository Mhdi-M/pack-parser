"""All-signals (CAN parser style) table with values at the current time."""

from __future__ import annotations

import threading
import time

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QSettings, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableView,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from . import theme
from .widgets import ElidingLabel, OverflowBar, install_full_text_tooltips


def _fmt(value) -> str:
    if value is None:
        return "—"
    if isinstance(value, float):
        if value == 0:
            return "0"
        if abs(value) >= 1000 or abs(value) < 0.01:
            return f"{value:.4g}"
        return f"{value:.3f}".rstrip("0").rstrip(".")
    return str(value)


class SignalsModel(QAbstractTableModel):
    HEADERS = ["group", "signal", "value", "unit"]

    def __init__(self, parent=None):
        super().__init__(parent)
        self.all_names: list[str] = []
        self.rows: list[str] = []
        self.values: dict = {}
        self.units: dict[str, str] = {}
        self._filter = ""
        self._nonzero = False
        self.favorites: set[str] = set()
        self._favorites_only = False

    # -- model -------------------------------------------------------------

    def rowCount(self, parent=QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else 4

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):  # noqa: N802
        if role == Qt.ItemDataRole.DisplayRole and orientation == Qt.Orientation.Horizontal:
            return self.HEADERS[section]
        return None

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        name = self.rows[index.row()]
        if role == Qt.ItemDataRole.DisplayRole:
            col = index.column()
            if col == 0:
                return name.split(".")[0]
            if col == 1:
                return ("★ " if name in self.favorites else "") + name
            if col == 2:
                return _fmt(self.values.get(name))
            return self.units.get(name, "")
        if role == Qt.ItemDataRole.ToolTipRole:
            value = _fmt(self.values.get(name))
            unit = self.units.get(name, "")
            return f"{name}\nvalue: {value}{(' ' + unit) if unit else ''}"
        if role == Qt.ItemDataRole.ForegroundRole and index.column() == 2:
            value = self.values.get(name)
            if isinstance(value, (int, float)) and value != 0:
                return QColor(theme.TEXT)
            return QColor(theme.MUTED)
        return None

    # -- api ---------------------------------------------------------------

    def set_infos(self, names: list[str], units: dict[str, str]) -> None:
        self.beginResetModel()
        self.all_names = list(names)
        self.units = units
        self._apply_filter()
        self.endResetModel()

    def set_values(self, values: dict) -> None:
        self.values = values
        if self.rows:
            self.dataChanged.emit(
                self.index(0, 2), self.index(len(self.rows) - 1, 2),
                [Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.ForegroundRole],
            )

    def set_filter(self, text: str) -> None:
        text = text.strip().lower()
        if text == self._filter:
            return
        self.beginResetModel()
        self._filter = text
        self._apply_filter()
        self.endResetModel()

    def set_nonzero(self, on: bool) -> None:
        self.beginResetModel()
        self._nonzero = on
        self._apply_filter()
        self.endResetModel()

    def set_favorites(self, favorites) -> None:
        self.beginResetModel()
        self.favorites = {str(name) for name in (favorites or [])}
        self._apply_filter()
        self.endResetModel()

    def set_favorites_only(self, on: bool) -> None:
        self.beginResetModel()
        self._favorites_only = bool(on)
        self._apply_filter()
        self.endResetModel()

    def _apply_filter(self) -> None:
        names = self.all_names
        if self._filter:
            names = [n for n in names if self._filter in n.lower()]
        if self._favorites_only:
            names = [n for n in names if n in self.favorites]
        if self._nonzero:
            names = [n for n in names if self.values.get(n) not in (None, 0, 0.0)]
        self.rows = names


class CrossingsDialog(QDialog):
    """Crossing list for one signal; double-click a row to jump there."""

    timeActivated = Signal(float)

    def __init__(self, name: str, entries: list[dict], parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Crossings — {name}")
        self.resize(560, 360)
        self.table = QTableWidget(len(entries), 4)
        self.table.setHorizontalHeaderLabels(["time s", "direction", "before", "after"])
        self.table.verticalHeader().setVisible(False)
        self.table.setAlternatingRowColors(True)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.Stretch
        )
        for row, entry in enumerate(entries):
            for column, value in enumerate(
                (
                    f"{entry['time']:.3f}",
                    entry["direction"],
                    _fmt(entry["before"]),
                    _fmt(entry["after"]),
                )
            ):
                item = QTableWidgetItem(str(value))
                item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                self.table.setItem(row, column, item)
        self.table.cellDoubleClicked.connect(self._activated)
        close = QPushButton("Close")
        close.clicked.connect(self.accept)
        lay = QVBoxLayout(self)
        lay.addWidget(self.table, 1)
        lay.addWidget(close, 0, Qt.AlignmentFlag.AlignHCenter)

    def _activated(self, row: int, _column: int) -> None:
        item = self.table.item(row, 0)
        if item is not None:
            self.timeActivated.emit(float(item.text()))


class _LoadWorker(QThread):
    progress = Signal(int, int)
    done = Signal(dict)

    def __init__(self, mf4, gate, parent=None):
        super().__init__(parent)
        self.mf4 = mf4
        #: cleared while video playback is running, so loading never steals frames
        self.gate = gate

    def run(self) -> None:
        names = self.mf4.signal_names()
        total = len(names)
        for i, name in enumerate(names):
            if self.isInterruptionRequested():
                return
            while not self.gate.wait(0.05):
                if self.isInterruptionRequested():
                    return
            self.mf4.signal(name)
            if i % 200 == 0:
                self.progress.emit(i, total)
            if i % 50 == 0:
                # yield the GIL so the UI stays responsive while loading
                time.sleep(0.002)
        self.progress.emit(total, total)
        self.done.emit(self.mf4.load_all())


class SignalsPanel(QWidget):
    """CAN-parser style: every MF4 signal with its value at the current time."""

    timeRequested = Signal(float)          # MF4 time to jump to
    plotRequested = Signal(list)           # signal names to plot

    def __init__(self, parent=None):
        super().__init__(parent)
        self.mf4 = None
        self.time: float | None = None
        self.worker: _LoadWorker | None = None
        self.model = SignalsModel(self)
        self._gate = threading.Event()
        self._gate.set()
        self.settings = QSettings("pack-parser", "pack-parser")
        self.favorites: set[str] = {
            str(name) for name in (self.settings.value("signal_favorites", []) or [])
        }
        self.model.set_favorites(self.favorites)

        self.filter = QLineEdit()
        self.filter.setPlaceholderText("filter signals — e.g. aeb, chassis, velocity, objects._11_")
        self.filter.setClearButtonEnabled(True)
        self.filter.textChanged.connect(self.model.set_filter)
        self.nonzero = QCheckBox("only non-zero")
        self.nonzero.toggled.connect(self._on_nonzero)
        self.fav_only = QCheckBox("favourites")
        self.fav_only.setToolTip("Show only starred signals")
        self.fav_only.toggled.connect(self.model.set_favorites_only)
        self.btn_fav = QPushButton("★ Favourite")
        self.btn_fav.setObjectName("toolbar")
        self.btn_fav.setToolTip("Star / unstar the selected signals (kept in settings)")
        self.btn_fav.setMinimumWidth(104)
        self.btn_fav.clicked.connect(self.toggle_favorite)
        self.btn_stats = QPushButton("Statistics…")
        self.btn_stats.setObjectName("toolbar")
        self.btn_stats.setToolTip(
            "Min / max / mean / std of the selected signals over the whole MF4"
        )
        self.btn_stats.clicked.connect(self.show_stats)
        self.btn_cross = QPushButton("Find crossings…")
        self.btn_cross.setObjectName("toolbar")
        self.btn_cross.setToolTip(
            "Find where the selected signal crosses a value; double-click to jump"
        )
        self.btn_cross.clicked.connect(self.show_crossings)
        self.btn_plot = QPushButton("Plot selected")
        self.btn_plot.setObjectName("primary")
        self.btn_plot.setToolTip(
            "Open the Plots tab with the selected MF4 signals (up to six)"
        )
        self.btn_plot.clicked.connect(self.request_plot)
        self.btn_csv = QPushButton("Save CSV…")
        self.btn_csv.setObjectName("toolbar")
        self.btn_csv.setToolTip(
            "Save the selected signal rows. With nothing selected, every signal "
            "currently shown (after the filter) is written."
        )
        self.btn_csv.clicked.connect(self.save_csv)
        self.lbl = ElidingLabel("load an MF4 to see its signals")
        self.lbl.setObjectName("muted")

        self.signal_controls = OverflowBar(spacing=6)
        self.signal_controls.addWidget(self.nonzero, priority=40)
        self.signal_controls.addWidget(self.fav_only, priority=30)
        self.signal_controls.addWidget(self.btn_fav, priority=30)
        self.signal_controls.addWidget(self.btn_stats, priority=30)
        self.signal_controls.addWidget(self.btn_cross, priority=30)
        self.signal_controls.addWidget(self.btn_plot, priority=45)
        self.signal_controls.addWidget(self.btn_csv, priority=35)

        bar = QHBoxLayout()
        bar.setContentsMargins(0, 0, 0, 0)
        bar.addWidget(self.filter, 1)
        bar.addWidget(self.signal_controls, 0)
        bar.addWidget(self.lbl, 0)

        self.table = QTableView()
        self.table.setModel(self.model)
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QTableView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(
            QTableView.SelectionMode.ExtendedSelection
        )
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionResizeMode(
            0, QHeaderView.ResizeMode.ResizeToContents
        )
        self.table.horizontalHeader().setSectionResizeMode(
            1, QHeaderView.ResizeMode.Stretch
        )
        self.table.horizontalHeader().setSectionResizeMode(
            2, QHeaderView.ResizeMode.ResizeToContents
        )
        self.table.horizontalHeader().setSectionResizeMode(
            3, QHeaderView.ResizeMode.ResizeToContents
        )
        install_full_text_tooltips(self.table)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addLayout(bar)
        lay.addWidget(self.table, 1)

        self._timer = QTimer(self)
        self._timer.setInterval(250)
        self._timer.timeout.connect(self.refresh)

    # -- api ---------------------------------------------------------------

    def clear(self) -> None:
        self.mf4 = None
        self.time = None
        self._timer.stop()
        self.model.set_infos([], {})
        self.model.set_values({})
        self.lbl.setText("load an MF4 to see its signals")

    def start_loading(self, mf4) -> None:
        self.stop_loading()
        self.clear()
        self.mf4 = mf4
        total = len(mf4.signal_names())
        self.lbl.setText(f"loading {total} signals...")
        self.btn_csv.setEnabled(False)
        worker = _LoadWorker(mf4, self._gate, self)
        self.worker = worker
        worker.progress.connect(
            lambda done, all_: self.lbl.setText(f"loading {done}/{all_} signals...")
        )
        worker.done.connect(self._loaded)
        worker.start()

    def stop_loading(self) -> None:
        worker, self.worker = self.worker, None
        if worker is not None and worker.isRunning():
            worker.requestInterruption()
            self._gate.set()
            worker.wait(5000)

    def set_paused(self, paused: bool) -> None:
        """Pause the background load while the video is playing."""
        if paused:
            self._gate.clear()
        else:
            self._gate.set()

    def _loaded(self, data: dict) -> None:
        if self.sender() is not self.worker:
            return
        self.worker = None
        assert self.mf4 is not None
        names = sorted(data.keys())
        units = {name: self.mf4.unit(name) for name in names}
        self.model.set_infos(names, units)
        self.btn_csv.setEnabled(True)
        self.lbl.setText(f"{len(names)} signals")
        self.refresh()

    def set_time(self, mf4_time: float | None) -> None:
        self.time = mf4_time
        if self.mf4 is None or not self.model.all_names:
            return
        # Only pay for the full snapshot while the tab is actually visible.
        if self.isVisible():
            if not self._timer.isActive():
                self._timer.start()
        else:
            self._timer.stop()

    def refresh(self) -> None:
        if self.mf4 is None or self.time is None or not self.model.all_names:
            return
        try:
            values = self.mf4.snapshot(self.time)
        except Exception:  # noqa: BLE001
            return
        self.model.set_values(values)

    def _on_nonzero(self, on: bool) -> None:
        self.refresh()
        self.model.set_nonzero(on)

    def _selected_names(self) -> list[str]:
        selection = self.table.selectionModel()
        rows = sorted({index.row() for index in selection.selectedRows()}) if selection else []
        return [
            self.model.rows[row]
            for row in rows
            if 0 <= row < len(self.model.rows)
        ]

    def _save_favorites(self) -> None:
        self.settings.setValue("signal_favorites", sorted(self.favorites))

    def request_plot(self) -> None:
        names = self._selected_names()
        if not names:
            index = self.table.currentIndex()
            if index.isValid() and 0 <= index.row() < len(self.model.rows):
                names = [self.model.rows[index.row()]]
        if not names:
            QMessageBox.information(
                self, "Plots", "Select one or more signals first."
            )
            return
        self.plotRequested.emit(names)

    def toggle_favorite(self) -> None:
        names = self._selected_names()
        if not names:
            index = self.table.currentIndex()
            if index.isValid() and 0 <= index.row() < len(self.model.rows):
                names = [self.model.rows[index.row()]]
        if not names:
            QMessageBox.information(
                self, "Favourites", "Select one or more signals first."
            )
            return
        if all(name in self.favorites for name in names):
            for name in names:
                self.favorites.discard(name)
        else:
            self.favorites.update(names)
        self.model.set_favorites(self.favorites)
        self._save_favorites()

    def show_stats(self) -> None:
        if self.mf4 is None:
            QMessageBox.information(self, "Stats", "Load an MF4 first.")
            return
        names = self._selected_names() or list(self.model.rows[:50])
        if not names:
            QMessageBox.information(self, "Stats", "No signals match the filter.")
            return
        from ..signal_tools import stats

        lines = []
        for name in names:
            try:
                ts, samples = self.mf4.signal(name)
                result = stats(ts, samples)
            except Exception:  # noqa: BLE001
                continue
            if not result.get("count"):
                continue
            lines.append(
                f"{name}\n"
                f"  n={result['count']}  min={_fmt(result['min'])} "
                f"@ {result['min_time']:.3f}s  max={_fmt(result['max'])} "
                f"@ {result['max_time']:.3f}s\n"
                f"  mean={_fmt(result['mean'])}  median={_fmt(result['median'])} "
                f"  std={_fmt(result['std'])}  rms={_fmt(result['rms'])}"
            )
        if not lines:
            QMessageBox.information(self, "Stats", "No numeric samples found.")
            return
        box = QMessageBox(self)
        box.setWindowTitle("Signal statistics")
        box.setIcon(QMessageBox.Icon.Information)
        box.setText(f"Statistics for {len(lines)} signal(s)")
        box.setDetailedText("\n\n".join(lines))
        box.exec()

    def show_crossings(self) -> None:
        if self.mf4 is None:
            QMessageBox.information(self, "Crossings", "Load an MF4 first.")
            return
        names = self._selected_names()
        if not names:
            index = self.table.currentIndex()
            if index.isValid() and 0 <= index.row() < len(self.model.rows):
                names = [self.model.rows[index.row()]]
        if len(names) != 1:
            QMessageBox.information(
                self, "Crossings", "Select exactly one signal first."
            )
            return
        name = names[0]
        from ..signal_tools import crossings

        try:
            ts, samples = self.mf4.signal(name)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "Crossings", f"Could not read the signal:\n{exc}")
            return
        default = self.model.values.get(name)
        try:
            target, ok = QInputDialog.getDouble(
                self,
                "Crossings",
                f"Find where {name} crosses:",
                float(default if default is not None else 0.0),
                -1e12,
                1e12,
                4,
            )
        except (TypeError, ValueError):
            target, ok = 0.0, False
        if not ok:
            return
        entries = crossings(ts, samples, target, limit=200)
        if not entries:
            QMessageBox.information(
                self, "Crossings", f"{name} never crosses {target:g}."
            )
            return
        dialog = CrossingsDialog(name, entries, self)
        dialog.timeActivated.connect(self.timeRequested)
        dialog.exec()

    def save_csv(self) -> None:
        if not self.model.rows:
            QMessageBox.information(self, "Save signals", "No signals to save yet.")
            return
        selected_rows = sorted(
            {index.row() for index in self.table.selectionModel().selectedRows()}
        )
        names = (
            [self.model.rows[row] for row in selected_rows if row < len(self.model.rows)]
            if selected_rows
            else self.model.rows
        )
        path, _ = QFileDialog.getSaveFileName(
            self, "Save signal values", "signals.csv", "CSV (*.csv)"
        )
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8", newline="") as fh:
                fh.write("group,signal,value,unit\n")
                for name in names:
                    fh.write(
                        f"{name.split('.')[0]},{name},"
                        f"{_fmt(self.model.values.get(name))},"
                        f"{self.model.units.get(name, '')}\n"
                    )
            what = (
                f"{len(names)} selected signals"
                if selected_rows
                else f"{len(names)} rows"
            )
            QMessageBox.information(self, "Save signals", f"Saved {what}.")
        except OSError as exc:
            QMessageBox.warning(self, "Save signals", f"Could not write the file:\\n{exc}")
