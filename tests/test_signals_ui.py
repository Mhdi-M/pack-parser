"""Signals table model: filtering, formatting and unit display."""

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtWidgets import QApplication

    from packparser.ui.signals import SignalsModel, SignalsPanel, _fmt
except ImportError:  # pragma: no cover - optional dependency
    QApplication = None
    SignalsModel = None
    SignalsPanel = None
    _fmt = None


@unittest.skipIf(QApplication is None, "PySide6 is not installed")
class SignalsModelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_filter_rows(self):
        model = SignalsModel()
        model.set_infos(
            ["a.b", "a.c", "d.e"], {"a.b": "m/s"}
        )
        self.assertEqual(model.rowCount(), 3)
        model.set_filter("a.")
        self.assertEqual(model.rowCount(), 2)
        model.set_filter("nope")
        self.assertEqual(model.rowCount(), 0)
        model.set_filter("")
        self.assertEqual(model.rowCount(), 3)

    def test_values_and_units(self):
        model = SignalsModel()
        model.set_infos(["a.b", "a.c"], {"a.b": "m/s"})
        model.set_values({"a.b": 1.5, "a.c": 0})
        self.assertEqual(model.data(model.index(0, 1)), "a.b")
        self.assertEqual(model.data(model.index(0, 2)), "1.5")
        self.assertEqual(model.data(model.index(0, 3)), "m/s")
        self.assertEqual(model.data(model.index(1, 2)), "0")

    def test_nonzero_filter_uses_current_values(self):
        model = SignalsModel()
        model.set_infos(["a.b", "a.c", "a.d"], {})
        model.set_values({"a.b": 1.5, "a.c": 0, "a.d": None})
        model.set_nonzero(True)
        self.assertEqual(model.rowCount(), 1)
        self.assertEqual(model.rows, ["a.b"])
        model.set_nonzero(False)
        self.assertEqual(model.rowCount(), 3)

    def test_format(self):
        self.assertEqual(_fmt(None), "—")
        self.assertEqual(_fmt(0), "0")
        self.assertEqual(_fmt(1.5), "1.5")
        self.assertEqual(_fmt(0.123456), "0.123")
        self.assertEqual(_fmt(12345.0), "1.234e+04")
        self.assertEqual(_fmt(7), "7")

    def test_plot_request_uses_current_row(self):
        panel = SignalsPanel()
        panel.model.set_infos(["a.b", "a.c"], {})
        panel.table.selectRow(0)
        received = []
        panel.plotRequested.connect(received.append)
        panel.request_plot()
        self.assertEqual(received, [["a.b"]])
        panel.deleteLater()


if __name__ == "__main__":
    unittest.main()
