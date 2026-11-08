"""Batch event detection over a folder of packs.

Useful for regression sweeps: open every pack in a folder, detect AEB/FCW/LDW
(either from the pack's own flags or from one attached MF4), and write a single
CSV summary.
"""

from __future__ import annotations

import csv
from pathlib import Path

from .align import pack_event_windows
from .pack import open_pack

__all__ = ["find_mf4_for_pack", "batch_detect"]


def _similarity(a: str, b: str) -> int:
    a, b = a.lower(), b.lower()
    score = 0
    for left, right in zip(a, b):
        if left != right:
            break
        score += 1
    return score


def find_mf4_for_pack(pack_path: str | Path, folder: str | Path | None = None) -> Path | None:
    """Find the MF4 next to a pack whose name best matches the pack stem."""
    pack_path = Path(pack_path)
    root = Path(folder) if folder is not None else pack_path.parent
    if not root.is_dir():
        return None
    candidates = sorted(root.glob("*.MF4")) + sorted(root.glob("*.mf4"))
    if not candidates:
        return None
    stem = pack_path.stem
    return max(candidates, key=lambda path: _similarity(stem, path.stem))


def batch_detect(
    folder: str | Path,
    mf4=None,
    kinds=("AEB", "FCW", "LDW"),
    out_csv: str | Path | None = None,
    limit: int = 100,
    offset: float = 0.0,
    auto_align_mf4: bool = False,
    progress=None,
) -> dict:
    """Detect events for every ``*.pack`` in ``folder``.

    When ``mf4`` is omitted the pack's own AEB/FCW flags are used (LDW is not
    available in the pack).  When an MF4 is given, its decision signals are used
    and the same clock offset is applied to every pack unless auto-alignment is
    requested (then each pack gets its own offset).
    """
    folder = Path(folder)
    packs = sorted(folder.glob("*.pack"))
    if limit:
        packs = packs[: max(1, int(limit))]
    kinds = [str(kind).upper() for kind in kinds]
    rows: list[dict] = []
    offsets: dict[str, float] = {}

    if mf4 is not None and auto_align_mf4:
        from .align import auto_align

        shared_offset = None
    else:
        shared_offset = float(offset)

    for number, path in enumerate(packs):
        if progress is not None:
            progress(number, len(packs))
        try:
            pack = open_pack(path)
        except Exception as exc:  # noqa: BLE001
            rows.append({
                "pack": path.name, "kind": "", "start": "", "end": "",
                "duration": "", "samples": "", "source": f"open failed: {exc}",
                "frame": "", "offset": "",
            })
            continue
        pack_offset = shared_offset or 0.0
        if mf4 is not None and auto_align_mf4:
            from .align import auto_align

            result = auto_align(pack, mf4)
            pack_offset = float(result.get("offset", 0.0))
        offsets[path.name] = round(pack_offset, 3)

        if mf4 is not None:
            try:
                events = [event for event in mf4.detect_events(tuple(kinds))]
            except Exception:  # noqa: BLE001
                events = []
            for event in events:
                frame = None
                try:
                    times = pack.frame_times()
                    target = event.start - pack_offset
                    best = None
                    for index, stamp in enumerate(times):
                        if stamp is None:
                            continue
                        delta = abs(float(stamp) - target)
                        if best is None or delta < best[0]:
                            best = (delta, index)
                    frame = None if best is None else best[1]
                except Exception:  # noqa: BLE001
                    frame = None
                rows.append({
                    "pack": path.name,
                    "kind": event.kind,
                    "start": round(event.start, 3),
                    "end": round(event.end, 3),
                    "duration": round(event.duration, 3),
                    "samples": event.samples,
                    "source": event.source,
                    "frame": frame if frame is not None else "",
                    "offset": pack_offset,
                })
        else:
            for kind in kinds:
                for start, end, samples in pack_event_windows(pack, kind):
                    rows.append({
                        "pack": path.name,
                        "kind": kind,
                        "start": round(start, 3),
                        "end": round(end, 3),
                        "duration": round(end - start, 3),
                        "samples": samples,
                        "source": "pack flags",
                        "frame": "",
                        "offset": 0.0,
                    })

    if progress is not None:
        progress(len(packs), len(packs))

    if out_csv is not None:
        out_csv = Path(out_csv)
        out_csv.parent.mkdir(parents=True, exist_ok=True)
        header = ["pack", "kind", "start", "end", "duration", "samples", "source",
                  "frame", "offset"]
        with open(out_csv, "w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=header)
            writer.writeheader()
            writer.writerows(rows)

    return {
        "folder": str(folder),
        "packs": len(packs),
        "events": len(rows),
        "csv": str(out_csv) if out_csv is not None else "",
        "offsets": offsets,
        "rows": rows[:500],
        "truncated": len(rows) > 500,
    }
