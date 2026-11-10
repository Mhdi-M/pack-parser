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


def repo_root() -> Path:
    """Directory that holds the source tree, or the folder beside the exe."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def default_export_root() -> Path:
    """Default destination for saved data (the repository folder).

    Every save creates its own ``<pack>_<date>_<time>`` folder inside it, so
    nothing is ever overwritten and the data sits next to the project.
    ``PACK_PARSER_EXPORT_DIR`` overrides the location for shared machines.
    """
    override = os.environ.get("PACK_PARSER_EXPORT_DIR")
    root = Path(override).expanduser() if override else repo_root() / "saved_data"
    try:
        root.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    return root


def ipc_discovery_path() -> Path:
    """Where the running app advertises its IPC port to agents."""
    return cache_dir() / "ipc.json"


def guide_path() -> Path:
    """Locate ``guide.txt`` in the source tree, beside the exe or in a build."""
    candidates = [repo_root() / "guide.txt"]
    if getattr(sys, "frozen", False):
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            candidates.append(Path(meipass) / "guide.txt")
    candidates.append(Path(__file__).resolve().parent.parent / "guide.txt")
    for path in candidates:
        if path.exists():
            return path
    return candidates[0]


def resource_path(name: str) -> Path:
    if getattr(sys, "frozen", False):
        base = Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent)) / "packparser"
    else:
        base = Path(__file__).resolve().parent
    return base / "resources" / name


def app_icon():
    from PySide6.QtGui import QIcon

    # The Windows build uses the multi-resolution .ico; the PNG is a fallback.
    name = "pack-parser.ico" if os.name == "nt" else "pack-parser.png"
    path = resource_path(name)
    if path.exists():
        return QIcon(str(path))
    fallback = resource_path("pack-parser.ico")
    return QIcon(str(fallback)) if fallback.exists() else QIcon()
