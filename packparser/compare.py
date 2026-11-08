"""Two-recording comparison: metric table plus speed overlays.

The Compare tab uses this module to put two packs on one axis.  Only data that
is present in the pack itself is compared (speed, yaw, object counts and the
pack-native AEB/FCW/LDW windows), so the result is meaningful even when no MF4
is attached.
"""

from __future__ import annotations

import math

from .align import pack_event_windows, pack_speed_series

__all__ = [
    "compare_packs",
    "pack_stats",
    "event_windows",
    "mf4_stats",
    "compare_mf4",
    "code_evidence_rows",
    "write_csv",
]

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


# -- MF4 comparison ---------------------------------------------------------

def mf4_stats(mf4) -> dict:
    """A compact inventory of one MF4 recording."""
    if mf4 is None:
        return {}
    try:
        summary = mf4.summary()
    except Exception:  # noqa: BLE001
        summary = {}
    try:
        names = set(mf4.signal_names())
    except Exception:  # noqa: BLE001
        names = set()
    try:
        events = list(mf4.detect_events(("AEB", "FCW", "LDW")))
    except Exception:  # noqa: BLE001
        events = []
    counts = {
        kind: sum(
            1 for event in events
            if str(getattr(event, "kind", "")).upper() == kind
        )
        for kind in ("AEB", "FCW", "LDW")
    }
    return {
        "path": str(getattr(mf4, "path", "") or summary.get("path", "")),
        "duration": summary.get("duration"),
        "channels": summary.get("channels", len(names)),
        "start_time": summary.get("start_time"),
        "events": counts,
        "event_count": len(events),
        "signal_names": names,
    }


def compare_mf4(a, b) -> dict:
    """Compare two MF4 recordings: duration, channels, events and coverage."""
    stats_a = mf4_stats(a)
    stats_b = mf4_stats(b)
    names_a = stats_a.get("signal_names") or set()
    names_b = stats_b.get("signal_names") or set()
    common = sorted(names_a & names_b)
    only_a = sorted(names_a - names_b)
    only_b = sorted(names_b - names_a)

    rows: list[dict] = []

    def add(label: str, key_a, key_b, unit: str = ""):
        delta = None
        if isinstance(key_a, (int, float)) and isinstance(key_b, (int, float)):
            delta = round(float(key_a) - float(key_b), 3)
        rows.append({
            "metric": label,
            "unit": unit,
            "a": key_a,
            "b": key_b,
            "delta": delta,
        })

    add("Duration", stats_a.get("duration"), stats_b.get("duration"), "s")
    add("Channels", stats_a.get("channels"), stats_b.get("channels"))
    add("Common signal names", len(common), len(common))
    add("Only in A", len(only_a), None)
    add("Only in B", None, len(only_b))
    for kind in ("AEB", "FCW", "LDW"):
        add(
            f"{kind} events",
            (stats_a.get("events") or {}).get(kind),
            (stats_b.get("events") or {}).get(kind),
        )
    add("All detected events", stats_a.get("event_count"), stats_b.get("event_count"))
    return {
        "a": stats_a,
        "b": stats_b,
        "rows": rows,
        "common": common,
        "only_a": only_a,
        "only_b": only_b,
    }


# -- code comparison --------------------------------------------------------

def _evidence_value(evidence: dict, key: str):
    if not isinstance(evidence, dict):
        return None
    if key == "version":
        return evidence.get("ref") or evidence.get("ref_label") or ""
    if key == "commit":
        return evidence.get("commit") or ""
    if key == "files":
        return len(evidence.get("files") or [])
    if key == "hits":
        return len(evidence.get("hits") or [])
    if key == "thresholds":
        return len(evidence.get("thresholds") or [])
    if key == "conditions":
        return len(evidence.get("conditions") or [])
    if key == "signals":
        return len(evidence.get("matched_signals") or [])
    if key == "triggers":
        return len(evidence.get("active_triggers") or [])
    if key == "inhibits":
        return len(evidence.get("active_inhibits") or [])
    if key == "conclusion":
        conclusion = evidence.get("conclusion") or {}
        return str(conclusion.get("status") or "inconclusive")
    if key == "headline":
        conclusion = evidence.get("conclusion") or {}
        return str(conclusion.get("headline") or "Not enough data to conclude.")
    return None


def code_evidence_rows(evidence_a: dict, evidence_b: dict) -> list[dict]:
    """Rows for comparing two versions of the same code evidence."""
    labels = (
        ("Version", "version", ""),
        ("Commit", "commit", ""),
        ("Files with references", "files", ""),
        ("Reference lines", "hits", ""),
        ("Thresholds", "thresholds", ""),
        ("Conditions", "conditions", ""),
        ("Matched MF4 signals", "signals", ""),
        ("Active triggers", "triggers", ""),
        ("Active inhibitors", "inhibits", ""),
        ("Conclusion", "conclusion", ""),
    )
    rows = []
    for label, key, unit in labels:
        rows.append({
            "metric": label,
            "unit": unit,
            "a": _evidence_value(evidence_a, key),
            "b": _evidence_value(evidence_b, key),
            "delta": None,
        })
    return rows
    return str(path)
