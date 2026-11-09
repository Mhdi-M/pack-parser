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
from .widgets import OverflowBar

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
        self.code = None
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

        self.top_controls = OverflowBar(spacing=8)
        self.top_controls.addWidget(self.combo, priority=50)
        self.top_controls.addWidget(self.btn_show, priority=40)
        self.top_controls.addWidget(self.btn_report, priority=30)
        top = QHBoxLayout()
        top.setSpacing(8)
        top.addStretch(1)
        top.addWidget(self.top_controls, 0)
        top.addStretch(1)

        self.bottom_controls = OverflowBar(spacing=8)
        self.bottom_controls.addWidget(self.reviewed, priority=30)
        self.bottom_controls.addWidget(self.btn_save, priority=50)
        bottom = QHBoxLayout()
        bottom.setSpacing(8)
        bottom.addWidget(self.bottom_controls, 0)
        bottom.addWidget(self.note, 1)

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

    def set_code(self, code) -> None:
        """Attach the optional project-code connector."""
        self.code = code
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
        result = explain_event(
            self.pack, self.mf4, event, self.offset, self.reviews, self.code
        )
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
        stop = result.get("stop_distance") or {}
        if stop.get("found"):
            target = stop.get("target") or {}
            extra += (
                "<h4 style='color:#7bd88f;margin-bottom:2px'>Stop distance</h4>"
                "<table>"
                f"<tr><td style='color:#9aa2ad'>stop distance</td>"
                f"<td><b>{stop.get('stop_distance_cm')} cm</b></td></tr>"
                f"<tr><td style='color:#9aa2ad'>target centre</td>"
                f"<td>{stop.get('distance_cm')} cm</td></tr>"
                f"<tr><td style='color:#9aa2ad'>target</td>"
                f"<td>{html.escape(str(target.get('label', 'target')))}</td></tr>"
                f"<tr><td style='color:#9aa2ad'>stop frame</td>"
                f"<td>{stop.get('stop_frame')} ({stop.get('stop_time_s')} s)</td></tr>"
                f"<tr><td style='color:#9aa2ad'>contact</td>"
                f"<td>{'likely' if stop.get('likely_impact') else 'not detected'}</td></tr>"
                "</table>"
            )
        code = result.get("code") or {}
        if code:
            code_html = self._code_html(code)
            if code_html:
                extra += code_html
        self.text.setHtml(
            f"<h3 style='color:{colour}'>{html.escape(result.get('kind', 'EVENT'))} — "
            "why flagged</h3>"
            f"<table>{''.join(rows)}</table>"
            f"<ul>{why}</ul>{extra}"
        )
        review = review_for(self.reviews, event)
        self.reviewed.setChecked(bool(review.get("reviewed")))
        self.note.setPlainText(review.get("note", ""))

    @staticmethod
    def _code_html(code: dict) -> str:
        """Render the code-link evidence section for the Explain tab."""
        verdict = str(code.get("verdict", "") or "")
        root = str(code.get("root", "") or "")
        ref = str(code.get("ref", "") or "")
        commit = str(code.get("commit", "") or "")
        commit_date = str(code.get("commit_date", "") or "")
        mode = str(code.get("mode", "") or "")
        if code.get("error"):
            return (
                "<h4 style='color:#e3b341;margin-bottom:2px'>Code check</h4>"
                f"<p style='color:#e3b341'>{html.escape(str(code['error']))}</p>"
            )
        if not verdict and not code.get("hits") and not code.get("conclusion"):
            return ""
        parts = ["<h4 style='color:#4f9cf9;margin-bottom:2px'>Code check</h4>"]
        if root:
            parts.append(
                "<p style='color:#9aa2ad;margin-top:0'>"
                f"{html.escape(root)}"
                + (f" · {html.escape(ref)}" if ref else "")
                + "</p>"
            )
        if commit or commit_date or mode:
            details = []
            if mode:
                details.append(html.escape(mode))
            if commit:
                details.append(f"commit {html.escape(commit)}")
            if commit_date:
                details.append(html.escape(commit_date))
            parts.append(
                "<p style='color:#9aa2ad;margin-top:0'>"
                + "  |  ".join(details)
                + "</p>"
            )
        if verdict:
            parts.append(f"<p><b>{html.escape(verdict)}</b></p>")
        conclusion = code.get("conclusion") or {}
        if conclusion:
            status = str(conclusion.get("status", "inconclusive") or "inconclusive")
            colour = {
                "triggered": "#ff7b72",
                "inhibited": "#7bd88f",
                "mixed": "#e3b341",
            }.get(status, "#e3b341")
            headline = str(
                conclusion.get("headline")
                or "Not enough data to conclude whether this event was triggered "
                   "or inhibited."
            )
            parts.append(
                "<div style='margin:8px 0;padding:8px;border:1px solid "
                f"{colour};border-radius:6px'>"
                f"<p style='margin:0;color:{colour}'><b>{html.escape(headline)}</b></p>"
            )
            for reason in (conclusion.get("reasons") or [])[:6]:
                parts.append(
                    f"<p style='margin:2px 0;color:#c9ced6'>• {html.escape(str(reason))}</p>"
                )
            for missing in (conclusion.get("missing") or [])[:4]:
                parts.append(
                    "<p style='margin:2px 0;color:#e3b341'>Missing data: "
                    f"{html.escape(str(missing))}</p>"
                )
            parts.append("</div>")
        for label, key in (("Trigger code", "triggers"), ("Inhibit code", "inhibits")):
            entries = code.get(key) or []
            if not entries:
                continue
            parts.append(f"<p style='color:#9aa2ad;margin-bottom:1px'>{label}</p><ul>")
            for hit in entries[:4]:
                parts.append(
                    "<li><code>"
                    f"{html.escape(str(hit.get('path', '')))}:"
                    f"{html.escape(str(hit.get('line', '')))}"
                    "</code> "
                    f"{html.escape(str(hit.get('text', ''))[:240])}</li>"
                )
            parts.append("</ul>")
        conditions = code.get("conditions") or []
        if conditions:
            rows = []
            for item in conditions[:10]:
                met = item.get("condition_met")
                state = "-" if met is None else ("met" if met else "not met")
                rows.append(
                    "<tr>"
                    f"<td>{html.escape(str(item.get('signal', '')))}</td>"
                    f"<td>{html.escape(str(item.get('role', 'related')))}</td>"
                    f"<td>{html.escape(str(item.get('operator', '')))} "
                    f"{html.escape(str(item.get('value', '')))}</td>"
                    f"<td>{html.escape(str(item.get('at_value')))}</td>"
                    f"<td>{html.escape(state)}</td>"
                    "</tr>"
                )
            parts.append(
                "<p style='color:#9aa2ad;margin-bottom:1px'>Code conditions vs MF4"
                "</p><table><tr><td style='color:#9aa2ad'>signal</td>"
                "<td style='color:#9aa2ad'>role</td>"
                "<td style='color:#9aa2ad'>condition</td>"
                "<td style='color:#9aa2ad'>at trigger</td>"
                "<td style='color:#9aa2ad'>state</td></tr>"
                + "".join(rows)
                + "</table>"
            )
        signals = [item for item in (code.get("signals") or []) if not item.get("error")]
        if signals:
            rows = []
            for item in signals[:8]:
                at = item.get("at_value")
                value = "-" if at is None else str(at)
                rng = f"{item.get('min')}..{item.get('max')}"
                role = item.get("role", "related")
                state = "active" if item.get("active") else "inactive"
                rows.append(
                    "<tr>"
                    f"<td>{html.escape(str(item.get('signal', '')))}</td>"
                    f"<td>{html.escape(role)}</td>"
                    f"<td>{html.escape(value)}</td>"
                    f"<td>{html.escape(rng)}</td>"
                    f"<td>{html.escape(state)}</td>"
                    "</tr>"
                )
            parts.append(
                "<p style='color:#9aa2ad;margin-bottom:1px'>Matched MF4 signals</p>"
                "<table><tr><td style='color:#9aa2ad'>signal</td>"
                "<td style='color:#9aa2ad'>role</td>"
                "<td style='color:#9aa2ad'>at trigger</td>"
                "<td style='color:#9aa2ad'>range</td>"
                "<td style='color:#9aa2ad'>state</td></tr>"
                + "".join(rows)
                + "</table>"
            )
        return "".join(parts)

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
