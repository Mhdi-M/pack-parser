"""Event timeline strip painted above the frame slider.

The strip puts the ego-speed curve, the AEB/FCW/LDW windows and the playhead on
one axis.  Clicking or dragging seeks to the corresponding pack time.
"""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QLinearGradient,
    QPainter,
    QPen,
    QPolygonF,
)
from PySide6.QtWidgets import QSizePolicy, QToolTip, QWidget

from . import theme

EVENT_COLORS = {"AEB": "#ff5d52", "FCW": "#e3b341", "LDW": "#4f9cf9"}
EVENT_ROWS = ("AEB", "FCW", "LDW")
EVENT_LANE_HEIGHT = 10.0
EVENT_LANE_GAP = 3.0
LABEL_HEIGHT = 20.0
LEFT_GUTTER = 46.0


class TimelineStrip(QWidget):
    """Speed curve + event windows + playhead; click or drag to seek."""

    seekRequested = Signal(float)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(128)
        self.setMaximumHeight(220)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(
            "Pack timeline: the blue curve is ego speed, the coloured bands are "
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
        self._hover_x: float | None = None
        self.show_speed = True
        self.show_events = True

    # -- data ---------------------------------------------------------------

    def set_pack(self, pack) -> None:
        self.pack = pack
        self.times = []
        self.speeds = []
        self.duration = 0.0
        self.events = []
        self.frame_index = 0
        self._hover_x = None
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

    def set_speed_visible(self, visible: bool) -> None:
        self.show_speed = bool(visible)
        self.update()

    def set_events_visible(self, visible: bool) -> None:
        self.show_events = bool(visible)
        self.update()

    def clear(self) -> None:
        self.set_pack(None)

    # -- geometry -----------------------------------------------------------

    def _plot_rect(self) -> QRectF:
        event_height = (
            len(EVENT_ROWS) * (EVENT_LANE_HEIGHT + EVENT_LANE_GAP) + 4.0
            if self.show_events else 0.0
        )
        top = 10.0
        bottom = max(
            top + 16.0,
            self.height() - LABEL_HEIGHT - event_height - 4.0,
        )
        left = LEFT_GUTTER
        return QRectF(left, top, max(1.0, self.width() - left - 10.0), bottom - top)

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

    def _event_y(self, row: int) -> float:
        label_height = LABEL_HEIGHT
        event_bottom = self.height() - label_height - 4.0
        return event_bottom - (len(EVENT_ROWS) - row) * (
            EVENT_LANE_HEIGHT + EVENT_LANE_GAP
        )

    # -- painting -----------------------------------------------------------

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = self.width(), self.height()
        panel = QLinearGradient(0, 0, 0, h)
        panel.setColorAt(0.0, QColor(theme.PANEL_ALT))
        panel.setColorAt(1.0, QColor(theme.PANEL))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(panel))
        p.drawRoundedRect(QRectF(0.5, 0.5, w - 1, h - 1), 9, 9)
        p.setPen(QPen(QColor(theme.BORDER), 1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(QRectF(0.5, 0.5, w - 1, h - 1), 9, 9)

        rect = self._plot_rect()
        event_bottom = (
            self._event_y(len(EVENT_ROWS) - 1) + EVENT_LANE_HEIGHT
            if self.show_events else rect.bottom()
        )

        # subtle grid: 25/50/75 percent in both directions
        grid = QPen(QColor(theme.GRID), 1, Qt.PenStyle.DotLine)
        p.setPen(grid)
        for fraction in (0.25, 0.5, 0.75):
            x = rect.left() + rect.width() * fraction
            p.drawLine(QPointF(x, rect.top()), QPointF(x, event_bottom))
            y = rect.top() + rect.height() * fraction
            p.drawLine(QPointF(rect.left(), y), QPointF(rect.right(), y))

        # translucent event windows behind the speed curve
        if self.show_events:
            for entry in self.events:
                start = entry["start"] - self.offset
                end = entry["end"] - self.offset
                if end < 0 or start > self.duration:
                    continue
                bx0 = self._x_for(max(0.0, start))
                bx1 = self._x_for(min(self.duration, end))
                colour = QColor(EVENT_COLORS.get(entry["kind"], theme.MUTED))
                colour.setAlpha(26)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(colour)
                p.drawRect(QRectF(
                    bx0, rect.top(), max(1.0, bx1 - bx0),
                    max(1.0, event_bottom - rect.top()),
                ))

        # speed curve with a soft gradient fill underneath it
        values = [v for v in self.speeds if v is not None]
        top_speed = max(values) if values else None
        if self.show_speed and values and self.times:
            low = min(0.0, min(values))
            span = max(1.0, max(values) - low)
            points: list[QPointF] = []
            for index, stamp in enumerate(self.times):
                speed = self.speeds[index]
                if stamp is None or speed is None:
                    continue
                y = rect.bottom() - (speed - low) / span * (rect.height() - 6)
                points.append(QPointF(self._x_for(stamp), y))
            if len(points) >= 2:
                polygon = QPolygonF(
                    [QPointF(points[0].x(), rect.bottom())]
                    + points
                    + [QPointF(points[-1].x(), rect.bottom())]
                )
                fill = QLinearGradient(0, rect.top(), 0, rect.bottom())
                accent = QColor(theme.ACCENT)
                accent.setAlpha(92)
                clear = QColor(theme.ACCENT)
                clear.setAlpha(6)
                fill.setColorAt(0.0, accent)
                fill.setColorAt(1.0, clear)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QBrush(fill))
                p.drawPolygon(polygon)
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.setPen(QPen(QColor(theme.ACCENT), 2.2))
                p.drawPolyline(QPolygonF(points))
            if top_speed is not None:
                p.setPen(QColor(theme.MUTED))
                font = p.font()
                font.setPointSize(max(8, font.pointSize() - 1))
                font.setBold(True)
                p.setFont(font)
                p.drawText(
                    QPointF(rect.left() + 4, rect.top() + 12),
                    f"{top_speed:.0f} km/h",
                )

        # Event lanes: labels in the gutter, thick coloured bands in the plot.
        offscreen = 0
        if self.show_events:
            for row, kind in enumerate(EVENT_ROWS):
                y = self._event_y(row)
                lane_colour = QColor(EVENT_COLORS.get(kind, theme.MUTED))
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(theme.LANE_BG))
                p.drawRoundedRect(
                    QRectF(rect.left(), y, rect.width(), EVENT_LANE_HEIGHT), 4, 4
                )
                # gutter label and colour dot
                p.setBrush(lane_colour)
                p.drawEllipse(QPointF(9.5, y + EVENT_LANE_HEIGHT / 2), 3.0, 3.0)
                p.setPen(QColor(theme.MUTED))
                font = p.font()
                font.setPointSize(max(7, font.pointSize() - 2))
                font.setBold(True)
                p.setFont(font)
                p.drawText(
                    QRectF(16, y - 2, LEFT_GUTTER - 18, EVENT_LANE_HEIGHT + 4),
                    Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                    kind,
                )
                for entry in self.events:
                    if entry["kind"] != kind:
                        continue
                    start = entry["start"] - self.offset
                    end = entry["end"] - self.offset
                    colour = QColor(EVENT_COLORS.get(kind, theme.MUTED))
                    x0 = self._x_for(start)
                    x1 = self._x_for(end)
                    if end < 0:
                        # The window is before the pack: keep a coloured edge
                        # marker so the event does not silently disappear.
                        x0 = rect.left()
                        x1 = rect.left() + 7.0
                        offscreen += 1
                    elif start > self.duration:
                        x0 = rect.right() - 7.0
                        x1 = rect.right()
                        offscreen += 1
                    if x1 <= x0:
                        x1 = x0 + 3.0
                    band = QRectF(
                        x0, y + 1.0, max(3.0, x1 - x0), EVENT_LANE_HEIGHT - 2.0
                    )
                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(colour)
                    p.drawRoundedRect(band, 3, 3)
                    mark = (
                        kind,
                        int(round(entry["start"] * 100)),
                        int(round(entry["end"] * 100)),
                    )
                    if mark in self.reviewed:
                        p.setBrush(Qt.BrushStyle.NoBrush)
                        p.setPen(QPen(QColor(theme.PLAYHEAD), 1.2))
                        p.drawRoundedRect(band, 3, 3)
            if offscreen:
                p.setPen(QColor(theme.WARN))
                font = p.font()
                font.setPointSize(max(8, font.pointSize() - 1))
                p.setFont(font)
                p.drawText(
                    QRectF(rect.left() + 4, rect.top() + 2, rect.width() - 8, 14),
                    Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignTop,
                    f"{offscreen} event(s) outside this pack window — use Auto-align",
                )

        # Playhead with a glow, a handle and a current-time badge.
        current_x = None
        current_time = None
        if 0 <= self.frame_index < len(self.times) and self.times[self.frame_index] is not None:
            current_time = float(self.times[self.frame_index])
            current_x = self._x_for(current_time)
            glow = QColor(theme.ACCENT)
            glow.setAlpha(70)
            p.setPen(QPen(glow, 7))
            p.drawLine(QPointF(current_x, rect.top()), QPointF(current_x, event_bottom))
            p.setPen(QPen(QColor(theme.PLAYHEAD), 2.0))
            p.drawLine(QPointF(current_x, rect.top()), QPointF(current_x, event_bottom))
            p.setBrush(QColor(theme.PLAYHEAD))
            p.setPen(Qt.PenStyle.NoPen)
            p.drawEllipse(QPointF(current_x, rect.top() + 4), 4.0, 4.0)
            p.drawPolygon(QPolygonF([
                QPointF(current_x - 5, rect.top()),
                QPointF(current_x + 5, rect.top()),
                QPointF(current_x, rect.top() + 8),
            ]))

        # hover guide so the scrubber responds before the click
        if self._hover_x is not None:
            hx = max(rect.left(), min(rect.right(), self._hover_x))
            p.setPen(QPen(QColor(theme.ACCENT), 1, Qt.PenStyle.DashLine))
            p.drawLine(QPointF(hx, rect.top()), QPointF(hx, event_bottom))
            hover_time = self._time_for(hx)
            label = f"{hover_time:.2f} s"
            font = p.font()
            font.setPointSize(max(8, font.pointSize() - 1))
            p.setFont(font)
            metrics = p.fontMetrics()
            tw = metrics.horizontalAdvance(label) + 12
            bx = max(rect.left(), min(hx - tw / 2, rect.right() - tw))
            bubble = QRectF(bx, rect.top() + 2, tw, 16)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(theme.PANEL_ALT))
            p.drawRoundedRect(bubble, 5, 5)
            p.setPen(QColor(theme.TEXT))
            p.drawText(bubble, Qt.AlignmentFlag.AlignCenter, label)

        # bottom time ruler
        p.setPen(QPen(QColor(theme.BORDER), 1))
        p.drawLine(
            QPointF(rect.left(), h - LABEL_HEIGHT),
            QPointF(rect.right(), h - LABEL_HEIGHT),
        )
        p.setPen(QColor(theme.MUTED))
        font = p.font()
        font.setPointSize(max(7, font.pointSize() - 2))
        p.setFont(font)
        for fraction in (0.0, 0.25, 0.5, 0.75, 1.0):
            x = rect.left() + rect.width() * fraction
            value = self.duration * fraction
            text = f"{value:.1f}s"
            metrics = p.fontMetrics()
            tw = metrics.horizontalAdvance(text)
            tx = max(rect.left(), min(x - tw / 2, rect.right() - tw))
            p.drawText(QPointF(tx, h - 5), text)
            p.setPen(QPen(QColor(theme.BORDER), 1))
            p.drawLine(QPointF(x, h - LABEL_HEIGHT), QPointF(x, h - LABEL_HEIGHT + 4))
            p.setPen(QColor(theme.MUTED))

        # current frame/time badge, always readable even when the playhead is off-screen
        if current_time is not None:
            badge = f"frame {self.frame_index:04d}   {current_time:0.3f} s"
            font.setPointSize(max(8, font.pointSize() - 1))
            font.setBold(True)
            p.setFont(font)
            metrics = p.fontMetrics()
            tw = metrics.horizontalAdvance(badge) + 14
            badge_rect = QRectF(rect.right() - tw, rect.top() + 2, tw, 17)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(theme.PANEL_ALT))
            p.drawRoundedRect(badge_rect, 5, 5)
            p.setPen(QColor(theme.TEXT))
            p.drawText(badge_rect, Qt.AlignmentFlag.AlignCenter, badge)

    # -- interaction --------------------------------------------------------

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._dragging = True
            self._hover_x = event.position().x()
            self.seekRequested.emit(self._time_for(event.position().x()))
            self.update()

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        self._hover_x = event.position().x()
        if self._dragging:
            self.seekRequested.emit(self._time_for(event.position().x()))
            self.update()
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
        self.update()

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        self._dragging = False
        self.update()

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._hover_x = None
        self.update()
        super().leaveEvent(event)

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
