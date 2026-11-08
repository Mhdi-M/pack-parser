"""Bird's-eye view and object table for the MF4 object list."""

from __future__ import annotations

import math

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QBrush, QColor, QFont, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHeaderView,
    QTableWidget,
    QTableWidgetItem,
    QWidget,
)

from . import theme

#: Inferred from the observed geometry (see mf4.CLASS_LABELS).
CLASS_COLORS = {
    0: "#6b7280",
    1: "#4f9cf9",
    2: "#e3b341",
    3: "#6b7280",
    4: "#c084fc",
    5: "#f97362",
}


class BevWidget(QWidget):
    """Top-down view: ego at the origin, boxes from the MF4 object list."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(360, 260)
        self.boxes: list = []
        self.mf4_time: float | None = None
        self.note = "no MF4 loaded"
        self.subtitle = ""

    def clear(self) -> None:
        self.boxes = []
        self.mf4_time = None
        self.note = "no MF4 loaded"
        self.subtitle = ""
        self.update()

    def set_objects(self, boxes: list, mf4_time: float | None, note: str = "") -> None:
        self.boxes = boxes
        self.mf4_time = mf4_time
        self.note = note or ("no objects at this time" if not boxes else "")
        self.update()

    # -- transform ---------------------------------------------------------

    def _ranges(self) -> tuple[float, float, float]:
        x_max = 50.0
        y_abs = 12.0
        for b in self.boxes:
            x_max = max(x_max, b.dist_x + b.length / 2 + 8)
            y_abs = max(y_abs, abs(b.dist_y - b.width / 2) + 4, abs(b.dist_y + b.width / 2) + 4)
        return -10.0, x_max, y_abs

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.fillRect(self.rect(), QColor(theme.BG))

        margin = 26
        w = max(1, self.width() - 2 * margin)
        h = max(1, self.height() - 2 * margin - 16)
        x_min, x_max, y_abs = self._ranges()
        sx = w / (x_max - x_min)
        sy = h / (2 * y_abs)
        scale = min(sx, sy)

        def to_screen(x: float, y: float) -> QPointF:
            px = margin + (x - x_min) * scale + (w - (x_max - x_min) * scale) / 2
            py = margin + 16 + h / 2 - y * scale
            return QPointF(px, py)

        # grid: distance rings every 10 m ahead of the ego
        p.setPen(QPen(QColor(theme.BORDER), 1, Qt.PenStyle.DotLine))
        font = QFont(self.font())
        font.setPointSizeF(max(7.0, font.pointSizeF() - 1))
        p.setFont(font)
        x = 10.0
        while x < x_max:
            a = to_screen(x, -y_abs)
            b = to_screen(x, y_abs)
            p.drawLine(a, b)
            p.setPen(QColor(theme.MUTED))
            p.drawText(QPointF(a.x() + 3, margin + 10), f"{x:.0f} m")
            p.setPen(QPen(QColor(theme.BORDER), 1, Qt.PenStyle.DotLine))
            x += 10.0
        a = to_screen(x_min, 0)
        b = to_screen(x_max, 0)
        p.setPen(QPen(QColor(theme.BORDER), 1))
        p.drawLine(a, b)

        # ego vehicle
        ego = QPolygonF([
            to_screen(2.2, 0.95), to_screen(2.2, -0.95),
            to_screen(-2.2, -0.95), to_screen(-2.2, 0.95),
        ])
        p.setPen(QPen(QColor(theme.ACCENT), 1.5))
        p.setBrush(QBrush(QColor(79, 156, 249, 60)))
        p.drawPolygon(ego)
        p.setPen(QColor(theme.MUTED))
        p.drawText(to_screen(-2.0, -1.8), "ego")

        # objects
        for box in self.boxes:
            pts = [to_screen(x, y) for x, y in box.outline()]
            colour = QColor(CLASS_COLORS.get(box.cls, "#6b7280"))
            fill = QColor(colour)
            fill.setAlpha(55)
            p.setPen(QPen(colour, 1.6))
            p.setBrush(QBrush(fill))
            p.drawPolygon(QPolygonF(pts))

            anchor = max(pts, key=lambda q: -q.y())  # front-most corner
            p.setPen(QColor(theme.TEXT))
            label = f"{box.label}  {box.length:.1f}x{box.width:.1f} m  {box.distance:.0f} m"
            p.drawText(QPointF(anchor.x() - 10, anchor.y() - 4), label)

        # header
        p.setPen(QColor(theme.MUTED))
        if self.mf4_time is None:
            p.drawText(margin, 18, self.note)
        else:
            p.drawText(margin, 18, f"MF4 t = {self.mf4_time:.2f} s")
            p.drawText(
                self.width() - margin - 130, 18,
                f"{len(self.boxes)} object(s)" if self.boxes else self.note,
            )


class ObjectTable(QTableWidget):
    """Bounding-box data: size, label, position, distance."""

    COLUMNS = ["id", "class", "label", "length m", "width m", "dist x m",
               "dist y m", "distance m", "heading rad"]

    def __init__(self, parent=None):
        super().__init__(0, len(self.COLUMNS), parent)
        self.setHorizontalHeaderLabels(self.COLUMNS)
        self.verticalHeader().setVisible(False)
        self.setAlternatingRowColors(True)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.ResizeToContents
        )
        self.horizontalHeader().setStretchLastSection(True)
        self.note = QTableWidgetItem("no objects")
        self.info = ""

    def set_objects(self, boxes: list) -> None:
        self.setRowCount(len(boxes))
        for row, b in enumerate(boxes):
            values = [
                b.object_id, b.cls, b.label, f"{b.length:.2f}", f"{b.width:.2f}",
                f"{b.dist_x:.2f}", f"{b.dist_y:.2f}", f"{b.distance:.1f}",
                f"{b.heading:.3f}",
            ]
            for col, value in enumerate(values):
                item = QTableWidgetItem(str(value))
                if col in (0, 1, 3, 4, 5, 6, 7, 8):
                    item.setTextAlignment(
                        Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
                    )
                if col == 2:
                    item.setForeground(QColor(CLASS_COLORS.get(b.cls, "#6b7280")))
                self.setItem(row, col, item)
