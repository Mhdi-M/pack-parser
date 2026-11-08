"""Persistent pack scan index.

Scanning a `.pack` means walking every byte and validating candidate records,
which dominates the time to open a recording.  The scan result is deterministic
for a given file content, so it is cached in the per-user cache directory as a
small JSON file keyed by the absolute path, size and modification time.

Only record headers are cached.  Payload bytes (JPEG frames, protobuf messages)
are read from the file when the pack is opened; that is a few sequential reads
instead of a full validation pass and cuts reopen time to well under a second
for the reference recordings.
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from pathlib import Path

from . import container
from .paths import cache_dir

__all__ = ["INDEX_VERSION", "cache_dir", "cache_path", "load", "save", "clear"]

INDEX_VERSION = 1


def _metadata(path: Path) -> tuple[int, int]:
    stat = path.stat()
    return int(stat.st_size), int(stat.st_mtime_ns)


def _key(path: Path, size: int, mtime_ns: int) -> str:
    digest = hashlib.sha1()
    digest.update(str(path.resolve()).encode("utf-8", "surrogatepass"))
    digest.update(b"\0")
    digest.update(f"{size}:{mtime_ns}:{INDEX_VERSION}".encode("ascii"))
    return digest.hexdigest()


def cache_path(path: str | os.PathLike, *, directory: str | os.PathLike | None = None) -> Path:
    path = Path(path)
    size, mtime_ns = _metadata(path)
    root = Path(directory) if directory is not None else cache_dir() / "index"
    return root / f"{_key(path, size, mtime_ns)}.json"


def load(path: str | os.PathLike, *, directory: str | os.PathLike | None = None):
    """Return a cached :class:`container.PackData` or ``None``.

    The returned records carry no payload bytes; :func:`container.read_pack`
    fills them from the file.
    """
    path = Path(path)
    try:
        target = cache_path(path, directory=directory)
        payload = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return None
    if payload.get("version") != INDEX_VERSION:
        return None
    try:
        size, mtime_ns = _metadata(path)
    except OSError:
        return None
    if payload.get("size") != size or payload.get("mtime_ns") != mtime_ns:
        return None
    if Path(str(payload.get("path", ""))).resolve() != path.resolve():
        return None
    records = []
    try:
        for entry in payload.get("records", []):
            offset, tag, length, kind = entry
            records.append(
                container.Record(int(offset), int(tag), int(length), str(kind))
            )
    except (TypeError, ValueError):
        return None
    return container.PackData(
        path=path,
        size=int(payload.get("size", size)),
        magic=int(payload.get("magic", 0)),
        records=records,
    )


def save(path: str | os.PathLike, data, *, directory: str | os.PathLike | None = None) -> Path | None:
    """Write a scan index for ``data``.  Returns the cache path, or ``None``."""
    path = Path(path)
    try:
        size, mtime_ns = _metadata(path)
        target = cache_path(path, directory=directory)
        target.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "version": INDEX_VERSION,
            "path": str(path.resolve()),
            "size": size,
            "mtime_ns": mtime_ns,
            "magic": int(getattr(data, "magic", 0)),
            "records": [
                [int(r.offset), int(r.tag), int(r.length), str(r.kind)]
                for r in getattr(data, "records", [])
            ],
        }
        # Atomic replace so a crash never leaves a half-written index behind.
        fd, tmp = tempfile.mkstemp(prefix=".index-", suffix=".json", dir=str(target.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, separators=(",", ":"))
            os.replace(tmp, target)
        finally:
            try:
                os.unlink(tmp)
            except OSError:
                pass
        return target
    except (OSError, TypeError, ValueError):
        return None


def clear(*, directory: str | os.PathLike | None = None) -> int:
    """Delete every cached index; returns how many files were removed."""
    root = Path(directory) if directory is not None else cache_dir() / "index"
    removed = 0
    if not root.is_dir():
        return 0
    for entry in root.glob("*.json"):
        try:
            entry.unlink()
            removed += 1
        except OSError:
            pass
    return removed
