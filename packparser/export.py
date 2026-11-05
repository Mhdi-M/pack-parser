"""Export selected channels and frames from a pack to a directory."""

from __future__ import annotations

import csv
import json
from datetime import datetime, timezone
from pathlib import Path

from .pack import Pack

#: Data kinds the tool can actually extract.  The pack's own channel schema is
#: not decoded yet, so these are the concrete streams rather than channel names.
CHANNELS: dict[str, str] = {
    "camera": "Camera images (JPEG), one per frame",
    "messages": "Decoded protobuf message per frame (JSON)",
    "raw": "Opaque per-frame blocks (.bin, not yet decoded)",
}


def available_channels() -> list[dict]:
    return [{"id": k, "description": v} for k, v in CHANNELS.items()]


def _select_frames(pack: Pack, frames) -> list[int]:
    if frames is None:
        return list(range(len(pack.frames)))
    if isinstance(frames, range):
        return list(frames)
    if isinstance(frames, (tuple, list)) and len(frames) == 2 and all(
        isinstance(x, int) for x in frames
    ):
        start, stop = frames
        return list(range(max(0, start), min(len(pack.frames), stop)))
    return [int(x) for x in frames if 0 <= int(x) < len(pack.frames)]


def export(
    pack: Pack,
    out_dir: str | Path,
    channels: list[str] | None = None,
    frames=None,
    write_csv: bool = True,
) -> dict:
    """Write the selected data to `out_dir` and return the manifest."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    selected = [c for c in (channels or list(CHANNELS)) if c in CHANNELS]
    if not selected:
        raise ValueError(f"no known channel in {channels!r}; pick from {list(CHANNELS)}")
    frame_ids = _select_frames(pack, frames)

    dirs: dict[str, Path] = {}
    for c in selected:
        d = out / {"camera": "camera", "messages": "messages", "raw": "raw"}[c]
        d.mkdir(exist_ok=True)
        dirs[c] = d

    written = {"frames": len(frame_ids), "files": 0, "bytes": 0}
    rows: list[dict] = []

    for idx in frame_ids:
        frame = pack.frame(idx)
        row = {"frame": idx, "offset": frame.offset, "tag": frame.tag}
        if "camera" in dirs and frame.image is not None:
            p = dirs["camera"] / f"frame_{idx:05d}.jpg"
            p.write_bytes(frame.image.payload)
            row["camera"] = p.name
            written["files"] += 1
            written["bytes"] += frame.image.length
        if "messages" in dirs and frame.message is not None:
            p = dirs["messages"] / f"frame_{idx:05d}.json"
            p.write_text(pack.message_json(idx), encoding="utf-8")
            row["message"] = p.name
            written["files"] += 1
            written["bytes"] += frame.message.length
        if "raw" in dirs:
            blob = pack.opaque_bytes(idx)
            if blob:
                p = dirs["raw"] / f"frame_{idx:05d}.bin"
                p.write_bytes(blob)
                row["raw"] = p.name
                written["files"] += 1
                written["bytes"] += len(blob)
        rows.append(row)

    manifest = {
        "pack": str(pack.path),
        "pack_size": pack.data.size,
        "created": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "channels": selected,
        "frame_count": len(pack.frames),
        "exported_frames": frame_ids,
        "written": written,
        "notes": [
            "camera: exact JPEG bytes as stored in the pack",
            "messages: protobuf decoded generically (field numbers only, no schema)",
            "raw: blocks the container reader does not resynchronise yet",
        ],
    }
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    if write_csv:
        with open(out / "index.csv", "w", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=["frame", "offset", "tag", "camera", "message", "raw"])
            writer.writeheader()
            for row in rows:
                writer.writerow(row)

    return manifest
