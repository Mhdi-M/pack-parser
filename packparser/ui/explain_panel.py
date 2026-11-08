"""Bottom dock, Explain tab: why a window was flagged, plus its review."""

from __future__ import annotations

import html
from datetime import datetime

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from ..explain import explain_event
from ..session import review_for, review_key, save_reviews

KIND_COLOURS = {"AEB": "#ff5d52", "FCW": "#e3b341", "LDW": "#4f9cf9"}


class ExplainPanel(QWidget):
    frameActivated = Signal(int)
    reviewsChanged = Signal(dict)
    reportRequested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.pack = None
        self.mf4 = None
        self.offset = 0.0
        self.events: list = []
        self.reviews: dict[str, dict] = {}
        self._current = None

        self.title = QLabel("Why flagged?")
        self.title.setObjectName("sectionTitle")
        self.title.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.combo = QComboBox()
        self.combo.setToolTip("Choose a detected window to explain")
        self.combo.setMinimumWidth(280)
        self.combo.currentIndexChanged.connect(lambda *_: self._render())

        self.btn_show = QPushButton("Show frame")
        self.btn_show.setToolTip("Jump the viewer to the frame where this window starts")
        self.btn_show.clicked.connect(self._show_frame)
        self.btn_report = QPushButton("HTML report…")
        self.btn_report.setToolTip(
            "Write a self-contained HTML report for all detected events"
        )
        self.btn_report.clicked.connect(self.reportRequested)
        self.btn_save = QPushButton("Save review")
        self.btn_save.setObjectName("primary")
        self.btn_save.setToolTip("Store the reviewed flag and note next to the pack file")
        self.btn_save.clicked.connect(self._save_review)

        self.reviewed = QCheckBox("reviewed")
        self.reviewed.setToolTip("Mark this window as checked by a reviewer")
        self.note = QPlainTextEdit()
        self.note.setPlaceholderText(
            "Reviewer note (what happened, decision, follow-up) — saved next to the pack"
        )
        self.note.setFixedHeight(58)

        self.text = QTextBrowser()
        self.text.setOpenExternalLinks(True)
        self.text.setToolTip("Plain-language explanation built from pack and MF4 data")
        self.text.setHtml(
            "<p style='color:#9aa2ad'>Select an event to see why it was flagged.</p>"
        )

        top = QHBoxLayout()
        top.setSpacing(8)
        top.addStretch(1)
        top.addWidget(self.combo)
        top.addWidget(self.btn_show)
        top.addWidget(self.btn_report)
        top.addStretch(1)

        bottom = QHBoxLayout()
        bottom.setSpacing(8)
        bottom.addWidget(self.reviewed)
        bottom.addWidget(self.note, 1)
        bottom.addWidget(self.btn_save)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 4, 8, 4)
        lay.setSpacing(5)
        lay.addWidget(self.title)
        lay.addLayout(top)
        lay.addWidget(self.text, 1)
        lay.addLayout(bottom)
        self._set_enabled(False)

    # -- data ---------------------------------------------------------------

    def set_pack(self, pack) -> None:
        self.pack = pack
        self._current = None
        self.events = []
        self.reviews = {}
        self.combo.clear()
        self.text.setHtml(
            "<p style='color:#9aa2ad'>Select an event to see why it was flagged.</p>"
        )
        self._set_enabled(False)

    def set_mf4(self, mf4) -> None:
        self.mf4 = mf4
        self._render()

    def set_offset(self, offset: float) -> None:
        self.offset = float(offset)
        self._render()

    def set_reviews(self, reviews: dict) -> None:
        self.reviews = dict(reviews or {})
        self._render()

    def set_events(self, events: list) -> None:
        self.events = list(events or [])
        current_key = review_key(self._current) if self._current is not None else None
        self.combo.blockSignals(True)
        self.combo.clear()
        for event in self.events:
            label = (
                f"{event.kind}  {event.start:.2f}–{event.end:.2f} s"
                f"  ({max(0.0, event.end - event.start):.2f} s)"
            )
            self.combo.addItem(label)
        self.combo.blockSignals(False)
        if current_key is not None:
            for index, event in enumerate(self.events):
                if review_key(event) == current_key:
                    self.combo.setCurrentIndex(index)
                    break
        self._set_enabled(bool(self.events))
        self._render()

    def select_event(self, event) -> None:
        for index, candidate in enumerate(self.events):
            if review_key(candidate) == review_key(event):
                self.combo.setCurrentIndex(index)
                return

    def current_event(self):
        index = self.combo.currentIndex()
        if 0 <= index < len(self.events):
            return self.events[index]
        return None

    # -- rendering ----------------------------------------------------------

    def _render(self) -> None:
        event = self.current_event()
        self._current = event
        if event is None or self.pack is None:
            self.text.setHtml(
                "<p style='color:#9aa2ad'>Select an event to see why it was flagged.</p>"
            )
            self.reviewed.setChecked(False)
            self.note.setPlainText("")
            return
        result = explain_event(self.pack, self.mf4, event, self.offset, self.reviews)
        colour = KIND_COLOURS.get(result.get("kind", ""), "#e6e8ea")
        rows = []
        for label, value in (
            ("window", f"{result['start']:.2f} – {result['end']:.2f} s"),
            ("duration", f"{result['duration']:.2f} s"),
            ("samples", result.get("samples") or result.get("evidence", {}).get("active_samples")),
            ("pack frame", result.get("frame")),
            ("MF4 time", f"{result.get('mf4_time')} s"),
        ):
            rows.append(
                f"<tr><td style='color:#9aa2ad'>{html.escape(str(label))}</td>"
                f"<td>{html.escape('' if value is None else str(value))}</td></tr>"
            )
        why = "".join(f"<li>{html.escape(line)}</li>" for line in result.get("why", []))
        evidence = result.get("evidence") or {}
        extra = ""
        if evidence:
            extra = (
                "<p style='color:#9aa2ad'>Decision signal: "
                f"{html.escape(str(evidence.get('signal', '')))} · "
                f"{evidence.get('active_samples', 0)} active samples · "
                f"rule {html.escape(str(evidence.get('rule', '')))}</p>"
            )
        self.text.setHtml(
            f"<h3 style='color:{colour}'>{html.escape(result.get('kind', 'EVENT'))} — "
            "why flagged</h3>"
            f"<table>{''.join(rows)}</table>"
            f"<ul>{why}</ul>{extra}"
        )
        review = review_for(self.reviews, event)
        self.reviewed.setChecked(bool(review.get("reviewed")))
        self.note.setPlainText(review.get("note", ""))

    def _show_frame(self) -> None:
        event = self.current_event()
        if event is None or self.pack is None:
            return
        from ..explain import event_frame

        frame = event_frame(self.pack, event, self.offset)
        if frame is not None:
            self.frameActivated.emit(int(frame))

    def _save_review(self) -> None:
        event = self.current_event()
        if event is None or self.pack is None:
            return
        key = review_key(event)
        entry = {
            "reviewed": self.reviewed.isChecked(),
            "note": self.note.toPlainText().strip(),
            "kind": event.kind,
            "start": float(event.start),
            "end": float(event.end),
            "updated": datetime.now().isoformat(timespec="seconds"),
        }
        if not entry["reviewed"] and not entry["note"]:
            self.reviews.pop(key, None)
        else:
            self.reviews[key] = entry
        try:
            save_reviews(self.pack.path, self.reviews)
        except OSError:
            pass
        self.reviewsChanged.emit(dict(self.reviews))
        self._render()

    def _set_enabled(self, enabled: bool) -> None:
        self.combo.setEnabled(enabled)
        self.btn_show.setEnabled(enabled)
        self.btn_save.setEnabled(enabled)
        self.btn_report.setEnabled(enabled)
        self.reviewed.setEnabled(enabled)
        self.note.setEnabled(enabled)
