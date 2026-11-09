"""Odometry view: ego path, signed speed and acceleration in one page."""

from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from ..channels import merge_ego_sources
from . import theme


def _fmt(value, digits: int = 2, suffix: str = "") -> str:
    if value is None:
        return "—"
    try:
        return f"{float(value):.{digits}f}{suffix}"
    except (TypeError, ValueError):
        return "—"


class OdometryCanvas(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(360, 260)
        self.samples: list[dict] = []
        self.current = 0
        self.setToolTip(
            "Ego path in vehicle coordinates. The amber dot is the current frame; "
            "speed is shown as a magnitude with a separate R/D/N gear."
        )

    def set_data(self, samples: list[dict], current: int) -> None:
        self.samples = samples
        self.current = max(0, min(len(samples) - 1, int(current))) if samples else 0
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.fillRect(self.rect(), QColor(theme.BG))
        if not self.samples:
            p.setPen(QColor(theme.MUTED))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter,
                       "No odometry channel in this pack")
            return

        current = self.samples[self.current]
        ego = current.get("ego") or {}
        x = float(ego.get("x") or 0.0)
        y = float(ego.get("y") or 0.0)
        xs = [float((item.get("ego") or {}).get("x") or 0.0) for item in self.samples]
        ys = [float((item.get("ego") or {}).get("y") or 0.0) for item in self.samples]
        min_x, max_x = min(xs + [x]), max(xs + [x])
        min_y, max_y = min(ys + [y]), max(ys + [y])
        span_x = max(8.0, max_x - min_x)
        span_y = max(8.0, max_y - min_y)
        pad = 46.0
        scale = min(
            max(0.01, (self.width() - pad * 2) / span_y),
            max(0.01, (self.height() - pad * 2) / span_x),
        )
        mid_x = (min_x + max_x) / 2
        mid_y = (min_y + max_y) / 2
        cx, cy = self.width() / 2, self.height() / 2

        def screen(px: float, py: float) -> QPointF:
            return QPointF(cx - (py - mid_y) * scale, cy - (px - mid_x) * scale)

        # Ground grid every 5 m.
        p.setPen(QPen(QColor("#243040"), 1.0))
        grid = 5.0
        start_x = math.floor((mid_x - (self.height() / 2) / scale) / grid) * grid
        while start_x <= mid_x + (self.height() / 2) / scale:
            a = screen(start_x, mid_y - (self.width() / 2) / scale)
            b = screen(start_x, mid_y + (self.width() / 2) / scale)
            p.drawLine(a, b)
            start_x += grid
        start_y = math.floor((mid_y - (self.width() / 2) / scale) / grid) * grid
        while start_y <= mid_y + (self.width() / 2) / scale:
            a = screen(mid_x - (self.height() / 2) / scale, start_y)
            b = screen(mid_x + (self.height() / 2) / scale, start_y)
            p.drawLine(a, b)
            start_y += grid

        path = QPolygonF([screen(px, py) for px, py in zip(xs, ys)])
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor("#3c4d63"), 2.0))
        p.drawPolyline(path)

        recent = QPolygonF([
            screen(px, py)
            for px, py in zip(xs[max(0, self.current - 160): self.current + 1],
                              ys[max(0, self.current - 160): self.current + 1])
        ])
        p.setPen(QPen(QColor(theme.ACCENT), 3.2))
        p.drawPolyline(recent)

        start = screen(xs[0], ys[0])
        p.setBrush(QColor("#3fb950"))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(start, 4.5, 4.5)

        here = screen(x, y)
        p.setBrush(QColor("#fbbf24"))
        p.setPen(QPen(QColor("#fff4c7"), 2.0))
        p.drawEllipse(here, 7.0, 7.0)

        self._paint_heading(p, here, float(ego.get("yaw") or 0.0), scale)
        self._paint_readout(p, current, ego)
        self._paint_legend(p)
        p.end()

    def _paint_heading(self, p: QPainter, at: QPointF, yaw: float,
                       scale: float) -> None:
        length = max(22.0, min(48.0, 3.0 * scale))
        # Vehicle yaw is positive left; screen y grows down.
        end = QPointF(
            at.x() - math.sin(yaw) * length,
            at.y() - math.cos(yaw) * length,
        )
        p.setPen(QPen(QColor("#fbbf24"), 2.5))
        p.drawLine(at, end)

    def _paint_readout(self, p: QPainter, current: dict, ego: dict) -> None:
        card = QRectF(12, 12, min(360.0, self.width() - 24), 108)
        p.setPen(QPen(QColor(theme.BORDER), 1.0))
        p.setBrush(QColor(18, 25, 34, 230))
        p.drawRoundedRect(card, 10, 10)

        speed = ego.get("speed_abs_kph")
        if speed is None and ego.get("speed_kph") is not None:
            try:
                speed = abs(float(ego.get("speed_kph")))
            except (TypeError, ValueError):
                speed = None
        if speed is None:
            speed = 0.0
        gear = ego.get("gear") or "N"
        direction = ego.get("direction") or ""
        font = QFont(self.font())
        font.setBold(True)
        font.setPointSizeF(max(22.0, font.pointSizeF() + 10))
        p.setFont(font)
        p.setPen(QColor("#f2f7ff"))
        p.drawText(QRectF(27, 20, 145, 42), Qt.AlignmentFlag.AlignLeft,
                   f"{float(speed):.1f}")
        small = QFont(self.font())
        small.setPointSizeF(max(9.0, small.pointSizeF() - 1))
        p.setFont(small)
        p.setPen(QColor(theme.MUTED))
        p.drawText(QRectF(140, 31, 80, 24), Qt.AlignmentFlag.AlignLeft, "km/h")
        gear_colour = {"R": "#ff8a80", "D": "#7ee787", "N": "#e3b341"}.get(gear, "#e3b341")
        p.setPen(QColor(gear_colour))
        p.setFont(font)
        p.drawText(QRectF(220, 20, 60, 42), Qt.AlignmentFlag.AlignCenter, gear)
        p.setFont(small)
        p.setPen(QColor(theme.MUTED))
        motion = "MF4 motion" if ego.get("motion_source") == "mf4" else "pack odometry"
        p.drawText(QRectF(27, 64, card.width() - 40, 20),
                   Qt.AlignmentFlag.AlignLeft,
                   f"frame {current.get('frame', '—')}   "
                   f"t {_fmt(current.get('time'), 2, ' s')}   {direction}   {motion}")
        p.drawText(QRectF(27, 84, card.width() - 40, 20),
                   Qt.AlignmentFlag.AlignLeft,
                   f"x {_fmt(ego.get('x'), 1, ' m')}   y {_fmt(ego.get('y'), 1, ' m')}   "
                   f"yaw {_fmt(ego.get('yaw'), 2, ' rad')}   "
                   f"ax {_fmt(ego.get('ax'), 2, ' m/s²')}")

    def _paint_legend(self, p: QPainter) -> None:
        p.setPen(QColor(theme.MUTED))
        small = QFont(self.font())
        small.setPointSizeF(max(8.5, small.pointSizeF() - 1.5))
        p.setFont(small)
        text = ("green = start   amber = current   blue = recent path   "
                "grid = 5 m")
        p.drawText(QRectF(14, self.height() - 26, self.width() - 28, 18),
                   Qt.AlignmentFlag.AlignLeft, text)


class OdometryPanel(QWidget):
    """Container with the odometry drawing and a short explanatory header."""

    sourceChanged = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.pack = None
        self.mf4 = None
        self.offset = 0.0
        self.samples: list[dict] = []
        self.current = 0
        self.source = "pack"

        title = QLabel("Odometry")
        title.setObjectName("sectionTitle")
        hint = QLabel(
            "Vehicle path, signed speed, gear and longitudinal acceleration. "
            "Pack odometry stays authoritative for R/D/N; MF4 motion can supply "
            "the speed magnitude, acceleration and yaw."
        )
        hint.setObjectName("muted")
        hint.setWordWrap(True)
        self.combo = QComboBox()
        self.combo.addItem("Pack odometry", "pack")
        self.combo.addItem("MF4 motion", "mf4")
        self.combo.setEnabled(False)
        self.combo.setToolTip(
            "Position and gear/direction always come from pack odometry. "
            "MF4 motion replaces speed magnitude, acceleration and yaw."
        )
        self.combo.currentIndexChanged.connect(self._source_changed)
        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        head.addWidget(title)
        head.addStretch(1)
        head.addWidget(QLabel("Ego source"))
        head.addWidget(self.combo)
        self.canvas = OdometryCanvas()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 8, 10, 8)
        lay.setSpacing(6)
        lay.addLayout(head)
        lay.addWidget(hint)
        lay.addWidget(self.canvas, 1)

    def _source_changed(self, _index: int | None = None) -> None:
        source = self.combo.currentData() or "pack"
        if source == "mf4" and self.mf4 is None:
            source = "pack"
            self.combo.blockSignals(True)
            self.combo.setCurrentIndex(0)
            self.combo.blockSignals(False)
        if source == self.source:
            return
        self.source = source
        self._rebuild()
        self.sourceChanged.emit(source)

    def set_source(self, source: str) -> None:
        source = source if source in ("pack", "mf4") else "pack"
        if source == "mf4" and self.mf4 is None:
            source = "pack"
        if source == self.source:
            self.combo.blockSignals(True)
            self.combo.setCurrentIndex(self.combo.findData(source))
            self.combo.blockSignals(False)
            return
        self.source = source
        self.combo.blockSignals(True)
        self.combo.setCurrentIndex(self.combo.findData(source))
        self.combo.blockSignals(False)
        self._rebuild()

    def set_context(self, mf4, offset: float) -> None:
        self.mf4 = mf4
        self.offset = float(offset or 0.0)
        self.combo.setEnabled(mf4 is not None)
        if mf4 is None:
            self.source = "pack"
            self.combo.blockSignals(True)
            self.combo.setCurrentIndex(0)
            self.combo.blockSignals(False)
        self._rebuild()

    def set_pack(self, pack) -> None:
        self.pack = pack
        self._rebuild()

    def clear(self) -> None:
        self.samples = []
        self.current = 0
        self.canvas.set_data([], 0)

    def _rebuild(self) -> None:
        self.samples = []
        if self.pack is None:
            self.clear()
            return
        times = self.pack.frame_times()
        for index in range(len(self.pack.frames)):
            try:
                ego = self.pack.ego_at(index) or {}
            except Exception:  # noqa: BLE001
                ego = {}
            t = times[index] if index < len(times) and times[index] is not None else None
            if self.mf4 is not None and t is not None:
                mf4_time = self.offset + float(t)
                if self.source == "mf4":
                    try:
                        ego = merge_ego_sources(ego, self.mf4.ego_at(mf4_time))
                    except Exception:  # noqa: BLE001
                        pass
                elif not ego:
                    try:
                        ego = self.mf4.ego_at(mf4_time) or {}
                    except Exception:  # noqa: BLE001
                        ego = {}
            self.samples.append({
                "frame": index,
                "time": t,
                "ego": ego,
            })
        self.current = min(self.current, max(0, len(self.samples) - 1))
        self.canvas.set_data(self.samples, self.current)

    def set_frame(self, index: int) -> None:
        if not self.samples:
            return
        self.current = max(0, min(len(self.samples) - 1, int(index)))
        self.canvas.set_data(self.samples, self.current)
