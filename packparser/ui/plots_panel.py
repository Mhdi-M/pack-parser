"""Signal plots: select MF4 channels or pack metrics and draw them over time."""

from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, QThread, QTimer, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from ..plot_data import PACK_METRICS, decimate, finite_series, pack_metric_series
from . import theme
from .widgets import ElidingLabel, OverflowBar, install_full_text_tooltips

#: Keep the canvas readable; more curves turn into unreadable slivers.
MAX_PLOTS = 6
SERIES_COLORS = (
    "#4f9cf9",
    "#e3b341",
    "#ff6b61",
    "#5ad19b",
    "#c084fc",
    "#22d3ee",
    "#f97316",
    "#f472b6",
)

EVENT_COLORS = {"AEB": "#ff5d52", "FCW": "#e3b341", "LDW": "#4f9cf9"}


def _fmt_axis(value: float) -> str:
    if value == 0:
        return "0"
    if abs(value) >= 10000 or abs(value) < 0.001:
        return f"{value:.2e}"
    if abs(value) >= 100:
        return f"{value:.1f}"
    return f"{value:.3g}"


def _elide(text: str, width: int, font: QFont) -> str:
    # QFontMetrics would need a painter; a rough character budget is enough for
    # the plot header and keeps paintEvent cheap.
    limit = max(8, int(width / max(6.0, font.pointSizeF() * 0.62)))
    return text if len(text) <= limit else text[: max(1, limit - 1)] + "…"


class _PlotWorker(QThread):
    """Read selected MF4 channels off the UI thread."""

    done = Signal(int, dict)
    failed = Signal(int, str)

    def __init__(self, mf4, names: list[str], generation: int, parent=None):
        super().__init__(parent)
        self.mf4 = mf4
        self.names = list(names)
        self.generation = generation

    def run(self) -> None:  # noqa: D401 - QThread API
        out: dict[str, dict] = {}
        try:
            for name in self.names:
                if self.isInterruptionRequested():
                    return
                try:
                    ts, samples = self.mf4.signal(name)
                except Exception:  # noqa: BLE001 - one bad channel must not stop the rest
                    continue
                times, values = finite_series(ts, samples)
                if not times:
                    continue
                try:
                    unit = self.mf4.unit(name) or ""
                except Exception:  # noqa: BLE001
                    unit = ""
                out[name] = {
                    "label": name,
                    "unit": unit,
                    "times": times,
                    "values": values,
                    "source": "mf4",
                }
        except Exception as exc:  # noqa: BLE001
            self.failed.emit(self.generation, str(exc))
            return
        if not self.isInterruptionRequested():
            self.done.emit(self.generation, out)


class PlotCanvas(QWidget):
    """Stacked, custom-painted plots with a shared time axis."""

    seekRequested = Signal(float)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.series: list[dict] = []
        self.events: list = []
        self.playhead: float | None = None
        self.view: tuple[float, float] | None = None
        self._hover: QPointF | None = None
        self._dragging = False
        self.setMinimumHeight(380)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setToolTip(
            "Mouse wheel: zoom around the cursor · double-click: reset zoom · "
            "click/drag: jump to that time"
        )

    # -- data ---------------------------------------------------------------

    def set_series(self, series: list[dict]) -> None:
        previous = [entry.get("label") for entry in self.series]
        current = [entry.get("label") for entry in series]
        self.series = list(series)
        if not series or previous != current:
            self.view = None
        names = "\n".join(str(entry.get("label") or "") for entry in self.series)
        self.setToolTip(
            ("Plotted signals:\n" + names + "\n\n" if names else "")
            + "Wheel zooms · double-click resets · click/drag seeks"
        )
        self.update()

    def set_events(self, events: list | None) -> None:
        self.events = list(events or [])
        self.update()

    def set_playhead(self, value: float | None) -> None:
        self.playhead = None if value is None else float(value)
        self.update()

    def save_png(self, path: str) -> bool:
        return self.grab().save(path)

    # -- geometry -----------------------------------------------------------

    @staticmethod
    def _margins() -> tuple[int, int, int, int]:
        return 66, 10, 12, 24

    def _plot_area(self) -> QRectF:
        left, top, right, bottom = self._margins()
        return QRectF(self.rect()).adjusted(left, top, -right, -bottom)

    @staticmethod
    def _pad_range(lo: float, hi: float) -> tuple[float, float]:
        if not math.isfinite(lo) or not math.isfinite(hi):
            return 0.0, 1.0
        if hi - lo < 1e-9:
            pad = max(abs(lo) * 0.1, 0.5)
            return lo - pad, hi + pad
        pad = (hi - lo) * 0.01
        return lo - pad, hi + pad

    def _full_range(self) -> tuple[float, float]:
        lo = hi = None
        for entry in self.series:
            times = entry.get("times") or []
            if not times:
                continue
            start, end = min(times), max(times)
            lo = start if lo is None else min(lo, start)
            hi = end if hi is None else max(hi, end)
        if lo is None or hi is None:
            return 0.0, 1.0
        return self._pad_range(float(lo), float(hi))

    def _view_range(self) -> tuple[float, float]:
        full_lo, full_hi = self._full_range()
        if self.view is None:
            return full_lo, full_hi
        lo, hi = self.view
        if hi - lo < 1e-9:
            return full_lo, full_hi
        lo = max(full_lo, lo)
        hi = min(full_hi, hi)
        if hi - lo < 1e-9:
            return full_lo, full_hi
        return lo, hi

    def _time_at(self, x: float) -> float:
        area = self._plot_area()
        lo, hi = self._view_range()
        if area.width() <= 0:
            return lo
        ratio = (x - area.left()) / area.width()
        return lo + max(0.0, min(1.0, ratio)) * (hi - lo)

    # -- interaction --------------------------------------------------------

    def wheelEvent(self, event) -> None:  # noqa: N802
        if not self.series:
            event.ignore()
            return
        delta = event.angleDelta().y()
        if not delta:
            event.ignore()
            return
        full_lo, full_hi = self._full_range()
        full_span = max(1e-9, full_hi - full_lo)
        lo, hi = self._view_range()
        span = max(1e-9, hi - lo)
        factor = 0.8 if delta > 0 else 1.25
        new_span = max(full_span * 1e-4, min(full_span, span * factor))
        anchor = self._time_at(event.position().x())
        ratio = (anchor - lo) / span
        new_lo = anchor - ratio * new_span
        new_hi = new_lo + new_span
        if new_lo < full_lo:
            new_lo = full_lo
            new_hi = full_lo + new_span
        if new_hi > full_hi:
            new_hi = full_hi
            new_lo = full_hi - new_span
        if new_hi - new_lo >= full_span * 0.999:
            self.view = None
        else:
            self.view = (new_lo, new_hi)
        self.update()
        event.accept()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self.series:
            self._dragging = True
            self.seekRequested.emit(self._time_at(event.position().x()))
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        self._hover = event.position()
        if self._dragging and self.series:
            self.seekRequested.emit(self._time_at(event.position().x()))
        self.update()
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._dragging = False
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self.view = None
            self.update()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._hover = None
        self.update()
        super().leaveEvent(event)

    # -- painting -----------------------------------------------------------

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.fillRect(self.rect(), QColor(theme.PANEL))

        if not self.series:
            p.setPen(QColor(theme.MUTED))
            p.drawText(
                self.rect(),
                Qt.AlignmentFlag.AlignCenter,
                "Select one or more signals on the left to plot them.",
            )
            return

        area = self._plot_area()
        if area.width() <= 10 or area.height() <= 10:
            return
        count = len(self.series)
        gap = 8.0 if count > 1 else 0.0
        panel_height = max(24.0, (area.height() - gap * (count - 1)) / count)
        lo, hi = self._view_range()
        base_font = QFont(self.font())
        small = QFont(base_font)
        small.setPointSizeF(max(7.5, base_font.pointSizeF() - 1.0))

        # Event bands behind every panel: AEB/FCW/LDW windows are drawn at the
        # same MF4 time axis as the curves, so a trigger can be checked against
        # the shared signals instead of trusting a bare timestamp.
        for event in self.events:
            try:
                start = float(getattr(event, "start", 0.0) or 0.0)
                end = float(getattr(event, "end", start) or start)
            except (TypeError, ValueError):
                continue
            if end < lo or start > hi:
                continue
            x0 = area.left() + (max(start, lo) - lo) / max(1e-12, hi - lo) * area.width()
            x1 = area.left() + (min(end, hi) - lo) / max(1e-12, hi - lo) * area.width()
            colour = QColor(EVENT_COLORS.get(str(getattr(event, "kind", "")), "#9aa2ad"))
            colour.setAlpha(40)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(colour)
            p.drawRect(QRectF(x0, area.top(), max(1.0, x1 - x0), area.height()))

        for index, entry in enumerate(self.series):
            top = area.top() + index * (panel_height + gap)
            bottom = min(area.bottom(), top + panel_height)
            if bottom <= top:
                continue
            header_h = 17.0
            plot = QRectF(area.left(), top + header_h, area.width(),
                          max(6.0, bottom - top - header_h))
            self._draw_panel(p, entry, plot, lo, hi, index, small, count)

        # x-axis labels under the last panel.
        p.setFont(small)
        p.setPen(QColor(theme.MUTED))
        ticks = 5
        for i in range(ticks):
            ratio = i / (ticks - 1)
            x = area.left() + ratio * area.width()
            stamp = lo + ratio * (hi - lo)
            label = f"{stamp:.2f}"
            if i == 0:
                p.drawText(QPointF(x, area.bottom() + 15), label)
            elif i == ticks - 1:
                width = p.fontMetrics().horizontalAdvance(label)
                p.drawText(QPointF(x - width, area.bottom() + 15), label)
            else:
                width = p.fontMetrics().horizontalAdvance(label)
                p.drawText(QPointF(x - width / 2, area.bottom() + 15), label)

        if self.playhead is not None and lo <= self.playhead <= hi:
            ratio = (self.playhead - lo) / max(1e-12, hi - lo)
            x = area.left() + ratio * area.width()
            p.setPen(QPen(QColor(theme.TEXT), 1, Qt.PenStyle.DashLine))
            p.drawLine(QPointF(x, area.top()), QPointF(x, area.bottom()))
            p.setPen(QColor(theme.TEXT))
            p.setFont(small)
            p.drawText(QPointF(x + 4, area.top() + 10), f"{self.playhead:.3f} s")

        if self._hover is not None and area.contains(self._hover):
            x = max(area.left(), min(area.right(), self._hover.x()))
            p.setPen(QPen(QColor(theme.ACCENT), 1, Qt.PenStyle.DotLine))
            p.drawLine(QPointF(x, area.top()), QPointF(x, area.bottom()))
            p.setPen(QColor(theme.ACCENT))
            p.setFont(small)
            p.drawText(QPointF(x + 4, area.bottom() - 4),
                       f"{self._time_at(x):.3f} s")

    def _draw_panel(
        self,
        p: QPainter,
        entry: dict,
        plot: QRectF,
        lo: float,
        hi: float,
        index: int,
        font: QFont,
        count: int,
    ) -> None:
        times = entry.get("times") or []
        values = entry.get("values") or []
        color = QColor(entry.get("color") or SERIES_COLORS[index % len(SERIES_COLORS)])
        label = str(entry.get("label") or "")
        unit = str(entry.get("unit") or "")

        visible = [
            (float(t), float(v))
            for t, v in zip(times, values)
            if lo <= t <= hi
        ]
        if visible:
            vmin = min(v for _, v in visible)
            vmax = max(v for _, v in visible)
        else:
            vmin, vmax = 0.0, 1.0
        if vmax - vmin < 1e-12:
            pad = max(abs(vmax) * 0.1, 0.5)
            vmin -= pad
            vmax += pad
        else:
            pad = (vmax - vmin) * 0.08
            vmin -= pad
            vmax += pad
        span = max(1e-12, vmax - vmin)

        p.setFont(font)
        header = _elide(label, int(plot.width() * 0.65), font)
        p.setPen(color)
        p.drawText(QPointF(plot.left(), plot.top() - 5), header)
        p.setPen(QColor(theme.MUTED))
        unit_text = f"  [{unit}]" if unit else ""
        p.drawText(
            QPointF(plot.left() + plot.width() * 0.68, plot.top() - 5),
            f"{_fmt_axis(vmin)} … {_fmt_axis(vmax)}{unit_text}",
        )

        p.setPen(QPen(QColor(theme.BORDER), 1))
        p.drawLine(plot.bottomLeft(), plot.bottomRight())
        p.drawLine(plot.bottomLeft(), plot.topLeft())
        # Subtle grid makes values comparable across panels and across A/B.
        p.setPen(QPen(QColor(theme.BORDER), 1, Qt.PenStyle.DotLine))
        for ratio in (0.25, 0.5, 0.75):
            y = plot.top() + ratio * plot.height()
            p.drawLine(QPointF(plot.left(), y), QPointF(plot.right(), y))
        for ratio in (0.25, 0.5, 0.75):
            x = plot.left() + ratio * plot.width()
            p.drawLine(QPointF(x, plot.top()), QPointF(x, plot.bottom()))
        p.setPen(QColor(theme.MUTED))
        for ratio, value in ((0.0, vmax), (0.5, (vmin + vmax) / 2), (1.0, vmin)):
            y = plot.bottom() - ratio * plot.height()
            p.drawText(
                QRectF(0, y - 7, plot.left() - 6, 14),
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                _fmt_axis(value),
            )

        # colour chip + full label in a rounded header, never a bare coloured word
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(color)
        p.drawRoundedRect(QRectF(plot.left(), plot.top() - 14, 7, 7), 2, 2)
        p.setBrush(Qt.BrushStyle.NoBrush)

        if vmin < 0 < vmax:
            y0 = plot.bottom() - (0.0 - vmin) / span * plot.height()
            p.setPen(QPen(QColor(theme.BORDER), 1, Qt.PenStyle.DashLine))
            p.drawLine(QPointF(plot.left(), y0), QPointF(plot.right(), y0))

        points: list[QPointF] = []
        if visible:
            draw_t, draw_v = decimate(
                [item[0] for item in visible],
                [item[1] for item in visible],
                max_points=max(32, int(plot.width() * 2)),
            )
        else:
            draw_t, draw_v = [], []
        for t, value in zip(draw_t, draw_v):
            x = plot.left() + (t - lo) / max(1e-12, hi - lo) * plot.width()
            y = plot.bottom() - (value - vmin) / span * plot.height()
            points.append(QPointF(x, y))
        if not points:
            p.setPen(QColor(theme.MUTED))
            p.drawText(
                plot,
                Qt.AlignmentFlag.AlignCenter,
                "no finite samples in this range",
            )
        elif len(points) == 1:
            p.setPen(QPen(color, 3))
            p.drawPoint(points[0])
        else:
            p.setPen(QPen(color, 1.7))
            p.drawPolyline(QPolygonF(points))


class PlotsPanel(QWidget):
    """Signal picker plus stacked plots over the recording time axis."""

    timeRequested = Signal(float)
    maximizeToggled = Signal(bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.pack = None
        self.mf4 = None
        self.offset = 0.0
        self.worker: _PlotWorker | None = None
        self._pending_specs: list[tuple[str, str]] | None = None
        self._generation = 0
        self._current_specs: list[tuple[str, str]] = []
        self._current_pack_series: dict[str, dict] = {}
        self._pack_cache: dict[str, tuple[list[float], list[float]]] = {}
        self._packed = False
        self._maximized = False
        self._picker_visible = True
        self._events: list = []

        self.filter = QLineEdit()
        self.filter.setPlaceholderText("filter by name — e.g. aeb, velocity, yaw")
        self.filter.setClearButtonEnabled(True)
        self.filter.textChanged.connect(self._apply_filter)

        self.source = QComboBox()
        self.source.addItem("All sources", "all")
        self.source.addItem("Pack metrics", "pack")
        self.source.addItem("MF4 channels", "mf4")
        self.source.setToolTip("Limit the signal list to pack metrics or MF4 channels")
        self.source.currentIndexChanged.connect(self._apply_filter)

        self.list = QListWidget()
        self.list.setUniformItemSizes(True)
        self.list.setAlternatingRowColors(True)
        self.list.setToolTip(
            "Tick up to six signals to draw them. Hover a narrow row to read the "
            "full signal name."
        )
        self.list.itemChanged.connect(self._item_changed)
        install_full_text_tooltips(self.list)

        self.status = ElidingLabel("open a pack to plot its metrics")
        self.status.setObjectName("muted")
        self.btn_clear = QPushButton("Clear selection")
        self.btn_clear.setObjectName("toolbar")
        self.btn_clear.setToolTip("Uncheck every signal")
        self.btn_clear.clicked.connect(self.clear_selection)
        self.btn_reset = QPushButton("Reset zoom")
        self.btn_reset.setObjectName("toolbar")
        self.btn_reset.setToolTip("Show the whole recording (double-click the plot too)")
        self.btn_reset.clicked.connect(self.reset_zoom)
        self.btn_png = QPushButton("Save PNG…")
        self.btn_png.setObjectName("toolbar")
        self.btn_png.setToolTip("Save the current plot as an image")
        self.btn_png.clicked.connect(self.save_png)
        self.btn_png.setEnabled(False)
        self.btn_picker = QPushButton("Hide signal list")
        self.btn_picker.setObjectName("toolbar")
        self.btn_picker.setToolTip("Collapse the signal picker; the plots keep their data")
        self.btn_picker.clicked.connect(self.toggle_picker)
        self.btn_max = QPushButton("Maximize plot")
        self.btn_max.setObjectName("toolbar")
        self.btn_max.setCheckable(True)
        self.btn_max.setToolTip(
            "Fill the viewer with the plots and hide the timeline/frame controls"
        )
        self.btn_max.toggled.connect(self._maximize_changed)

        self.canvas = PlotCanvas()
        self.canvas.seekRequested.connect(self.timeRequested)

        self.left = QWidget()
        left_lay = QVBoxLayout(self.left)
        left_lay.setContentsMargins(0, 0, 0, 0)
        left_lay.addWidget(self.source)
        left_lay.addWidget(self.filter)
        left_lay.addWidget(self.list, 1)
        hint = ElidingLabel(
            "Tick up to 6 signals. Wheel zooms, double-click resets, click or drag "
            "seeks. AEB/FCW/LDW windows are shaded on the shared time axis."
        )
        hint.setObjectName("muted")
        left_lay.addWidget(hint)
        self.left.setMinimumWidth(270)
        self.left.setMaximumWidth(560)

        right = QWidget()
        right_lay = QVBoxLayout(right)
        right_lay.setContentsMargins(0, 0, 0, 0)
        right_lay.addWidget(self.canvas, 1)

        self.split = QSplitter(Qt.Orientation.Horizontal)
        self.split.addWidget(self.left)
        self.split.addWidget(right)
        self.split.setStretchFactor(1, 1)
        self.split.setSizes([320, 900])

        bar = QHBoxLayout()
        bar.setContentsMargins(0, 0, 0, 0)
        bar.setSpacing(8)
        title = QLabel("Signal plots")
        title.setObjectName("sectionTitle")
        self.plot_controls = OverflowBar(spacing=6)
        self.plot_controls.addWidget(self.btn_picker, priority=20)
        self.plot_controls.addWidget(self.btn_clear, priority=20)
        self.plot_controls.addWidget(self.btn_reset, priority=20)
        self.plot_controls.addWidget(self.btn_png, priority=10)
        self.plot_controls.addWidget(self.btn_max, priority=10)
        bar.addWidget(title)
        bar.addWidget(self.status, 1)
        bar.addWidget(self.plot_controls, 0)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addLayout(bar)
        lay.addWidget(self.split, 1)

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(180)
        self._timer.timeout.connect(self._start_plot)

    # -- public api ---------------------------------------------------------

    def set_pack(self, pack) -> None:
        self.pack = pack
        self._pack_cache.clear()
        self._packed = False
        self.canvas.set_series([])
        self._populate()
        if pack is None:
            self.status.setText("open a pack to plot its metrics")

    def set_context(self, mf4, offset: float) -> None:
        changed = self.mf4 is not mf4
        self.mf4 = mf4
        self.offset = float(offset or 0.0)
        self._pack_cache.clear()
        if changed:
            self._populate()
        else:
            self._schedule()

    def set_time(self, value: float | None) -> None:
        self.canvas.set_playhead(value)

    def set_events(self, events: list | None) -> None:
        """Draw AEB/FCW/LDW windows on the same axis as the curves."""
        self._events = list(events or [])
        self.canvas.set_events(self._events)

    def toggle_picker(self) -> None:
        self.set_picker_visible(not self._picker_visible)

    def set_picker_visible(self, visible: bool) -> None:
        self._picker_visible = bool(visible)
        self.left.setVisible(self._picker_visible and not self._maximized)
        if self._picker_visible:
            self.btn_picker.setText("Hide signal list")
            self.btn_picker.setToolTip(
                "Collapse the signal picker; the plots keep their data"
            )
        else:
            self.btn_picker.setText("Show signal list")
            self.btn_picker.setToolTip("Bring the signal picker back")

    def _maximize_changed(self, checked: bool) -> None:
        self.set_maximized(bool(checked))
        self.maximizeToggled.emit(bool(checked))

    def set_maximized(self, maximized: bool) -> None:
        self._maximized = bool(maximized)
        self.btn_max.blockSignals(True)
        if self._maximized:
            self.left.setVisible(False)
            self.btn_max.setText("Restore plot")
            self.btn_max.setChecked(True)
        else:
            self.left.setVisible(self._picker_visible)
            self.btn_max.setText("Maximize plot")
            self.btn_max.setChecked(False)
        self.btn_max.blockSignals(False)
        self.split.setSizes([0, max(1, self.split.width())] if self._maximized
                            else [320, max(1, self.split.width() - 320)])

    def is_maximized(self) -> bool:
        return self._maximized

    def select_signals(self, names: list[str]) -> None:
        """Check the given MF4 channels, replacing the current selection."""
        wanted = {str(name) for name in names if name}
        if not wanted:
            return
        self.list.blockSignals(True)
        matched = 0
        for item in self._items():
            if item is None:
                continue
            spec = item.data(Qt.ItemDataRole.UserRole)
            match = bool(spec) and spec[0] == "mf4" and spec[1] in wanted
            item.setCheckState(
                Qt.CheckState.Checked if match else Qt.CheckState.Unchecked
            )
            matched += 1 if match else 0
        self.list.blockSignals(False)
        if matched:
            self._schedule()
        else:
            self.status.setText("those signals are not available in this recording")

    def clear_selection(self) -> None:
        self.list.blockSignals(True)
        for row in range(self.list.count()):
            item = self.list.item(row)
            if item is not None and item.flags() & Qt.ItemFlag.ItemIsUserCheckable:
                item.setCheckState(Qt.CheckState.Unchecked)
        self.list.blockSignals(False)
        self._schedule()

    def reset_zoom(self) -> None:
        self.canvas.view = None
        self.canvas.update()

    def save_png(self) -> None:
        if not self.canvas.series:
            QMessageBox.information(self, "Save plot", "Select at least one signal first.")
            return
        path, _ = QFileDialog.getSaveFileName(
            self,
            "Save plot",
            "signal-plots.png",
            "PNG image (*.png);;JPEG image (*.jpg *.jpeg)",
        )
        if not path:
            return
        if self.canvas.save_png(path):
            self.status.setText(f"saved {path}")
        else:
            QMessageBox.warning(self, "Save plot", f"Could not write {path}")

    def stop_plotting(self) -> None:
        self._timer.stop()
        worker, self.worker = self.worker, None
        if worker is not None and worker.isRunning():
            try:
                worker.requestInterruption()
                worker.wait(5000)
            except Exception:  # noqa: BLE001
                pass

    # -- signal list --------------------------------------------------------

    def _specs(self) -> list[tuple[tuple[str, str], str, str]]:
        out: list[tuple[tuple[str, str], str, str]] = []
        if self.pack is not None:
            for key, (label, unit) in PACK_METRICS.items():
                suffix = f" ({unit})" if unit else ""
                out.append((("pack", key), f"Pack · {label}{suffix}", label))
        if self.mf4 is not None:
            for name in self.mf4.signal_names():
                out.append((("mf4", name), name, name))
        return out

    def _populate(self) -> None:
        checked = {spec for spec in self._checked_specs()}
        self._packed = False
        self.list.blockSignals(True)
        self.list.clear()
        for spec, text, tooltip in self._specs():
            item = QListWidgetItem(text)
            item.setData(Qt.ItemDataRole.UserRole, spec)
            item.setToolTip(tooltip)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Unchecked)
            self.list.addItem(item)
        available = {item.data(Qt.ItemDataRole.UserRole) for item in self._items()}
        desired = {spec for spec in checked if spec in available}
        if not desired and self.pack is not None:
            desired = {("pack", "speed_kph")}
        for item in self._items():
            spec = item.data(Qt.ItemDataRole.UserRole)
            if spec in desired:
                item.setCheckState(Qt.CheckState.Checked)
        self.list.blockSignals(False)
        self._packed = True
        self._apply_filter()
        self._schedule()

    def _items(self):
        return [self.list.item(row) for row in range(self.list.count())]

    def _apply_filter(self, *_args) -> None:
        needle = self.filter.text().strip().lower()
        wanted = self.source.currentData() or "all"
        for item in self._items():
            if item is None:
                continue
            spec = item.data(Qt.ItemDataRole.UserRole)
            source = spec[0] if spec else ""
            source_ok = wanted == "all" or source == wanted
            item.setHidden((not source_ok) or (bool(needle) and needle not in item.text().lower()))

    def _item_changed(self, _item) -> None:
        if self._packed:
            self._schedule()

    def _checked_specs(self) -> list[tuple[str, str]]:
        out: list[tuple[str, str]] = []
        for item in self._items():
            if item is None:
                continue
            if item.checkState() != Qt.CheckState.Checked:
                continue
            spec = item.data(Qt.ItemDataRole.UserRole)
            if spec:
                out.append(tuple(spec))
        return out

    # -- plotting -----------------------------------------------------------

    def _schedule(self) -> None:
        self._timer.start()

    def _start_plot(self) -> None:
        specs = self._checked_specs()[:MAX_PLOTS]
        self._generation += 1
        generation = self._generation

        if not specs:
            self._pending_specs = None
            self.canvas.set_series([])
            self.status.setText("select one or more signals")
            self.btn_png.setEnabled(False)
            return

        if self.worker is not None and self.worker.isRunning():
            self._pending_specs = specs
            self.status.setText("loading selected signals…")
            return

        pack_series: dict[str, dict] = {}
        mf4_names: list[str] = []
        color_index = 0
        for source, name in specs:
            if source == "pack":
                if name not in self._pack_cache:
                    self._pack_cache[name] = pack_metric_series(self.pack, name, self.offset)
                times, values = self._pack_cache[name]
                if not times:
                    continue
                label, unit = PACK_METRICS.get(name, (name, ""))
                pack_series[name] = {
                    "label": f"Pack · {label}",
                    "unit": unit,
                    "times": times,
                    "values": values,
                    "color": SERIES_COLORS[color_index % len(SERIES_COLORS)],
                    "source": "pack",
                }
                color_index += 1
            else:
                mf4_names.append(name)

        self._current_specs = list(specs)
        self._current_pack_series = pack_series

        if mf4_names and self.mf4 is not None:
            worker = _PlotWorker(self.mf4, mf4_names, generation, self)
            self.worker = worker
            worker.done.connect(self._worker_done)
            worker.failed.connect(self._worker_failed)
            self.status.setText(f"loading {len(mf4_names)} MF4 signal(s)…")
            worker.start()
            return

        self._finish_plot(generation, {})

    def _finish_plot(self, generation: int, mf4_series: dict) -> None:
        if generation != self._generation:
            return
        out: list[dict] = []
        for source, name in self._current_specs:
            entry = (
                self._current_pack_series.get(name)
                if source == "pack"
                else mf4_series.get(name)
            )
            if entry and entry.get("times"):
                out.append(entry)
        # Colours follow the order of the selected rows, not the source type.
        for index, entry in enumerate(out):
            entry["color"] = SERIES_COLORS[index % len(SERIES_COLORS)]
        self.canvas.set_series(out)
        self.btn_png.setEnabled(bool(out))
        if not out:
            self.status.setText("no finite samples in the selected signals")
        else:
            self.status.setText(
                f"{len(out)} signal(s), {self._view_label()} — "
                "wheel zooms, double-click resets"
            )

    def _view_label(self) -> str:
        lo, hi = self.canvas._view_range()
        return f"{lo:.2f}–{hi:.2f} s"

    def _worker_done(self, generation: int, data: dict) -> None:
        sender = self.sender()
        if sender is not self.worker:
            return
        self.worker = None
        pending = self._pending_specs
        self._pending_specs = None
        if pending is not None:
            self._start_plot()
            return
        if generation != self._generation:
            return
        self._finish_plot(generation, data)

    def _worker_failed(self, generation: int, message: str) -> None:
        sender = self.sender()
        if sender is not self.worker:
            return
        self.worker = None
        pending = self._pending_specs
        self._pending_specs = None
        if pending is not None:
            self._start_plot()
            return
        if generation == self._generation:
            self.status.setText(f"could not load the MF4 signals: {message}")
