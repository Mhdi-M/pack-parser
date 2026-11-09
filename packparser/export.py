"""Export selected data from a pack (and optional MF4) to a directory.

The export is deliberately self-describing: every CSV has a stable header and
the manifest records exactly which groups were selected and where each file
lives.  The viewer uses the same extractors, so exported numbers cannot drift
from what is on screen.
"""

from __future__ import annotations

import bisect
import csv
import json
from contextlib import ExitStack
from datetime import datetime, timezone
from pathlib import Path

from . import channels as channel_data
from .pack import Pack

#: Data kinds the tool can extract.  Keeping this registry in one place means
#: the Save-data panel and the `available_channels()` API never disagree.
CHANNELS: dict[str, str] = {
    "camera": "Camera images (JPEG), one per frame",
    "messages": "Decoded protobuf message per frame (JSON)",
    "objects": "Valid object boxes per frame (CSV)",
    "lanes": "Lane boundaries per frame (CSV)",
    "ego": "Ego / odometry values per frame (CSV)",
    "channels": "All decoded pack channels per frame (JSON)",
    "events": "Pack event state per frame (CSV)",
    "plots": "Compact plot timeline per frame (CSV)",
    "raw": "Opaque per-frame blocks (BIN)",
    "mf4_signals": "Every MF4 signal sample in the pack window (CSV)",
    "mf4_geometry": "MF4 objects and lanes at each frame time (CSV)",
    "mf4_events": "Detected MF4 AEB / FCW / LDW windows (CSV)",
}

#: Directory names inside the chosen export folder.
DIRS = {
    "camera": "camera",
    "messages": "messages",
    "channels": "channels",
    "raw": "raw",
    "objects": "objects",
    "lanes": "lanes",
    "ego": "ego",
    "events": "events",
    "plots": "plots",
    "mf4_signals": "mf4_signals",
    "mf4_geometry": "mf4_geometry",
    "mf4_events": "mf4_events",
}

FRAME_FIELDS = ["frame", "time_s", "offset", "tag"]

OBJECT_FIELDS = [
    "frame", "time_s", "channel", "object_id", "uid", "class", "label",
    "type_id", "type_name", "confidence", "x_m", "y_m", "distance_m",
    "length_m", "width_m", "height_m", "heading_rad", "speed_mps",
    "pixel_x", "pixel_y", "pixel_w", "pixel_h",
]

LANE_FIELDS = [
    "frame", "time_s", "lane_index", "id", "side", "confidence",
    "width_m", "point_index", "x_m", "y_m",
]

EGO_FIELDS = [
    "frame", "time_s", "speed_mps", "speed_kph", "speed_abs_mps",
    "speed_abs_kph", "gear", "direction", "yaw", "yaw_rate",
    "x_m", "y_m", "ax_mps2", "ay_mps2",
]

EVENT_FIELDS = ["frame", "time_s", "AEB", "FCW", "LDW", "active"]
PLOT_FIELDS = [
    "frame", "time_s", "speed_abs_kph", "gear", "objects", "lanes",
    "AEB", "FCW", "LDW",
]
MF4_GEOMETRY_FIELDS = [
    "frame", "time_s", "mf4_time_s", "kind", "object_id", "class", "label",
    "side", "confidence", "length_m", "width_m", "x_m", "y_m",
    "distance_m", "heading_rad", "point_index", "point_x_m", "point_y_m",
]
MF4_EVENT_FIELDS = [
    "kind", "source", "start_s", "end_s", "duration_s", "peak", "samples",
    "frame_start", "frame_end",
]


def available_channels() -> list[dict]:
    return [{"id": key, "description": value} for key, value in CHANNELS.items()]


def _select_frames(pack: Pack, frames) -> list[int]:
    if frames is None:
        return list(range(len(pack.frames)))
    if isinstance(frames, range):
        return [i for i in frames if 0 <= i < len(pack.frames)]
    if isinstance(frames, (tuple, list)) and len(frames) == 2 and all(
        isinstance(x, int) for x in frames
    ):
        start, stop = frames
        return list(range(max(0, start), min(len(pack.frames), stop)))
    return [int(x) for x in frames if 0 <= int(x) < len(pack.frames)]


def _num(value, digits: int = 6):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return ""
    if number != number or number in (float("inf"), float("-inf")):
        return ""
    return round(number, digits)


def _scalar(value):
    """Make an MF4 sample safe for one CSV cell."""
    try:
        if hasattr(value, "item"):
            value = value.item()
        if isinstance(value, bytes):
            return value.decode("utf-8", "replace").strip("\x00")
        if isinstance(value, (list, tuple)):
            return " | ".join(str(_scalar(v)) for v in value)
        if hasattr(value, "__len__") and not isinstance(value, str):
            return None
        return value
    except Exception:  # noqa: BLE001
        return None


def _frame_abs_times(pack: Pack, frames: list[int], offset: float) -> list[float | None]:
    times = pack.frame_times()
    out: list[float | None] = []
    for index in frames:
        t = times[index] if 0 <= index < len(times) else None
        out.append(None if t is None else float(t) + float(offset))
    return out


def _nearest_frame(abs_times: list[float | None], value: float) -> int | None:
    pairs = [(i, t) for i, t in enumerate(abs_times) if t is not None]
    if not pairs:
        return None
    values = [t for _, t in pairs]
    position = bisect.bisect_left(values, value)
    choices = []
    if position > 0:
        choices.append(pairs[position - 1])
    if position < len(pairs):
        choices.append(pairs[position])
    return min(choices, key=lambda item: abs(item[1] - value))[0]


def _add_file(out: Path, written: dict, path: Path) -> None:
    written["files"] += 1
    written["bytes"] += path.stat().st_size if path.exists() else 0


def export(
    pack: Pack,
    out_dir: str | Path,
    channels: list[str] | None = None,
    frames=None,
    write_csv: bool = True,
    *,
    mf4=None,
    offset: float = 0.0,
    progress=None,
    cancelled=None,
) -> dict:
    """Write the selected data to ``out_dir`` and return the manifest.

    ``progress(done, total)`` is called after each frame and each MF4 channel;
    ``cancelled()`` is polled between units so the Cancel button stops promptly.
    A cancelled export still leaves a valid manifest with ``"cancelled": true``.
    """
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    default_channels = [key for key in CHANNELS if not key.startswith("mf4_")]
    selected = [c for c in (channels or default_channels) if c in CHANNELS]
    if not selected:
        raise ValueError(f"no known channel in {channels!r}; pick from {list(CHANNELS)}")
    if any(c.startswith("mf4_") for c in selected) and mf4 is None:
        raise ValueError("MF4 groups were selected but no MF4 recording is loaded")

    frame_ids = _select_frames(pack, frames)
    offset = float(offset or 0.0)
    dirs: dict[str, Path] = {}
    for key in selected:
        if key in DIRS:
            folder = out / DIRS[key]
            folder.mkdir(exist_ok=True)
            dirs[key] = folder

    abs_times = _frame_abs_times(pack, frame_ids, offset)
    has_mf4 = mf4 is not None
    mf4_signals = has_mf4 and "mf4_signals" in selected
    signal_names = list(mf4.signal_names()) if mf4_signals else []
    total_work = len(frame_ids) + len(signal_names) + (1 if has_mf4 and "mf4_events" in selected else 0)
    done_work = 0

    def tick() -> None:
        nonlocal done_work
        done_work += 1
        if progress is not None:
            progress(done_work, max(1, total_work))

    def stop_requested() -> bool:
        try:
            return bool(cancelled and cancelled())
        except Exception:  # noqa: BLE001
            return False

    written = {"frames": len(frame_ids), "files": 0, "bytes": 0, "cancelled": False}
    rows: list[dict] = []
    csv_paths: list[Path] = []
    was_cancelled = False

    with ExitStack() as stack:
        writers: dict[str, csv.DictWriter] = {}

        def open_csv(key: str, filename: str, fields: list[str]) -> csv.DictWriter:
            path = dirs[key] / filename
            handle = stack.enter_context(open(path, "w", newline="", encoding="utf-8"))
            writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
            writer.writeheader()
            csv_paths.append(path)
            writers[key] = writer
            return writer

        if write_csv:
            if "objects" in dirs:
                open_csv("objects", "objects.csv", OBJECT_FIELDS)
            if "lanes" in dirs:
                open_csv("lanes", "lanes.csv", LANE_FIELDS)
            if "ego" in dirs:
                open_csv("ego", "ego.csv", EGO_FIELDS)
            if "events" in dirs:
                open_csv("events", "events.csv", EVENT_FIELDS)
            if "plots" in dirs:
                open_csv("plots", "plots.csv", PLOT_FIELDS)
            if has_mf4 and "mf4_geometry" in dirs:
                open_csv("mf4_geometry", "mf4_geometry.csv", MF4_GEOMETRY_FIELDS)
            if has_mf4 and "mf4_events" in dirs:
                open_csv("mf4_events", "mf4_events.csv", MF4_EVENT_FIELDS)
            if mf4_signals:
                open_csv("mf4_signals", "mf4_signals.csv",
                         ["frame", "frame_time_s", "time_s", "signal", "value", "unit"])

        for index, abs_t in zip(frame_ids, abs_times):
            if stop_requested():
                was_cancelled = True
                break
            frame = pack.frame(index)
            t = (abs_t - offset) if abs_t is not None else None
            row = {
                "frame": index,
                "time_s": _num(t, 6),
                "offset": frame.offset,
                "tag": frame.tag,
            }

            if "camera" in dirs and frame.image is not None:
                path = dirs["camera"] / f"frame_{index:05d}.jpg"
                path.write_bytes(frame.image.payload)
                row["camera"] = path.name
                _add_file(out, written, path)
            if "messages" in dirs and frame.message is not None:
                path = dirs["messages"] / f"frame_{index:05d}.json"
                path.write_text(pack.message_json(index), encoding="utf-8")
                row["message"] = path.name
                _add_file(out, written, path)
            if "channels" in dirs:
                payload = {}
                for name, sample in pack.channels_at(index).items():
                    try:
                        payload[name] = channel_data.decode_payload(name, sample.payload)
                    except Exception:  # noqa: BLE001
                        payload[name] = {"error": "could not decode",
                                         "bytes": len(sample.payload or b"")}
                path = dirs["channels"] / f"frame_{index:05d}.json"
                path.write_text(
                    json.dumps(payload, indent=1, ensure_ascii=False, default=str),
                    encoding="utf-8",
                )
                row["channels"] = path.name
                _add_file(out, written, path)
            if "raw" in dirs:
                blob = pack.opaque_bytes(index)
                if blob:
                    path = dirs["raw"] / f"frame_{index:05d}.bin"
                    path.write_bytes(blob)
                    row["raw"] = path.name
                    _add_file(out, written, path)

            objects = pack.objects_at(index) if (
                "objects" in dirs or "plots" in dirs or "ego" in dirs
            ) else []
            lanes = pack.lanes_at(index) if (
                "lanes" in dirs or "plots" in dirs
            ) else []
            ego = pack.ego_at(index) if ("ego" in dirs or "plots" in dirs) else {}
            active = pack.events_at(index) if (
                "events" in dirs or "plots" in dirs
            ) else {}

            if write_csv and "objects" in dirs:
                writer = writers["objects"]
                for box in objects:
                    size = box.pixel_size
                    rect = box.rect or (None, None, None, None)
                    writer.writerow({
                        "frame": index, "time_s": _num(t, 6),
                        "channel": box.channel, "object_id": box.object_id,
                        "uid": box.uid, "class": box.cls, "label": box.label,
                        "type_id": box.type_id, "type_name": box.type_name,
                        "confidence": _num(box.conf, 3),
                        "x_m": _num(box.dist_x, 4), "y_m": _num(box.dist_y, 4),
                        "distance_m": _num(box.distance, 4),
                        "length_m": _num(box.length, 4),
                        "width_m": _num(box.width, 4),
                        "height_m": _num(box.height, 4),
                        "heading_rad": _num(box.heading, 4),
                        "speed_mps": _num(box.speed, 3),
                        "pixel_x": _num(rect[0], 1),
                        "pixel_y": _num(rect[1], 1),
                        "pixel_w": _num(size[0] if size else None, 1),
                        "pixel_h": _num(size[1] if size else None, 1),
                    })
            if write_csv and "lanes" in dirs:
                writer = writers["lanes"]
                for lane_index, lane in enumerate(lanes):
                    for point_index, (x, y) in enumerate(lane.get("points") or []):
                        writer.writerow({
                            "frame": index, "time_s": _num(t, 6),
                            "lane_index": lane_index,
                            "id": lane.get("id", ""),
                            "side": lane.get("side", ""),
                            "confidence": _num(lane.get("confidence"), 3),
                            "width_m": _num(lane.get("width"), 4),
                            "point_index": point_index,
                            "x_m": _num(x, 4), "y_m": _num(y, 4),
                        })
            if write_csv and "ego" in dirs:
                writers["ego"].writerow({
                    "frame": index, "time_s": _num(t, 6),
                    "speed_mps": _num(ego.get("speed_mps"), 4),
                    "speed_kph": _num(ego.get("speed_kph"), 3),
                    "speed_abs_mps": _num(ego.get("speed_abs_mps"), 4),
                    "speed_abs_kph": _num(ego.get("speed_abs_kph"), 3),
                    "gear": ego.get("gear", ""),
                    "direction": ego.get("direction", ""),
                    "yaw": _num(ego.get("yaw", ego.get("yaw_rad")), 4),
                    "yaw_rate": _num(ego.get("yaw_rate"), 4),
                    "x_m": _num(ego.get("x"), 4), "y_m": _num(ego.get("y"), 4),
                    "ax_mps2": _num(ego.get("ax"), 4),
                    "ay_mps2": _num(ego.get("ay"), 4),
                })
            if write_csv and "events" in dirs:
                names = [name for name, value in active.items() if value]
                writers["events"].writerow({
                    "frame": index, "time_s": _num(t, 6),
                    "AEB": int(bool(active.get("AEB"))),
                    "FCW": int(bool(active.get("FCW"))),
                    "LDW": int(bool(active.get("LDW"))),
                    "active": "|".join(sorted(names)),
                })
            if write_csv and "plots" in dirs:
                writers["plots"].writerow({
                    "frame": index, "time_s": _num(t, 6),
                    "speed_abs_kph": _num(ego.get("speed_abs_kph"), 3),
                    "gear": ego.get("gear", ""),
                    "objects": len(objects), "lanes": len(lanes),
                    "AEB": int(bool(active.get("AEB"))),
                    "FCW": int(bool(active.get("FCW"))),
                    "LDW": int(bool(active.get("LDW"))),
                })

            if write_csv and has_mf4 and "mf4_geometry" in dirs and abs_t is not None:
                writer = writers["mf4_geometry"]
                for box in mf4.objects_at(abs_t):
                    writer.writerow({
                        "frame": index, "time_s": _num(t, 6),
                        "mf4_time_s": _num(abs_t, 6), "kind": "object",
                        "object_id": box.object_id, "class": box.cls,
                        "label": box.label,
                        "length_m": _num(box.length, 4),
                        "width_m": _num(box.width, 4),
                        "x_m": _num(box.dist_x, 4),
                        "y_m": _num(box.dist_y, 4),
                        "distance_m": _num(box.distance, 4),
                        "heading_rad": _num(box.heading, 4),
                    })
                for lane in mf4.lanes_at(abs_t):
                    for point_index, (x, y) in enumerate(lane.get("points") or []):
                        writer.writerow({
                            "frame": index, "time_s": _num(t, 6),
                            "mf4_time_s": _num(abs_t, 6), "kind": "lane",
                            "side": lane.get("side", ""),
                            "confidence": _num(lane.get("confidence"), 3),
                            "point_index": point_index,
                            "point_x_m": _num(x, 4),
                            "point_y_m": _num(y, 4),
                        })

            rows.append(row)
            tick()

        if write_csv and mf4_signals and not was_cancelled:
            writer = writers["mf4_signals"]
            valid = [
                (float(t), frame_ids[i])
                for i, t in enumerate(abs_times) if t is not None
            ]
            valid.sort(key=lambda item: item[0])
            valid_times = [item[0] for item in valid]
            low = valid_times[0] if valid_times else None
            high = valid_times[-1] if valid_times else None
            if low is not None and high is not None:
                # Include the samples that bracket each selected frame; a
                # one-frame window is zero-width, so an exact time filter would
                # otherwise export no rows at all.
                gaps = [
                    b - a for a, b in zip(valid_times, valid_times[1:]) if b > a
                ]
                step = min(gaps) if gaps else 0.04
                margin = max(0.03, step)
                low -= margin
                high += margin

            def nearest(value: float):
                if not valid:
                    return None, None
                position = bisect.bisect_left(valid_times, value)
                choices = []
                if position > 0:
                    choices.append(valid[position - 1])
                if position < len(valid):
                    choices.append(valid[position])
                return min(choices, key=lambda item: abs(item[0] - value))

            for name in signal_names:
                if stop_requested():
                    was_cancelled = True
                    break
                ts, samples = mf4.signal(name)
                if ts is not None and samples is not None and len(ts):
                    unit = mf4.unit(name)
                    for position, stamp in enumerate(ts):
                        value = float(stamp)
                        if low is not None and value < low:
                            continue
                        if high is not None and value > high:
                            continue
                        sample = _scalar(samples[position])
                        if sample is None:
                            continue
                        frame_time, frame_index = nearest(value)
                        writer.writerow({
                            "frame": "" if frame_index is None else frame_index,
                            "frame_time_s": _num(frame_time, 6),
                            "time_s": _num(value, 6),
                            "signal": name,
                            "value": sample,
                            "unit": unit,
                        })
                tick()

        if write_csv and has_mf4 and "mf4_events" in dirs and not was_cancelled:
            writer = writers["mf4_events"]
            for kind, windows in mf4.event_windows().items():
                for event in windows:
                    start_frame = _nearest_frame(abs_times, float(event.start))
                    end_frame = _nearest_frame(abs_times, float(event.end))
                    writer.writerow({
                        "kind": kind, "source": event.source,
                        "start_s": _num(event.start, 6),
                        "end_s": _num(event.end, 6),
                        "duration_s": _num(event.duration, 6),
                        "peak": event.peak, "samples": event.samples,
                        "frame_start": "" if start_frame is None else frame_ids[start_frame],
                        "frame_end": "" if end_frame is None else frame_ids[end_frame],
                    })
            tick()

    for path in csv_paths:
        _add_file(out, written, path)

    if was_cancelled:
        written["cancelled"] = True
    manifest = {
        "pack": str(pack.path),
        "pack_size": pack.data.size,
        "mf4": str(mf4.path) if has_mf4 else None,
        "offset_s": offset,
        "created": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "channels": selected,
        "frame_count": len(pack.frames),
        "exported_frame_ids": frame_ids,
        "exported_frames": len(frame_ids),
        "written": written,
        "notes": [
            "camera: exact JPEG bytes as stored in the pack",
            "objects: deduplicated valid boxes (VehicleFull preferred over VehicleRear)",
            "lanes: side and confidence from the selected lane channel",
            "ego: signed speed plus magnitude and R/D/N gear",
            "channels: decoded payload for every named pack channel",
            "mf4_signals: every sample in the pack time window, long format",
            "mf4_geometry: fusion objects and lane points at each frame time",
            "frame time = pack time; mf4 time = pack time + offset_s",
            "cancelled: true means the export stopped at the written frame count",
        ],
    }
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    if write_csv:
        path = out / "index.csv"
        with open(path, "w", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(
                fh,
                fieldnames=["frame", "time_s", "offset", "tag", "camera",
                            "message", "channels", "raw"],
                extrasaction="ignore",
            )
            writer.writeheader()
            for row in rows:
                writer.writerow(row)
        _add_file(out, written, path)
        # The index is written after the manifest so include its size there too.
        manifest["written"] = written
        (out / "manifest.json").write_text(
            json.dumps(manifest, indent=2), encoding="utf-8"
        )

    return manifest
