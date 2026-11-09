"""Bottom dock, Note tab: free-form notes with an explicit save path."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import (
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from .widgets import ElidingLabel, OverflowBar


class NotePanel(QWidget):
    """A small editor whose text can be saved to any path the user chooses.

    The editor is intentionally independent of the pack/MF4 session: a note can
    describe a recording, a code review, a hypothesis or a hand-over.  The
    current data paths are offered through *Insert data paths* rather than being
    forced into the text.
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.settings = QSettings("pack-parser", "pack-parser")
        self.pack = None
        self.mf4 = None
        self.code = None
        self._last_default = ""

        self.title = QLabel("Note")
        self.title.setObjectName("sectionTitle")
        self.subtitle = ElidingLabel(
            "Write anything here, choose where it should live, then Save."
        )
        self.subtitle.setObjectName("muted")

        self.path_edit = QLineEdit()
        self.path_edit.setPlaceholderText(r"note path, e.g. D:\reports\aeb-review.md")
        self.path_edit.setToolTip(
            "The file that Save writes. Use Browse to pick a folder and file name."
        )
        self.path_edit.returnPressed.connect(self.save_note)

        self.btn_browse = QPushButton("Browse...")
        self.btn_browse.setToolTip("Choose a path for this note")
        self.btn_browse.clicked.connect(self._browse)

        self.btn_save = QPushButton("Save")
        self.btn_save.setObjectName("primary")
        self.btn_save.setToolTip("Write the note to the path above (Ctrl+S)")
        self.btn_save.clicked.connect(self.save_note)

        self.btn_load = QPushButton("Load")
        self.btn_load.setToolTip("Load a note file into this editor")
        self.btn_load.clicked.connect(self.load_note)

        self.btn_insert = QPushButton("Insert data paths")
        self.btn_insert.setToolTip(
            "Append the current pack, MF4 and code paths to the note"
        )
        self.btn_insert.clicked.connect(self.insert_data_paths)

        self.edit = QPlainTextEdit()
        self.edit.setPlaceholderText(
            "Write the observation, the hypothesis, the reviewer note or the "
            "hand-over here…"
        )
        self.edit.setTabChangesFocus(False)

        self.status = QLabel("")
        self.status.setObjectName("muted")
        self.status.setWordWrap(True)

        self.path_controls = OverflowBar(spacing=7)
        self.path_controls.addWidget(self.btn_browse, priority=40)
        self.path_controls.addWidget(self.btn_save, priority=50)
        self.path_controls.addWidget(self.btn_load, priority=40)
        path_row = QHBoxLayout()
        path_row.setContentsMargins(0, 0, 0, 0)
        path_row.setSpacing(7)
        path_row.addWidget(self.path_edit, 1)
        path_row.addWidget(self.path_controls, 0)

        self.top_controls = OverflowBar(spacing=7)
        self.top_controls.addWidget(self.btn_insert, priority=30)
        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(10)
        top.addWidget(self.title)
        top.addWidget(self.subtitle, 1)
        top.addWidget(self.top_controls, 0)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 8, 10, 8)
        lay.setSpacing(8)
        lay.addLayout(top)
        lay.addLayout(path_row)
        lay.addWidget(self.edit, 1)
        lay.addWidget(self.status)

        self._set_default_path()

    # -- context ------------------------------------------------------------

    def set_context(self, pack=None, mf4=None, code=None) -> None:
        """Remember the current recording/code so notes can reference them."""
        self.pack = pack
        self.mf4 = mf4
        self.code = code
        self._set_default_path()

    def _default_path(self) -> Path:
        if self.pack is not None:
            try:
                path = Path(self.pack.path)
                return path.with_suffix(".notes.md")
            except Exception:  # noqa: BLE001
                pass
        return Path.home() / "Documents" / "Pack Parser Notes" / "note.md"

    def _set_default_path(self) -> None:
        current = self.path_edit.text().strip()
        default = str(self._default_path())
        # Do not overwrite a path the user already typed or selected, but do
        # follow the newly opened pack while the field is untouched.
        if not current or current == self._last_default:
            self.path_edit.setText(default)
        self._last_default = default

    def data_paths(self) -> list[tuple[str, str]]:
        rows: list[tuple[str, str]] = []
        if self.pack is not None:
            rows.append(("Pack", str(getattr(self.pack, "path", "") or "")))
        if self.mf4 is not None:
            rows.append(("MF4", str(getattr(self.mf4, "path", "") or "")))
        if self.code is not None:
            root = str(getattr(self.code, "root", "") or "")
            ref = str(getattr(self.code, "ref_label", "") or "")
            rows.append(("Code", f"{root} [{ref}]" if ref else root))
        return [(label, value) for label, value in rows if value]

    def insert_data_paths(self) -> None:
        rows = self.data_paths()
        if not rows:
            self.status.setText("No pack, MF4 or code is connected yet.")
            return
        block = "\n".join(f"{label}: {value}" for label, value in rows)
        text = self.edit.toPlainText()
        if text and not text.endswith("\n"):
            text += "\n"
        self.edit.setPlainText(text + block + "\n")
        self.status.setText(f"Inserted {len(rows)} data path(s).")

    # -- file actions -------------------------------------------------------

    def _browse(self) -> None:
        start = self.path_edit.text().strip() or str(self._default_path())
        path, _ = QFileDialog.getSaveFileName(
            self,
            "Save note as",
            start,
            "Markdown (*.md);;Text (*.txt);;All files (*)",
        )
        if path:
            self.path_edit.setText(path)

    def save_note(self, path: str | None = None) -> bool:
        target = str(path or self.path_edit.text() or "").strip()
        if not target:
            target, _ = QFileDialog.getSaveFileName(
                self,
                "Save note",
                str(self._default_path()),
                "Markdown (*.md);;Text (*.txt);;All files (*)",
            )
        if not target:
            self.status.setText("Save cancelled.")
            return False
        try:
            file_path = Path(target).expanduser()
            if not file_path.suffix:
                file_path = file_path.with_suffix(".md")
            file_path.parent.mkdir(parents=True, exist_ok=True)
            file_path.write_text(self.edit.toPlainText(), encoding="utf-8")
        except OSError as exc:
            QMessageBox.warning(self, "Note", f"Could not save the note:\n{exc}")
            self.status.setText(f"Save failed: {exc}")
            return False
        self.path_edit.setText(str(file_path))
        self.settings.setValue("note_path", str(file_path))
        self.status.setText(f"Saved {file_path}")
        return True

    def load_note(self, path: str | None = None) -> bool:
        target = str(path or self.path_edit.text() or "").strip()
        if not target:
            target, _ = QFileDialog.getOpenFileName(
                self,
                "Open note",
                str(self._default_path()),
                "Notes (*.md *.txt);;All files (*)",
            )
        if not target:
            return False
        try:
            text = Path(target).expanduser().read_text(encoding="utf-8")
        except OSError as exc:
            QMessageBox.warning(self, "Note", f"Could not open the note:\n{exc}")
            self.status.setText(f"Load failed: {exc}")
            return False
        self.path_edit.setText(str(Path(target)))
        self.edit.setPlainText(text)
        self.status.setText(f"Loaded {target}")
        return True

    # -- test helpers -------------------------------------------------------

    def note_text(self) -> str:
        return self.edit.toPlainText()

    def set_note_text(self, text: str) -> None:
        self.edit.setPlainText(str(text))
