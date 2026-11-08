"""Two-recording comparison: metric table plus speed overlays.

The Compare tab uses this module to put two packs on one axis.  Only data that
is present in the pack itself is compared (speed, yaw, object counts and the
pack-native AEB/FCW/LDW windows), so the result is meaningful even when no MF4
is attached.
"""

from __future__ import annotations

import math

from .align import pack_event_windows, pack_speed_series

__all__ = ["compare_packs", "pack_stats", "event_windows", "write_csv"]

_METRICS = (
    ("frames", "Frames", ""),
    ("duration_s", "Duration", "s"),
    ("fps", "Frame rate", "fps"),
    ("speed_min_kph", "Speed min", "km/h"),
    ("speed_max_kph", "Speed max", "km/h"),
    ("speed_mean_kph", "Speed mean", "km/h"),
    ("yaw_rate_max", "Yaw-rate max", "rad/s"),
    ("objects_mean", "Objects mean", ""),
    ("objects_max", "Objects max", ""),
    ("event_count", "Pack events", ""),
)


def _value(pack, index: int, key: str):
    try:
        value = (pack.ego_at(index) or {}).get(key)
        return None if value is None else float(value)
    except Exception:  # noqa: BLE001
        return None


def pack_stats(pack, object_step: int = 5) -> dict:
    """Summary statistics for one pack."""
    out: dict = {
        "path": str(getattr(pack, "path", "") or ""),
        "name": getattr(getattr(pack, "path", None), "name", "") or "",
        "frames": len(getattr(pack, "frames", []) or []),
    }
    try:
        out["duration_s"] = round(float(pack.duration()), 3)
    except Exception:  # noqa: BLE001
        out["duration_s"] = None
    try:
        out["fps"] = round(float(pack.fps()), 3)
    except Exception:  # noqa: BLE001
        out["fps"] = None

    speeds = pack_speed_series(pack)
    if speeds:
        values = [value for _t, value in speeds]
        out["speed_min_kph"] = round(min(values), 2)
        out["speed_max_kph"] = round(max(values), 2)
        out["speed_mean_kph"] = round(sum(values) / len(values), 2)
        out["speed_samples"] = len(values)
    else:
        out["speed_min_kph"] = out["speed_max_kph"] = out["speed_mean_kph"] = None
        out["speed_samples"] = 0

    yaw_max = None
    for index in range(out["frames"]):
        value = _value(pack, index, "yaw_rate")
        if value is not None:
            yaw_max = abs(value) if yaw_max is None else max(yaw_max, abs(value))
    out["yaw_rate_max"] = None if yaw_max is None else round(yaw_max, 4)

    counts: list[int] = []
    if out["frames"]:
        for index in range(0, out["frames"], max(1, int(object_step))):
            try:
                counts.append(len(pack.objects_at(index)))
            except Exception:  # noqa: BLE001
                continue
    out["objects_mean"] = round(sum(counts) / len(counts), 2) if counts else None
    out["objects_max"] = max(counts) if counts else None

    try:
        event_counts = pack.event_counts()
    except Exception:  # noqa: BLE001
        event_counts = {}
    out["event_counts"] = {kind: int(event_counts.get(kind, 0)) for kind in ("AEB", "FCW", "LDW")}
    out["event_count"] = sum(out["event_counts"].values())
    return out


def event_windows(pack) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {"AEB": [], "FCW": [], "LDW": []}
    for kind in out:
        for start, end, samples in pack_event_windows(pack, kind):
            out[kind].append({
                "start": round(start, 3),
                "end": round(end, 3),
                "duration": round(end - start, 3),
                "samples": samples,
            })
    return out


def compare_packs(a, b) -> dict:
    """Compare two packs.  ``a`` is the currently open pack."""
    stats_a = pack_stats(a)
    stats_b = pack_stats(b)
    rows = []
    for key, label, unit in _METRICS:
        value_a = stats_a.get(key)
        value_b = stats_b.get(key)
        delta = None
        if isinstance(value_a, (int, float)) and isinstance(value_b, (int, float)):
            delta = round(float(value_a) - float(value_b), 3)
        rows.append({
            "key": key,
            "metric": label,
            "unit": unit,
            "a": value_a,
            "b": value_b,
            "delta": delta,
        })
    series_a = pack_speed_series(a)
    series_b = pack_speed_series(b)
    events = {"a": event_windows(a), "b": event_windows(b)}
    return {
        "a": stats_a,
        "b": stats_b,
        "rows": rows,
        "series": {
            "a": {
                "name": stats_a.get("name", "A"),
                "t": [round(t, 3) for t, _v in series_a],
                "v": [round(v, 2) for _t, v in series_a],
            },
            "b": {
                "name": stats_b.get("name", "B"),
                "t": [round(t, 3) for t, _v in series_b],
                "v": [round(v, 2) for _t, v in series_b],
            },
        },
        "events": events,
    }


def _fmt(value) -> str:
    if value is None:
        return "—"
    if isinstance(value, float):
        if math.isfinite(value):
            return f"{value:.4g}"
        return "—"
    return str(value)


def write_csv(path, result: dict) -> str:
    """Write the metric table (and event windows) as CSV."""
    from pathlib import Path

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = ["metric,a,b,delta,unit"]
    for row in result.get("rows", []):
        lines.append(
            f"{row['metric']},{_fmt(row['a'])},{_fmt(row['b'])},"
            f"{_fmt(row['delta'])},{row.get('unit', '')}"
        )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return str(path)
