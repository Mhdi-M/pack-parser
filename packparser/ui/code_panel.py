"""Bottom dock, Code tab: connect a project source tree for trigger analysis.

The link is read-only.  Choosing a branch/tag/commit loads that version into the
inspector and the Explain tab; the user's checkout is never changed.
"""

from __future__ import annotations

import html
from pathlib import Path

from PySide6.QtCore import QSettings, Qt, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from ..code_link import connect_code
from .widgets import CollapsibleBox

SETTING_ROOT = "code_root"
SETTING_REF = "code_ref"


class CodePanel(QWidget):
    """Connect a source folder and show code evidence for AEB/FCW/LDW."""

    codeChanged = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.settings = QSettings("pack-parser", "pack-parser")
        self.project = None
        self._loading_versions = False

        title = QLabel("Project code link")
        title.setObjectName("sectionTitle")
        hint = QLabel(
            "Point the app at the ADAS source tree. The connector reads branches, "
            "tags and commits without checking anything out, then Explain compares "
            "code trigger/inhibit references with MF4 signals."
        )
        hint.setObjectName("muted")
        hint.setWordWrap(True)

        self.path_edit = QLineEdit(
            str(self.settings.value(SETTING_ROOT, "", type=str) or "")
        )
        self.path_edit.setPlaceholderText(
            r"source folder, e.g. D:\repos\matrix-v3"
        )
        self.path_edit.setToolTip(
            "Folder that contains the project source. A git repository is "
            "recommended so you can choose a version."
        )
        self.btn_browse = QPushButton("Browse…")
        self.btn_browse.setToolTip("Choose the project source folder")
        self.btn_browse.clicked.connect(self._browse)

        self.version_box = QComboBox()
        self.version_box.setEditable(True)
        self.version_box.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.version_box.setToolTip(
            "Working tree, branch, tag or commit. Type a commit/ref or pick one; "
            "the checkout on disk is not changed."
        )
        self.version_box.setMinimumWidth(280)
        self.version_box.currentIndexChanged.connect(self._version_changed)
        if self.version_box.lineEdit() is not None:
            self.version_box.lineEdit().returnPressed.connect(self._connect)

        self.btn_connect = QPushButton("Connect code")
        self.btn_connect.setObjectName("primary")
        self.btn_connect.setToolTip(
            "Read the selected version and make its trigger/inhibit logic "
            "available to Explain and the agent"
        )
        self.btn_connect.clicked.connect(self._connect)

        self.status = QLabel("No project connected")
        self.status.setObjectName("muted")
        self.status.setWordWrap(True)

        repo_box = CollapsibleBox(
            "Repository",
            "Source folder, code version and connection state",
            expanded=True,
        )
        repo_lay = repo_box.body_layout
        path_row = QHBoxLayout()
        path_row.setContentsMargins(0, 0, 0, 0)
        path_row.setSpacing(7)
        path_row.addWidget(self.path_edit, 1)
        path_row.addWidget(self.btn_browse)
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(7)
        row.addWidget(QLabel("Version"))
        row.addWidget(self.version_box, 1)
        row.addWidget(self.btn_connect)
        repo_lay.addLayout(path_row)
        repo_lay.addLayout(row)
        repo_lay.addWidget(self.status)

        search_box = CollapsibleBox(
            "Inspect code",
            "Search the selected version and compare AEB, FCW and LDW logic",
            expanded=True,
        )
        search_lay = search_box.body_layout
        self.query_edit = QLineEdit()
        self.query_edit.setPlaceholderText(
            "Search the selected version, e.g. aeb trigger, inhibit, ttc, ldw"
        )
        self.query_edit.returnPressed.connect(self._search)
        self.btn_search = QPushButton("Search")
        self.btn_search.setToolTip("Search the connected source version")
        self.btn_search.clicked.connect(self._search)
        search_row = QHBoxLayout()
        search_row.setContentsMargins(0, 0, 0, 0)
        search_row.setSpacing(7)
        search_row.addWidget(self.query_edit, 1)
        search_row.addWidget(self.btn_search)
        kind_row = QHBoxLayout()
        kind_row.setContentsMargins(0, 0, 0, 0)
        kind_row.setSpacing(7)
        kind_row.addWidget(QLabel("Inspect triggers:"))
        for kind in ("AEB", "FCW", "LDW"):
            button = QPushButton(kind)
            button.setToolTip(f"Show {kind} trigger/inhibit references and matching MF4 signals")
            button.clicked.connect(lambda _=False, k=kind: self._inspect(k))
            kind_row.addWidget(button)
        kind_row.addStretch(1)
        search_lay.addLayout(search_row)
        search_lay.addLayout(kind_row)

        self.result = QTextBrowser()
        self.result.setOpenExternalLinks(False)
        self.result.setHtml(
            "<p style='color:#9aa2ad'>Connect a source folder to inspect the "
            "AEB/FCW/LDW trigger and inhibit logic here. Explain then adds the "
            "matched code references and MF4 signal values.</p>"
        )

        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 8, 10, 8)
        lay.setSpacing(8)
        lay.addWidget(title)
        lay.addWidget(hint)
        boxes = QHBoxLayout()
        boxes.setContentsMargins(0, 0, 0, 0)
        boxes.setSpacing(8)
        boxes.addWidget(repo_box, 1)
        boxes.addWidget(search_box, 1)
        lay.addLayout(boxes)
        lay.addWidget(self.result, 1)

        saved = self.path_edit.text().strip()
        saved_ref = str(self.settings.value(SETTING_REF, "", type=str) or "")
        if saved and Path(saved).is_dir():
            self._connect(ref=saved_ref, quiet=True)
        else:
            self._update_enabled(False)

    # -- actions ------------------------------------------------------------

    def _browse(self) -> None:
        start = self.path_edit.text().strip() or str(Path.home())
        folder = QFileDialog.getExistingDirectory(self, "Select project source folder", start)
        if folder:
            self.path_edit.setText(folder)
            self._connect(ref="")

    def _update_enabled(self, enabled: bool) -> None:
        self.version_box.setEnabled(enabled)
        self.query_edit.setEnabled(enabled)
        self.btn_search.setEnabled(enabled)

    def _selected_ref(self) -> str:
        """Return the picked ref, or the text the user typed in the editable box."""
        text = self.version_box.currentText().strip()
        index = self.version_box.currentIndex()
        if index >= 0 and text == self.version_box.itemText(index):
            data = self.version_box.itemData(index)
            return str(data or "")
        return text

    def _populate_versions(self, selected: str) -> None:
        self._loading_versions = True
        self.version_box.blockSignals(True)
        self.version_box.clear()
        for version in self.project.versions():
            label = version.label
            if version.kind == "working":
                label = "Working tree (current files, no checkout change)"
            self.version_box.addItem(label, version.ref)
        index = self.version_box.findData(selected or "")
        if index < 0 and selected:
            # A commit ref typed by the user is not in the branch/tag list.
            self.version_box.addItem(selected, selected)
            index = self.version_box.count() - 1
        self.version_box.setCurrentIndex(max(0, index))
        self.version_box.blockSignals(False)
        self._loading_versions = False

    def _connect(self, ref: str | None = None, quiet: bool = False) -> None:
        root = self.path_edit.text().strip()
        if not root:
            if not quiet:
                QMessageBox.information(
                    self, "Project code link", "Choose the project source folder first."
                )
            return
        selected = ref if ref is not None else self._selected_ref()
        if ref is None and self.project is not None:
            try:
                same_root = Path(root).resolve() == self.project.root
            except OSError:
                same_root = False
            if not same_root:
                selected = ""
        try:
            project = connect_code(root, selected)
        except (OSError, ValueError) as exc:
            self.project = None
            self.codeChanged.emit(None)
            self._update_enabled(False)
            self.status.setText(f"Could not connect: {exc}")
            if not quiet:
                QMessageBox.warning(self, "Project code link", str(exc))
            return
        self.project = project
        self._populate_versions(project.ref)
        self._update_enabled(True)
        self.settings.setValue(SETTING_ROOT, str(project.root))
        self.settings.setValue(SETTING_REF, project.ref)
        label = project.ref_label
        commit = f", commit {project.commit}" if project.commit else ""
        self.status.setText(
            f"Connected: {project.root.name} · {label}{commit} · read-only"
        )
        self.result.setHtml(
            "<p style='color:#7bd88f'>Code link ready.</p>"
            f"<p style='color:#9aa2ad'>{html.escape(str(project.root))}<br>"
            f"Version: {html.escape(label)}{html.escape(commit)}<br>"
            "Use Inspect triggers or open Explain on an event to see code-vs-MF4 "
            "evidence.</p>"
        )
        self.codeChanged.emit(project)

    def _version_changed(self, _index: int) -> None:
        if self._loading_versions or self.project is None:
            return
        self._connect(ref=self._selected_ref())

    def _render_hits(self, title: str, hits: list[dict]) -> str:
        if not hits:
            return "<p style='color:#9aa2ad'>No matching lines.</p>"
        parts = [f"<p style='color:#9aa2ad'>{html.escape(title)}</p><ul>"]
        for hit in hits[:30]:
            parts.append(
                "<li><code>"
                f"{html.escape(str(hit.get('path', '')))}:"
                f"{html.escape(str(hit.get('line', '')))}"
                "</code> "
                f"{html.escape(str(hit.get('text', ''))[:320])}</li>"
            )
        parts.append("</ul>")
        return "".join(parts)

    def _search(self) -> None:
        if self.project is None:
            self._connect()
            if self.project is None:
                return
        query = self.query_edit.text().strip()
        if not query:
            self.result.setHtml(
                "<p style='color:#9aa2ad'>Type a search term or use one of the "
                "Inspect triggers buttons.</p>"
            )
            return
        try:
            hits = self.project.search(query, limit=120)
        except Exception as exc:  # noqa: BLE001
            self.result.setHtml(
                f"<p style='color:#ff7b72'>Search failed: {html.escape(str(exc))}</p>"
            )
            return
        self.result.setHtml(
            f"<h3>{html.escape(query)}</h3>"
            f"<p style='color:#9aa2ad'>{len(hits)} matching line(s) in "
            f"{html.escape(self.project.ref_label)}</p>"
            + self._render_hits("Matches", [hit.to_dict() for hit in hits])
        )

    def _inspect(self, kind: str) -> None:
        if self.project is None:
            self._connect()
            if self.project is None:
                return
        mf4 = getattr(self, "mf4", None)
        try:
            evidence = self.project.evidence(kind, mf4)
        except Exception as exc:  # noqa: BLE001
            self.result.setHtml(
                f"<p style='color:#ff7b72'>Inspection failed: {html.escape(str(exc))}</p>"
            )
            return
        parts = [
            f"<h3>{html.escape(kind)} code check</h3>",
            f"<p><b>{html.escape(str(evidence.get('verdict', '')))}</b></p>",
        ]
        parts.append(self._render_hits("Trigger/inhibit references", evidence.get("hits") or []))
        signals = [item for item in (evidence.get("signals") or []) if not item.get("error")]
        if signals:
            rows = []
            for item in signals[:10]:
                rows.append(
                    "<tr>"
                    f"<td>{html.escape(str(item.get('signal', '')))}</td>"
                    f"<td>{html.escape(str(item.get('role', 'related')))}</td>"
                    f"<td>{html.escape(str(item.get('at_value')))}</td>"
                    f"<td>{'active' if item.get('active') else 'inactive'}</td>"
                    "</tr>"
                )
            parts.append(
                "<p style='color:#9aa2ad'>Matched MF4 signals</p>"
                "<table><tr><td>signal</td><td>role</td><td>at trigger</td>"
                "<td>state</td></tr>" + "".join(rows) + "</table>"
            )
        else:
            parts.append(
                "<p style='color:#9aa2ad'>No MF4 signal was matched. Load an MF4 "
                "and open the Explain tab for values at a specific event.</p>"
            )
        self.result.setHtml("".join(parts))

    def set_mf4(self, mf4) -> None:
        """Keep the optional MF4 reference so the inspect buttons can compare."""
        self.mf4 = mf4
