"""Additional export groups: synchronised timeline, recording summary and an
MF4 file of the pack signals for asammdf.

These groups make a saved folder self-sufficient for review and analysis:

* ``synced/synced_timeline.csv`` — one row per frame with pack *and* MF4
  values side by side on both clocks (pack time, MF4 time, wall clock).
* ``summary/recording_summary.json`` + ``.md`` — validation, data-quality
  notes, synchronisation evidence, events and stop distance.
* ``mdf/<pack>_pack_signals.mf4`` — the decoded pack signals written as an
  ASAM MDF 4.10 file whose time axis is the MF4 time axis (when an MF4 is
  loaded), so asammdf shows pack and vehicle data on one time base.
"""

from __future__ import annotations

import json
import math
from datetime import datetime, timedelta, timezone
from pathlib import Path

#: Columns of ``synced_timeline.csv`` with meaning and unit.
SYNCED_COLUMNS: list[tuple[str, str, str]] = [
    ("frame", "Pack frame index", ""),
    ("pack_time_s", "Seconds since the first pack frame", "s"),
    ("mf4_time_s", "Same instant on the MF4 time axis (pack_time_s + offset)", "s"),
    ("wall_clock", "Same instant as local wall-clock time (MF4 header zone)", "ISO 8601"),
    ("pack_speed_kph", "Pack odometry speed, signed (negative = pack says reverse)", "km/h"),
    ("pack_speed_abs_kph", "Pack odometry speed magnitude", "km/h"),
    ("mf4_speed_kph", "MF4 ego speed magnitude at the same instant", "km/h"),
    ("speed_diff_kph", "pack_speed_abs_kph - mf4_speed_kph (sync/decode check)", "km/h"),
    ("pack_gear", "R / D / N derived from the pack speed sign", ""),
    ("pack_yaw_rate", "Pack yaw rate", "rad/s"),
    ("pack_ax_mps2", "Pack longitudinal acceleration", "m/s²"),
    ("pack_objects", "Number of valid pack objects", ""),
    ("pack_lanes", "Number of pack lane boundaries", ""),
    ("pack_target_id", "Nearest in-path pack object (|y| < 1.8 m, x > 0)", ""),
    ("pack_target_x_m", "Longitudinal distance to that object", "m"),
    ("mf4_target_id", "Nearest in-path MF4 fusion object", ""),
    ("mf4_target_x_m", "Longitudinal distance to that object", "m"),
    ("pack_AEB", "Pack (camera) AEB flag", "0/1"),
    ("pack_FCW", "Pack (camera) FCW flag", "0/1"),
    ("mf4_AEB", "MF4 AEB decision active", "0/1"),
    ("mf4_FCW", "MF4 FCW decision active", "0/1"),
    ("mf4_LDW", "MF4 LDW decision active", "0/1"),
]
SYNCED_FIELDS = [name for name, _meaning, _unit in SYNCED_COLUMNS]

IN_PATH_Y_M = 1.8


def _f(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _cell(value, digits: int = 4):
    number = _f(value)
    return "" if number is None else round(number, digits)


def _nearest_in_path(boxes, x_attr: str = "dist_x", y_attr: str = "dist_y"):
    best = None
    for box in boxes or []:
        x = _f(getattr(box, x_attr, None))
        y = _f(getattr(box, y_attr, None))
        if x is None or y is None or x <= 0 or abs(y) >= IN_PATH_Y_M:
            continue
        if best is None or x < best[0]:
            best = (x, getattr(box, "object_id", getattr(box, "uid", "")))
    return best


def _mf4_start(mf4):
    value = getattr(mf4, "start_time", None)
    if callable(value):
        try:
            value = value()
        except Exception:  # noqa: BLE001
            value = None
    return value if isinstance(value, datetime) else None


def collect_frame_table(pack, frame_ids, offset: float, mf4=None,
                        cancelled=None) -> list[dict]:
    """Per-frame joined pack/MF4 values used by the synced CSV and the MDF."""
    import numpy as np

    from .align import mf4_speed_series

    times = pack.frame_times()
    speed_t = speed_v = None
    if mf4 is not None:
        series, _channel = mf4_speed_series(mf4)
        if series:
            speed_t = np.array([t for t, _ in series], dtype=float)
            speed_v = np.abs(np.array([v for _, v in series], dtype=float))
            order = np.argsort(speed_t)
            speed_t, speed_v = speed_t[order], speed_v[order]
    start = _mf4_start(mf4) if mf4 is not None else None
    if start is None:
        from .sync import pack_start_wallclock

        wall = pack_start_wallclock(getattr(pack, "path", ""))
        base = wall
        base_offset = 0.0
    else:
        base = start
        base_offset = float(offset)

    rows: list[dict] = []
    for index in frame_ids:
        if cancelled is not None and cancelled():
            break
        t = times[index] if 0 <= index < len(times) else None
        mf4_t = None if t is None else float(t) + float(offset)
        try:
            ego = pack.ego_at(index) or {}
        except Exception:  # noqa: BLE001
            ego = {}
        try:
            boxes = pack.objects_at(index)
        except Exception:  # noqa: BLE001
            boxes = []
        try:
            lanes = pack.lanes_at(index)
        except Exception:  # noqa: BLE001
            lanes = []
        try:
            flags = pack.events_at(index) or {}
        except Exception:  # noqa: BLE001
            flags = {}
        pack_target = _nearest_in_path(boxes)
        mf4_speed = None
        mf4_target = None
        mf4_flags: dict = {}
        if mf4 is not None and mf4_t is not None:
            if speed_t is not None and speed_t[0] <= mf4_t <= speed_t[-1]:
                mf4_speed = float(np.interp(mf4_t, speed_t, speed_v))
            try:
                mf4_target = _nearest_in_path(mf4.objects_at(mf4_t))
            except Exception:  # noqa: BLE001
                mf4_target = None
            try:
                mf4_flags = mf4.active_events(mf4_t) or {}
            except Exception:  # noqa: BLE001
                mf4_flags = {}
        wall_clock = ""
        if base is not None and t is not None:
            instant = base + timedelta(seconds=float(t) + base_offset)
            wall_clock = instant.isoformat(timespec="milliseconds")
        speed_abs = _f(ego.get("speed_abs_kph"))
        rows.append({
            "frame": index,
            "pack_time_s": t,
            "mf4_time_s": mf4_t if mf4 is not None else None,
            "wall_clock": wall_clock,
            "pack_speed_kph": _f(ego.get("speed_kph")),
            "pack_speed_abs_kph": speed_abs,
            "mf4_speed_kph": mf4_speed,
            "speed_diff_kph": (
                None if speed_abs is None or mf4_speed is None
                else speed_abs - mf4_speed
            ),
            "pack_gear": ego.get("gear", ""),
            "pack_yaw": _f(ego.get("yaw")),
            "pack_yaw_rate": _f(ego.get("yaw_rate")),
            "pack_ax_mps2": _f(ego.get("ax")),
            "pack_ay_mps2": _f(ego.get("ay")),
            "pack_x_m": _f(ego.get("x")),
            "pack_y_m": _f(ego.get("y")),
            "pack_objects": len(boxes),
            "pack_lanes": len(lanes),
            "pack_target_id": "" if pack_target is None else pack_target[1],
            "pack_target_x_m": None if pack_target is None else pack_target[0],
            "mf4_target_id": "" if mf4_target is None else mf4_target[1],
            "mf4_target_x_m": None if mf4_target is None else mf4_target[0],
            "pack_AEB": int(bool(flags.get("AEB"))),
            "pack_FCW": int(bool(flags.get("FCW"))),
            "mf4_AEB": "" if mf4 is None else int(bool(mf4_flags.get("AEB"))),
            "mf4_FCW": "" if mf4 is None else int(bool(mf4_flags.get("FCW"))),
            "mf4_LDW": "" if mf4 is None else int(bool(mf4_flags.get("LDW"))),
        })
    return rows


def write_synced_csv(path: Path, rows: list[dict]) -> Path:
    import csv

    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=SYNCED_FIELDS, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            out = dict(row)
            for key in ("pack_time_s", "mf4_time_s"):
                value = _f(out.get(key))
                out[key] = "" if value is None else f"{value:.6f}"
            for key in (
                "pack_speed_kph", "pack_speed_abs_kph", "mf4_speed_kph",
                "speed_diff_kph", "pack_target_x_m", "mf4_target_x_m",
            ):
                out[key] = _cell(out.get(key), 3)
            for key in ("pack_yaw_rate", "pack_ax_mps2"):
                out[key] = _cell(out.get(key), 5)
            writer.writerow(out)
    return path


# ---------------------------------------------------------------------------
# MDF
# ---------------------------------------------------------------------------

#: (row key, MDF channel name, unit, comment)
MDF_CHANNELS: list[tuple[str, str, str, str]] = [
    ("frame", "pack.frame", "", "Pack frame index"),
    ("pack_time_s", "pack.time", "s", "Seconds since the first pack frame"),
    ("pack_speed_kph", "pack.speed", "km/h", "Odometry speed, signed by the pack"),
    ("pack_speed_abs_kph", "pack.speed_abs", "km/h", "Odometry speed magnitude"),
    ("gear_code", "pack.gear", "", "-1 = R, 0 = N, 1 = D (from the pack speed sign)"),
    ("pack_yaw", "pack.yaw", "rad", "Odometry heading"),
    ("pack_yaw_rate", "pack.yaw_rate", "rad/s", "Odometry yaw rate"),
    ("pack_ax_mps2", "pack.accel_x", "m/s^2", "Longitudinal acceleration"),
    ("pack_ay_mps2", "pack.accel_y", "m/s^2", "Lateral acceleration"),
    ("pack_x_m", "pack.position_x", "m", "Odometry position X"),
    ("pack_y_m", "pack.position_y", "m", "Odometry position Y"),
    ("pack_objects", "pack.objects", "", "Number of valid objects"),
    ("pack_lanes", "pack.lanes", "", "Number of lane boundaries"),
    ("pack_target_x_m", "pack.target_distance", "m", "Nearest in-path object distance (NaN = none)"),
    ("pack_AEB", "pack.aeb_flag", "", "Camera AEB flag"),
    ("pack_FCW", "pack.fcw_flag", "", "Camera FCW flag"),
]


def write_pack_mdf(path: Path, rows: list[dict], *, mf4=None, offset: float = 0.0,
                   sync: dict | None = None, pack_path: str = "") -> dict:
    """Write the per-frame pack signals as MDF 4.10 and return a short report."""
    import numpy as np
    from asammdf import MDF, Signal

    usable = [row for row in rows if _f(row.get("pack_time_s")) is not None]
    if not usable:
        raise ValueError("no timestamped frames to write")
    times = np.array([
        float(row["pack_time_s"]) + (float(offset) if mf4 is not None else 0.0)
        for row in usable
    ])
    gear_codes = {"R": -1, "N": 0, "D": 1}
    for row in usable:
        row["gear_code"] = gear_codes.get(str(row.get("pack_gear") or "N"), 0)

    signals = []
    for key, name, unit, comment in MDF_CHANNELS:
        values = []
        for row in usable:
            value = _f(row.get(key))
            values.append(np.nan if value is None else value)
        array = np.array(values, dtype=float)
        if key in ("frame", "pack_objects", "pack_lanes", "pack_AEB", "pack_FCW", "gear_code"):
            array = np.nan_to_num(array).astype(np.int32)
        signals.append(Signal(
            samples=array, timestamps=times, name=name, unit=unit, comment=comment,
        ))

    mdf = MDF(version="4.10")
    start = _mf4_start(mf4) if mf4 is not None else None
    if start is None:
        from .sync import pack_start_wallclock

        start = pack_start_wallclock(pack_path)
    if start is not None:
        if start.tzinfo is None:
            start = start.replace(tzinfo=timezone.utc)
        mdf.header.start_time = start
    method = (sync or {}).get("method") or ("manual offset" if mf4 is not None else "none")
    mdf.header.comment = (
        "<HDcomment><TX>Pack Parser export of "
        f"{Path(pack_path).name}. Time axis: "
        + ("MF4 time (pack time + offset "
           f"{float(offset):+.3f} s, {method})" if mf4 is not None else "pack time")
        + "</TX></HDcomment>"
    )
    mdf.append(signals, comment="Pack Parser decoded pack signals")
    mdf.save(str(path), overwrite=True)
    mdf.close()
    return {
        "path": str(path),
        "channels": [name for _key, name, _unit, _comment in MDF_CHANNELS],
        "samples": int(len(times)),
        "time_base": "mf4" if mf4 is not None else "pack",
        "start_time": start.isoformat() if start is not None else None,
    }


# ---------------------------------------------------------------------------
# summary
# ---------------------------------------------------------------------------


def _clean(value):
    """JSON-safe copy (drops numpy arrays / curves, rounds floats)."""
    if isinstance(value, dict):
        return {
            str(k): _clean(v) for k, v in value.items()
            if k not in ("curve",)
        }
    if isinstance(value, (list, tuple)):
        return [_clean(v) for v in value]
    if isinstance(value, float):
        return None if not math.isfinite(value) else round(value, 6)
    if hasattr(value, "item") and not isinstance(value, (str, bytes)):
        try:
            return _clean(value.item())
        except Exception:  # noqa: BLE001
            return str(value)
    if isinstance(value, (str, int, bool)) or value is None:
        return value
    return str(value)


def build_summary(pack, mf4, offset: float, sync: dict | None,
                  frame_ids: list[int], context: dict | None = None,
                  rows: list[dict] | None = None) -> dict:
    from .align import match_events, pack_event_windows

    summary: dict = {
        "generated": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "context": _clean(context or {}),
        "pack": {},
        "validation": {},
        "mf4": None,
        "synchronisation": None,
        "events": [],
        "pack_flags": {},
        "stop_distance": None,
        "agreement": None,
    }
    try:
        summary["pack"] = _clean(pack.summary())
    except Exception as exc:  # noqa: BLE001
        summary["pack"] = {"error": str(exc)}
    try:
        summary["validation"] = _clean(pack.validation(deep=True))
    except Exception as exc:  # noqa: BLE001
        summary["validation"] = {"error": str(exc)}
    try:
        summary["pack_flags"] = {
            kind: [
                {"start_s": round(a, 3), "end_s": round(b, 3), "frames": n}
                for a, b, n in pack_event_windows(pack, kind)
            ]
            for kind in ("AEB", "FCW")
        }
    except Exception:  # noqa: BLE001
        pass
    try:
        summary["stop_distance"] = _clean(pack.stop_distance())
    except Exception:  # noqa: BLE001
        summary["stop_distance"] = None
    if mf4 is not None:
        try:
            summary["mf4"] = _clean(mf4.summary())
        except Exception as exc:  # noqa: BLE001
            summary["mf4"] = {"path": str(getattr(mf4, "path", "")), "error": str(exc)}
        try:
            summary["events"] = _clean(match_events(pack, mf4, offset))
        except Exception:  # noqa: BLE001
            summary["events"] = []
    sync_block = dict(sync or {})
    sync_block["applied_offset_s"] = float(offset)
    if sync and abs(float(sync.get("offset") or 0.0) - float(offset)) > 0.005:
        sync_block["note"] = "the applied offset was changed by hand after auto-sync"
    summary["synchronisation"] = _clean(sync_block) if (sync or mf4 is not None) else None
    if rows:
        diffs = [abs(r["speed_diff_kph"]) for r in rows if _f(r.get("speed_diff_kph")) is not None]
        if diffs:
            diffs.sort()
            summary["agreement"] = {
                "speed_abs_diff_median_kph": round(diffs[len(diffs) // 2], 3),
                "speed_abs_diff_p95_kph": round(diffs[min(len(diffs) - 1, int(len(diffs) * 0.95))], 3),
                "frames_compared": len(diffs),
                "meaning": "|pack speed| vs MF4 speed after synchronisation",
            }
    summary["exported_frames"] = len(frame_ids)
    return summary


def write_summary(folder: Path, summary: dict) -> list[Path]:
    json_path = folder / "recording_summary.json"
    json_path.write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    md_path = folder / "recording_summary.md"
    md_path.write_text(summary_markdown(summary), encoding="utf-8")
    return [json_path, md_path]


def summary_markdown(summary: dict) -> str:
    pack = summary.get("pack") or {}
    validation = summary.get("validation") or {}
    sync = summary.get("synchronisation")
    lines = [
        "# Recording summary",
        "",
        f"Generated: {summary.get('generated', '')}",
        "",
        "## Pack",
        "",
        f"- File: `{pack.get('path', '')}`",
        f"- Frames: {pack.get('frames', '—')} · channels: {pack.get('channels', '—')}",
        f"- Duration: {validation.get('duration_s', '—')} s at "
        f"{round(validation.get('fps') or 0, 2)} fps",
        "",
        "## Data validity",
        "",
        "- Container and frame checks: "
        + ("passed" if validation.get("ok") else "problems found"),
    ]
    for item in validation.get("problems") or []:
        lines.append(f"  - problem: {item}")
    for item in validation.get("warnings") or []:
        lines.append(f"  - warning: {item}")
    agreement = summary.get("agreement")
    if agreement:
        lines.append(
            f"- Speed agreement with the MF4 after sync: median "
            f"{agreement['speed_abs_diff_median_kph']} km/h, 95th percentile "
            f"{agreement['speed_abs_diff_p95_kph']} km/h over "
            f"{agreement['frames_compared']} frames"
        )
    lines += ["", "## Synchronisation", ""]
    if not sync:
        lines.append("No MF4 was loaded; times are pack times.")
    else:
        lines += [
            f"- Applied offset: {sync.get('applied_offset_s', 0):+.3f} s "
            "(MF4 time = pack time + offset)",
            f"- Method: {sync.get('method') or 'manual'}",
            f"- Quality: {sync.get('quality') or '—'} "
            f"(confidence {sync.get('confidence')})",
        ]
        if sync.get("speed_rmse_kph") is not None:
            lines.append(
                f"- Speed residual: {sync['speed_rmse_kph']} km/h · sharpness "
                f"{sync.get('sharpness')} · overlap {sync.get('overlap_s')} s"
            )
        prior = sync.get("prior") if isinstance(sync.get("prior"), dict) else {}
        if prior:
            lines.append(
                f"- File clocks: pack starts {prior.get('pack_start')}, MF4 starts "
                f"{prior.get('mf4_start')} → prior {prior.get('offset')} s"
            )
        if sync.get("note"):
            lines.append(f"- Note: {sync['note']}")
        for warning in sync.get("warnings") or []:
            lines.append(f"- Warning: {warning}")
        if sync.get("reason"):
            lines.append(f"- Reason: {sync['reason']}")
    events = summary.get("events") or []
    if events:
        lines += ["", "## MF4 events", "", "| Kind | MF4 start s | Pack start s | Frame | In pack |",
                  "| --- | --- | --- | --- | --- |"]
        for event in events:
            lines.append(
                f"| {event.get('kind')} | {event.get('start')} | {event.get('pack_start')} | "
                f"{event.get('frame')} | {'yes' if event.get('in_pack') else 'no'} |"
            )
    flags = summary.get("pack_flags") or {}
    if any(flags.values()):
        lines += ["", "## Pack (camera) flags", ""]
        for kind, windows in flags.items():
            for window in windows:
                lines.append(
                    f"- {kind}: {window['start_s']} – {window['end_s']} s "
                    f"({window['frames']} frames)"
                )
    stop = summary.get("stop_distance")
    if isinstance(stop, dict) and stop:
        lines += ["", "## Stop distance", ""]
        for key in ("distance_cm", "frame", "target", "contact", "message"):
            if key in stop:
                lines.append(f"- {key}: {stop[key]}")
    lines.append("")
    return "\n".join(lines)
