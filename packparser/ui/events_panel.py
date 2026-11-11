"""Bottom dock, Events tab: detect AEB/FCW/LDW and export frame folders."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QDoubleSpinBox,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..mf4 import Event, MdfRecording
from ..pack import Pack
from .widgets import CollapsibleBox, ElidingLabel, OverflowBar, install_full_text_tooltips


class EventsPanel(QWidget):
    loadRequested = Signal()
    detectRequested = Signal(list)          # kinds
    exportRequested = Signal(dict)          # options
    frameActivated = Signal(int)
    offsetEdited = Signal(float)
    centerRequested = Signal()
    alignFrameRequested = Signal(float)     # MF4 time to give the current frame
    autoAlignRequested = Signal()
    reviewToggled = Signal(int, bool)       # table row, reviewed

    def __init__(self, parent=None):
        super().__init__(parent)
        self.pack: Pack | None = None
        self.recording: MdfRecording | None = None
        self._last_sync_warning = ""
        self.events: list[Event] = []
        self._frames: dict[int, int] = {}
        self._offset = 0.0
        self._syncing = False
        self.sync: dict | None = None
        self._matches: list[dict] = []
        self.reviews: dict[str, dict] = {}

        self.title = QLabel("Events")
        self.title.setObjectName("sectionTitle")
        self.title.setAlignment(Qt.AlignmentFlag.AlignCenter)

        # -- header row ----------------------------------------------------
        self.btn_load = QPushButton("Load MF4...")
        self.btn_load.setObjectName("primary")
        self.btn_load.setToolTip(
            "Attach the .MF4 measurement recorded next to this pack; events and "
            "signal values come from it."
        )
        self.btn_load.clicked.connect(self.loadRequested)
        self.lbl_file = QLabel("No MF4 loaded — load one to detect and export events")
        self.lbl_file.setObjectName("muted")
        self.lbl_file.setWordWrap(True)
        self.lbl_file.setMinimumWidth(0)
        self.lbl_file.setWordWrap(False)
        self.lbl_file.setMaximumWidth(420)
        self.lbl_file.setSizePolicy(
            QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred
        )
        self.lbl_file.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.spin_offset = QDoubleSpinBox()
        self.spin_offset.setRange(-10000.0, 10000.0)
        self.spin_offset.setDecimals(2)
        self.spin_offset.setSingleStep(0.1)
        self.spin_offset.setSuffix(" s")
        self.spin_offset.setFixedWidth(112)
        self.spin_offset.setToolTip(
            "Sync offset used as: mf4_time = offset + pack_time.\n"
            "It may be negative: a negative value means the MF4 clock starts "
            "before the pack, so an early MF4 event can still line up."
        )
        self.spin_offset.valueChanged.connect(self._offset_edited)
        btn_center = QPushButton("Center on events")
        btn_center.setToolTip(
            "Put the first detected event in the middle of the pack before manual tuning"
        )
        btn_center.clicked.connect(self.centerRequested)
        self.btn_auto_align = QPushButton("Auto-align clocks")
        self.btn_auto_align.setToolTip(
            "Match the pack and MF4 clocks from several shared motion signals "
            "(speed, yaw rate, acceleration) and, when available, event timing; "
            "negative offsets and weak matches are reported instead of hidden."
        )
        self.btn_auto_align.clicked.connect(self.autoAlignRequested)
        self.btn_auto_align.setEnabled(False)

        self.spin_align = QDoubleSpinBox()
        self.spin_align.setRange(-10000.0, 10000.0)
        self.spin_align.setDecimals(2)
        self.spin_align.setSuffix(" s")
        self.spin_align.setFixedWidth(104)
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
        kinds_row.setSpacing(10)
        kinds_row.addStretch(1)
        kinds_label = QLabel("Show:")
        kinds_label.setObjectName("muted")
        kinds_row.addWidget(kinds_label)
        for kind in ("AEB", "FCW", "LDW"):
            box = QCheckBox(kind)
            box.setChecked(True)
            box.setToolTip(
                f"Detect {kind} windows from the MF4 safety-decision signals "
                f"(not from camera status flags)"
            )
            self.kind_boxes[kind] = box
            kinds_row.addWidget(box)
        self.btn_detect = QPushButton("Detect events")
        self.btn_detect.setEnabled(False)
        self.btn_detect.setToolTip(
            "Find interventions in the MF4 decision signals; each row is one window"
        )
        self.btn_detect.clicked.connect(
            lambda: self.detectRequested.emit(
                [k for k, b in self.kind_boxes.items() if b.isChecked()]
            )
        )
        kinds_row.addWidget(self.btn_detect)
        self.btn_prev_event = QPushButton("◀ Previous event")
        self.btn_prev_event.setToolTip("Select the previous detected event")
        self.btn_prev_event.clicked.connect(lambda: self._step_event(-1))
        self.btn_next_event = QPushButton("Next event ▶")
        self.btn_next_event.setToolTip("Select the next detected event")
        self.btn_next_event.clicked.connect(lambda: self._step_event(1))
        kinds_row.addWidget(self.btn_prev_event)
        kinds_row.addWidget(self.btn_next_event)
        kinds_row.addStretch(1)

        # -- table ----------------------------------------------------------
        self.table = QTableWidget(0, 11)
        self.table.setHorizontalHeaderLabels(
            ["Event", "Source signal", "Pack evidence", "Start s", "End s",
             "Duration s", "Samples", "Frame", "Frames saved", "Reviewed", "Note"]
        )
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(26)
        self.table.horizontalHeader().setDefaultAlignment(Qt.AlignmentFlag.AlignCenter)
        self.table.setAlternatingRowColors(True)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setToolTip(
            "One row per detected window; double-click a row to jump the viewer to it.\n"
            "“Pack evidence” says whether the pack itself contains the same-kind "
            "flag; “MF4 only” means the timestamp came from the MF4 and must be "
            "verified against shared motion signals."
        )
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(
            0, QHeaderView.ResizeMode.ResizeToContents
        )
        for column in (2, 3, 4, 5, 6, 7, 8, 9):
            self.table.horizontalHeader().setSectionResizeMode(
                column, QHeaderView.ResizeMode.ResizeToContents
            )
        self.table.cellDoubleClicked.connect(self._jump)
        self.table.itemChanged.connect(self._review_item_changed)
        self.table.setMinimumHeight(70)
        install_full_text_tooltips(self.table)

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
        self.lbl_export.setAlignment(Qt.AlignmentFlag.AlignCenter)

        opts_box = CollapsibleBox("Export options", expanded=True)
        opts_box.setMinimumWidth(340)
        opts_body = QWidget()
        opts = QVBoxLayout(opts_body)
        opts.setContentsMargins(0, 0, 0, 0)
        opts.setSpacing(7)
        for label, spin, tip in (
            ("Before event", self.spin_pre,
             "Extra MF4 time saved before the event window starts"),
            ("After event", self.spin_post,
             "Extra MF4 time saved after the event window ends"),
        ):
            row = QHBoxLayout()
            row.setSpacing(8)
            text = QLabel(label)
            text.setMinimumWidth(96)
            text.setToolTip(tip)
            row.addWidget(text)
            row.addWidget(spin, 1)
            opts.addLayout(row)
        signal_label = QLabel("Signals to save")
        signal_label.setObjectName("muted")
        opts.addWidget(signal_label)
        opts.addWidget(self.rb_all)
        opts.addWidget(self.rb_sel)
        opts.addSpacing(6)
        opts.addWidget(self.btn_export)
        opts.addWidget(self.progress)
        self.export_hint = QLabel(
            "One CSV per event window: the event row plus every MF4 sample "
            "inside the padded window."
        )
        self.export_hint.setObjectName("muted")
        self.export_hint.setWordWrap(True)
        opts.addWidget(self.export_hint)
        opts.addStretch(1)
        opts_scroll = QScrollArea()
        opts_scroll.setWidgetResizable(True)
        opts_scroll.setFrameShape(QFrame.Shape.NoFrame)
        opts_scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        opts_scroll.setWidget(opts_body)
        opts_box.body_layout.addWidget(opts_scroll, 1)

        left = QWidget()
        left_lay = QVBoxLayout(left)
        left_lay.setContentsMargins(0, 0, 0, 0)
        left_lay.setSpacing(4)
        left_lay.addWidget(self.table, 1)
        left_lay.addWidget(self.lbl_export)

        body = QSplitter(Qt.Orientation.Horizontal)
        body.addWidget(left)
        body.addWidget(opts_box)
        body.setChildrenCollapsible(False)
        body.setSizes([760, 360])
        self.body_splitter = body

        head = QHBoxLayout()
        head.setSpacing(8)
        head.addStretch(1)
        head.addWidget(self.btn_load)
        head.addWidget(self.lbl_file)
        head.addStretch(1)

        self.sync_status = ElidingLabel("Sync: not checked")
        self.sync_status.setObjectName("syncStatus")
        self.sync_status.setToolTip(
            "Run “Auto-align clocks” to compare shared motion signals and event "
            "timing. A weak or event-only match is labelled as such."
        )
        self.btn_sync_details = QPushButton("Sync details…")
        self.btn_sync_details.setObjectName("toolbar")
        self.btn_sync_details.setToolTip(
            "Show confidence, method, offset range, matched events and warnings"
        )
        self.btn_sync_details.setEnabled(False)
        self.btn_sync_details.clicked.connect(self._show_sync_details)

        offset_label = QLabel("offset")
        offset_label.setToolTip(
            "MF4 time of pack frame 0 (mf4_time = offset + pack_time); may be negative"
        )
        frame_label = QLabel("frame time:")
        self.sync_bar = OverflowBar(spacing=6)
        self.sync_bar.addWidget(QLabel("Sync:"), priority=40)
        self.sync_bar.addWidget(self.sync_status, priority=30)
        self.sync_bar.addWidget(self.btn_sync_details, priority=50)
        self.sync_bar.addWidget(btn_center, priority=50)
        self.sync_bar.addWidget(self.btn_auto_align, priority=50)
        self.sync_bar.addWidget(offset_label, priority=20)
        self.sync_bar.addWidget(self.spin_offset, priority=40)
        self.sync_bar.addWidget(frame_label, priority=20)
        self.sync_bar.addWidget(self.spin_align, priority=40)
        self.sync_bar.addWidget(btn_align, priority=50)
        sync = QHBoxLayout()
        sync.setSpacing(6)
        sync.addWidget(self.sync_bar, 1)

        self.sync_warning = QLabel("")
        self.sync_warning.setObjectName("muted")
        self.sync_warning.setWordWrap(True)
        self.sync_warning.setVisible(False)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 4, 8, 4)
        lay.setSpacing(4)
        lay.addWidget(self.title)
        lay.addLayout(head)
        lay.addLayout(kinds_row)
        lay.addLayout(sync)
        lay.addWidget(self.sync_warning)
        lay.addWidget(body, 1)

    # -- api ---------------------------------------------------------------

    def _notify(self, kind: str, title: str, message: str) -> None:
        try:
            notifier = self.window().notifications
        except (AttributeError, RuntimeError):
            return
        notifier.show_message(kind, title, message)

    def set_pack(self, pack: Pack) -> None:
        self.pack = pack
        self._last_sync_warning = ""
        self.spin_align.setValue(0.0)
        self.btn_auto_align.setEnabled(self.recording is not None and pack is not None)
        self._refresh_evidence()
        self._update_export_hint()

    def set_reviews(self, reviews: dict | None) -> None:
        self.reviews = dict(reviews or {})
        self._fill_reviews()

    def set_review_entry(self, event, reviewed: bool, note: str) -> None:
        from ..session import review_key

        key = review_key(event)
        entry = {
            "reviewed": bool(reviewed),
            "note": str(note or "").strip(),
            "kind": event.kind,
            "start": float(event.start),
            "end": float(event.end),
        }
        if not entry["reviewed"] and not entry["note"]:
            self.reviews.pop(key, None)
        else:
            self.reviews[key] = entry
        self._fill_reviews()

    def set_offset_range(self, minimum: float, maximum: float | None = None) -> None:
        """Allow the full offset range, including negative offsets.

        ``set_offset_range(maximum)`` is accepted for older callers: it becomes a
        symmetric range so an MF4 that starts before the pack still aligns.
        """
        if maximum is None:
            maximum = float(minimum)
            minimum = -abs(float(maximum))
        elif minimum > maximum:
            minimum, maximum = maximum, minimum
        self.spin_offset.setRange(float(minimum), float(maximum))
        self.spin_align.setRange(float(minimum), float(maximum))

    def set_sync(self, result: dict | None) -> None:
        """Show how the current offset was obtained and how much to trust it."""
        self.sync = dict(result) if result else None
        self.btn_sync_details.setEnabled(bool(self.sync))
        if not self.sync:
            self._last_sync_warning = ""
            self.sync_status.setText("Sync: not checked")
            self.sync_status.setStyleSheet("")
            self.sync_status.setToolTip(
                "Run “Auto-align clocks” to compare shared motion signals and "
                "event timing."
            )
            self.sync_warning.setVisible(False)
            self.sync_warning.setText("")
            return
        confidence = float(self.sync.get("confidence") or 0.0)
        method = str(self.sync.get("method") or "manual")
        matched = int(self.sync.get("matched_events") or 0)
        event_match = self.sync.get("event_match") or {}
        if event_match:
            matched = max(matched, int(event_match.get("matched") or 0))
        if confidence >= 0.60:
            colour = "#3fb950"
            label = "strong"
        elif confidence >= 0.30:
            colour = "#e3b341"
            label = "weak"
        else:
            colour = "#ff7b72"
            label = "unconfirmed"
        text = f"Sync: {label} · {confidence * 100:.0f}% · {method}"
        if matched:
            text += f" · {matched} event match(es)"
        self.sync_status.setText(text)
        self.sync_status.setStyleSheet(f"color: {colour}; font-weight: 700;")
        self._update_sync_status()

    def _update_sync_status(self) -> None:
        if not self.sync:
            return
        offset = float(self.sync.get("offset") or 0.0)
        current = float(self._offset)
        sign = "manual offset" if abs(current - offset) > 0.02 else "offset"
        tooltip_lines = [
            f"offset: {current:+.2f} s  (auto-align: {offset:+.2f} s)",
            "definition: mf4_time = offset + pack_time",
            f"method: {self.sync.get('method') or '—'}",
        ]
        confidence = self.sync.get("confidence")
        if confidence is not None:
            tooltip_lines.append(f"confidence: {float(confidence) * 100:.0f}%")
        score = self.sync.get("score")
        if score is not None:
            tooltip_lines.append(f"score: {score}")
        bounds = self.sync.get("offset_range") or {}
        if bounds:
            tooltip_lines.append(
                f"allowed offset range: {bounds.get('min', '—')} … "
                f"{bounds.get('max', '—')} s"
            )
        event_match = self.sync.get("event_match") or {}
        if event_match:
            tooltip_lines.append(
                f"event check: {event_match.get('kind')} · "
                f"{event_match.get('matched')} match(es) · "
                f"Δ{event_match.get('delta_s')} s"
            )
        checks = self.sync.get("event_checks") or {}
        for kind in ("AEB", "FCW", "LDW"):
            check = checks.get(kind)
            if not check:
                continue
            tooltip_lines.append(
                f"{kind}: pack flags {check.get('pack_windows', 0)} · "
                f"MF4 events {check.get('mf4_events', 0)} · "
                f"matched {check.get('matched', 0)}"
            )
        for item in self.sync.get("evidence") or []:
            if isinstance(item, dict):
                tooltip_lines.append(
                    f"signal {item.get('signal', '?')}: correlation "
                    f"{item.get('correlation', '—')}"
                )
        warnings = [str(w) for w in self.sync.get("warnings") or [] if w]
        if abs(current - offset) > 0.02:
            warnings.insert(
                0,
                f"you moved the offset by {current - offset:+.2f} s after auto-align",
            )
        self.sync_status.setToolTip("\n".join(tooltip_lines))
        # Warnings belong in the Logs tab, never painted between the event
        # controls and the table.
        self.sync_warning.setText("")
        self.sync_warning.setVisible(False)
        signature = "\n".join(warnings)
        if signature and signature != self._last_sync_warning:
            self._last_sync_warning = signature
            self._notify(
                "warning",
                "Clock synchronisation",
                "  ·  ".join(warnings[:4]),
            )
        elif not signature:
            self._last_sync_warning = ""

    def _show_sync_details(self) -> None:
        if not self.sync:
            return
        lines = [
            f"offset: {float(self._offset):+.3f} s",
            "definition: mf4_time = offset + pack_time",
            f"method: {self.sync.get('method') or '—'}",
            f"confidence: {self.sync.get('confidence')}",
            f"score: {self.sync.get('score')}",
        ]
        bounds = self.sync.get("offset_range") or {}
        if bounds:
            lines.append(
                f"allowed range: {bounds.get('min')} … {bounds.get('max')} s"
            )
        if self.sync.get("reason"):
            lines.append(f"reason: {self.sync['reason']}")
        checks = self.sync.get("event_checks") or {}
        if checks:
            lines.append("")
            lines.append("Event evidence:")
            for kind in ("AEB", "FCW", "LDW"):
                check = checks.get(kind)
                if check:
                    lines.append(
                        f"  {kind}: pack windows {check.get('pack_windows', 0)}, "
                        f"MF4 events {check.get('mf4_events', 0)}, "
                        f"matched {check.get('matched', 0)}"
                    )
        evidence = self.sync.get("evidence") or []
        if evidence:
            lines.append("")
            lines.append("Shared-signal evidence:")
            for item in evidence:
                if isinstance(item, dict):
                    lines.append(
                        f"  {item.get('signal', '?')}: "
                        f"correlation {item.get('correlation', '—')}, "
                        f"samples {item.get('samples', '—')}"
                    )
        standstill = self.sync.get("standstill") or {}
        camera = self.sync.get("camera_clock") or {}
        if standstill or camera:
            lines.append("")
            lines.append("Independent checks:")
        if standstill:
            lines.append(f"  stop / move-off: {standstill.get('status')} · {standstill.get('summary')}")
            for item in standstill.get("matched") or []:
                lines.append(
                    f"    {item.get('kind')}: pack {item.get('pack_s')} s -> MF4 "
                    f"{item.get('mf4_s')} s (residual {item.get('residual_s'):+.3f} s)"
                )
        if camera:
            if camera.get("status") == "overlap":
                lines.append(
                    f"  camera clock: {camera.get('check', 'overlap')} · image offset "
                    f"{camera.get('image_offset_s')} s + pipeline {camera.get('pipeline_s')} s "
                    f"= {camera.get('expected_offset_s')} s"
                    + (f" (residual {camera['residual_s']:+.3f} s)" if camera.get("residual_s") is not None else "")
                    + f" · {camera.get('frames_matched')}/{camera.get('frames')} frames"
                )
            else:
                lines.append(
                    f"  camera clock: no overlap · pack {camera.get('pack_clock_s')} s, "
                    f"MF4 {camera.get('mf4_clock_s')} s since camera start"
                )
        warnings = [str(w) for w in self.sync.get("warnings") or [] if w]
        if warnings:
            lines.append("")
            lines.append("Warnings:")
            lines.extend(f"  - {w}" for w in warnings)
        QMessageBox.information(self, "Sync details", "\n".join(lines))

    def set_recording(self, recording: MdfRecording | None) -> None:
        self.recording = recording
        self.events = []
        self._frames = {}
        self._matches = []
        self.set_sync(None)
        self.table.setRowCount(0)
        self.btn_detect.setEnabled(recording is not None)
        self.btn_auto_align.setEnabled(recording is not None and self.pack is not None)
        self.title.setText("Events")
        if recording is None:
            self.lbl_file.setText("No MF4 loaded — load one to detect and export events")
            self.lbl_file.setToolTip("")
        else:
            start = recording.start_time
            seconds = recording.duration()
            channels = len(recording.signal_names())
            details = f"{recording.path.name} · {seconds:.1f} s · {channels} channels"
            if start:
                details += f" · start {start:%H:%M:%S}"
            self.lbl_file.setText(recording.path.name)
            self.lbl_file.setToolTip(details)
        self.btn_export.setEnabled(False)
        self.lbl_export.setText("")
        self._update_export_hint()

    def set_offset(self, offset: float) -> None:
        self._offset = offset
        self.spin_offset.blockSignals(True)
        self.spin_offset.setValue(offset)
        self.spin_offset.blockSignals(False)
        self._fill_frames()
        self._refresh_evidence()
        self._update_sync_status()

    def set_events(self, events: list[Event], fps: float,
                   sync: dict | None = None,
                   matches: list[dict] | None = None) -> None:
        self.events = events
        self._fps = fps
        self._matches = list(matches or [])
        if sync is not None:
            self.set_sync(sync)
        self._frames = {}
        self.table.setRowCount(len(events))
        for row, event in enumerate(events):
            frame, frame_text = self._frame_for(event)
            self._frames[row] = frame
            evidence, evidence_tip, evidence_colour = self._pack_evidence(event)
            values = [
                event.kind,
                event.source,
                evidence,
                f"{event.start:.2f}",
                f"{event.end:.2f}",
                f"{event.duration:.2f}",
                str(event.samples) if event.samples else "",
                frame_text,
                "",
            ]
            for col, value in enumerate(values):
                item = QTableWidgetItem(value)
                if col == 1:
                    item.setTextAlignment(
                        Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
                    )
                else:
                    item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                if col == 0:
                    item.setForeground(QColor(
                        {"AEB": "#ff7b72", "FCW": "#e3b341", "LDW": "#4f9cf9"}.get(
                            event.kind, "#e6e8ea"
                        )
                    ))
                    item.setToolTip(
                        "Event kind. If the pack has no same-kind flag, the row "
                        "is positioned from the synchronised MF4 clock."
                    )
                if col == 1:
                    item.setToolTip(
                        f"{event.source}\n"
                        "Decoded MF4 signal this window came from "
                        f"({event.samples} active samples)"
                    )
                if col == 2:
                    item.setForeground(QColor(evidence_colour))
                    item.setToolTip(evidence_tip)
                if col == 3:
                    item.setToolTip(
                        "MF4 event start. Pack time is computed as "
                        "start − offset; negative values mean the event is before "
                        "the pack."
                    )
                if col == 7:
                    item.setToolTip(
                        "Pack frame at the synchronised event start. “before” / "
                        "“after” means the MF4 event lies outside the pack."
                    )
                self.table.setItem(row, col, item)
        if events:
            self.title.setText(f"Events · {len(events)} window(s)")
        else:
            self.title.setText("Events · no windows found")
        self.btn_export.setEnabled(bool(events))
        self._update_export_hint()
        self._fill_reviews()

    def set_offset_frames(self, fps: float) -> None:
        """Recompute the frame column after the sync offset changed."""
        self._fill_frames(fps)
        self._refresh_evidence()
        self._update_sync_status()

    def _frame_for(self, event) -> tuple[int, str]:
        if self._fps <= 0:
            return -1, "—"
        pack_time = float(event.start) - float(self._offset)
        if self.pack is not None:
            from ..align import frame_at_time

            frame = frame_at_time(self.pack, pack_time)
            if frame is not None:
                return frame, str(frame)
            first = next((t for t in self.pack.frame_times() if t is not None), 0.0)
            return -1, ("before" if pack_time < first else "after")
        frame = int(round(pack_time * self._fps))
        if self.pack is not None:
            try:
                count = len(self.pack.frames)
            except Exception:  # noqa: BLE001
                count = 0
            if frame < 0:
                return -1, "before"
            if count and frame >= count:
                return -1, "after"
            if not count:
                return -1, "—"
        return (frame, str(frame)) if frame >= 0 else (-1, "before")

    def _pack_evidence(self, event) -> tuple[str, str, str]:
        """Does the pack itself contain this kind of event near the window?

        This is deliberately independent of the offset confidence: an MF4 event
        is never labelled as pack-confirmed just because its timestamp looks
        plausible.  If the pack has no same-kind flag at all (for example LDW),
        the row is marked “MF4 only”.
        """
        if self.pack is None:
            return "—", "No pack open, so the pack cannot confirm this event.", "#9aa2ad"
        kind = str(event.kind).upper()
        try:
            counts = self.pack.event_counts() or {}
            pack_has_flag = int(counts.get(kind, 0) or 0) > 0
        except Exception:  # noqa: BLE001
            pack_has_flag = False
        start = float(event.start) - float(self._offset)
        end = float(event.end) - float(self._offset)
        tolerance = max(0.20, (1.0 / self._fps) if self._fps > 0 else 0.20)
        active = 0
        try:
            times = self.pack.frame_times()
            for index, stamp in enumerate(times):
                if stamp is None:
                    continue
                stamp = float(stamp)
                if stamp < start - tolerance:
                    continue
                if stamp > end + tolerance:
                    break
                try:
                    if (self.pack.events_at(index) or {}).get(kind):
                        active += 1
                except Exception:  # noqa: BLE001
                    continue
        except Exception:  # noqa: BLE001
            active = 0
        if active:
            return (
                f"pack flag ×{active}",
                f"Pack-native {kind} flag is active on {active} frame(s) inside "
                f"the synchronised window (pack time {start:.2f} … {end:.2f} s).",
                "#3fb950",
            )
        if not pack_has_flag:
            return (
                "MF4 only · no pack flag",
                f"The pack has no {kind} flag at any frame. This window exists only "
                "in the MF4; its position depends on the shared-signal sync and must "
                "not be treated as pack-confirmed.",
                "#e3b341",
            )
        return (
            "MF4 only · flag elsewhere",
            f"The pack has {kind} flags, but none inside the synchronised window. "
            "The event is MF4-only at this offset; verify the shared signals before "
            "trusting the position.",
            "#e3b341",
        )

    def _refresh_evidence(self) -> None:
        for row, event in enumerate(self.events):
            item = self.table.item(row, 2)
            if item is None:
                continue
            text, tip, colour = self._pack_evidence(event)
            item.setText(text)
            item.setToolTip(tip)
            item.setForeground(QColor(colour))

    # -- reviews ------------------------------------------------------------

    def _fill_reviews(self) -> None:
        from ..session import review_for

        self._syncing = True
        try:
            for row, event in enumerate(self.events):
                review = review_for(self.reviews, event)
                check = QTableWidgetItem("")
                check.setFlags(
                    Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled
                    | Qt.ItemFlag.ItemIsSelectable
                )
                check.setCheckState(
                    Qt.CheckState.Checked if review["reviewed"] else Qt.CheckState.Unchecked
                )
                check.setToolTip(
                    "Tick when a reviewer has checked this window; a tick is a "
                    "human review, not proof that the pack flagged the event"
                )
                self.table.setItem(row, 9, check)
                note = QTableWidgetItem(review["note"])
                note.setToolTip(review["note"] or "No reviewer note")
                self.table.setItem(row, 10, note)
        finally:
            self._syncing = False

    def _review_item_changed(self, item: QTableWidgetItem) -> None:
        if self._syncing or item.column() != 9:
            return
        if not (0 <= item.row() < len(self.events)):
            return
        self.reviewToggled.emit(item.row(), item.checkState() == Qt.CheckState.Checked)

    def select_event(self, event) -> None:
        from ..session import review_key

        key = review_key(event)
        for row, candidate in enumerate(self.events):
            if review_key(candidate) == key:
                self.table.selectRow(row)
                self.table.scrollToItem(
                    self.table.item(row, 0),
                    QAbstractItemView.ScrollHint.PositionAtCenter,
                )
                return

    def current_row(self) -> int:
        rows = sorted({index.row() for index in self.table.selectedIndexes()})
        return rows[0] if rows else -1

    def _step_event(self, delta: int) -> None:
        if not self.events:
            return
        row = self.current_row()
        if row < 0:
            row = 0 if delta > 0 else len(self.events) - 1
        else:
            row = max(0, min(len(self.events) - 1, row + delta))
        self.table.selectRow(row)
        frame = self._frames.get(row)
        if frame is not None and frame >= 0:
            self.frameActivated.emit(frame)

    def _fill_frames(self, fps: float | None = None) -> None:
        if fps is None:
            fps = self._fps
        else:
            self._fps = fps
        if not self.events:
            return
        for row, event in enumerate(self.events):
            frame, text = self._frame_for(event)
            self._frames[row] = frame
            item = self.table.item(row, 7)
            if item is not None:
                item.setText(text)

    _fps = 25.0

    def set_fps(self, fps: float) -> None:
        self._fps = fps
        self._fill_frames()

    def set_busy(self, busy: bool, text: str = "") -> None:
        self.btn_detect.setEnabled(not busy and self.recording is not None)
        self.btn_auto_align.setEnabled(
            not busy and self.recording is not None and self.pack is not None
        )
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
                item = self.table.item(row, 8)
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
        self._refresh_evidence()
        self._update_sync_status()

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
