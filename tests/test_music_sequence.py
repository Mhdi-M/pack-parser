"""Ctrl + M U S I C key sequence (no audio is played here)."""

from __future__ import annotations

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QLineEdit  # noqa: E402

from packparser.ui.music_notch import SEQUENCE_TIMEOUT_MS, MusicSequence  # noqa: E402


class MusicSequenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.calls = []
        self.seq = MusicSequence(lambda: self.calls.append("ctrl+m"))
        self.seq.triggered.connect(lambda: self.calls.append("music"))
        self.app.installEventFilter(self.seq)
        self.widget = QLineEdit()
        self.widget.show()
        self.widget.setFocus()

    def tearDown(self):
        self.app.removeEventFilter(self.seq)
        self.widget.close()

    def _ctrl(self, *keys):
        for key in keys:
            QTest.keyClick(self.widget, key, Qt.KeyboardModifier.ControlModifier)

    def test_full_sequence_triggers(self):
        self._ctrl(Qt.Key.Key_M, Qt.Key.Key_U, Qt.Key.Key_S, Qt.Key.Key_I, Qt.Key.Key_C)
        QTest.qWait(SEQUENCE_TIMEOUT_MS + 100)
        self.assertEqual(["music"], self.calls)

    def test_plain_ctrl_m_still_runs_its_action(self):
        self._ctrl(Qt.Key.Key_M)
        QTest.qWait(SEQUENCE_TIMEOUT_MS + 100)
        self.assertEqual(["ctrl+m"], self.calls)

    def test_other_shortcuts_pass_through(self):
        self.widget.setText("abc")
        self._ctrl(Qt.Key.Key_A)  # select all is not swallowed
        QTest.qWait(50)
        self.assertEqual("abc", self.widget.selectedText())
        self.assertEqual([], self.calls)


if __name__ == "__main__":
    unittest.main()
