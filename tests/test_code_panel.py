"""Code-tab UI tests: paste/Enter connection and readable split layout."""

from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["PACK_PARSER_NO_RESTORE"] = "1"

try:
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication

    from packparser.ui.code_panel import CodePanel
except ImportError:  # pragma: no cover - optional dependency
    QApplication = None
    QSettings = None
    CodePanel = None


def _git(root: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(root), *args],
        check=True,
        capture_output=True,
        text=True,
    )
    return result.stdout.strip()


@unittest.skipIf(QApplication is None, "PySide6 is not installed")
class CodePanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.settings_dir = tempfile.TemporaryDirectory()
        # Keep the user's real settings out of the test.
        QSettings.setDefaultFormat(QSettings.Format.IniFormat)
        QSettings.setPath(
            QSettings.Format.IniFormat,
            QSettings.Scope.UserScope,
            cls.settings_dir.name,
        )
        cls.repo_dir = tempfile.TemporaryDirectory()
        cls.root = Path(cls.repo_dir.name)
        _git(cls.root, "init")
        _git(cls.root, "config", "user.email", "test@example.invalid")
        _git(cls.root, "config", "user.name", "Test")
        (cls.root / "aeb.c").write_text(
            "bool aeb_trigger(AebInput *in) {\n"
            "  if (in->ttc_s < 1.2 && in->aeb_enable) return true;\n"
            "  return false;\n"
            "}\n",
            encoding="utf-8",
        )
        _git(cls.root, "add", "aeb.c")
        _git(cls.root, "commit", "-m", "add aeb logic")
        cls.commit = _git(cls.root, "rev-parse", "HEAD")

    @classmethod
    def tearDownClass(cls):
        cls.repo_dir.cleanup()
        cls.settings_dir.cleanup()

    def setUp(self):
        self.panel = CodePanel()
        self.panel.path_edit.clear()
        self.panel.resize(1200, 360)
        self.panel.show()
        self.app.processEvents()

    def tearDown(self):
        self.panel.stop()
        self.panel.close()
        self.app.processEvents()

    def test_paste_path_and_enter_connects(self):
        self.panel.path_edit.setText(str(self.root))
        self.panel.path_edit.returnPressed.emit()
        self.app.processEvents()
        self.assertIsNotNone(self.panel.project)
        self.assertEqual(Path(self.panel.project.root), self.root.resolve())
        self.assertGreaterEqual(self.panel.local_version.count(), 1)
        self.assertIn("Connected local code", self.panel.status.text())

    def test_commit_hash_can_be_selected(self):
        self.panel.path_edit.setText(str(self.root))
        self.panel._connect_local(ref=self.commit)
        self.app.processEvents()
        self.assertIsNotNone(self.panel.project)
        self.assertEqual(self.panel.project.ref, self.commit)
        self.assertTrue(self.panel.project.commit)
        self.assertIn("add aeb logic", self.panel.project.commit_subject)

    def test_connection_and_results_do_not_overlap(self):
        left = self.panel.left_scroll.geometry()
        right = self.panel.results_panel.geometry()
        self.assertLess(left.right(), right.left())
        self.assertGreater(left.width(), 350)
        self.assertGreater(right.width(), 350)
        self.assertLessEqual(
            self.panel.source_tabs.minimumSizeHint().width(),
            self.panel.left_scroll.viewport().width(),
        )

    def test_pack_date_hint_is_visible(self):
        self.panel.path_edit.setText(str(self.root))
        self.panel._connect_local()
        pack = SimpleNamespace(path=Path("ADAS_20260910-110103_209_0.pack"))
        self.panel.set_pack(pack)
        self.app.processEvents()
        self.assertIn("Recording date: 2026-09-10", self.panel.pack_hint.text())


if __name__ == "__main__":
    unittest.main()
