"""Shareable view/session files and event-review sidecars.

A session file is plain JSON: open paths, clock offset, current frame, visible
tabs, favourites and the derived-signal definitions.  It deliberately contains
no credentials, so it can be shared with a colleague.

Event reviews live next to the pack in ``<pack>.review.json``.  A review is
keyed by kind and window so it survives re-detection and remains valid when the
pack is opened on another machine.
"""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import asdict, dataclass, field
from pathlib import Path

__all__ = [
    "SESSION_VERSION",
    "Session",
    "save_session",
    "load_session",
    "reviews_path",
    "load_reviews",
    "save_reviews",
    "review_key",
    "review_for",
]

SESSION_VERSION = 1


@dataclass
class Session:
    version: int = SESSION_VERSION
    pack: str = ""
    mf4: str = ""
    offset: float = 0.0
    frame: int = 0
    viewer_tab: int = 0
    bottom_tab: int = 0
    compare_pack: str = ""
    favorites: list[str] = field(default_factory=list)
    derived: list[str] = field(default_factory=list)
    kinds: list[str] = field(default_factory=lambda: ["AEB", "FCW", "LDW"])
    notes: str = ""

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "Session":
        if not isinstance(data, dict):
            raise ValueError("session must be a JSON object")
        session = cls()
        session.version = int(data.get("version", SESSION_VERSION) or SESSION_VERSION)
        session.pack = str(data.get("pack", "") or "")
        session.mf4 = str(data.get("mf4", "") or "")
        session.offset = float(data.get("offset", 0.0) or 0.0)
        session.frame = int(data.get("frame", 0) or 0)
        session.viewer_tab = int(data.get("viewer_tab", 0) or 0)
        session.bottom_tab = int(data.get("bottom_tab", 0) or 0)
        session.compare_pack = str(data.get("compare_pack", "") or "")
        session.favorites = [str(name) for name in (data.get("favorites") or [])]
        session.derived = [str(name) for name in (data.get("derived") or [])]
        kinds = [str(kind).upper() for kind in (data.get("kinds") or [])]
        session.kinds = [k for k in kinds if k in ("AEB", "FCW", "LDW")] or [
            "AEB", "FCW", "LDW"
        ]
        session.notes = str(data.get("notes", "") or "")
        return session


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", suffix=path.suffix, dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
        os.replace(tmp, path)
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass


def save_session(path: str | os.PathLike, session: Session) -> Path:
    path = Path(path)
    _atomic_write(path, json.dumps(session.to_dict(), indent=2) + "\n")
    return path


def load_session(path: str | os.PathLike) -> Session:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if isinstance(data, dict) and "session" in data and isinstance(data["session"], dict):
        data = data["session"]
    return Session.from_dict(data)


# -- reviews ----------------------------------------------------------------


def reviews_path(pack_path: str | os.PathLike) -> Path:
    path = Path(pack_path)
    return path.with_name(path.name + ".review.json")


def review_key(event) -> str:
    kind = str(getattr(event, "kind", "") or "").upper()
    start = float(getattr(event, "start", 0.0) or 0.0)
    end = float(getattr(event, "end", 0.0) or 0.0)
    return f"{kind}:{start:.2f}:{end:.2f}"


def load_reviews(pack_path: str | os.PathLike) -> dict[str, dict]:
    path = reviews_path(pack_path)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    out: dict[str, dict] = {}
    for key, entry in data.items():
        if not isinstance(entry, dict):
            continue
        out[str(key)] = {
            "reviewed": bool(entry.get("reviewed")),
            "note": str(entry.get("note", "") or ""),
            "kind": str(entry.get("kind", "") or ""),
            "start": float(entry.get("start", 0.0) or 0.0),
            "end": float(entry.get("end", 0.0) or 0.0),
            "updated": str(entry.get("updated", "") or ""),
        }
    return out


def save_reviews(pack_path: str | os.PathLike, reviews: dict[str, dict]) -> Path:
    path = reviews_path(pack_path)
    cleaned: dict[str, dict] = {}
    for key, entry in (reviews or {}).items():
        if not isinstance(entry, dict):
            continue
        reviewed = bool(entry.get("reviewed"))
        note = str(entry.get("note", "") or "").strip()
        if not reviewed and not note:
            continue
        cleaned[str(key)] = {
            "reviewed": reviewed,
            "note": note,
            "kind": str(entry.get("kind", "") or ""),
            "start": float(entry.get("start", 0.0) or 0.0),
            "end": float(entry.get("end", 0.0) or 0.0),
            "updated": str(entry.get("updated", "") or ""),
        }
    if not cleaned:
        try:
            path.unlink()
        except OSError:
            pass
        return path
    _atomic_write(path, json.dumps(cleaned, indent=2, sort_keys=True) + "\n")
    return path


def review_for(reviews: dict[str, dict], event) -> dict:
    entry = (reviews or {}).get(review_key(event), {})
    return {
        "reviewed": bool(entry.get("reviewed")),
        "note": str(entry.get("note", "") or ""),
    }
