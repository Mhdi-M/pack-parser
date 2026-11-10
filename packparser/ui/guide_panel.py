"""The visual user guide opened from Help -> Guide (F1).

Left: the list of sections.  Right: the selected page with steps, tips,
notes, tables and annotated screenshots.  The search box filters the
sections and highlights the term on the page.  The complete text reference
(``guide.txt``) is the last page.
"""

from __future__ import annotations

import html
from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QTextCursor, QTextDocument
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSplitter,
    QTextBrowser,
    QVBoxLayout,
)

from ..paths import guide_path, resource_path
from . import theme
from .guide_content import SECTIONS, render_section

_FALLBACK = (
    "PACK PARSER - USER GUIDE\n"
    "=======================\n\n"
    "The guide file could not be found. The source tree keeps it as guide.txt; "
    "a packaged build bundles the same file.\n"
)
REFERENCE_ID = "reference"


def guide_text() -> str:
    """Read the bundled text reference, falling back to a short explanation."""
    try:
        return Path(guide_path()).read_text(encoding="utf-8")
    except OSError:
        return _FALLBACK


def _image_url(name: str) -> str | None:
    path = resource_path(f"guide/{name}")
    return QUrl.fromLocalFile(str(path)).toString() if path.exists() else None


def _plain(section: dict) -> str:
    """Searchable plain text of a section."""
    chunks = [section["title"], section.get("lead", "")]
    for _kind, payload in section.get("blocks", []):
        if isinstance(payload, str):
            chunks.append(payload)
        else:
            for item in payload:
                chunks.extend(item if isinstance(item, tuple) else [item])
    return " ".join(str(c) for c in chunks).lower()


class GuideDialog(QDialog):
    """Sectioned, searchable guide with tips and annotated screenshots."""

    def __init__(self, text: str | None = None, parent=None):
        super().__init__(parent)
        self.setObjectName("guideDialog")
        self.setWindowTitle("Pack Parser Guide")
        self.resize(1180, 820)
        self.setMinimumSize(760, 480)
        self.text = guide_text() if text is None else str(text)
        self.sections = list(SECTIONS) + [{
            "id": REFERENCE_ID,
            "title": "Full reference",
            "lead": "Every feature in detail (the text guide).",
            "blocks": [],
        }]

        title = QLabel("Pack Parser guide")
        title.setObjectName("sectionTitle")
        hint = QLabel(
            "Pick a topic on the left. Green boxes are tips, blue boxes explain how "
            "the app works, amber boxes are things to watch out for."
        )
        hint.setObjectName("muted")
        hint.setWordWrap(True)

        self.search = QLineEdit()
        self.search.setPlaceholderText("Search the guide…")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._filter)
        self.search.returnPressed.connect(self._find_next)

        self.contents = QListWidget()
        self.contents.setMinimumWidth(210)
        self.contents.setMaximumWidth(280)
        for section in self.sections:
            item = QListWidgetItem(section["title"])
            item.setData(Qt.ItemDataRole.UserRole, section["id"])
            item.setToolTip(section.get("lead", ""))
            self.contents.addItem(item)
        self.contents.currentRowChanged.connect(self._show_row)

        self.browser = QTextBrowser()
        self.browser.setObjectName("guideBrowser")
        self.browser.setOpenExternalLinks(True)

        close = QPushButton("Close")
        close.setToolTip("Close the guide (Esc)")
        close.clicked.connect(self.close)

        top = QHBoxLayout()
        top.setSpacing(8)
        top.addWidget(self.search, 1)
        top.addWidget(close, 0)

        split = QSplitter(Qt.Orientation.Horizontal)
        split.addWidget(self.contents)
        split.addWidget(self.browser)
        split.setStretchFactor(1, 1)
        split.setSizes([240, 900])

        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(9)
        lay.addWidget(title)
        lay.addWidget(hint)
        lay.addLayout(top)
        lay.addWidget(split, 1)
        self.contents.setCurrentRow(0)

    # -- pages ----------------------------------------------------------------

    def _colours(self) -> dict:
        return theme.PALETTES.get(theme.MODE, theme.DARK)

    def _show_row(self, row: int) -> None:
        if not (0 <= row < len(self.sections)):
            return
        section = self.sections[row]
        colours = self._colours()
        if section["id"] == REFERENCE_ID:
            body = html.escape(self.text)
            page = (
                f"<h1 style='color:{colours['TEXT']}; font-size:22px'>Full reference</h1>"
                f"<pre style='color:{colours['TEXT']}; font-family:Consolas, monospace; "
                f"font-size:12px'>{body}</pre>"
            )
        else:
            page = render_section(section, colours, _image_url)
        self.browser.setHtml(page)
        self.browser.moveCursor(QTextCursor.MoveOperation.Start)
        term = self.search.text().strip()
        if term:
            self._find(term, from_top=True)

    def show_section(self, section_id: str) -> None:
        for row, section in enumerate(self.sections):
            if section["id"] == section_id:
                self.contents.setCurrentRow(row)
                return

    # -- search ---------------------------------------------------------------

    def _filter(self, text: str) -> None:
        term = str(text or "").strip().lower()
        first_match = None
        for row, section in enumerate(self.sections):
            haystack = (
                self.text.lower() if section["id"] == REFERENCE_ID else _plain(section)
            )
            match = not term or term in haystack
            self.contents.item(row).setHidden(not match)
            if match and first_match is None:
                first_match = row
        if term and first_match is not None:
            if self.contents.currentRow() != first_match or self.contents.item(
                self.contents.currentRow()
            ).isHidden():
                self.contents.setCurrentRow(first_match)
            else:
                self._find(term, from_top=True)

    def _find_next(self) -> None:
        term = self.search.text().strip()
        if term:
            self._find(term, from_top=False)

    def _find(self, term: str, from_top: bool) -> None:
        document = self.browser.document()
        cursor = QTextCursor(document) if from_top else self.browser.textCursor()
        found = document.find(term, cursor, QTextDocument.FindFlag(0))
        if found.isNull() and not from_top:
            found = document.find(term, QTextCursor(document))
        if found.isNull():
            return
        self.browser.setTextCursor(found)
        self.browser.ensureCursorVisible()


def open_guide(parent=None, section: str | None = None) -> GuideDialog:
    """Open (or reuse) the guide window and keep a reference on the window."""
    window = parent.window() if parent is not None else None
    old = getattr(window, "_guide_dialog", None)
    if old is not None:
        try:
            old.close()
        except RuntimeError:
            pass
    dialog = GuideDialog(parent=window)
    dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
    if window is not None:
        window._guide_dialog = dialog
    if section:
        dialog.show_section(section)
    dialog.show()
    dialog.raise_()
    return dialog
