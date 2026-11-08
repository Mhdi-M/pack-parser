"""Compare tab: two packs, one metric table and one speed axis."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QPointF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from . import theme


def _fmt(value, unit: str = "") -> str:
    if value is None:
        return "—"
    if isinstance(value, float):
        text = f"{value:.4g}"
    else:
        text = str(value)
    return f"{text} {unit}".strip()


class SpeedPlot(QWidget):
    """Two ego-speed curves over pack time."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(150)
        self.result: dict | None = None

    def set_result(self, result: dict | None) -> None:
        self.result = result
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.fillRect(self.rect(), QColor(theme.BG))
        rect = self.rect().adjusted(10, 10, -10, -18)
        p.setPen(QPen(QColor(theme.BORDER), 1))
        p.drawLine(rect.bottomLeft(), rect.bottomRight())
        p.drawLine(rect.bottomLeft(), rect.topLeft())
        series = (self.result or {}).get("series") or {}
        a = series.get("a") or {}
        b = series.get("b") or {}
        times = list(a.get("t") or []) + list(b.get("t") or [])
        values = list(a.get("v") or []) + list(b.get("v") or [])
        if not times or not values:
            p.setPen(QColor(theme.MUTED))
            p.drawText(rect, Qt.AlignmentFlag.AlignCenter, "open a second pack to compare")
            return
        duration = max(times) or 1.0
        top = max(values) or 1.0
        bottom = min(0.0, min(values))
        span = max(1.0, top - bottom)
        for name, source, colour in (
            ("A", a, "#4f9cf9"),
            ("B", b, "#f97362"),
        ):
            t = source.get("t") or []
            v = source.get("v") or []
            points = [
                QPointF(
                    rect.left() + (float(stamp) / duration) * rect.width(),
                    rect.bottom() - (float(value) - bottom) / span * rect.height(),
                )
                for stamp, value in zip(t, v)
            ]
            if len(points) >= 2:
                p.setPen(QPen(QColor(colour), 1.8))
                p.drawPolyline(QPolygonF(points))
                p.setPen(QColor(colour))
                p.drawText(
                    QPointF(rect.left() + 6, rect.top() + 12 + (10 if name == "A" else 24)),
                    f"{name}: {source.get('name', '')[:40]}",
                )
        p.setPen(QColor(theme.MUTED))
        p.drawText(QPointF(rect.left(), rect.bottom() + 14), "0 s")
        p.drawText(QPointF(rect.right() - 42, rect.bottom() + 14), f"{duration:.1f} s")
        p.drawText(QPointF(rect.right() - 40, rect.top() + 12), f"max {top:.0f} km/h")


class ComparePanel(QWidget):
    openRequested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.pack_a = None
        self.pack_b = None
        self.result: dict | None = None

        self.lbl_a = QLabel("A: no pack")
        self.lbl_b = QLabel("B: no pack")
        self.lbl_a.setObjectName("muted")
        self.lbl_b.setObjectName("muted")
        self.lbl_a.setToolTip("The pack currently open in the viewer")
        self.lbl_b.setToolTip("A second pack to compare against it")

        self.btn_open = QPushButton("Open pack B…")
        self.btn_open.setToolTip("Choose a second .pack recording to diff")
        self.btn_open.clicked.connect(self.openRequested)
        self.btn_clear = QPushButton("Clear")
        self.btn_clear.setToolTip("Remove the second pack")
        self.btn_clear.clicked.connect(lambda: self.set_compare_pack(None))
        self.btn_csv = QPushButton("Save CSV…")
        self.btn_csv.setToolTip("Write the metric table and event windows to CSV")
        self.btn_csv.clicked.connect(self.save_csv)

        bar = QHBoxLayout()
        bar.addWidget(self.lbl_a, 1)
        bar.addWidget(self.lbl_b, 1)
        bar.addWidget(self.btn_open)
        bar.addWidget(self.btn_clear)
        bar.addWidget(self.btn_csv)

        self.plot = SpeedPlot()
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["metric", "A", "B", "A − B"])
        self.table.verticalHeader().setVisible(False)
        self.table.setAlternatingRowColors(True)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for column in (1, 2, 3):
            self.table.horizontalHeader().setSectionResizeMode(
                column, QHeaderView.ResizeMode.ResizeToContents
            )
        self.table.setToolTip("Metric comparison; the last column is A minus B")

        self.lbl_events = QLabel("")
        self.lbl_events.setObjectName("muted")
        self.lbl_events.setWordWrap(True)
        self.lbl_events.setAlignment(Qt.AlignmentFlag.AlignCenter)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.addLayout(bar)
        lay.addWidget(self.plot)
        lay.addWidget(self.table, 1)
        lay.addWidget(self.lbl_events)
        self._refresh()

    # -- data ---------------------------------------------------------------

    def set_pack(self, pack) -> None:
        self.pack_a = pack
        self.lbl_a.setText(f"A: {Path(pack.path).name}" if pack is not None else "A: no pack")
        self._refresh()

    def set_compare_pack(self, pack) -> None:
        self.pack_b = pack
        self.lbl_b.setText(f"B: {Path(pack.path).name}" if pack is not None else "B: no pack")
        self._refresh()

    def _refresh(self) -> None:
        self.table.setRowCount(0)
        self.plot.set_result(None)
        if self.pack_a is None:
            self.lbl_events.setText("Open a pack to compare.")
            return
        if self.pack_b is None:
            self.lbl_events.setText("Open a second pack to see the diff.")
            return
        try:
            from ..compare import compare_packs

            self.result = compare_packs(self.pack_a, self.pack_b)
        except Exception as exc:  # noqa: BLE001
            self.result = None
            self.lbl_events.setText(f"comparison failed: {exc}")
            return
        self.table.setRowCount(len(self.result["rows"]))
        for row, entry in enumerate(self.result["rows"]):
            unit = entry.get("unit", "")
            values = [
                entry["metric"],
                _fmt(entry["a"], unit),
                _fmt(entry["b"], unit),
                _fmt(entry["delta"], unit),
            ]
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                if column:
                    item.setTextAlignment(
                        Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
                    )
                if column == 3 and entry["delta"] not in (None, 0):
                    item.setForeground(QColor("#e3b341" if entry["delta"] > 0 else "#4f9cf9"))
                self.table.setItem(row, column, item)
        self.plot.set_result(self.result)
        events_a = self.result["events"]["a"]
        events_b = self.result["events"]["b"]
        self.lbl_events.setText(
            "events  A: "
            + ", ".join(f"{k} {len(v)}" for k, v in events_a.items())
            + "   ·   B: "
            + ", ".join(f"{k} {len(v)}" for k, v in events_b.items())
        )

    def save_csv(self) -> None:
        if self.result is None:
            QMessageBox.information(self, "Compare", "Open two packs first.")
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "Save comparison", "comparison.csv", "CSV (*.csv)"
        )
        if not path:
            return
        try:
            from ..compare import write_csv

            write_csv(path, self.result)
            QMessageBox.information(self, "Compare", f"Saved {path}.")
        except OSError as exc:
            QMessageBox.warning(self, "Compare", f"Could not write the file:\n{exc}")
