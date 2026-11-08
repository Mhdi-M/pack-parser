"""Compare tab: packs, MF4 recordings and code versions side by side."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QPointF, QThread, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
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
        self.tabs.addTab(self._build_code_tab(), "Code")
        self.tabs.addTab(self._build_data_tab(), "Data")
        self.tabs.setToolTip(
            "Compare packs, MF4 recordings and code versions; the Data tab shows "
            "which datasets are missing instead of guessing."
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
        return table

    def _build_pack_tab(self) -> QWidget:
        self.pack_tab = QWidget()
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
        self.btn_csv.setToolTip("Write the pack metric table to CSV")
        self.btn_csv.clicked.connect(self.save_csv)

        bar = QHBoxLayout()
        bar.addWidget(self.lbl_a, 1)
        bar.addWidget(self.lbl_b, 1)
        bar.addWidget(self.btn_open)
        bar.addWidget(self.btn_clear)
        bar.addWidget(self.btn_csv)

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

        self.mf4_table = self._new_table(["metric", "A", "B", "A − B"])
        self.mf4_note = QLabel("")
        self.mf4_note.setObjectName("muted")
        self.mf4_note.setWordWrap(True)

        lay = QVBoxLayout(self.mf4_tab)
        lay.setContentsMargins(4, 4, 4, 4)
        lay.setSpacing(6)
        lay.addLayout(bar)
        lay.addWidget(self.mf4_table, 1)
        lay.addWidget(self.mf4_note)
        return self.mf4_tab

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
        self._refresh_pack()
        self._refresh_inventory()

    def set_compare_pack(self, pack) -> None:
        self.pack_b = pack
        self.lbl_b.setText(
            f"B: {Path(pack.path).name}" if pack is not None else "B: no pack"
        )
        self._refresh_pack()
        self._refresh_inventory()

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
        self.mf4_note.setText(
            f"common channel names: {len(self.mf4_result['common'])}   ·   "
            f"only A: {len(self.mf4_result['only_a'])}   ·   "
            f"only B: {len(self.mf4_result['only_b'])}   ·   "
            f"A events: {stats_a.get('event_count', 0)}   ·   "
            f"B events: {stats_b.get('event_count', 0)}"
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
