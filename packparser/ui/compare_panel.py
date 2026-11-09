"""Compare tab: packs, MF4 recordings and code versions side by side."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, QThread, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QSlider,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from . import theme
from .bev import CLASS_COLORS, CLASS_COLORS_B, BevWidget, Scene3D
from .plots_panel import PlotCanvas, SERIES_COLORS
from .widgets import ElidingLabel, OverflowBar, install_full_text_tooltips
from ..plot_data import finite_series


def _fmt(value, unit: str = "") -> str:
    if value is None:
        return "—"
    if isinstance(value, float):
        text = f"{value:.4g}"
    else:
        text = str(value)
    return f"{text} {unit}".strip()


class SpeedPlot(QWidget):
    """Two ego-speed curves over pack time, with event bands and a clear legend."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(170)
        self.result: dict | None = None
        self.setToolTip("Ego speed of pack A and pack B on a shared time axis")

    def set_result(self, result: dict | None) -> None:
        self.result = result
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.fillRect(self.rect(), QColor(theme.PANEL))
        rect = self.rect().adjusted(42, 28, -12, -24)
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
            p.drawText(rect, Qt.AlignmentFlag.AlignCenter, "open a second pack to compare speeds")
            return
        duration = max(times) or 1.0
        top = max(values) or 1.0
        bottom = min(0.0, min(values))
        span = max(1.0, top - bottom)
        font = QFont(self.font())
        font.setPointSizeF(max(7.0, font.pointSizeF() - 1.0))
        p.setFont(font)

        # horizontal and vertical grid
        p.setPen(QPen(QColor(theme.BORDER), 1, Qt.PenStyle.DotLine))
        for ratio in (0.25, 0.5, 0.75):
            y = rect.top() + ratio * rect.height()
            p.drawLine(QPointF(rect.left(), y), QPointF(rect.right(), y))
            x = rect.left() + ratio * rect.width()
            p.drawLine(QPointF(x, rect.top()), QPointF(x, rect.bottom()))
        p.setPen(QColor(theme.MUTED))
        for ratio, value in ((0.0, top), (0.5, (top + bottom) / 2), (1.0, bottom)):
            y = rect.bottom() - ratio * rect.height()
            p.drawText(
                QRectF(0, y - 7, rect.left() - 5, 14),
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                f"{value:.0f}",
            )

        # event windows from both packs, shaded behind the curves
        events = (self.result or {}).get("events") or {}
        for label, source, colour, alpha in (
            ("A", events.get("a"), "#ff5d52", 34),
            ("B", events.get("b"), "#f97316", 22),
        ):
            for kind, windows in (source or {}).items():
                for window in windows:
                    if isinstance(window, dict):
                        start = float(window.get("start", 0.0) or 0.0)
                        end = float(window.get("end", start) or start)
                    elif isinstance(window, (list, tuple)) and window:
                        start = float(window[0])
                        end = float(window[1]) if len(window) > 1 else start
                    else:
                        continue
                    x0 = rect.left() + max(0.0, start) / duration * rect.width()
                    x1 = rect.left() + min(duration, end) / duration * rect.width()
                    band = QColor(colour)
                    band.setAlpha(alpha)
                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(band)
                    p.drawRect(QRectF(x0, rect.top(), max(1.0, x1 - x0), rect.height()))

        for name, source, colour, pen_style in (
            ("A", a, "#4f9cf9", Qt.PenStyle.SolidLine),
            ("B", b, "#f97316", Qt.PenStyle.DashLine),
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
                p.setPen(QPen(QColor(colour), 2.0, pen_style))
                p.drawPolyline(QPolygonF(points))
            p.setPen(QColor(colour))
            label = f"{name}: {Path(str(source.get('name', ''))).name or 'recording'}"
            p.drawText(QPointF(rect.left() + 4, 12 + (10 if name == "A" else 24)), label)

        p.setPen(QColor(theme.MUTED))
        p.drawText(QPointF(rect.left(), rect.bottom() + 15), "0 s")
        p.drawText(QPointF(rect.right() - 44, rect.bottom() + 15), f"{duration:.1f} s")
        p.drawText(QPointF(rect.right() - 54, 12), f"max {top:.0f} km/h")


class _Worker(QThread):
    """Run a potentially slow code comparison without freezing the viewer."""

    done = Signal(object)
    failed = Signal(str)

    def __init__(self, fn, parent=None):
        super().__init__(parent)
        self._fn = fn

    def run(self) -> None:  # noqa: D401
        try:
            self.done.emit(self._fn())
        except Exception as exc:  # noqa: BLE001
            self.failed.emit(f"{type(exc).__name__}: {exc}")


class ComparePanel(QWidget):
    """Compare packs, MF4 recordings and code versions.

    The pack table is the original side-by-side speed/object diff.  MF4 adds a
    second recording with duration, channel coverage and event counts.  Code
    compares two versions of the connected project without asking for the token
    again.  A small inventory tab always says which datasets are actually
    present, so missing data is never mistaken for a zero result.
    """

    openRequested = Signal()
    mf4Requested = Signal()
    codeRequested = Signal()
    busyChanged = Signal(bool, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.pack_a = None
        self.pack_b = None
        self.mf4_a = None
        self.mf4_b = None
        self.code_a = None
        self.result: dict | None = None
        self.mf4_result: dict | None = None
        self.code_result: dict | None = None
        self._worker: _Worker | None = None

        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        self.tabs.addTab(self._build_pack_tab(), "Packs")
        self.tabs.addTab(self._build_mf4_tab(), "MF4")
        self.tabs.addTab(self._build_scene_tab(), "3D / BEV")
        self.tabs.addTab(self._build_code_tab(), "Code")
        self.tabs.addTab(self._build_data_tab(), "Data")
        self.tabs.setToolTip(
            "Compare packs, MF4 recordings, a side-by-side BEV/3D scene and code "
            "versions; the Data tab shows which datasets are missing instead of "
            "guessing."
        )

        lay = QVBoxLayout(self)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.setSpacing(6)
        lay.addWidget(self.tabs, 1)
        self._refresh()

    # -- construction -------------------------------------------------------

    def _new_table(self, headers: list[str]) -> QTableWidget:
        table = QTableWidget(0, len(headers))
        table.setHorizontalHeaderLabels(headers)
        table.verticalHeader().setVisible(False)
        table.setAlternatingRowColors(True)
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for column in range(1, len(headers)):
            table.horizontalHeader().setSectionResizeMode(
                column, QHeaderView.ResizeMode.ResizeToContents
            )
        install_full_text_tooltips(table)
        return table

    def _build_pack_tab(self) -> QWidget:
        self.pack_tab = QWidget()
        self.lbl_a = ElidingLabel("A: no pack")
        self.lbl_b = ElidingLabel("B: no pack")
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
        self.btn_csv.setToolTip("Write the pack metric table to CSV")
        self.btn_csv.clicked.connect(self.save_csv)

        self.compare_controls = OverflowBar(spacing=6)
        self.compare_controls.addWidget(self.btn_open, priority=50)
        self.compare_controls.addWidget(self.btn_clear, priority=40)
        self.compare_controls.addWidget(self.btn_csv, priority=40)

        bar = QHBoxLayout()
        bar.addWidget(self.lbl_a, 1)
        bar.addWidget(self.lbl_b, 1)
        bar.addWidget(self.compare_controls, 0)

        self.plot = SpeedPlot()
        self.table = self._new_table(["metric", "A", "B", "A − B"])
        self.table.setToolTip("Pack metric comparison; the last column is A minus B")
        self.lbl_events = QLabel("")
        self.lbl_events.setObjectName("muted")
        self.lbl_events.setWordWrap(True)
        self.lbl_events.setAlignment(Qt.AlignmentFlag.AlignCenter)

        lay = QVBoxLayout(self.pack_tab)
        lay.setContentsMargins(4, 4, 4, 4)
        lay.setSpacing(6)
        lay.addLayout(bar)
        lay.addWidget(self.plot)
        lay.addWidget(self.table, 1)
        lay.addWidget(self.lbl_events)
        return self.pack_tab

    def _build_mf4_tab(self) -> QWidget:
        self.mf4_tab = QWidget()
        self.mf4_lbl_a = QLabel("A: no MF4")
        self.mf4_lbl_b = QLabel("B: no MF4")
        for label in (self.mf4_lbl_a, self.mf4_lbl_b):
            label.setObjectName("muted")
        self.mf4_lbl_a.setToolTip("The MF4 currently attached to the viewer")
        self.mf4_lbl_b.setToolTip("A second MF4 recording to compare against it")
        self.btn_mf4_open = QPushButton("Open MF4 B…")
        self.btn_mf4_open.setToolTip("Choose a second MF4 recording to compare")
        self.btn_mf4_open.clicked.connect(self.mf4Requested)
        self.btn_mf4_clear = QPushButton("Clear")
        self.btn_mf4_clear.clicked.connect(lambda: self.set_mf4_b(None))

        bar = QHBoxLayout()
        bar.addWidget(self.mf4_lbl_a, 1)
        bar.addWidget(self.mf4_lbl_b, 1)
        bar.addWidget(self.btn_mf4_open)
        bar.addWidget(self.btn_mf4_clear)

        self.mf4_plot_signal = QComboBox()
        self.mf4_plot_signal.setMinimumWidth(260)
        self.mf4_plot_signal.setToolTip(
            "Choose a channel that both recordings contain, then overlay A and B"
        )
        self.btn_mf4_plot = QPushButton("Plot A / B")
        self.btn_mf4_plot.setObjectName("primary")
        self.btn_mf4_plot.setToolTip(
            "Plot the selected shared MF4 channel on one time axis"
        )
        self.btn_mf4_plot.clicked.connect(self._plot_mf4_signal)
        self.btn_mf4_plot.setEnabled(False)
        plot_bar = QHBoxLayout()
        plot_bar.setContentsMargins(0, 0, 0, 0)
        plot_bar.addWidget(QLabel("Shared channel:"))
        plot_bar.addWidget(self.mf4_plot_signal, 1)
        plot_bar.addWidget(self.btn_mf4_plot)

        self.mf4_plot = PlotCanvas()
        self.mf4_plot.setMinimumHeight(210)
        self.mf4_plot.setToolTip("MF4 A/B overlay; the same wheel/zoom/seek controls apply")

        self.mf4_table = self._new_table(["metric", "A", "B", "A − B"])
        self.mf4_note = QLabel("")
        self.mf4_note.setObjectName("muted")
        self.mf4_note.setWordWrap(True)

        lay = QVBoxLayout(self.mf4_tab)
        lay.setContentsMargins(4, 4, 4, 4)
        lay.setSpacing(6)
        lay.addLayout(bar)
        lay.addLayout(plot_bar)
        lay.addWidget(self.mf4_plot, 1)
        lay.addWidget(self.mf4_table, 1)
        lay.addWidget(self.mf4_note)
        return self.mf4_tab

    def _build_scene_tab(self) -> QWidget:
        self.scene_tab = QWidget()
        self.scene_lbl_a = ElidingLabel("A: no pack")
        self.scene_lbl_b = ElidingLabel("B: no pack")
        for label in (self.scene_lbl_a, self.scene_lbl_b):
            label.setObjectName("muted")
        self.btn_scene_open = QPushButton("Open pack B…")
        self.btn_scene_open.setObjectName("toolbar")
        self.btn_scene_open.setToolTip("Open the second pack for the A/B scene")
        self.btn_scene_open.clicked.connect(self.openRequested)
        self.btn_scene_clear = QPushButton("Clear B")
        self.btn_scene_clear.setObjectName("toolbar")
        self.btn_scene_clear.setToolTip("Remove pack B from the scene")
        self.btn_scene_clear.clicked.connect(lambda: self.set_compare_pack(None))

        self.scene_time = QLabel("shared relative time")
        self.scene_time.setObjectName("muted")
        self.scene_slider = QSlider(Qt.Orientation.Horizontal)
        self.scene_slider.setRange(0, 0)
        self.scene_slider.setToolTip(
            "Move both scenes to the same relative point in their recordings"
        )
        self.scene_slider.valueChanged.connect(self._update_scene)
        self.scene_note = QLabel(
            "A uses blue/cyan, B uses orange/rose. The slider keeps both scenes at "
            "the same relative time; missing data is shown as an empty scene, not "
            "as a zero result."
        )
        self.scene_note.setObjectName("muted")
        self.scene_note.setWordWrap(True)

        self.scene_bev_a = BevWidget(
            palette=CLASS_COLORS, accent="#4f9cf9", view_label="A"
        )
        self.scene_bev_b = BevWidget(
            palette=CLASS_COLORS_B, accent="#f97316", view_label="B"
        )
        self.scene_3d_a = Scene3D(
            palette=CLASS_COLORS, accent="#4f9cf9", view_label="A"
        )
        self.scene_3d_b = Scene3D(
            palette=CLASS_COLORS_B, accent="#f97316", view_label="B"
        )

        bev_page = QWidget()
        bev_row = QHBoxLayout(bev_page)
        bev_row.setContentsMargins(0, 0, 0, 0)
        bev_row.setSpacing(6)
        bev_row.addWidget(self.scene_bev_a, 1)
        bev_row.addWidget(self.scene_bev_b, 1)

        three_page = QWidget()
        three_row = QHBoxLayout(three_page)
        three_row.setContentsMargins(0, 0, 0, 0)
        three_row.setSpacing(6)
        three_row.addWidget(self.scene_3d_a, 1)
        three_row.addWidget(self.scene_3d_b, 1)

        self.scene_tabs = QTabWidget()
        self.scene_tabs.setDocumentMode(True)
        self.scene_tabs.addTab(bev_page, "BEV A / B")
        self.scene_tabs.addTab(three_page, "3D A / B")
        self.scene_tabs.setToolTip(
            "Side-by-side bird's-eye and 3D scenes at the same relative time"
        )

        self.scene_controls = OverflowBar(spacing=6)
        self.scene_controls.addWidget(self.btn_scene_open, priority=50)
        self.scene_controls.addWidget(self.btn_scene_clear, priority=40)

        bar = QHBoxLayout()
        bar.addWidget(self.scene_lbl_a, 1)
        bar.addWidget(self.scene_lbl_b, 1)
        bar.addWidget(self.scene_controls, 0)

        slider_row = QHBoxLayout()
        slider_row.setContentsMargins(0, 0, 0, 0)
        slider_row.addWidget(QLabel("Time"))
        slider_row.addWidget(self.scene_slider, 1)
        slider_row.addWidget(self.scene_time)

        lay = QVBoxLayout(self.scene_tab)
        lay.setContentsMargins(4, 4, 4, 4)
        lay.setSpacing(6)
        lay.addLayout(bar)
        lay.addLayout(slider_row)
        lay.addWidget(self.scene_tabs, 1)
        lay.addWidget(self.scene_note)
        return self.scene_tab

    def _build_code_tab(self) -> QWidget:
        self.code_tab = QWidget()
        self.code_lbl = QLabel("A: no code")
        self.code_lbl.setObjectName("muted")
        self.code_lbl.setToolTip("The code project connected in the Code tab")
        self.code_kind = QComboBox()
        self.code_kind.addItems(["AEB", "FCW", "LDW"])
        self.code_kind.setToolTip("Which safety function to compare")
        self.code_version = QComboBox()
        self.code_version.setEditable(True)
        self.code_version.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.code_version.setMinimumContentsLength(22)
        self.code_version.setMinimumWidth(220)
        self.code_version.setToolTip(
            "Version B of the connected project: any branch, tag or commit hash"
        )
        self.code_version.currentIndexChanged.connect(
            lambda *_: self._refresh_inventory()
        )
        self.code_version.editTextChanged.connect(
            lambda *_: self._refresh_inventory()
        )
        self.btn_code_compare = QPushButton("Compare versions")
        self.btn_code_compare.setObjectName("primary")
        self.btn_code_compare.setToolTip(
            "Read version A and B and compare their trigger/inhibit evidence"
        )
        self.btn_code_compare.clicked.connect(self._compare_code)
        self.btn_code_compare.setEnabled(False)
        self.btn_code_connect = QPushButton("Open Code tab")
        self.btn_code_connect.setToolTip(
            "Connect a local checkout or GitLab project in the Code tab first"
        )
        self.btn_code_connect.clicked.connect(self.codeRequested)

        bar = QHBoxLayout()
        bar.addWidget(self.code_lbl, 1)
        bar.addWidget(self.code_kind)
        bar.addWidget(self.code_version, 1)
        bar.addWidget(self.btn_code_compare)
        bar.addWidget(self.btn_code_connect)

        self.code_table = self._new_table(["metric", "A", "B"])
        self.code_note = QLabel("")
        self.code_note.setObjectName("muted")
        self.code_note.setWordWrap(True)
        self.code_note.setTextFormat(Qt.TextFormat.RichText)

        lay = QVBoxLayout(self.code_tab)
        lay.setContentsMargins(4, 4, 4, 4)
        lay.setSpacing(6)
        lay.addLayout(bar)
        lay.addWidget(self.code_table, 1)
        lay.addWidget(self.code_note)
        return self.code_tab

    def _build_data_tab(self) -> QWidget:
        self.data_tab = QWidget()
        self.data_table = self._new_table(["data", "A", "B"])
        self.data_table.horizontalHeader().setSectionResizeMode(
            0, QHeaderView.ResizeMode.ResizeToContents
        )
        self.data_table.horizontalHeader().setSectionResizeMode(
            1, QHeaderView.ResizeMode.Stretch
        )
        self.data_table.horizontalHeader().setSectionResizeMode(
            2, QHeaderView.ResizeMode.Stretch
        )
        self.data_note = QLabel(
            "Everything available is compared. A missing dataset is shown as — "
            "and is never treated as a zero result."
        )
        self.data_note.setObjectName("muted")
        self.data_note.setWordWrap(True)

        lay = QVBoxLayout(self.data_tab)
        lay.setContentsMargins(4, 4, 4, 4)
        lay.setSpacing(6)
        lay.addWidget(self.data_table, 1)
        lay.addWidget(self.data_note)
        return self.data_tab

    # -- data ---------------------------------------------------------------

    def set_pack(self, pack) -> None:
        self.pack_a = pack
        self.lbl_a.setText(
            f"A: {Path(pack.path).name}" if pack is not None else "A: no pack"
        )
        self.scene_lbl_a.setText(
            f"A: {Path(pack.path).name}" if pack is not None else "A: no pack"
        )
        self._refresh_pack()
        self._refresh_scene()
        self._refresh_inventory()

    def set_compare_pack(self, pack) -> None:
        self.pack_b = pack
        self.lbl_b.setText(
            f"B: {Path(pack.path).name}" if pack is not None else "B: no pack"
        )
        self.scene_lbl_b.setText(
            f"B: {Path(pack.path).name}" if pack is not None else "B: no pack"
        )
        self._refresh_pack()
        self._refresh_scene()
        self._refresh_inventory()

    def _refresh_scene(self) -> None:
        self.scene_lbl_a.setText(
            f"A: {Path(self.pack_a.path).name}"
            if self.pack_a is not None else "A: no pack"
        )
        self.scene_lbl_b.setText(
            f"B: {Path(self.pack_b.path).name}"
            if self.pack_b is not None else "B: no pack"
        )
        counts = [
            len(getattr(pack, "frames", []) or [])
            for pack in (self.pack_a, self.pack_b)
            if pack is not None
        ]
        maximum = max(counts) if counts else 0
        self.scene_slider.blockSignals(True)
        self.scene_slider.setRange(0, max(0, maximum - 1))
        self.scene_slider.setValue(min(self.scene_slider.value(), max(0, maximum - 1)))
        self.scene_slider.blockSignals(False)
        self._update_scene(self.scene_slider.value())

    def _update_scene(self, index: int) -> None:
        counts = [
            len(getattr(pack, "frames", []) or [])
            for pack in (self.pack_a, self.pack_b)
            if pack is not None
        ]
        maximum = max(counts) if counts else 0
        if maximum <= 0:
            for widget in (
                self.scene_bev_a, self.scene_bev_b, self.scene_3d_a, self.scene_3d_b,
            ):
                widget.clear()
            self.scene_time.setText("no pack")
            return
        ratio = max(0.0, min(1.0, float(index) / max(1, maximum - 1)))
        parts: list[str] = []
        for tag, pack, views in (
            ("A", self.pack_a, (self.scene_bev_a, self.scene_3d_a)),
            ("B", self.pack_b, (self.scene_bev_b, self.scene_3d_b)),
        ):
            if pack is None or not getattr(pack, "frames", None):
                for widget in views:
                    widget.clear()
                parts.append(f"{tag} —")
                continue
            frame_count = len(pack.frames)
            frame = min(frame_count - 1, round(ratio * max(0, frame_count - 1)))
            try:
                boxes = pack.objects_at(frame)
                lanes = pack.lanes_at(frame)
                ego = pack.ego_at(frame) or {}
                active = pack.events_at(frame) or {}
            except Exception:  # noqa: BLE001 - a bad channel must not blank both scenes
                boxes, lanes, ego, active = [], [], {}, {}
            times = pack.frame_times()
            stamp = times[frame] if 0 <= frame < len(times) else None
            note = f"{tag} · {Path(pack.path).name} · frame {frame}"
            for widget in views:
                widget.set_scene(
                    boxes, stamp, note=note, lanes=lanes, ego=ego, active=active
                )
            if stamp is None:
                parts.append(f"{tag} frame {frame}")
            else:
                parts.append(f"{tag} frame {frame} · {float(stamp):.2f} s")
        self.scene_time.setText("   |   ".join(parts))

    def set_mf4(self, mf4) -> None:
        self.mf4_a = mf4
        self.mf4_lbl_a.setText(
            f"A: {Path(mf4.path).name}" if mf4 is not None else "A: no MF4"
        )
        self._refresh_mf4()
        self._refresh_inventory()

    def set_mf4_b(self, mf4) -> None:
        self.mf4_b = mf4
        self.mf4_lbl_b.setText(
            f"B: {Path(mf4.path).name}" if mf4 is not None else "B: no MF4"
        )
        self._refresh_mf4()
        self._refresh_inventory()

    def set_code(self, project) -> None:
        self.code_a = project
        self.code_lbl.setText(
            f"A: {project.display_name}" if project is not None else "A: no code"
        )
        self.code_version.blockSignals(True)
        self.code_version.clear()
        if project is not None:
            try:
                versions = project.versions(limit=120)
            except Exception:  # noqa: BLE001 - listing is optional
                versions = []
            current = getattr(project, "ref", "") or ""
            for version in versions:
                ref = str(getattr(version, "ref", "") or getattr(version, "commit", ""))
                label = str(getattr(version, "label", "") or ref or "working tree")
                self.code_version.addItem(label, ref)
                if ref and ref == current:
                    self.code_version.setCurrentIndex(self.code_version.count() - 1)
        self.code_version.blockSignals(False)
        self.code_result = None
        self.code_table.setRowCount(0)
        self.code_note.clear()
        enabled = project is not None
        self.btn_code_compare.setEnabled(enabled)
        self.btn_code_connect.setEnabled(not enabled)
        self._refresh_inventory()

    def _compare_code(self) -> None:
        project = self.code_a
        if project is None:
            self.code_note.setText(
                "<span style='color:#e3b341'>Connect code in the Code tab first.</span>"
            )
            return
        if self._worker is not None:
            return
        ref = self.code_version.currentData()
        if not ref:
            ref = self.code_version.currentText().strip()
        current = str(getattr(project, "ref", "") or "")
        if not ref:
            self.code_note.setText(
                "<span style='color:#e3b341'>Choose version B (a branch, tag or "
                "commit).</span>"
            )
            return
        if current and ref == current:
            self.code_note.setText(
                "<span style='color:#e3b341'>Version B is the same as version A; "
                "choose a different branch, tag or commit.</span>"
            )
            return
        kind = self.code_kind.currentText().strip() or "AEB"
        mf4 = self.mf4_a
        start = end = None
        if mf4 is not None:
            try:
                events = [
                    event for event in mf4.detect_events((kind,))
                    if str(getattr(event, "kind", "")).upper() == kind
                ]
                if events:
                    start = float(getattr(events[0], "start", 0.0) or 0.0)
                    end = float(getattr(events[0], "end", 0.0) or 0.0)
            except Exception:  # noqa: BLE001
                start = end = None

        def work():
            other = project.with_ref(ref)
            evidence_a = project.evidence(kind, mf4, start, end)
            evidence_b = other.evidence(kind, mf4, start, end)
            return {
                "kind": kind,
                "a": evidence_a,
                "b": evidence_b,
                "b_source": other.to_dict(),
            }

        self._start_worker(
            work,
            self._on_code_compared,
            self._on_code_failed,
            "Comparing code versions...",
        )

    def _start_worker(self, fn, on_done, on_failed, message: str) -> None:
        worker = _Worker(fn, self)
        worker.done.connect(on_done)
        worker.failed.connect(on_failed)
        worker.finished.connect(self._worker_finished)
        self._worker = worker
        self.busyChanged.emit(True, message)
        worker.start()

    def _worker_finished(self) -> None:
        worker = self._worker
        self._worker = None
        if worker is not None:
            worker.deleteLater()
        self.busyChanged.emit(False, "")

    def _on_code_compared(self, result) -> None:
        self.code_result = result
        from ..compare import code_evidence_rows

        rows = code_evidence_rows(result.get("a") or {}, result.get("b") or {})
        self._fill_table(self.code_table, rows, delta=False)
        conclusion_a = (result.get("a") or {}).get("conclusion") or {}
        conclusion_b = (result.get("b") or {}).get("conclusion") or {}
        self.code_note.setText(
            f"<p style='margin:2px 0'><b>A:</b> "
            f"{_escape(conclusion_a.get('headline') or 'Not enough data to conclude.')}"
            f"</p><p style='margin:2px 0'><b>B:</b> "
            f"{_escape(conclusion_b.get('headline') or 'Not enough data to conclude.')}"
            f"</p>"
        )
        self._refresh_inventory()

    def _on_code_failed(self, message: str) -> None:
        self.code_note.setText(
            f"<span style='color:#ff7b72'>Code comparison failed: {_escape(message)}</span>"
        )

    def _fill_table(self, table: QTableWidget, rows: list[dict], delta: bool = True) -> None:
        table.setRowCount(len(rows))
        for row, entry in enumerate(rows):
            unit = entry.get("unit", "")
            values = [
                entry.get("metric", ""),
                _fmt(entry.get("a"), unit),
                _fmt(entry.get("b"), unit),
            ]
            if delta:
                values.append(_fmt(entry.get("delta"), unit))
            for column, value in enumerate(values):
                item = QTableWidgetItem(str(value))
                if column:
                    item.setTextAlignment(
                        Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
                    )
                if delta and column == 3 and entry.get("delta") not in (None, 0):
                    item.setForeground(
                        QColor("#e3b341" if entry["delta"] > 0 else "#4f9cf9")
                    )
                table.setItem(row, column, item)

    def _refresh(self) -> None:
        self._refresh_pack()
        self._refresh_mf4()
        self._refresh_scene()
        self._refresh_inventory()

    def _refresh_pack(self) -> None:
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
        self._fill_table(self.table, self.result["rows"])
        self.plot.set_result(self.result)
        events_a = self.result["events"]["a"]
        events_b = self.result["events"]["b"]
        self.lbl_events.setText(
            "events  A: "
            + ", ".join(f"{k} {len(v)}" for k, v in events_a.items())
            + "   ·   B: "
            + ", ".join(f"{k} {len(v)}" for k, v in events_b.items())
        )

    def _refresh_mf4(self) -> None:
        self.mf4_table.setRowCount(0)
        self.mf4_result = None
        self.mf4_plot.set_series([])
        self.mf4_plot_signal.clear()
        self.btn_mf4_plot.setEnabled(False)
        if self.mf4_a is None:
            self.mf4_note.setText("Load an MF4 to compare recordings.")
            return
        if self.mf4_b is None:
            self.mf4_note.setText(
                "Open a second MF4 to compare duration, channel coverage and "
                "AEB/FCW/LDW events."
            )
            return
        try:
            from ..compare import compare_mf4

            self.mf4_result = compare_mf4(self.mf4_a, self.mf4_b)
        except Exception as exc:  # noqa: BLE001
            self.mf4_note.setText(f"MF4 comparison failed: {exc}")
            return
        self._fill_table(self.mf4_table, self.mf4_result["rows"])
        stats_a = self.mf4_result["a"]
        stats_b = self.mf4_result["b"]
        common = self.mf4_result.get("common") or []
        self.mf4_plot_signal.blockSignals(True)
        self.mf4_plot_signal.clear()
        for name in common:
            self.mf4_plot_signal.addItem(name, name)
            self.mf4_plot_signal.setItemData(
                self.mf4_plot_signal.count() - 1, name, Qt.ItemDataRole.ToolTipRole
            )
        preferred = self._preferred_signal(common)
        if preferred:
            index = self.mf4_plot_signal.findData(preferred)
            if index >= 0:
                self.mf4_plot_signal.setCurrentIndex(index)
        self.mf4_plot_signal.blockSignals(False)
        self.btn_mf4_plot.setEnabled(bool(common))
        self.mf4_plot.set_series([])
        self.mf4_note.setText(
            f"common channel names: {len(common)}   ·   "
            f"only A: {len(self.mf4_result['only_a'])}   ·   "
            f"only B: {len(self.mf4_result['only_b'])}   ·   "
            f"A events: {stats_a.get('event_count', 0)}   ·   "
            f"B events: {stats_b.get('event_count', 0)}"
        )

    @staticmethod
    def _preferred_signal(names: list[str]) -> str:
        preferred = (
            "sm_req_ego_motion.velocity.x.value",
            "sm_req_ego_motion.velocity.x",
            "sm_req_can_in_chassis.veh_spd",
            "sm_req_ego_motion.angular_velocity.z.value",
            "sm_req_ego_motion.acceleration.x.value",
        )
        for name in preferred:
            if name in names:
                return name
        for needle in ("velocity.x", "veh_spd", "speed", "yaw_rate", "acceleration.x"):
            for name in names:
                if needle in name:
                    return name
        return names[0] if names else ""

    def _plot_mf4_signal(self) -> None:
        name = self.mf4_plot_signal.currentData() or self.mf4_plot_signal.currentText()
        if self.mf4_a is None or self.mf4_b is None or not name:
            self.mf4_note.setText("Load both MF4 recordings and choose a shared channel.")
            return
        series: list[dict] = []
        for label, mf4, colour in (
            ("A", self.mf4_a, SERIES_COLORS[0]),
            ("B", self.mf4_b, "#f97316"),
        ):
            try:
                ts, samples = mf4.signal(str(name))
                times, values = finite_series(ts, samples)
                unit = mf4.unit(str(name)) or ""
            except Exception as exc:  # noqa: BLE001
                self.mf4_note.setText(f"Could not read {name} from {label}: {exc}")
                continue
            if not times:
                continue
            series.append({
                "label": f"{label} · {name}",
                "unit": unit,
                "times": times,
                "values": values,
                "color": colour,
                "source": "mf4",
            })
        self.mf4_plot.set_series(series)
        if not series:
            self.mf4_note.setText(f"No finite samples for {name} in either recording.")
        else:
            self.mf4_note.setText(
                f"Plotted {name} for {', '.join(item['label'][0] for item in series)}. "
                "Wheel zooms, double-click resets, click seeks."
            )

    def _refresh_inventory(self) -> None:
        rows = [
            ("Pack", _file_name(self.pack_a), _file_name(self.pack_b)),
            ("MF4", _file_name(self.mf4_a), _file_name(self.mf4_b)),
            (
                "Code",
                getattr(self.code_a, "display_name", "") if self.code_a else "",
                (
                    self.code_version.currentText().strip()
                    if self.code_a is not None else ""
                ),
            ),
        ]
        self.data_table.setRowCount(len(rows))
        for index, values in enumerate(rows):
            for column, value in enumerate(values):
                item = QTableWidgetItem(str(value or "—"))
                item.setToolTip(str(value or "not available"))
                self.data_table.setItem(index, column, item)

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

    # -- lifecycle ----------------------------------------------------------

    def stop(self) -> None:
        worker = self._worker
        if worker is None or not worker.isRunning():
            return
        worker.requestInterruption()
        if not worker.wait(5000):
            worker.terminate()
            worker.wait(1000)


def _file_name(value) -> str:
    if value is None:
        return ""
    try:
        return Path(getattr(value, "path", "")).name
    except Exception:  # noqa: BLE001
        return ""


def _escape(value) -> str:
    from html import escape

    return escape(str(value or ""))
