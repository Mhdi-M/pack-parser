"""Bottom dock, Events tab: detect AEB/FCW/LDW and export frame folders."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QDoubleSpinBox,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QProgressBar,
    QPushButton,
    QRadioButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..mf4 import Event, MdfRecording
from ..pack import Pack


class EventsPanel(QWidget):
    loadRequested = Signal()
    detectRequested = Signal(list)          # kinds
    exportRequested = Signal(dict)          # options
    frameActivated = Signal(int)
    offsetEdited = Signal(float)
    centerRequested = Signal()
    alignFrameRequested = Signal(float)     # MF4 time to give the current frame

    def __init__(self, parent=None):
        super().__init__(parent)
        self.pack: Pack | None = None
        self.recording: MdfRecording | None = None
        self.events: list[Event] = []
        self._frames: dict[int, int] = {}
        self._offset = 0.0

        # -- header row ----------------------------------------------------
        self.btn_load = QPushButton("Load MF4...")
        self.btn_load.setObjectName("primary")
        self.btn_load.setToolTip(
            "Attach the .MF4 measurement recorded next to this pack; events and "
            "signal values come from it."
        )
        self.btn_load.clicked.connect(self.loadRequested)
        self.lbl_file = QLabel("no MF4 loaded — load one to detect and export events")
        self.lbl_file.setObjectName("muted")
        self.lbl_file.setWordWrap(True)
        self.lbl_file.setMinimumWidth(0)

        self.spin_offset = QDoubleSpinBox()
        self.spin_offset.setRange(0.0, 10000.0)
        self.spin_offset.setDecimals(2)
        self.spin_offset.setSingleStep(0.1)
        self.spin_offset.setSuffix(" s")
        self.spin_offset.setFixedWidth(110)
        self.spin_offset.setToolTip(
            "MF4 time that corresponds to pack frame 0.\n"
            "Increase it to move the MF4 window earlier in the pack."
        )
        self.spin_offset.valueChanged.connect(self._offset_edited)
        btn_center = QPushButton("Center events")
        btn_center.setToolTip("Put the first detected event in the middle of the pack")
        btn_center.clicked.connect(self.centerRequested)

        self.spin_align = QDoubleSpinBox()
        self.spin_align.setRange(0.0, 10000.0)
        self.spin_align.setDecimals(2)
        self.spin_align.setSuffix(" s")
        self.spin_align.setFixedWidth(100)
        self.spin_align.setToolTip(
            "MF4 time shown on the currently selected frame; press Align to apply."
        )
        btn_align = QPushButton("Align to frame")
        btn_align.setToolTip(
            "Make the MF4 time in the box line up with the frame selected in the viewer"
        )
        btn_align.clicked.connect(lambda: self.alignFrameRequested.emit(self.spin_align.value()))

        # -- detection row -------------------------------------------------
        self.kind_boxes: dict[str, QCheckBox] = {}
        kinds_row = QHBoxLayout()
        kinds_row.setSpacing(6)
        kinds_row.addWidget(QLabel("events:"))
        for kind in ("AEB", "FCW", "LDW"):
            box = QCheckBox(kind)
            box.setChecked(True)
            box.setToolTip(
                f"Detect {kind} windows from the MF4 safety-decision signals "
                f"(not from camera status flags)"
            )
            self.kind_boxes[kind] = box
            kinds_row.addWidget(box)
        self.btn_detect = QPushButton("Detect")
        self.btn_detect.setToolTip(
            "Find interventions in the MF4 decision signals; each row is one window"
        )
        self.btn_detect.clicked.connect(
            lambda: self.detectRequested.emit(
                [k for k, b in self.kind_boxes.items() if b.isChecked()]
            )
        )
        self.lbl_detect = QLabel("")
        self.lbl_detect.setObjectName("muted")
        kinds_row.addWidget(self.btn_detect)
        kinds_row.addWidget(self.lbl_detect)
        kinds_row.addStretch(1)

        # -- table ----------------------------------------------------------
        self.table = QTableWidget(0, 8)
        self.table.setHorizontalHeaderLabels(
            ["event", "source signal", "start s", "end s", "duration s",
             "samples", "frame", "frames exported"]
        )
        self.table.verticalHeader().setVisible(False)
        self.table.setAlternatingRowColors(True)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setToolTip(
            "One row per detected window; double-click a row to jump the viewer to it"
        )
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        for column in (2, 3, 4, 5, 6, 7):
            self.table.horizontalHeader().setSectionResizeMode(
                column, QHeaderView.ResizeMode.ResizeToContents
            )
        self.table.cellDoubleClicked.connect(self._jump)

        # -- export column ---------------------------------------------------
        self.spin_pre = QDoubleSpinBox()
        self.spin_pre.setRange(0.0, 30.0)
        self.spin_pre.setDecimals(1)
        self.spin_pre.setSingleStep(0.5)
        self.spin_pre.setValue(1.5)
        self.spin_pre.setSuffix(" s")
        self.spin_pre.setToolTip("Extra MF4 time exported before each event starts")
        self.spin_post = QDoubleSpinBox()
        self.spin_post.setRange(0.0, 30.0)
        self.spin_post.setDecimals(1)
        self.spin_post.setSingleStep(0.5)
        self.spin_post.setValue(1.5)
        self.spin_post.setSuffix(" s")
        self.spin_post.setToolTip("Extra MF4 time exported after each event ends")

        self.rb_all = QRadioButton("all MF4 signals")
        self.rb_all.setChecked(True)
        self.rb_all.setToolTip("Export every signal in the measurement (large file)")
        self.rb_sel = QRadioButton("selected signals")
        self.rb_sel.setToolTip("Signals ticked in the MF4 tab on the left")
        self.spin_pre.valueChanged.connect(lambda *_: self._update_export_hint())
        self.spin_post.valueChanged.connect(lambda *_: self._update_export_hint())
        self.rb_sel.toggled.connect(lambda *_: self._update_export_hint())

        self.btn_export = QPushButton("Export events...")
        self.btn_export.setObjectName("primary")
        self.btn_export.setToolTip(
            "Write one CSV per detected window, with the selected MF4 signals"
        )
        self.btn_export.clicked.connect(self._export)
        self.btn_export.setEnabled(False)
        self.progress = QProgressBar()
        self.progress.setVisible(False)
        self.lbl_export = QLabel("")
        self.lbl_export.setObjectName("muted")
        self.lbl_export.setWordWrap(True)

        opts = QVBoxLayout()
        opts.setSpacing(3)
        pre_row = QHBoxLayout()
        pre_row.setSpacing(4)
        pre_row.addWidget(QLabel("before"))
        pre_row.addWidget(self.spin_pre)
        pre_row.addWidget(QLabel("after"))
        pre_row.addWidget(self.spin_post)
        pre_row.addStretch(1)
        opts.addLayout(pre_row)
        opts.addWidget(self.rb_all)
        opts.addWidget(self.rb_sel)
        opts.addWidget(self.btn_export)
        opts.addWidget(self.progress)
        opts.addWidget(self.lbl_export)
        opts_box = QGroupBox("export")
        opts_box.setLayout(opts)

        left = QVBoxLayout()
        left.setSpacing(4)
        left.addLayout(kinds_row)
        left.addWidget(self.table, 1)

        body = QHBoxLayout()
        body.setSpacing(10)
        body.addLayout(left, 1)
        body.addWidget(opts_box)

        head = QHBoxLayout()
        head.setSpacing(6)
        head.addWidget(self.btn_load)
        head.addWidget(self.lbl_file, 1)

        sync = QHBoxLayout()
        sync.setSpacing(6)
        sync.addWidget(btn_center)
        sync.addWidget(QLabel("MF4 time at frame 0"))
        sync.addWidget(self.spin_offset)
        sync.addSpacing(8)
        sync.addWidget(QLabel("align:"))
        sync.addWidget(self.spin_align)
        sync.addWidget(btn_align)
        sync.addStretch(1)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(6, 4, 6, 4)
        lay.setSpacing(4)
        lay.addLayout(head)
        lay.addLayout(sync)
        lay.addLayout(body, 1)

    # -- api ---------------------------------------------------------------

    def set_pack(self, pack: Pack) -> None:
        self.pack = pack
        self.spin_align.setValue(0.0)
        self._update_export_hint()

    def set_offset_range(self, maximum: float) -> None:
        self.spin_offset.setRange(0.0, max(0.0, maximum))

    def set_recording(self, recording: MdfRecording | None) -> None:
        self.recording = recording
        self.events = []
        self._frames = {}
        self.table.setRowCount(0)
        if recording is None:
            self.lbl_file.setText("no MF4 loaded — load one to detect and export events")
        else:
            start = recording.start_time
            self.lbl_file.setText(
                f"{recording.path.name} · {recording.duration():.1f} s · "
                f"{len(recording.signal_names())} channels"
                + (f" · start {start:%H:%M:%S}" if start else "")
            )
        self.btn_export.setEnabled(False)
        self.lbl_detect.setText("")
        self.lbl_export.setText("")
        self._update_export_hint()

    def set_offset(self, offset: float) -> None:
        self._offset = offset
        self.spin_offset.blockSignals(True)
        self.spin_offset.setValue(offset)
        self.spin_offset.blockSignals(False)
        self._fill_frames()

    def set_events(self, events: list[Event], fps: float) -> None:
        self.events = events
        self._fps = fps
        self._frames = {}
        self.table.setRowCount(len(events))
        for row, event in enumerate(events):
            frame = int(round((event.start - self._offset) * fps)) if fps > 0 else -1
            self._frames[row] = frame
            values = [
                event.kind,
                event.source,
                f"{event.start:.2f}",
                f"{event.end:.2f}",
                f"{event.duration:.2f}",
                str(event.samples) if event.samples else "",
                str(frame) if frame >= 0 else "—",
                "",
            ]
            for col, value in enumerate(values):
                item = QTableWidgetItem(value)
                if col in (2, 3, 4, 5, 6):
                    item.setTextAlignment(
                        Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
                    )
                if col == 0:
                    item.setForeground(QColor(
                        {"AEB": "#ff7b72", "FCW": "#e3b341", "LDW": "#4f9cf9"}.get(
                            event.kind, "#e6e8ea"
                        )
                    ))
                if col == 1:
                    item.setToolTip(
                        "Decoded MF4 signal this window came from "
                        f"({event.samples} active samples)"
                    )
                self.table.setItem(row, col, item)
        self.lbl_detect.setText(f"{len(events)} event(s)")
        self.btn_export.setEnabled(bool(events))
        self._update_export_hint()

    def set_offset_frames(self, fps: float) -> None:
        """Recompute the frame column after the sync offset changed."""
        self._fill_frames(fps)

    def _fill_frames(self, fps: float | None = None) -> None:
        if fps is None:
            fps = self._fps
        if not self.events:
            return
        for row, event in enumerate(self.events):
            frame = int(round((event.start - self._offset) * fps)) if fps > 0 else -1
            self._frames[row] = frame
            item = self.table.item(row, 6)
            if item is not None:
                item.setText(str(frame) if frame >= 0 else "—")

    _fps = 25.0

    def set_fps(self, fps: float) -> None:
        self._fps = fps
        self._fill_frames()

    def set_busy(self, busy: bool, text: str = "") -> None:
        self.btn_detect.setEnabled(not busy)
        self.btn_load.setEnabled(not busy)
        self.btn_export.setEnabled(bool(self.events) and not busy)
        if text:
            self.lbl_export.setText(text)
        self.progress.setVisible(busy)

    def set_progress(self, done: int, total: int) -> None:
        self.progress.setRange(0, max(1, total))
        self.progress.setValue(done)

    def export_finished(self, manifest: dict) -> None:
        self.progress.setVisible(False)
        self.btn_export.setEnabled(bool(self.events))
        for row, entry in enumerate(manifest.get("events", [])):
            if row < self.table.rowCount():
                item = self.table.item(row, 5)
                if item is not None:
                    item.setText(str(entry.get("frames", 0)))
        total = sum(e.get("frames", 0) for e in manifest.get("events", []))
        self.lbl_export.setText(
            f"exported {len(manifest.get('events', []))} event(s), {total} frames → "
            f"{Path(manifest.get('events', [{}])[0].get('folder', '')).parent}"
        )

    def export_failed(self, message: str) -> None:
        self.progress.setVisible(False)
        self.btn_export.setEnabled(bool(self.events))
        self.lbl_export.setText("export failed: " + message)

    def checked_events(self) -> list[Event]:
        rows = sorted({i.row() for i in self.table.selectedIndexes()})
        if not rows:
            return list(self.events)
        return [self.events[r] for r in rows if 0 <= r < len(self.events)]

    # -- internals ---------------------------------------------------------

    def _offset_edited(self, value: float) -> None:
        self._offset = value
        self.offsetEdited.emit(value)
        self._fill_frames()

    def _jump(self, row: int, _col: int) -> None:
        frame = self._frames.get(row)
        if frame is not None and frame >= 0:
            self.frameActivated.emit(frame)

    def _update_export_hint(self) -> None:
        if not self.events:
            self.lbl_export.setText("")
            return
        count = len(self.events)
        self.lbl_export.setText(
            f"{count} event(s) · ±{self.spin_pre.value():.1f}/{self.spin_post.value():.1f} s · "
            + ("all signals" if self.rb_all.isChecked() else "selected signals")
        )

    def _export(self) -> None:
        self.exportRequested.emit({
            "events": self.checked_events(),
            "pre": self.spin_pre.value(),
            "post": self.spin_post.value(),
            "all_signals": self.rb_all.isChecked(),
            "offset": self._offset,
        })
