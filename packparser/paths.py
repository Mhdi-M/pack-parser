"""Locate bundled resources both from the source tree and from a frozen build."""

from __future__ import annotations

import os
import sys
from pathlib import Path


def cache_dir() -> Path:
    """Per-user cache directory for derived data (pack indexes, etc.)."""
    override = os.environ.get("PACK_PARSER_CACHE_DIR")
    if override:
        return Path(override).expanduser()
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
    else:
        base = Path(os.environ.get("XDG_CACHE_HOME") or (Path.home() / ".cache"))
    return base / "pack-parser"


def resource_path(name: str) -> Path:
    if getattr(sys, "frozen", False):
        base = Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent)) / "packparser"
    else:
        base = Path(__file__).resolve().parent
    return base / "resources" / name


def guide_path() -> Path:
    """Locate guide.txt in the source tree, beside the exe, or inside a build."""
    if getattr(sys, "frozen", False):
        bundle = Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
        candidates = [bundle / "guide.txt", Path(sys.executable).parent / "guide.txt"]
    else:
        root = Path(__file__).resolve().parent.parent
        candidates = [root / "guide.txt", Path.cwd() / "guide.txt"]
    for path in candidates:
        if path.exists():
            return path
    return candidates[0]


def app_icon():
    from PySide6.QtGui import QIcon

    # Windows uses the multi-resolution .ico; Linux icon themes and the
    # installed desktop entry use the PNG that ships next to it.
    name = "pack-parser.ico" if os.name == "nt" else "pack-parser.png"
    path = resource_path(name)
    if path.exists():
        return QIcon(str(path))
    fallback = resource_path("pack-parser.ico")
    return QIcon(str(fallback)) if fallback.exists() else QIcon()
