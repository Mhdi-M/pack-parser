"""Odometry view: ego map, speed, distance and heading in one page.

The pack's odometry ``x``/``y`` values are a recording pose, not the live
vehicle frame used by the camera boxes.  Keeping that distinction visible in
the UI matters: a path that is labelled "vehicle coordinates" but plotted from
global poses is confusing and makes the heading marker point the wrong way.
This page therefore plots the pose with X to the right and Y up, and draws the
heading in that same frame.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen, QPolygonF
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ..channels import merge_ego_sources
from . import theme
from .widgets import ElidingLabel


def _number(value) -> float | None:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if math.isfinite(result) else None


def _fmt(value, digits: int = 2, suffix: str = "") -> str:
    number = _number(value)
    if number is None:
        return "—"
    return f"{number:.{digits}f}{suffix}"


def _xy(ego: dict | None) -> tuple[float, float] | None:
    """Return a finite pose only when the odometry message carried x and y."""
    if not isinstance(ego, dict) or "x" not in ego or "y" not in ego:
        return None
    x = _number(ego.get("x"))
    y = _number(ego.get("y"))
    if x is None or y is None:
        return None
    return (x, y)


@dataclass
class PathMetrics:
    """The path split at missing samples and odometry resets."""

    segments: list[list[tuple[float, float]]]
    start: tuple[float, float] | None
    current: tuple[float, float] | None
    recent: list[tuple[float, float]]
    total_m: float
    displacement_m: float
    current_index: int

    @property
    def points(self) -> list[tuple[float, float]]:
        return [point for segment in self.segments for point in segment]

    @property
    def has_position(self) -> bool:
        return bool(self.segments)


def path_metrics(samples: list[dict], current_index: int) -> PathMetrics:
    """Compute path length, displacement and the last 120 recent points.

    A jump over 50 m in one frame is treated as an odometry reset instead of a
    real drive, so one bad sample cannot stretch the map or the distance total
    across the whole recording.  Missing poses split the line instead of
    drawing a misleading straight segment through the gap.
    """
    if not samples:
        return PathMetrics([], None, None, [], 0.0, 0.0, 0)

    current_index = max(0, min(len(samples) - 1, int(current_index)))
    segments: list[list[tuple[float, float]]] = []
    segment: list[tuple[float, float]] = []
    last: tuple[float, float] | None = None
    current: tuple[float, float] | None = None
    current_segment = -1
    current_offset = -1

    for index, sample in enumerate(samples):
        point = _xy((sample or {}).get("ego"))
        if point is None:
            if segment:
                segments.append(segment)
            segment = []
            last = None
            continue
        if last is not None and math.dist(last, point) > 50.0:
            if segment:
                segments.append(segment)
            segment = []
        segment.append(point)
        if index == current_index:
            current = point
            current_segment = len(segments)
            current_offset = len(segment) - 1
        last = point

    if segment:
        segments.append(segment)

    if current is None:
        # The current frame has no position (for example a speed-only sample):
        # use the most recent pose so the marker stays anchored.
        for index in range(current_index, -1, -1):
            point = _xy((samples[index] or {}).get("ego"))
            if point is not None:
                current = point
                current_segment = max(0, len(segments) - 1)
                current_offset = len(segments[current_segment]) - 1 if segments else -1
                break

    if current is None and segments:
        current = segments[-1][-1]
        current_segment = len(segments) - 1
        current_offset = len(segments[-1]) - 1

    recent: list[tuple[float, float]] = []
    if 0 <= current_segment < len(segments) and current_offset >= 0:
        recent = segments[current_segment][max(0, current_offset - 120): current_offset + 1]

    total = 0.0
    for line in segments:
        for first, second in zip(line, line[1:]):
            total += math.dist(first, second)

    start = segments[0][0] if segments else None
    displacement = (
        math.dist(start, current) if start is not None and current is not None else 0.0
    )
    return PathMetrics(
        segments=segments,
        start=start,
        current=current,
        recent=recent,
        total_m=total,
        displacement_m=displacement,
        current_index=current_index,
    )


def path_bounds(points: list[tuple[float, float]]) -> tuple[float, float, float, float]:
    """Return a square-ish bounds box with at least an 8 m view."""
    if not points:
        return (0.0, 0.0, 0.0, 0.0)
    xs = [point[0] for point in points]
    ys = [point[1] for point in points]
    min_x, max_x = min(xs), max(xs)
    min_y, max_y = min(ys), max(ys)
    span = max(max_x - min_x, max_y - min_y, 8.0)
    mid_x = (min_x + max_x) / 2.0
    mid_y = (min_y + max_y) / 2.0
    return (mid_x - span / 2.0, mid_x + span / 2.0,
            mid_y - span / 2.0, mid_y + span / 2.0)


def map_point(
    x: float,
    y: float,
    bounds: tuple[float, float, float, float],
    width: float,
    height: float,
    pad: float = 46.0,
) -> QPointF:
    """Map recording X/Y to screen: X right, Y up."""
    min_x, max_x, min_y, max_y = bounds
    span_x = max(0.01, max_x - min_x)
    span_y = max(0.01, max_y - min_y)
    scale = min(
        max(0.01, (width - pad * 2.0) / span_x),
        max(0.01, (height - pad * 2.0) / span_y),
    )
    mid_x = (min_x + max_x) / 2.0
    mid_y = (min_y + max_y) / 2.0
    return QPointF(
        width / 2.0 + (x - mid_x) * scale,
        height / 2.0 - (y - mid_y) * scale,
    )


def _grid_step(span: float) -> float:
    for step in (1.0, 2.0, 5.0, 10.0, 20.0, 25.0, 50.0, 100.0, 200.0, 500.0):
        if span / step <= 8.0:
            return step
    return 1000.0


def _distance_text(value: float | None) -> str:
    if value is None or not math.isfinite(value):
        return "—"
    if value >= 1000.0:
        return f"{value / 1000.0:.2f} km"
    return f"{value:.1f} m"


def _heading_text(yaw) -> str:
    value = _number(yaw)
    if value is None:
        return "—"
    degrees = math.degrees(value)
    degrees = (degrees + 180.0) % 360.0 - 180.0
    return f"{degrees:.0f}°"


class MetricTile(QFrame):
    """A compact, readable number card above the odometry map."""

    def __init__(self, title: str, unit: str = "", parent=None):
        super().__init__(parent)
        self.setObjectName("metricTile")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

        title_label = QLabel(title.upper())
        title_label.setObjectName("metricTitle")
        self.value_label = QLabel("—")
        self.value_label.setObjectName("metricValue")
        self.unit_label = QLabel(unit)
        self.unit_label.setObjectName("metricUnit")
        self.detail_label = QLabel("")
        self.detail_label.setObjectName("metricDetail")
        self.detail_label.setWordWrap(True)

        value_row = QHBoxLayout()
        value_row.setContentsMargins(0, 0, 0, 0)
        value_row.setSpacing(5)
        value_row.addWidget(self.value_label)
        value_row.addWidget(self.unit_label, 0, Qt.AlignmentFlag.AlignBottom)
        value_row.addStretch(1)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(11, 8, 11, 8)
        lay.setSpacing(1)
        lay.addWidget(title_label)
        lay.addLayout(value_row)
        lay.addWidget(self.detail_label)

    def set_value(self, value: str, detail: str = "", colour: str | None = None) -> None:
        self.value_label.setText(value)
        self.detail_label.setText(detail)
        self.value_label.setStyleSheet(f"color: {colour};" if colour else "")


class OdometryCanvas(QWidget):
    """The map itself: full trace, recent trace, start and current pose."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(360, 220)
        self.samples: list[dict] = []
        self.current = 0
        self.metrics = path_metrics([], 0)
        self.empty_text = (
            "No X/Y position in this pack's odometry.\n"
            "Speed and gear are still shown above."
        )
        self.setToolTip(
            "Ego path in recording coordinates: X points right, Y points up. "
            "The car marker follows the current frame and its heading."
        )

    def set_data(self, samples: list[dict], current: int) -> PathMetrics:
        self.samples = samples
        self.current = max(0, min(len(samples) - 1, int(current))) if samples else 0
        self.metrics = path_metrics(self.samples, self.current)
        self.update()
        return self.metrics

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.fillRect(self.rect(), QColor(theme.BG))
        p.setPen(QPen(QColor(theme.BORDER), 1.0))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 9, 9)

        metrics = self.metrics
        if not metrics.has_position:
            p.setPen(QColor(theme.MUTED))
            p.drawText(
                self.rect().adjusted(30, 30, -30, -30),
                Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap,
                self.empty_text,
            )
            p.end()
            return

        bounds = path_bounds(metrics.points)
        step = _grid_step(max(bounds[1] - bounds[0], bounds[3] - bounds[2]))
        min_x, max_x, min_y, max_y = bounds

        # Background grid. Ticks are at nice metric intervals, not every 5 m.
        p.setPen(QPen(QColor("#243040"), 1.0))
        x = math.floor(min_x / step) * step
        while x <= max_x:
            p.drawLine(
                map_point(x, min_y, bounds, self.width(), self.height()),
                map_point(x, max_y, bounds, self.width(), self.height()),
            )
            x += step
        y = math.floor(min_y / step) * step
        while y <= max_y:
            p.drawLine(
                map_point(min_x, y, bounds, self.width(), self.height()),
                map_point(max_x, y, bounds, self.width(), self.height()),
            )
            y += step

        # Full history, then the recent tail on top.
        for segment in metrics.segments:
            points = [
                map_point(px, py, bounds, self.width(), self.height())
                for px, py in segment
            ]
            if len(points) > 1:
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.setPen(QPen(QColor("#3c4d63"), 2.0))
                p.drawPolyline(QPolygonF(points))
        recent = [
            map_point(px, py, bounds, self.width(), self.height())
            for px, py in metrics.recent
        ]
        if len(recent) > 1:
            p.setPen(QPen(QColor(theme.ACCENT), 3.2))
            p.drawPolyline(QPolygonF(recent))

        if metrics.start is not None:
            start = map_point(*metrics.start, bounds, self.width(), self.height())
            p.setBrush(QColor(theme.OK))
            p.setPen(Qt.PenStyle.NoPen)
            p.drawEllipse(start, 4.5, 4.5)
            p.setPen(QColor(theme.MUTED))
            p.setFont(self._small_font())
            p.drawText(QPointF(start.x() + 8, start.y() - 7), "start")

        if metrics.current is not None:
            current = map_point(*metrics.current, bounds, self.width(), self.height())
            ego = (self.samples[self.current].get("ego") or {}) if self.samples else {}
            self._paint_current(p, current, _number(ego.get("yaw")) or 0.0)
            p.setPen(QColor(theme.MUTED))
            p.setFont(self._small_font())
            p.drawText(QPointF(current.x() + 12, current.y() + 4), "now")

        self._paint_scale(p, step, bounds)
        self._paint_axes(p)
        p.end()

    def _small_font(self) -> QFont:
        font = QFont(self.font())
        font.setPointSizeF(max(8.5, font.pointSizeF() - 2.0))
        return font

    def _paint_current(self, p: QPainter, at: QPointF, yaw: float) -> None:
        # Halo, then a small car pointing along the recording heading.  X is
        # right and Y is up, so Qt's negative rotation is the screen heading.
        p.setBrush(QColor(251, 191, 36, 36))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(at, 17.0, 17.0)
        p.save()
        p.translate(at)
        p.rotate(-math.degrees(yaw))
        car = QPainterPath()
        car.addRoundedRect(QRectF(-12, -7, 24, 14), 4.5, 4.5)
        p.setBrush(QColor("#fbbf24"))
        p.setPen(QPen(QColor("#fff4c7"), 1.6))
        p.drawPath(car)
        p.setBrush(QColor("#11161d"))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawRoundedRect(QRectF(-2, -4.5, 7, 9), 1.8, 1.8)
        p.restore()

    def _paint_scale(self, p: QPainter, step: float,
                     bounds: tuple[float, float, float, float]) -> None:
        left = map_point(bounds[0], 0.0, bounds, self.width(), self.height())
        right = map_point(bounds[0] + step, 0.0, bounds, self.width(), self.height())
        length = max(18.0, min(130.0, abs(right.x() - left.x())))
        x = self.width() - 24.0 - length
        y = self.height() - 25.0
        p.setPen(QPen(QColor(theme.MUTED), 1.6))
        p.drawLine(QPointF(x, y), QPointF(x + length, y))
        p.drawLine(QPointF(x, y - 4), QPointF(x, y + 4))
        p.drawLine(QPointF(x + length, y - 4), QPointF(x + length, y + 4))
        p.setFont(self._small_font())
        p.drawText(QPointF(x, y - 8), f"{step:g} m")

    def _paint_axes(self, p: QPainter) -> None:
        p.setPen(QPen(QColor(theme.MUTED), 1.2))
        x0, y0 = 20.0, self.height() - 26.0
        p.drawLine(QPointF(x0, y0), QPointF(x0 + 22, y0))
        p.drawLine(QPointF(x0, y0), QPointF(x0, y0 - 22))
        p.setFont(self._small_font())
        p.drawText(QPointF(x0 + 27, y0 + 4), "X")
        p.drawText(QPointF(x0 - 4, y0 - 28), "Y")


class OdometryPanel(QWidget):
    """Container with a readable metric strip and the odometry map."""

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
        self.combo = QComboBox()
        self.combo.addItem("Pack odometry", "pack")
        self.combo.addItem("MF4 motion", "mf4")
        self.combo.setEnabled(False)
        self.combo.setToolTip(
            "The map and position always come from the pack. MF4 motion can "
            "replace speed, acceleration and yaw while pack gear/direction "
            "stays authoritative."
        )
        self.combo.currentIndexChanged.connect(self._source_changed)
        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        head.addWidget(title)
        head.addStretch(1)
        head.addWidget(QLabel("Ego source"))
        head.addWidget(self.combo)

        hint = ElidingLabel(
            "Path in recording coordinates: X right, Y up. Distance is the "
            "driven length; from-start is the straight line to the current pose."
        )
        hint.setObjectName("muted")

        self.speed_tile = MetricTile("Speed", "km/h")
        self.distance_tile = MetricTile("Path length", "m")
        self.displacement_tile = MetricTile("From start", "m")
        self.heading_tile = MetricTile("Heading", "°")
        tiles = QHBoxLayout()
        tiles.setContentsMargins(0, 0, 0, 0)
        tiles.setSpacing(7)
        for tile in (
            self.speed_tile,
            self.distance_tile,
            self.displacement_tile,
            self.heading_tile,
        ):
            tiles.addWidget(tile, 1)

        self.caption = ElidingLabel("Open a pack to inspect its odometry.")
        self.caption.setObjectName("muted")

        self.canvas = OdometryCanvas()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 8, 10, 8)
        lay.setSpacing(6)
        lay.addLayout(head)
        lay.addWidget(hint)
        lay.addLayout(tiles)
        lay.addWidget(self.canvas, 1)
        lay.addWidget(self.caption)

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
        self.current = 0
        self._rebuild()

    def clear(self) -> None:
        self.samples = []
        self.current = 0
        self._update_canvas()

    def _update_canvas(self) -> None:
        metrics = self.canvas.set_data(self.samples, self.current)
        self._update_readout(metrics)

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
        self._update_canvas()

    def set_frame(self, index: int) -> None:
        if not self.samples:
            return
        self.current = max(0, min(len(self.samples) - 1, int(index)))
        self._update_canvas()

    def _update_readout(self, metrics: PathMetrics) -> None:
        sample = self.samples[self.current] if self.samples else {}
        ego = sample.get("ego") or {}
        speed = _number(ego.get("speed_abs_kph"))
        if speed is None:
            signed = _number(ego.get("speed_kph"))
            speed = abs(signed) if signed is not None else None
        gear = str(ego.get("gear") or "N")
        direction = str(ego.get("direction") or "").replace("standstill", "stopped")
        gear_colour = {"R": theme.DANGER, "D": theme.OK, "N": theme.WARN}.get(
            gear, theme.WARN
        )
        speed_text = f"{speed:.1f}" if speed is not None else "—"
        detail = f"{gear} · {direction}" if direction else gear
        self.speed_tile.set_value(speed_text, detail, gear_colour)

        has_position = metrics.has_position
        self.distance_tile.set_value(
            _distance_text(metrics.total_m) if has_position else "—",
            "whole recording" if has_position else "no X/Y pose",
        )
        self.displacement_tile.set_value(
            _distance_text(metrics.displacement_m) if has_position else "—",
            "straight to now" if has_position else "no X/Y pose",
        )
        self.heading_tile.set_value(
            _heading_text(ego.get("yaw")) if has_position else "—",
            "0° = +X" if has_position else "no X/Y pose",
        )

        frame = sample.get("frame", "—")
        time_text = _fmt(sample.get("time"), 2, " s")
        source = "MF4 motion" if ego.get("motion_source") == "mf4" else "pack odometry"
        if has_position and metrics.current is not None:
            x, y = metrics.current
            ax = _fmt(ego.get("ax"), 2, " m/s²")
            self.caption.setText(
                f"Frame {frame} · t {time_text} · x {x:.1f} m · y {y:.1f} m · "
                f"ax {ax} · {source}"
            )
            self.canvas.empty_text = ""
        else:
            self.caption.setText(
                f"Frame {frame} · t {time_text} · no X/Y position in this "
                f"odometry channel · {source}"
            )
            self.canvas.empty_text = (
                "No X/Y position in this pack's odometry.\n"
                "Speed and gear are still shown above."
            )
