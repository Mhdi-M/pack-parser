"""Entry point for the packaged Windows app (double-click target).

`Pack Parser.exe --selftest [file.mf4]` writes a report next to the temp folder,
which is how the frozen build is verified without a console.
"""

from __future__ import annotations

import os
import sys
import tempfile
import traceback
from pathlib import Path


def _fatal(exc_type, exc, tb) -> None:
    text = "".join(traceback.format_exception(exc_type, exc, tb))
    print(text, file=sys.stderr)
    try:
        from PySide6.QtWidgets import QApplication, QMessageBox

        app = QApplication.instance() or QApplication([])
        QMessageBox.critical(None, "Pack Parser could not start", text[-3000:])
    except Exception:  # noqa: BLE001
        pass


def _selftest(argv: list[str]) -> int:
    lines: list[str] = []
    ok = True
    try:
        import PySide6

        lines.append(f"PySide6 {PySide6.__version__}")
    except Exception as exc:  # noqa: BLE001
        ok = False
        lines.append(f"PySide6 import failed: {exc}")
    try:
        import asammdf

        lines.append(f"asammdf {asammdf.__version__}")
    except Exception as exc:  # noqa: BLE001
        ok = False
        lines.append(f"asammdf import failed: {exc}")
    target = next((a for a in argv[1:] if a.lower().endswith(".mf4")), None)
    if target and Path(target).exists():
        try:
            from packparser.mf4 import MdfRecording

            m = MdfRecording(Path(target))
            lines.append(f"mf4 ok: {len(m.signal_names())} channels, {m.duration():.1f} s")
            boxes = m.objects_at(min(1.0, m.duration()))
            lines.append(f"objects_at ok: {len(boxes)} boxes")
            m.close()
        except Exception as exc:  # noqa: BLE001
            ok = False
            lines.append(f"mf4 failed: {type(exc).__name__}: {exc}")
    report = Path(os.environ.get("TEMP", tempfile.gettempdir())) / "pack-parser-selftest.txt"
    lines.append("RESULT: " + ("PASS" if ok else "FAIL"))
    report.write_text("\n".join(lines), encoding="utf-8")
    return 0 if ok else 1


def main() -> int:
    sys.excepthook = _fatal
    if "--selftest" in sys.argv:
        return _selftest(sys.argv)
    from packparser.ui.app import main as run

    args = [a for a in sys.argv[1:] if not a.startswith("-")]
    return run(args[0] if args else None)


if __name__ == "__main__":
    raise SystemExit(main())
