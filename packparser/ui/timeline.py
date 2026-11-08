"""Event timeline strip painted above the frame slider.

The strip puts the ego-speed curve, the AEB/FCW/LDW windows and the playhead on
one axis.  Clicking or dragging seeks to the corresponding pack time.
"""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QSizePolicy, QToolTip, QWidget

from . import theme

EVENT_COLORS = {"AEB": "#ff5d52", "FCW": "#e3b341", "LDW": "#4f9cf9"}
EVENT_ROWS = ("AEB", "FCW", "LDW")


class TimelineStrip(QWidget):
    """Speed curve + event windows + playhead; click to seek."""

    seekRequested = Signal(float)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(46)
        self.setMaximumHeight(78)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setMouseTracking(True)
        self.setToolTip(
            "Pack timeline: the blue curve is ego speed, the coloured bars are "
            "AEB/FCW/LDW windows; click or drag to seek."
        )
        self.pack = None
        self.times: list[float | None] = []
        self.speeds: list[float | None] = []
        self.duration = 0.0
        self.offset = 0.0
        self.frame_index = 0
        self.events: list[dict] = []
        self.reviewed: set[tuple[str, int, int]] = set()
        self._dragging = False

    # -- data ---------------------------------------------------------------

    def set_pack(self, pack) -> None:
        self.pack = pack
        self.times = []
        self.speeds = []
        self.duration = 0.0
        self.events = []
        self.frame_index = 0
        if pack is not None:
            try:
                self.times = list(pack.frame_times())
            except Exception:  # noqa: BLE001
                self.times = []
            for index in range(len(self.times)):
                try:
                    speed = (pack.ego_at(index) or {}).get("speed_kph")
                except Exception:  # noqa: BLE001
                    speed = None
                self.speeds.append(None if speed is None else float(speed))
            values = [t for t in self.times if t is not None]
            self.duration = max(values) if values else 0.0
        self.update()

    def set_offset(self, offset: float) -> None:
        self.offset = float(offset)
        self.update()

    def set_frame(self, index: int) -> None:
        self.frame_index = int(index)
        self.update()

    def set_events(self, events, offset: float | None = None) -> None:
        if offset is not None:
            self.offset = float(offset)
        out: list[dict] = []
        for event in events or []:
            try:
                out.append({
                    "kind": str(getattr(event, "kind", "") or "").upper(),
                    "start": float(getattr(event, "start", 0.0) or 0.0),
                    "end": float(getattr(event, "end", 0.0) or 0.0),
                })
            except (TypeError, ValueError):
                continue
        self.events = out
        self.update()

    def set_reviews(self, reviews: dict | None) -> None:
        marks: set[tuple[str, int, int]] = set()
        for entry in (reviews or {}).values():
            if not isinstance(entry, dict) or not entry.get("reviewed"):
                continue
            marks.add((
                str(entry.get("kind", "")).upper(),
                int(round(float(entry.get("start", 0.0) or 0.0) * 100)),
                int(round(float(entry.get("end", 0.0) or 0.0) * 100)),
            ))
        self.reviewed = marks
        self.update()

    def clear(self) -> None:
        self.set_pack(None)

    # -- geometry -----------------------------------------------------------

    def _plot_rect(self) -> QRectF:
        return QRectF(8.0, 4.0, max(1.0, self.width() - 16.0), max(1.0, self.height() - 22.0))

    def _x_for(self, pack_time: float) -> float:
        rect = self._plot_rect()
        if self.duration <= 0:
            return rect.left()
        fraction = max(0.0, min(1.0, float(pack_time) / self.duration))
        return rect.left() + fraction * rect.width()

    def _time_for(self, x: float) -> float:
        rect = self._plot_rect()
        if rect.width() <= 0 or self.duration <= 0:
            return 0.0
        fraction = max(0.0, min(1.0, (x - rect.left()) / rect.width()))
        return fraction * self.duration

    # -- painting -----------------------------------------------------------

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.fillRect(self.rect(), QColor(theme.BG))
        rect = self._plot_rect()
        p.setPen(QPen(QColor(theme.BORDER), 1))
        p.drawRoundedRect(self.rect().adjusted(1, 1, -1, -1), 6, 6)
        p.drawLine(QPointF(rect.left(), rect.bottom()), QPointF(rect.right(), rect.bottom()))

        # speed curve
        values = [v for v in self.speeds if v is not None]
        if values and self.times:
            top = max(values)
            bottom = min(0.0, min(values))
            span = max(1.0, top - bottom)
            points: list[QPointF] = []
            for index, stamp in enumerate(self.times):
                speed = self.speeds[index]
                if stamp is None or speed is None:
                    continue
                y = rect.bottom() - (speed - bottom) / span * (rect.height() - 4)
                points.append(QPointF(self._x_for(stamp), y))
            if len(points) >= 2:
                p.setPen(QPen(QColor(theme.ACCENT), 1.6))
                p.drawPolyline(QPolygonF(points))
            p.setPen(QColor(theme.MUTED))
            p.drawText(QPointF(rect.left() + 3, rect.top() + 11), f"{top:.0f} km/h")

        # event rows
        row_height = 5.0
        gap = 2.0
        base = self.height() - 4.0
        for row, kind in enumerate(EVENT_ROWS):
            y = base - (len(EVENT_ROWS) - row) * (row_height + gap)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor("#1a222d"))
            p.drawRect(QRectF(rect.left(), y, rect.width(), row_height))
            for entry in self.events:
                if entry["kind"] != kind:
                    continue
                x0 = self._x_for(entry["start"] - self.offset)
                x1 = self._x_for(entry["end"] - self.offset)
                if x1 <= x0:
                    x1 = x0 + 1.0
                colour = QColor(EVENT_COLORS.get(kind, "#e6e8ea"))
                p.setBrush(colour)
                p.drawRect(QRectF(x0, y, max(1.0, x1 - x0), row_height))
                mark = (
                    kind,
                    int(round(entry["start"] * 100)),
                    int(round(entry["end"] * 100)),
                )
                if mark in self.reviewed:
                    p.setBrush(Qt.BrushStyle.NoBrush)
                    p.setPen(QPen(QColor("#ffffff"), 1.0))
                    p.drawRect(QRectF(x0, y - 0.5, max(1.0, x1 - x0), row_height + 1))
                    p.setPen(Qt.PenStyle.NoPen)
            p.setPen(QColor(theme.MUTED))
            p.drawText(QPointF(rect.right() - 34, y + row_height), kind)

        # playhead
        if 0 <= self.frame_index < len(self.times) and self.times[self.frame_index] is not None:
            x = self._x_for(float(self.times[self.frame_index]))
            p.setPen(QPen(QColor("#ffffff"), 1.2))
            p.drawLine(QPointF(x, rect.top()), QPointF(x, self.height() - 2))
            p.setBrush(QColor("#ffffff"))
            p.setPen(Qt.PenStyle.NoPen)
            p.drawPolygon(QPolygonF([
                QPointF(x - 4, rect.top()), QPointF(x + 4, rect.top()),
                QPointF(x, rect.top() + 6),
            ]))

        # time labels
        p.setPen(QColor(theme.MUTED))
        p.drawText(QPointF(rect.left(), self.height() - 15), "0 s")
        p.drawText(
            QPointF(max(rect.left(), rect.right() - 46), self.height() - 15),
            f"{self.duration:.1f} s",
        )

    # -- interaction --------------------------------------------------------

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._dragging = True
            self.seekRequested.emit(self._time_for(event.position().x()))

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._dragging:
            self.seekRequested.emit(self._time_for(event.position().x()))
            return
        t = self._time_for(event.position().x())
        entry = self._event_at(t)
        lines = [f"pack {t:.2f} s  ·  MF4 {self.offset + t:.2f} s"]
        speed = self._speed_at(t)
        if speed is not None:
            lines.append(f"ego {speed:.1f} km/h")
        if entry:
            lines.append(f"{entry['kind']} {entry['start']:.2f}–{entry['end']:.2f} s")
        QToolTip.showText(event.globalPosition().toPoint(), "\n".join(lines), self)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        self._dragging = False

    def _speed_at(self, pack_time: float):
        best = None
        for index, stamp in enumerate(self.times):
            if stamp is None or self.speeds[index] is None:
                continue
            delta = abs(float(stamp) - pack_time)
            if best is None or delta < best[0]:
                best = (delta, self.speeds[index])
        return None if best is None else best[1]

    def _event_at(self, pack_time: float):
        for entry in self.events:
            mf4_time = pack_time + self.offset
            if entry["start"] - 1e-9 <= mf4_time <= entry["end"] + 1e-9:
                return entry
        return None
