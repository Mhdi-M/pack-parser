"""Export MF4 events as frame folders with a full signal snapshot."""

from __future__ import annotations

import csv
import json
from datetime import timedelta
from pathlib import Path

from .mf4 import Event, MdfRecording
from .pack import Pack


def _stamp(mdf: MdfRecording, t: float) -> str:
    start = mdf.start_time
    if start is not None:
        return (start + timedelta(seconds=t)).strftime("%Y%m%d-%H%M%S")
    return f"t{t:010.2f}s".replace(".", "")


def _unique(folder: Path) -> Path:
    if not folder.exists():
        return folder
    for i in range(2, 1000):
        cand = folder.with_name(f"{folder.name}_{i}")
        if not cand.exists():
            return cand
    return folder


def _frames_for_window(times: list, offset: float, start: float, end: float) -> list[int]:
    out = []
    for i, t in enumerate(times):
        if t is None:
            continue
        mf4_t = offset + t
        if start <= mf4_t <= end:
            out.append(i)
    return out


def export_events(
    pack: Pack,
    mdf: MdfRecording,
    events: list[Event],
    out_root: str | Path,
    offset: float = 0.0,
    pre: float = 1.5,
    post: float = 1.5,
    signals: list[str] | None = None,
    progress=None,
) -> dict:
    """Write one folder per event and return a manifest.

    Each folder contains the camera frames around the event, `signals.csv` (one
    row: every selected signal at the event start), `objects.csv` (bounding
    boxes with size/label/position) and `frames.csv`.
    """
    out_root = Path(out_root)
    out_root.mkdir(parents=True, exist_ok=True)
    times = pack.frame_times()
    data = mdf.load_all()
    names = sorted(signals if signals else data.keys())

    manifest = {
        "pack": str(pack.path),
        "mf4": str(mdf.path),
        "offset": offset,
        "pre": pre,
        "post": post,
        "events": [],
        "frame_fps": round(pack.fps(), 3),
    }

    for n, event in enumerate(events, 1):
        if progress is not None:
            progress(n - 1, len(events))
        window = (event.start - pre, event.end + post)
        frames = _frames_for_window(times, offset, *window)
        folder = _unique(out_root / f"{pack.path.stem}_{event.kind}_{_stamp(mdf, event.start)}")
        frames_dir = folder / "frames"
        frames_dir.mkdir(parents=True, exist_ok=True)

        written = []
        for idx in frames:
            frame = pack.frame(idx)
            if frame.image is None:
                continue
            path = frames_dir / f"frame_{idx:05d}.jpg"
            path.write_bytes(frame.image.payload)
            written.append((idx, path.name))

        snapshot = mdf.snapshot(event.start, names, preloaded=data)
        _write_csv(
            folder / "signals.csv",
            ["signal", "value", "unit"],
            [(k, _fmt(snapshot.get(k)), mdf.infos().get(k).unit if k in mdf.infos() else "")
             for k in names],
        )

        objects = mdf.objects_at(event.start)
        _write_csv(
            folder / "objects.csv",
            ["id", "class", "label", "length_m", "width_m", "dist_x_m", "dist_y_m",
             "distance_m", "shape_points"],
            [
                [b.object_id, b.cls, b.label, round(b.length, 3), round(b.width, 3),
                 round(b.dist_x, 3), round(b.dist_y, 3), round(b.distance, 3),
                 " ".join(f"{x:.2f},{y:.2f}" for x, y in b.points)]
                for b in objects
            ],
        )

        _write_csv(
            folder / "frames.csv",
            ["frame", "mf4_time_s", "pack_time_s", "file"],
            [[idx, round(offset + times[idx], 3), round(times[idx], 3), name]
             for idx, name in written],
        )

        summary = {
            "kind": event.kind,
            "source": event.source,
            "start": round(event.start, 3),
            "end": round(event.end, 3),
            "duration": round(event.duration, 3),
            "folder": str(folder),
            "frames": len(written),
            "objects": len(objects),
            "signals": len(names),
        }
        (folder / "event.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
        manifest["events"].append(summary)

    if progress is not None:
        progress(len(events), len(events))
    (out_root / "events_manifest.json").write_text(
        json.dumps(manifest, indent=2), encoding="utf-8"
    )
    return manifest


def _fmt(value):
    if isinstance(value, float):
        return f"{value:.6g}"
    if isinstance(value, bytes):
        return value.decode("utf-8", "replace")
    return value


def _write_csv(path: Path, header: list[str], rows) -> None:
    with open(path, "w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(header)
        writer.writerows(rows)
