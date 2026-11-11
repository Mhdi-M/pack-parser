"""Analysis panel: event KPIs & delays, lanes & LDW, compare runs, batch.

Every number comes from :mod:`packparser.kpi`; the panel only runs those
functions in a worker thread and presents the result.
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt, QThread, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QDoubleSpinBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QProgressBar,
    QPushButton,
    QSlider,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from .. import kpi
from . import theme

VERDICT_COLOURS = {"pass": "OK", "fail": "DANGER", "no AEB": "MUTED",
                   "files do not match": "DANGER", "error": "DANGER", "n/a": "MUTED"}


def _fmt(value, digits=2) -> str:
    if value is None:
        return "—"
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, float):
        return f"{value:.{digits}f}"
    return str(value)


def _table(headers: list[str]) -> QTableWidget:
    table = QTableWidget(0, len(headers))
    table.setHorizontalHeaderLabels(headers)
    table.verticalHeader().setVisible(False)
    table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    table.setAlternatingRowColors(True)
    table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
    table.horizontalHeader().setStretchLastSection(True)
    return table


def _set_row(table: QTableWidget, row: int, values: list, colour: QColor | None = None,
             colour_col: int | None = None, data=None) -> None:
    for col, value in enumerate(values):
        item = QTableWidgetItem(value if isinstance(value, str) else _fmt(value))
        if data is not None and col == 0:
            item.setData(Qt.ItemDataRole.UserRole, data)
        if colour is not None and (colour_col is None or col == colour_col):
            item.setForeground(colour)
        table.setItem(row, col, item)


class Worker(QThread):
    done = Signal(object)
    failed = Signal(str)
    progress = Signal(int, int, str)

    def __init__(self, fn, parent=None):
        super().__init__(parent)
        self.fn = fn

    def run(self) -> None:
        try:
            self.done.emit(self.fn(self))
        except Exception as exc:  # noqa: BLE001
            self.failed.emit(f"{type(exc).__name__}: {exc}")


# ---------------------------------------------------------------------------
# charts
# ---------------------------------------------------------------------------


class SeriesChart(QWidget):
    """Small multi-series line chart with shaded windows and markers."""

    seekRequested = Signal(float)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(170)
        self.series: list[dict] = []
        self.bands: list[tuple[float, float, str]] = []
        self.markers: list[tuple[float, str, str]] = []
        self.playhead: float | None = None
        self.x_label = "s"
        self.zero_line = False
        self._x_range = (0.0, 1.0)

    def set_data(self, series, bands=(), markers=(), x_label="s", zero_line=False):
        self.series = [s for s in series if s.get("x")]
        self.bands = list(bands)
        self.markers = list(markers)
        self.x_label = x_label
        self.zero_line = zero_line
        xs = [x for s in self.series for x in s["x"] if x is not None]
        self._x_range = (min(xs), max(xs)) if xs else (0.0, 1.0)
        self.update()

    def set_playhead(self, x):
        self.playhead = x
        self.update()

    def _plot_rect(self) -> QRectF:
        return QRectF(46, 10, max(10, self.width() - 60), max(10, self.height() - 34))

    def _xpos(self, x, rect):
        lo, hi = self._x_range
        return rect.left() + (x - lo) / max(1e-9, hi - lo) * rect.width()

    def mousePressEvent(self, event):  # noqa: N802
        rect = self._plot_rect()
        if rect.width() <= 0:
            return
        lo, hi = self._x_range
        x = lo + (event.position().x() - rect.left()) / rect.width() * (hi - lo)
        self.seekRequested.emit(float(x))

    def paintEvent(self, _event):  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.fillRect(self.rect(), QColor(theme.PANEL))
        rect = self._plot_rect()
        p.setPen(QPen(QColor(theme.BORDER), 1))
        p.drawRect(rect)
        if not self.series:
            p.setPen(QColor(theme.MUTED))
            p.drawText(rect, Qt.AlignmentFlag.AlignCenter, "no data")
            return
        for start, end, colour in self.bands:
            c = QColor(colour)
            c.setAlpha(55)
            x0, x1 = self._xpos(start, rect), self._xpos(end, rect)
            p.fillRect(QRectF(x0, rect.top(), max(1.0, x1 - x0), rect.height()), c)
        font = self.font()
        font.setPointSizeF(max(7.0, font.pointSizeF() - 1.5))
        p.setFont(font)
        legend_x = rect.left() + 6
        for index, s in enumerate(self.series):
            ys = [y for y in s["y"] if y is not None]
            if not ys:
                continue
            lo, hi = s.get("range") or (min(ys), max(ys))
            if hi - lo < 1e-9:
                hi = lo + 1.0
            colour = QColor(s.get("colour", theme.ACCENT))
            pen = QPen(colour, 1.8)
            if s.get("dash"):
                pen.setStyle(Qt.PenStyle.DashLine)
            p.setPen(pen)
            prev = None
            for x, y in zip(s["x"], s["y"]):
                if x is None or y is None:
                    prev = None
                    continue
                point = QPointF(self._xpos(x, rect),
                                rect.bottom() - (y - lo) / (hi - lo) * rect.height())
                if prev is not None:
                    p.drawLine(prev, point)
                prev = point
            if self.zero_line and lo < 0 < hi and index == 0:
                zy = rect.bottom() - (0 - lo) / (hi - lo) * rect.height()
                p.setPen(QPen(QColor(theme.DANGER), 1, Qt.PenStyle.DotLine))
                p.drawLine(QPointF(rect.left(), zy), QPointF(rect.right(), zy))
            p.setPen(colour)
            text = f"{s.get('name', '')} [{lo:.1f}…{hi:.1f}]"
            p.drawText(QPointF(legend_x, rect.top() + 13), text)
            legend_x += p.fontMetrics().horizontalAdvance(text) + 14
        for x, label, colour in self.markers:
            xp = self._xpos(x, rect)
            p.setPen(QPen(QColor(colour), 1.4))
            p.drawLine(QPointF(xp, rect.top()), QPointF(xp, rect.bottom()))
            p.drawText(QPointF(xp + 3, rect.bottom() - 4), label)
        if self.playhead is not None:
            xp = self._xpos(self.playhead, rect)
            p.setPen(QPen(QColor(theme.PLAYHEAD), 1.2))
            p.drawLine(QPointF(xp, rect.top()), QPointF(xp, rect.bottom()))
        p.setPen(QColor(theme.MUTED))
        lo, hi = self._x_range
        p.drawText(QPointF(rect.left(), rect.bottom() + 16), f"{lo:.1f}")
        p.drawText(QPointF(rect.right() - 40, rect.bottom() + 16), f"{hi:.1f} {self.x_label}")


# ---------------------------------------------------------------------------
# tabs
# ---------------------------------------------------------------------------


def _criteria_box(parent) -> tuple[QWidget, dict]:
    widgets: dict = {}
    box = QWidget(parent)
    lay = QHBoxLayout(box)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(8)
    for key, label, maximum, step in (
        ("min_fcw_lead_s", "Min FCW lead s", 5.0, 0.1),
        ("max_brake_delay_s", "Max brake delay s", 5.0, 0.1),
        ("min_gap_m", "Min gap m", 20.0, 0.1),
    ):
        check = QCheckBox(label)
        spin = QDoubleSpinBox()
        spin.setRange(0.0, maximum)
        spin.setSingleStep(step)
        spin.setDecimals(2)
        default = kpi.DEFAULT_CRITERIA.get(key)
        check.setChecked(default is not None)
        spin.setValue(default if default is not None else {"min_fcw_lead_s": 0.6,
                                                             "max_brake_delay_s": 1.0}.get(key, 0.0))
        spin.setEnabled(check.isChecked())
        check.toggled.connect(spin.setEnabled)
        check.setToolTip("Review criterion. Off = not part of the verdict.")
        lay.addWidget(check)
        lay.addWidget(spin)
        widgets[key] = (check, spin)
    lay.addStretch(1)
    return box, widgets


def _criteria(widgets: dict) -> dict:
    out = {}
    for key, (check, spin) in widgets.items():
        out[key] = float(spin.value()) if check.isChecked() else None
    if out.get("min_gap_m") is None:
        out["min_gap_m"] = 0.0
    return out


class EventsTab(QWidget):
    frameRequested = Signal(int)

    COLUMNS = ["Event", "Frame", "MF4 s", "Speed km/h", "TTC s", "Target m",
               "FCW lead s", "CAN delay s", "Brake delay s", "Decel 50% s",
               "Peak decel", "Requested", "Speed drop", "Min gap m",
               "Camera lag s", "Verdict"]

    def __init__(self, parent=None):
        super().__init__(parent)
        self.result: dict | None = None
        intro = QLabel(
            "Delays and KPIs of every AEB / FCW decision. Times on the MF4 clock; "
            "brake delay = AEB decision → ego deceleration below −1 m/s². "
            "Criteria are review aids you can switch on."
        )
        intro.setObjectName("muted")
        intro.setWordWrap(True)
        crit, self.criteria = _criteria_box(self)
        self.btn_run = QPushButton("Analyse")
        self.btn_run.setObjectName("primary")
        self.btn_csv = QPushButton("Export CSV…")
        top = QHBoxLayout()
        top.addWidget(crit, 1)
        top.addWidget(self.btn_run)
        top.addWidget(self.btn_csv)
        self.table = _table(self.COLUMNS)
        self.table.itemSelectionChanged.connect(self._selection_changed)
        self.table.itemDoubleClicked.connect(self._jump)
        self.chart = SeriesChart()
        self.evidence = QLabel("")
        self.evidence.setObjectName("muted")
        self.evidence.setWordWrap(True)
        split = QSplitter(Qt.Orientation.Vertical)
        split.addWidget(self.table)
        split.addWidget(self.chart)
        split.setSizes([220, 220])
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.addWidget(intro)
        lay.addLayout(top)
        lay.addWidget(split, 1)
        lay.addWidget(self.evidence)
        self.btn_csv.clicked.connect(self._export)
        self._sig = None

    def show_result(self, result: dict, sig) -> None:
        self.result = result
        self._sig = sig
        events = result.get("events") or []
        self.table.setRowCount(len(events))
        for row, e in enumerate(events):
            verdict = (e.get("checks") or {}).get("verdict")
            text = "pass" if verdict else ("fail" if verdict is False else "—")
            colour = QColor(getattr(theme, VERDICT_COLOURS.get(text, "TEXT"), theme.TEXT))
            _set_row(self.table, row, [
                e["kind"], e.get("frame"), e.get("mf4_start_s"), e.get("speed_kph"),
                e.get("ttc_s"), e.get("target_distance_m"), e.get("fcw_lead_s"),
                e.get("can_output_delay_s"), e.get("brake_onset_delay_s"),
                e.get("decel_50pct_delay_s"), e.get("peak_decel_mps2"),
                e.get("requested_decel_mps2"), e.get("speed_reduction_kph"),
                e.get("min_gap_m"), e.get("pack_flag_lag_s"), text,
            ], colour, len(self.COLUMNS) - 1, data=e)
        run = result.get("run") or {}
        self.evidence.setText(
            f"Pack stop distance {_fmt(run.get('pack_stop_distance_m'))} m · camera AEB/FCW "
            f"flags lag the MF4 decision by {_fmt(run.get('pack_flag_lag_median_s'))} s (median) · "
            f"pack acceleration lags the MF4 by {_fmt(run.get('pack_accel_lag_s'))} s · "
            f"signals: {', '.join(f'{k}={v}' for k, v in (result.get('signals') or {}).items() if v)}"
            if events else (result.get("reason") or "No AEB or FCW decision in this MF4.")
        )
        aeb_row = next((r for r, e in enumerate(events) if e["kind"] == "AEB"), 0 if events else None)
        if aeb_row is not None:
            self.table.selectRow(aeb_row)
        else:
            self.chart.set_data([])

    def _selection_changed(self) -> None:
        rows = self.table.selectionModel().selectedRows()
        if not rows or self._sig is None or not self.result:
            return
        item = self.table.item(rows[0].row(), 0)
        event = item.data(Qt.ItemDataRole.UserRole) if item else None
        if not event:
            return
        start = float(event["mf4_start_s"])
        lo, hi = start - 3.0, start + 4.0
        series = []
        speed = self._sig.speed()
        accel = self._sig.get(kpi.ACCEL_X)
        request = self._sig.get(kpi.AEB_DECEL_REQUEST)
        for data, name, colour, rng, dash in (
            (speed, "speed km/h", theme.ACCENT, None, False),
            (accel, "accel m/s²", "#ff9f1c", (-10.0, 3.0), False),
            (request, "AEB request m/s²", theme.DANGER, (-10.0, 3.0), True),
        ):
            if data is None:
                continue
            ts, vs, _ = data
            mask = (ts >= lo) & (ts <= hi)
            series.append({"x": [float(t - start) for t in ts[mask]],
                           "y": [float(v) for v in vs[mask]], "name": name,
                           "colour": colour, "range": rng, "dash": dash})
        bands = []
        for e in self.result.get("events") or []:
            s0, s1 = float(e["mf4_start_s"]) - start, float(e["mf4_end_s"]) - start
            if s1 >= lo - start and s0 <= hi - start:
                bands.append((s0, s1, theme.DANGER if e["kind"] == "AEB" else theme.WARN))
        markers = [(0.0, f"{event['kind']} decision", theme.TEXT)]
        if event.get("brake_onset_delay_s") is not None:
            markers.append((float(event["brake_onset_delay_s"]), "brake onset", theme.OK))
        if event.get("fcw_lead_s"):
            markers.append((-float(event["fcw_lead_s"]), "FCW", theme.WARN))
        self.chart.set_data(series, bands, markers, x_label="s from decision")

    def _jump(self, item) -> None:
        event = self.table.item(item.row(), 0).data(Qt.ItemDataRole.UserRole)
        if event and event.get("frame") is not None:
            self.frameRequested.emit(int(event["frame"]))

    def _export(self) -> None:
        if not self.result:
            return
        path, _ = QFileDialog.getSaveFileName(self, "Export event KPIs", "event_kpis.csv", "CSV (*.csv)")
        if not path:
            return
        import csv

        events = self.result.get("events") or []
        keys = sorted({k for e in events for k in e if k != "checks"})
        with open(path, "w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=keys + ["verdict"], extrasaction="ignore")
            writer.writeheader()
            for e in events:
                writer.writerow({**e, "verdict": (e.get("checks") or {}).get("verdict")})


class LanesTab(QWidget):
    frameRequested = Signal(int)
    seekRequested = Signal(float)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.result: dict | None = None
        intro = QLabel(
            "Distance from the ego side to each lane line (MF4 LDW lane model, "
            "lost lanes removed), LDW windows, and line crossings without a "
            "warning. Click the chart to seek."
        )
        intro.setObjectName("muted")
        intro.setWordWrap(True)
        self.half = QDoubleSpinBox()
        self.half.setRange(0.5, 1.5)
        self.half.setSingleStep(0.05)
        self.half.setValue(kpi.DEFAULT_CRITERIA["ego_half_width_m"])
        self.half.setSuffix(" m")
        self.btn_run = QPushButton("Analyse")
        self.btn_run.setObjectName("primary")
        top = QHBoxLayout()
        label = QLabel("Ego half width")
        label.setObjectName("fieldLabel")
        top.addWidget(label)
        top.addWidget(self.half)
        top.addStretch(1)
        top.addWidget(self.btn_run)
        self.chart = SeriesChart()
        self.chart.seekRequested.connect(self.seekRequested)
        self.ldw = _table(["Frame", "MF4 s", "Side", "Distance m", "Lateral speed m/s",
                           "TLC s", "Crossing s", "Warning lead s", "Confidence", "Before crossing"])
        self.ldw.itemDoubleClicked.connect(lambda item: self._jump(self.ldw, item))
        self.cross = _table(["Frame", "MF4 s", "Side", "Note"])
        self.cross.itemDoubleClicked.connect(lambda item: self._jump(self.cross, item))
        self.stats = QLabel("")
        self.stats.setObjectName("muted")
        self.stats.setWordWrap(True)
        tables = QTabWidget()
        tables.addTab(self.ldw, "LDW events")
        tables.addTab(self.cross, "Crossings without LDW")
        split = QSplitter(Qt.Orientation.Vertical)
        split.addWidget(self.chart)
        split.addWidget(tables)
        split.setSizes([240, 200])
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.addWidget(intro)
        lay.addLayout(top)
        lay.addWidget(split, 1)
        lay.addWidget(self.stats)

    def show_result(self, result: dict) -> None:
        self.result = result
        series = result.get("series") or {}
        t = series.get("pack_time_s") or []
        lines = []
        for key, name, colour in (("dlc_left_m", "left line m", theme.ACCENT),
                                  ("dlc_right_m", "right line m", "#ff9f1c")):
            if series.get(key):
                lines.append({"x": t, "y": series[key], "name": name, "colour": colour,
                              "range": (-0.5, 2.5)})
        if not lines:
            for key, name, colour in (("pack_offset_left_m", "pack left offset", theme.ACCENT),
                                      ("pack_offset_right_m", "pack right offset", "#ff9f1c")):
                if series.get(key):
                    lines.append({"x": t, "y": series[key], "name": name, "colour": colour})
        bands = []
        active = series.get("ldw_active") or []
        start = None
        for x, on in zip(t, active):
            if on and start is None:
                start = x
            if not on and start is not None:
                bands.append((start, x, theme.WARN))
                start = None
        if start is not None and t:
            bands.append((start, t[-1], theme.WARN))
        markers = [(float(c["pack_time_s"]), "crossing", theme.DANGER)
                   for c in result.get("crossings") or [] if c.get("pack_time_s") is not None]
        self.chart.set_data(lines, bands, markers, x_label="s pack time", zero_line=True)
        self.ldw.setRowCount(len(result.get("ldw") or []))
        for row, e in enumerate(result.get("ldw") or []):
            ok = (e.get("checks") or {}).get("warning_before_crossing")
            _set_row(self.ldw, row, [
                e.get("frame"), e.get("mf4_start_s"), e.get("side"), e.get("dlc_m"),
                e.get("lateral_speed_mps"), e.get("tlc_s"), e.get("crossing_mf4_s"),
                e.get("warning_lead_s"), e.get("lane_confidence"),
                "no crossing" if ok is None else ok,
            ], data=e)
        self.cross.setRowCount(len(result.get("crossings") or []))
        for row, c in enumerate(result.get("crossings") or []):
            _set_row(self.cross, row, [c.get("frame"), c.get("mf4_s"), c.get("side"), c.get("note")], data=c)
        stats = result.get("stats") or {}
        agreement = stats.get("pack_vs_mf4_offset") or {}
        parts = [f"{stats.get('ldw_events', 0)} LDW event(s)",
                 f"{stats.get('crossings_without_ldw', 0)} crossing(s) without LDW",
                 f"pack lane confidence median L {_fmt(stats.get('pack_conf_left_median'))} / "
                 f"R {_fmt(stats.get('pack_conf_right_median'))}"]
        for side, a in agreement.items():
            parts.append(
                f"pack vs MF4 {side} line: same line on {a.get('match_rate', 0) * 100:.0f}% of frames, "
                f"offset difference median {_fmt(a.get('median_m'))} m, p90 {_fmt(a.get('p90_m'))} m"
            )
        if result.get("reason"):
            parts.append(result["reason"])
        self.stats.setText(" · ".join(parts))

    def set_playhead(self, pack_time) -> None:
        self.chart.set_playhead(pack_time)

    def _jump(self, table, item) -> None:
        data = table.item(item.row(), 0).data(Qt.ItemDataRole.UserRole)
        if data and data.get("frame") is not None:
            self.frameRequested.emit(int(data["frame"]))


class SignsTab(QWidget):
    """Traffic signs / lights seen by the camera and where they are."""

    frameRequested = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        intro = QLabel(
            "Traffic signs and lights from the camera's raw detector "
            "(<code>obstacles_raw</code>). Detections of the same sign in nearby "
            "frames are one sighting. <b>Side</b>: <i>top</i> = overhead (box centre "
            "in the upper 30 % of the image), otherwise <i>left</i> / <i>right</i> "
            "of the image centre. Double-click a row to open the frame where the "
            "sign is largest."
        )
        intro.setObjectName("muted")
        intro.setWordWrap(True)
        self.btn_run = QPushButton("Analyse")
        self.btn_run.setObjectName("primary")
        top = QHBoxLayout()
        self.summary = QLabel("")
        self.summary.setWordWrap(True)
        top.addWidget(self.summary, 1)
        top.addWidget(self.btn_run)
        self.table = _table(["Frame", "Kind", "Side", "Frames", "Pack time s",
                             "Seen for s", "Image x %", "Image y %", "Largest px",
                             "Detections"])
        self.table.itemDoubleClicked.connect(self._jump)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.addWidget(intro)
        lay.addLayout(top)
        lay.addWidget(self.table, 1)

    def show_result(self, result: dict) -> None:
        rows = result.get("sightings") or []
        self.table.setRowCount(len(rows))
        side_colours = {"left": theme.ACCENT, "right": theme.OK, "top": theme.WARN}
        for row, s in enumerate(rows):
            first, last = s.get("first_time_s"), s.get("last_time_s")
            seen = (last - first) if first is not None and last is not None else None
            _set_row(self.table, row, [
                s.get("best_frame"), s.get("kind"), s.get("side") or "—",
                f"{s.get('first_frame')}–{s.get('last_frame')}",
                first, seen, s.get("x_pct"), s.get("y_pct"),
                f"{s.get('max_width_px', 0):.0f}×{s.get('max_height_px', 0):.0f}",
                s.get("detections"),
            ], colour=QColor(side_colours.get(s.get("side"), theme.MUTED)),
                colour_col=2, data=s)
        by_side = result.get("by_side") or {}
        by_kind = result.get("by_kind") or {}
        if rows:
            kinds = ", ".join(f"{n} {k.lower()}{'s' if n != 1 else ''}" for k, n in by_kind.items())
            self.summary.setText(
                f"<b>{len(rows)} sighting(s)</b> ({kinds}) from "
                f"{result.get('detections', 0)} detection(s) · "
                f"left <b>{by_side.get('left', 0)}</b> · right "
                f"<b>{by_side.get('right', 0)}</b> · top <b>{by_side.get('top', 0)}</b>"
            )
        else:
            self.summary.setText("No traffic signs or lights detected in this recording.")

    def _jump(self, item) -> None:
        data = self.table.item(item.row(), 0).data(Qt.ItemDataRole.UserRole)
        if data and data.get("best_frame") is not None:
            self.frameRequested.emit(int(data["best_frame"]))


class CameraPair(QWidget):
    """Two camera frames at the same time relative to each run's AEB decision."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.labels = [QLabel(), QLabel()]
        self.titles = [QLabel("Run A"), QLabel("Run B")]
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(-30, 40)
        self.slider.setValue(0)
        self.slider.setToolTip("Time relative to the AEB decision (0.1 s steps)")
        self.slider_label = QLabel("t = 0.0 s from AEB")
        grid = QGridLayout(self)
        grid.setContentsMargins(0, 0, 0, 0)
        for col in range(2):
            self.labels[col].setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.labels[col].setMinimumHeight(150)
            self.titles[col].setObjectName("muted")
            grid.addWidget(self.titles[col], 0, col)
            grid.addWidget(self.labels[col], 1, col)
        row = QHBoxLayout()
        row.addWidget(self.slider, 1)
        row.addWidget(self.slider_label)
        grid.addLayout(row, 2, 0, 1, 2)
        self.runs: list = [None, None]
        self.slider.valueChanged.connect(self.refresh)

    def set_runs(self, a, b) -> None:
        self.runs = [a, b]
        self.refresh()

    def refresh(self, *_args) -> None:
        from ..align import frame_at_time

        rel = self.slider.value() / 10.0
        self.slider_label.setText(f"t = {rel:+.1f} s from AEB")
        for col, run in enumerate(self.runs):
            if not run:
                self.labels[col].setText("—")
                continue
            pack, aeb_pack_time, title = run
            self.titles[col].setText(title)
            if aeb_pack_time is None:
                self.labels[col].setText("no AEB in this run")
                continue
            index = frame_at_time(pack, aeb_pack_time + rel)
            if index is None or pack.frame(index).image is None:
                self.labels[col].setText("outside the recording")
                continue
            image = QImage.fromData(pack.frame(index).image.payload, "JPG")
            valid = pack.preview_valid_size()
            if valid:
                image = image.copy(0, 0, min(image.width(), valid[0]), min(image.height(), valid[1]))
            sw, sh = pack.source_image_size()
            painter = QPainter(image)
            painter.setPen(QPen(QColor("#38e08a"), 1.2))
            for box in pack.objects_at(index):
                if box.norm_rect:
                    l, t, r, b = box.norm_rect
                    painter.drawRect(QRectF(l * image.width(), t * image.height(),
                                            (r - l) * image.width(), (b - t) * image.height()))
            ego = pack.ego_at(index) or {}
            painter.setPen(QColor("#ffffff"))
            painter.drawText(6, 14, f"frame {index} · {ego.get('speed_abs_kph', 0):.1f} km/h")
            painter.end()
            pix = QPixmap.fromImage(image)
            width = max(200, self.labels[col].width() - 4)
            self.labels[col].setPixmap(pix.scaledToWidth(width, Qt.TransformationMode.SmoothTransformation))


class CompareTab(QWidget):
    pickRequested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        intro = QLabel(
            "Compare this run (A) with another pack (B). Its MF4 is found in the "
            "same folder. Each run is synchronised on its own; the speed traces "
            "and cameras are aligned at the AEB decision."
        )
        intro.setObjectName("muted")
        intro.setWordWrap(True)
        self.btn_pick = QPushButton("Choose run B…")
        self.btn_pick.setObjectName("primary")
        self.btn_pick.clicked.connect(self.pickRequested)
        self.status = QLabel("")
        self.status.setObjectName("muted")
        top = QHBoxLayout()
        top.addWidget(self.btn_pick)
        top.addWidget(self.status, 1)
        self.table = _table(["Metric", "A", "B", "B − A"])
        self.chart = SeriesChart()
        self.cameras = CameraPair()
        lower = QTabWidget()
        lower.addTab(self.chart, "Speed around AEB")
        lower.addTab(self.cameras, "Cameras side by side")
        split = QSplitter(Qt.Orientation.Vertical)
        split.addWidget(self.table)
        split.addWidget(lower)
        split.setSizes([260, 260])
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.addWidget(intro)
        lay.addLayout(top)
        lay.addWidget(split, 1)

    def show_result(self, a: dict, b: dict, traces: list, cameras) -> None:
        rows = kpi.compare_summaries(a, b)
        self.table.setRowCount(len(rows))
        for row, r in enumerate(rows):
            _set_row(self.table, row, [r["metric"], r["a"], r["b"], r["delta"]])
        self.chart.set_data(traces, markers=[(0.0, "AEB decision", theme.TEXT)],
                            x_label="s from AEB")
        self.cameras.set_runs(*cameras)


class BatchTab(QWidget):
    """Tick any packs and MF4s, then run the dashboard or extract the events."""

    runRequested = Signal(list)
    extractRequested = Signal(list, dict)
    openRequested = Signal(str, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        from PySide6.QtWidgets import QTreeWidget

        self.rows: list[dict] = []
        intro = QLabel(
            "Tick the pack and MF4 files to process (a pack is paired with the "
            "ticked MF4 in its folder). <b>Run dashboard</b> gives one KPI row per "
            "run; <b>Extract events</b> finds every AEB / FCW / LDW, saves the frame "
            "of each as a PNG and writes a CSV plus a results page."
        )
        intro.setObjectName("muted")
        intro.setWordWrap(True)
        self.folder = QLabel("No folder chosen")
        self.btn_folder = QPushButton("Choose folder…")
        self.btn_add = QPushButton("Add files…")
        self.btn_all = QPushButton("Select all")
        self.btn_none = QPushButton("Select none")
        top = QHBoxLayout()
        top.addWidget(self.btn_folder)
        top.addWidget(self.btn_add)
        top.addWidget(self.folder, 1)
        top.addWidget(self.btn_all)
        top.addWidget(self.btn_none)

        self.files = QTreeWidget()
        self.files.setHeaderLabels(["File", "Type", "Size MB"])
        self.files.setAlternatingRowColors(True)
        self.files.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.files.setMinimumHeight(150)
        self.selection_label = QLabel("")
        self.selection_label.setObjectName("muted")
        self.files.itemChanged.connect(self._update_selection_label)

        # extraction options
        self.kind_boxes = {}
        options = QHBoxLayout()
        label = QLabel("Events")
        label.setObjectName("fieldLabel")
        options.addWidget(label)
        for kind in ("AEB", "FCW", "LDW"):
            box = QCheckBox(kind)
            box.setChecked(True)
            self.kind_boxes[kind] = box
            options.addWidget(box)
        self.camera_flags = QCheckBox("Camera-only flags")
        self.camera_flags.setChecked(True)
        self.camera_flags.setToolTip("Also list pack camera AEB/FCW flags the MF4 has no decision for")
        self.ground_truth = QCheckBox("MF4 truth on pictures")
        self.context = QCheckBox("Also ±1 s frames")
        self.context.setToolTip("Save the frames one second before and after each event too")
        options.addWidget(self.camera_flags)
        options.addWidget(self.ground_truth)
        options.addWidget(self.context)
        options.addStretch(1)

        self.btn_run = QPushButton("Run dashboard")
        self.btn_extract = QPushButton("Extract events")
        self.btn_extract.setObjectName("primary")
        self.btn_cancel = QPushButton("Cancel")
        self.btn_cancel.setEnabled(False)
        self.btn_results = QPushButton("Open last results")
        self.btn_results.setEnabled(False)
        self.btn_csv = QPushButton("Export CSV…")
        self.btn_html = QPushButton("Export HTML…")
        actions = QHBoxLayout()
        actions.addWidget(self.btn_run)
        actions.addWidget(self.btn_extract)
        actions.addWidget(self.btn_cancel)
        actions.addWidget(self.btn_results)
        actions.addStretch(1)
        actions.addWidget(self.btn_csv)
        actions.addWidget(self.btn_html)
        self.progress = QProgressBar()
        self.progress.setVisible(False)

        self.cards = QHBoxLayout()
        self.card_labels = {}
        for key, title in (("runs", "Runs"), ("pass", "Pass"), ("fail", "Fail"),
                           ("noaeb", "No AEB"), ("mismatch", "Files do not match")):
            frame = QFrame()
            frame.setObjectName("metricTile")
            fl = QVBoxLayout(frame)
            t = QLabel(title.upper())
            t.setObjectName("metricTitle")
            v = QLabel("—")
            v.setObjectName("metricValue")
            fl.addWidget(t)
            fl.addWidget(v)
            self.card_labels[key] = v
            self.cards.addWidget(frame)
        self.table = _table([label for _, label in kpi.SUMMARY_FIELDS])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
        self.table.setColumnWidth(0, 260)
        self.table.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.table.itemDoubleClicked.connect(self._open)
        results = QWidget()
        rl = QVBoxLayout(results)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.addLayout(self.cards)
        rl.addWidget(self.table, 1)
        split = QSplitter(Qt.Orientation.Vertical)
        picker = QWidget()
        pl = QVBoxLayout(picker)
        pl.setContentsMargins(0, 0, 0, 0)
        pl.addWidget(self.files, 1)
        pl.addWidget(self.selection_label)
        split.addWidget(picker)
        split.addWidget(results)
        split.setSizes([220, 320])

        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.addWidget(intro)
        lay.addLayout(top)
        lay.addLayout(options)
        lay.addLayout(actions)
        lay.addWidget(self.progress)
        lay.addWidget(split, 1)
        self.btn_folder.clicked.connect(self._choose)
        self.btn_add.clicked.connect(self._add_files)
        self.btn_all.clicked.connect(lambda: self._tick_all(True))
        self.btn_none.clicked.connect(lambda: self._tick_all(False))
        self.btn_run.clicked.connect(lambda: self.runRequested.emit(self.selected_pairs()))
        self.btn_extract.clicked.connect(
            lambda: self.extractRequested.emit(self.selected_pairs(), self.extract_options())
        )
        self.btn_csv.clicked.connect(lambda: self._export("csv"))
        self.btn_html.clicked.connect(lambda: self._export("html"))

    # -- files ----------------------------------------------------------------

    def load_folder(self, folder: str) -> int:
        from PySide6.QtWidgets import QTreeWidgetItem

        from ..event_extract import scan_folder

        self.folder.setText(str(folder))
        self.files.blockSignals(True)
        self.files.clear()
        groups: dict[str, QTreeWidgetItem] = {}
        files = scan_folder(folder)
        for entry in files:
            group = groups.get(entry["folder"])
            if group is None:
                group = QTreeWidgetItem([entry["folder"], "", ""])
                group.setFlags(group.flags() | Qt.ItemFlag.ItemIsAutoTristate
                               | Qt.ItemFlag.ItemIsUserCheckable)
                group.setCheckState(0, Qt.CheckState.Checked)
                self.files.addTopLevelItem(group)
                groups[entry["folder"]] = group
            self._add_item(group, entry)
        self.files.expandAll()
        self.files.blockSignals(False)
        self._update_selection_label()
        return len(files)

    def _add_item(self, group, entry: dict) -> None:
        from PySide6.QtWidgets import QTreeWidgetItem

        item = QTreeWidgetItem([entry["name"], entry["kind"].upper(), f"{entry['size_mb']:.1f}"])
        item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
        item.setCheckState(0, Qt.CheckState.Checked)
        item.setData(0, Qt.ItemDataRole.UserRole, entry["path"])
        item.setToolTip(0, entry["path"])
        group.addChild(item)

    def _add_files(self) -> None:
        from PySide6.QtWidgets import QTreeWidgetItem

        paths, _ = QFileDialog.getOpenFileNames(
            self, "Add pack and MF4 files", "", "Recordings (*.pack *.mf4 *.MF4 *.mdf)"
        )
        if not paths:
            return
        self.files.blockSignals(True)
        for path in paths:
            p = Path(path)
            folder = p.parent.name
            group = next((self.files.topLevelItem(i) for i in range(self.files.topLevelItemCount())
                          if self.files.topLevelItem(i).text(0) == folder), None)
            if group is None:
                group = QTreeWidgetItem([folder, "", ""])
                group.setFlags(group.flags() | Qt.ItemFlag.ItemIsAutoTristate
                               | Qt.ItemFlag.ItemIsUserCheckable)
                group.setCheckState(0, Qt.CheckState.Checked)
                self.files.addTopLevelItem(group)
            self._add_item(group, {
                "path": str(p), "name": p.name,
                "kind": "pack" if p.suffix.lower() == ".pack" else "mf4",
                "size_mb": round(p.stat().st_size / 1048576, 1),
            })
        self.files.expandAll()
        self.files.blockSignals(False)
        self._update_selection_label()

    def _tick_all(self, on: bool) -> None:
        state = Qt.CheckState.Checked if on else Qt.CheckState.Unchecked
        for i in range(self.files.topLevelItemCount()):
            self.files.topLevelItem(i).setCheckState(0, state)

    def selected_paths(self) -> list[str]:
        out = []
        for i in range(self.files.topLevelItemCount()):
            group = self.files.topLevelItem(i)
            for j in range(group.childCount()):
                item = group.child(j)
                if item.checkState(0) == Qt.CheckState.Checked:
                    out.append(str(item.data(0, Qt.ItemDataRole.UserRole)))
        return out

    def selected_pairs(self) -> list:
        from ..event_extract import pair_selection

        return pair_selection(self.selected_paths())

    def set_selection(self, paths) -> None:
        wanted = {str(Path(p)) for p in paths}
        for i in range(self.files.topLevelItemCount()):
            group = self.files.topLevelItem(i)
            for j in range(group.childCount()):
                item = group.child(j)
                on = str(Path(item.data(0, Qt.ItemDataRole.UserRole))) in wanted
                item.setCheckState(0, Qt.CheckState.Checked if on else Qt.CheckState.Unchecked)

    def _update_selection_label(self, *_args) -> None:
        pairs = self.selected_pairs()
        with_mf4 = sum(1 for _p, m in pairs if m)
        self.selection_label.setText(
            f"{len(pairs)} pack(s) ticked · {with_mf4} with an MF4 · "
            f"{len(pairs) - with_mf4} pack-only (camera flags only)"
        )

    def extract_options(self) -> dict:
        return {
            "kinds": [k for k, box in self.kind_boxes.items() if box.isChecked()],
            "camera_flags": self.camera_flags.isChecked(),
            "ground_truth": self.ground_truth.isChecked(),
            "context_s": [-1.0, 1.0] if self.context.isChecked() else [],
        }

    def _choose(self) -> None:
        start = self.folder.text() if Path(self.folder.text()).is_dir() else ""
        folder = QFileDialog.getExistingDirectory(self, "Folder with recordings", start)
        if folder:
            self.load_folder(folder)

    # -- dashboard ------------------------------------------------------------

    def show_rows(self, rows: list[dict]) -> None:
        self.rows = rows
        self.table.setRowCount(len(rows))
        for row, r in enumerate(rows):
            verdict = str(r.get("verdict") or "")
            colour = QColor(getattr(theme, VERDICT_COLOURS.get(verdict, "TEXT"), theme.TEXT))
            values = [r.get(key) for key, _ in kpi.SUMMARY_FIELDS]
            _set_row(self.table, row, values, colour, 1, data=r)
        counts = {
            "runs": len(rows),
            "pass": sum(1 for r in rows if r.get("verdict") == "pass"),
            "fail": sum(1 for r in rows if r.get("verdict") == "fail"),
            "noaeb": sum(1 for r in rows if r.get("verdict") == "no AEB"),
            "mismatch": sum(1 for r in rows if r.get("verdict") == "files do not match"),
        }
        for key, value in counts.items():
            self.card_labels[key].setText(str(value))

    def _open(self, item) -> None:
        data = self.table.item(item.row(), 0).data(Qt.ItemDataRole.UserRole)
        if data:
            self.openRequested.emit(str(data.get("pack") or ""), str(data.get("mf4") or ""))

    def _export(self, kind: str) -> None:
        if not self.rows:
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "Export batch dashboard", f"batch_dashboard.{kind}",
            "CSV (*.csv)" if kind == "csv" else "HTML (*.html)",
        )
        if not path:
            return
        if kind == "csv":
            kpi.write_batch_csv(self.rows, path)
        else:
            kpi.write_batch_html(self.rows, path)


class EventResultsDialog(QWidget):
    """The extracted events with their pictures (also saved as index.html)."""

    openRequested = Signal(str, str, int)

    def __init__(self, manifest: dict, parent=None):
        from PySide6.QtWidgets import QComboBox

        from ..event_extract import COLUMNS

        super().__init__(parent, Qt.WindowType.Window)
        self.setWindowTitle("Event extraction results")
        self.resize(1320, 820)
        self.manifest = manifest
        self.folder = Path(manifest.get("folder", "."))
        rows = manifest.get("rows") or []
        title = QLabel(f"{len(rows)} event row(s) from {len(manifest.get('runs') or [])} recording(s)")
        title.setObjectName("sectionTitle")
        where = QLabel(str(self.folder))
        where.setObjectName("muted")
        where.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.kind = QComboBox()
        self.kind.addItem("All events", "")
        for kind in sorted({str(r.get("kind", "")).split()[0] for r in rows if r.get("kind")}):
            self.kind.addItem(kind, kind)
        self.kind.currentIndexChanged.connect(self._filter)
        open_folder = QPushButton("Open folder")
        open_page = QPushButton("Open results page")
        open_page.setObjectName("primary")
        open_csv = QPushButton("Open CSV")
        for button, target in ((open_folder, self.folder), (open_page, self.folder / "index.html"),
                               (open_csv, self.folder / "events.csv")):
            button.clicked.connect(lambda _c=False, t=target: self._open_path(t))
        top = QHBoxLayout()
        top.addWidget(self.kind)
        top.addStretch(1)
        top.addWidget(open_folder)
        top.addWidget(open_csv)
        top.addWidget(open_page)
        columns = [name for name, _ in COLUMNS if name != "image"]
        self.table = _table(["Picture"] + columns)
        self.table.setIconSize(self._icon_size())
        self.table.verticalHeader().setDefaultSectionSize(self._icon_size().height() + 8)
        for col, (name, meaning) in enumerate([(n, m) for n, m in COLUMNS if n != "image"], 1):
            header = self.table.horizontalHeaderItem(col)
            if header is not None:
                header.setToolTip(meaning)
        self.table.setRowCount(len(rows))
        from PySide6.QtGui import QIcon

        for r, row in enumerate(rows):
            pic = QTableWidgetItem("" if row.get("image") else "no frame")
            image = row.get("image")
            if image:
                pix = QPixmap(str(self.folder / image))
                if not pix.isNull():
                    pic.setIcon(QIcon(pix.scaled(self._icon_size(), Qt.AspectRatioMode.KeepAspectRatio,
                                                 Qt.TransformationMode.SmoothTransformation)))
            pic.setData(Qt.ItemDataRole.UserRole, row)
            self.table.setItem(r, 0, pic)
            for c, name in enumerate(columns, 1):
                value = row.get(name, "")
                item = QTableWidgetItem("" if value is None else str(value))
                if name == "kind":
                    from ..event_extract import KIND_COLOURS

                    item.setForeground(QColor(KIND_COLOURS.get(str(value).split()[0], theme.TEXT)))
                self.table.setItem(r, c, item)
        self.table.setColumnWidth(0, self._icon_size().width() + 12)
        self.table.itemDoubleClicked.connect(self._activate)
        hint = QLabel("Double-click a row to open that recording at the event frame. "
                      "Hover a column header for its meaning.")
        hint.setObjectName("muted")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.addWidget(title)
        lay.addWidget(where)
        lay.addLayout(top)
        lay.addWidget(self.table, 1)
        lay.addWidget(hint)

    @staticmethod
    def _icon_size():
        from PySide6.QtCore import QSize

        return QSize(228, 128)

    def _filter(self, _index: int) -> None:
        wanted = self.kind.currentData() or ""
        for r in range(self.table.rowCount()):
            row = self.table.item(r, 0).data(Qt.ItemDataRole.UserRole) or {}
            self.table.setRowHidden(r, bool(wanted) and str(row.get("kind", "")).split()[0] != wanted)

    def _open_path(self, path) -> None:
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices

        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    def _activate(self, item) -> None:
        row = self.table.item(item.row(), 0).data(Qt.ItemDataRole.UserRole) or {}
        runs = {r["run"]: r for r in self.manifest.get("runs") or []}
        run = runs.get(row.get("run"), {})
        frame = row.get("frame")
        if run.get("pack") and frame not in (None, ""):
            self.openRequested.emit(run["pack"], run.get("mf4") or "", int(frame))


# ---------------------------------------------------------------------------
# panel
# ---------------------------------------------------------------------------


class AnalysisPanel(QWidget):
    frameRequested = Signal(int)
    seekRequested = Signal(float)
    openRunRequested = Signal(str, str)
    openFrameRequested = Signal(str, str, int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.pack = None
        self.mf4 = None
        self.offset = 0.0
        self.sync: dict | None = None
        self.workers: list[Worker] = []
        self.events_result: dict | None = None
        self.lanes_result: dict | None = None
        self.batch_rows: list[dict] = []
        self.compare_result: dict | None = None
        self._batch_cancel = False
        self.tabs = QTabWidget()
        self.events_tab = EventsTab()
        self.lanes_tab = LanesTab()
        self.signs_tab = SignsTab()
        self.signs_result: dict | None = None
        self.compare_tab = CompareTab()
        self.batch_tab = BatchTab()
        self.tabs.addTab(self.events_tab, "Events && delays")
        self.tabs.addTab(self.lanes_tab, "Lanes && LDW")
        self.tabs.addTab(self.signs_tab, "Traffic signs")
        self.tabs.addTab(self.compare_tab, "Compare runs")
        self.tabs.addTab(self.batch_tab, "Batch dashboard")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.tabs)
        self.events_tab.btn_run.clicked.connect(self.analyse_events)
        self.lanes_tab.btn_run.clicked.connect(self.analyse_lanes)
        self.signs_tab.btn_run.clicked.connect(self.analyse_signs)
        self.signs_tab.frameRequested.connect(self.frameRequested)
        self.events_tab.frameRequested.connect(self.frameRequested)
        self.lanes_tab.frameRequested.connect(self.frameRequested)
        self.lanes_tab.seekRequested.connect(self.seekRequested)
        self.compare_tab.pickRequested.connect(self._pick_compare)
        self.batch_tab.runRequested.connect(self.run_batch)
        self.batch_tab.extractRequested.connect(self.extract_events)
        self.batch_tab.btn_results.clicked.connect(self.show_extract_results)
        self.extract_result: dict | None = None
        self.results_window = None
        self.batch_tab.btn_cancel.clicked.connect(self.cancel_batch)
        self.batch_tab.openRequested.connect(self.openRunRequested)
        self.tabs.currentChanged.connect(self._tab_changed)

    # -- context ------------------------------------------------------------

    def set_context(self, pack, mf4, offset: float, sync: dict | None) -> None:
        changed = (pack is not self.pack) or (mf4 is not self.mf4) or abs(float(offset) - self.offset) > 1e-6
        self.pack, self.mf4, self.offset, self.sync = pack, mf4, float(offset or 0.0), sync
        if pack is not None and self.batch_tab.files.topLevelItemCount() == 0:
            try:
                self.batch_tab.load_folder(str(Path(pack.path).parent.parent))
            except OSError:
                pass
        if changed:
            self.events_result = None
            self.lanes_result = None
            self.signs_result = None
            if self.isVisible():
                self._tab_changed(self.tabs.currentIndex())

    def set_frame(self, index: int) -> None:
        if self.pack is None:
            return
        times = self.pack.frame_times()
        if 0 <= index < len(times) and times[index] is not None:
            self.lanes_tab.set_playhead(float(times[index]))

    def showEvent(self, event):  # noqa: N802
        super().showEvent(event)
        self._tab_changed(self.tabs.currentIndex())

    def _tab_changed(self, index: int) -> None:
        widget = self.tabs.widget(index)
        if widget is self.events_tab and self.events_result is None and self.pack is not None:
            self.analyse_events()
        elif widget is self.lanes_tab and self.lanes_result is None and self.pack is not None:
            self.analyse_lanes()
        elif widget is self.signs_tab and self.signs_result is None and self.pack is not None:
            self.analyse_signs()

    def _start(self, fn, done, failed=None) -> Worker:
        worker = Worker(fn, self)
        worker.done.connect(done)
        worker.failed.connect(failed or self._failed)
        worker.finished.connect(lambda w=worker: self.workers.remove(w) if w in self.workers else None)
        self.workers.append(worker)
        worker.start()
        return worker

    def _failed(self, message: str) -> None:
        try:
            self.window().notifications.show_message("error", "Analysis failed", message)
        except (AttributeError, RuntimeError):
            pass

    # -- events & lanes -----------------------------------------------------------

    def analyse_events(self) -> None:
        if self.pack is None:
            return
        pack, mf4, offset = self.pack, self.mf4, self.offset
        criteria = _criteria(self.events_tab.criteria)
        self.events_tab.evidence.setText("Analysing…")

        def job(_worker):
            return kpi.event_kpis(pack, mf4, offset, criteria), (kpi.Signals(mf4) if mf4 else None)

        def done(result):
            self.events_result = result[0]
            self.events_tab.show_result(result[0], result[1])

        self._start(job, done)

    def analyse_lanes(self) -> None:
        if self.pack is None:
            return
        pack, mf4, offset = self.pack, self.mf4, self.offset
        criteria = {"ego_half_width_m": float(self.lanes_tab.half.value())}
        self.lanes_tab.stats.setText("Analysing…")

        def done(result):
            self.lanes_result = result
            self.lanes_tab.show_result(result)

        self._start(lambda _w: kpi.lane_review(pack, mf4, offset, criteria), done)

    def analyse_signs(self) -> None:
        if self.pack is None:
            return
        from ..signs import traffic_sign_review

        pack = self.pack
        self.signs_tab.summary.setText("Analysing…")

        def done(result):
            self.signs_result = result
            self.signs_tab.show_result(result)

        self._start(lambda _w: traffic_sign_review(pack), done)

    # -- compare -------------------------------------------------------------------

    def _pick_compare(self) -> None:
        start = str(Path(self.pack.path).parent.parent) if self.pack is not None else ""
        path, _ = QFileDialog.getOpenFileName(self, "Run B: choose a pack", start, "Pack files (*.pack)")
        if path:
            self.compare_with(path)

    def compare_with(self, pack_path: str, mf4_path: str | None = None) -> None:
        if self.pack is None:
            raise ValueError("open run A first")
        pack_a, mf4_a, sync_a = self.pack, self.mf4, self.sync
        self.compare_tab.status.setText(f"Analysing {Path(pack_path).name}…")

        def job(_worker):
            import numpy as np

            from ..mf4 import MdfRecording
            from ..pack import open_pack

            b_path = Path(pack_path)
            b_mf4_path = mf4_path
            if not b_mf4_path:
                found = [q for q in b_path.parent.iterdir() if q.suffix.lower() in (".mf4", ".mdf")]
                b_mf4_path = str(found[0]) if len(found) == 1 else None
            pack_b = open_pack(b_path)
            mf4_b = MdfRecording(b_mf4_path) if b_mf4_path else None
            a = kpi.run_summary(pack_a, mf4_a, sync=sync_a)
            b = kpi.run_summary(pack_b, mf4_b)
            traces = []
            cameras = []
            for summary, pack, mf4, colour, title in (
                (a, pack_a, mf4_a, theme.ACCENT, "A"), (b, pack_b, mf4_b, "#ff9f1c", "B"),
            ):
                aeb = next((e for e in summary.get("events") or [] if e["kind"] == "AEB"), None)
                name = f"{title}: {summary.get('run')}"
                if aeb is None or mf4 is None:
                    cameras.append((pack, None, name))
                    continue
                start = float(aeb["mf4_start_s"])
                sig = kpi.Signals(mf4)
                speed = sig.speed()
                if speed is not None:
                    ts, vs, _ = speed
                    mask = (ts >= start - 3) & (ts <= start + 4)
                    traces.append({"x": [float(t - start) for t in ts[mask]],
                                   "y": [float(v) for v in vs[mask]],
                                   "name": f"{title} speed", "colour": colour,
                                   "range": (0.0, max(10.0, float(np.max(vs[mask])) if mask.any() else 10.0))})
                cameras.append((pack, float(aeb["pack_time_s"]), name))
            return {"a": a, "b": b, "traces": traces, "cameras": cameras, "mf4_b": mf4_b}

        def done(result):
            self.compare_result = result
            self.compare_tab.status.setText(
                f"A: {result['a'].get('run')} · B: {result['b'].get('run')}"
            )
            self.compare_tab.show_result(result["a"], result["b"], result["traces"], result["cameras"])
            self.tabs.setCurrentWidget(self.compare_tab)

        self._start(job, done, lambda m: (self.compare_tab.status.setText(m), self._failed(m)))

    # -- batch ----------------------------------------------------------------------

    def _busy(self, on: bool) -> None:
        self.batch_tab.progress.setVisible(on)
        self.batch_tab.btn_run.setEnabled(not on)
        self.batch_tab.btn_extract.setEnabled(not on)
        self.batch_tab.btn_cancel.setEnabled(on)
        if on:
            self.batch_tab.progress.setValue(0)

    def run_batch(self, pairs) -> None:
        """KPI dashboard for ``pairs`` [(pack, mf4|None)] or a folder path."""
        if isinstance(pairs, (str, Path)):
            folder = str(pairs)
            if not Path(folder).is_dir():
                raise ValueError(f"not a folder: {folder}")
            self.batch_tab.load_folder(folder)
            pairs = self.batch_tab.selected_pairs()
        if not pairs:
            raise ValueError("tick at least one pack")
        if self.batch_running():
            raise ValueError("a batch is already running")
        self._batch_cancel = False
        self._busy(True)
        self.batch_progress = {"done": 0, "total": len(pairs), "current": "", "task": "dashboard"}

        def job(worker):
            return kpi.batch_analyse(
                list(pairs),
                progress=lambda d, t, n: worker.progress.emit(d, t, n),
                cancelled=lambda: self._batch_cancel,
            )

        def done(rows):
            self.batch_rows = rows
            self.batch_tab.show_rows(rows)
            self._busy(False)

        def failed(message):
            self._busy(False)
            self._failed(message)

        worker = self._start(job, done, failed)
        worker.is_batch = True
        worker.progress.connect(self._batch_progress)

    def extract_events(self, pairs, options: dict | None = None, out_dir: str | None = None) -> str:
        """Extract every event of ``pairs`` into a new folder; returns it."""
        from datetime import datetime

        from ..event_extract import extract_events
        from ..paths import default_export_root

        if not pairs:
            raise ValueError("tick at least one pack")
        if self.batch_running():
            raise ValueError("a batch is already running")
        options = dict(options or {})
        if not options.get("kinds"):
            raise ValueError("tick at least one event kind")
        out = Path(out_dir) if out_dir else (
            default_export_root() / f"events_{datetime.now():%Y-%m-%d_%H-%M-%S}"
        )
        self._batch_cancel = False
        self._busy(True)
        self.batch_progress = {"done": 0, "total": len(pairs), "current": "", "task": "extract",
                               "folder": str(out)}

        def job(worker):
            return extract_events(
                list(pairs), out,
                kinds=options.get("kinds", ("AEB", "FCW", "LDW")),
                camera_flags=bool(options.get("camera_flags", True)),
                ground_truth=bool(options.get("ground_truth", False)),
                context_s=options.get("context_s") or (),
                progress=lambda d, t, n: worker.progress.emit(d, t, n),
                cancelled=lambda: self._batch_cancel,
            )

        def done(manifest):
            self.extract_result = manifest
            self._busy(False)
            self.batch_tab.btn_results.setEnabled(True)
            self.show_extract_results()

        def failed(message):
            self._busy(False)
            self._failed(message)

        worker = self._start(job, done, failed)
        worker.is_batch = True
        worker.progress.connect(self._batch_progress)
        return str(out)

    def show_extract_results(self) -> None:
        if not self.extract_result:
            return
        if self.results_window is not None:
            try:
                self.results_window.close()
            except RuntimeError:
                pass
        self.results_window = EventResultsDialog(self.extract_result, self)
        self.results_window.openRequested.connect(self.openFrameRequested)
        self.results_window.show()
        self.results_window.raise_()

    def _batch_progress(self, done: int, total: int, name: str) -> None:
        self.batch_progress = {**getattr(self, "batch_progress", {}),
                               "done": done, "total": total, "current": name}
        self.batch_tab.progress.setRange(0, max(1, total))
        self.batch_tab.progress.setValue(done)
        self.batch_tab.progress.setFormat(f"{done}/{total}  {name}")

    def cancel_batch(self) -> None:
        self._batch_cancel = True

    def batch_running(self) -> bool:
        return any(getattr(w, "is_batch", False) and w.isRunning() for w in self.workers)

    def stop(self) -> None:
        self._batch_cancel = True
        for worker in list(self.workers):
            worker.wait(15000)
