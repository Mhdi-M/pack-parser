"""Locate bundled resources both from the source tree and from a frozen build."""

from __future__ import annotations

import sys
from pathlib import Path


def resource_path(name: str) -> Path:
    if getattr(sys, "frozen", False):
        base = Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent)) / "packparser"
    else:
        base = Path(__file__).resolve().parent
    return base / "resources" / name


def app_icon():
    from PySide6.QtGui import QIcon

    path = resource_path("pack-parser.ico")
    return QIcon(str(path)) if path.exists() else QIcon()
