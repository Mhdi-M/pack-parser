"""Time-aligned "joined" table: pack values + decoded channels + MF4 signals.

One row per pack frame.  The MF4 side is sampled at ``offset + pack_time``, the
same mapping the viewer uses everywhere else, so a row is exactly what the two
views show at that moment.
"""

from __future__ import annotations

import csv
import math
from pathlib import Path

from .align import mf4_speed_series

__all__ = ["join_table", "write_csv", "field_at"]

_PACK_COLUMNS = (
    ("speed_kph", "Speed", "km/h"),
    ("yaw", "Yaw", "rad"),
    ("yaw_rate", "Yaw rate", "rad/s"),
)


def field_at(message, path: str):
    """Follow a dotted path (dict keys and ``[n]`` indices) through ``message``."""
    value = message
    for part in (path or "").split("."):
        if not part:
            continue
        name = part
        index = None
        if part.endswith("]") and "[" in part:
            name, raw = part[:-1].split("[", 1)
            try:
                index = int(raw)
            except ValueError:
                index = None
        if name:
            if isinstance(value, dict):
                value = value.get(name)
            elif isinstance(value, list):
                try:
                    value = value[int(name)]
                except (IndexError, ValueError):
                    return None
            else:
                return None
        if index is not None:
            if isinstance(value, (list, tuple)):
                try:
                    value = value[index]
                except IndexError:
                    return None
            else:
                return None
    return value


def _fmt(value) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        if not math.isfinite(value):
            return ""
        if value == 0:
            return "0"
        return f"{value:.6g}"
    return str(value)


def _nearest(ts, samples, t: float):
    if ts is None or samples is None or len(ts) == 0:
        return None
    import numpy as np

    index = int(np.searchsorted(ts, t))
    if index <= 0:
        chosen = 0
    elif index >= len(ts):
        chosen = len(ts) - 1
    else:
        before, after = index - 1, index
        chosen = before if abs(float(ts[before]) - t) <= abs(float(ts[after]) - t) else after
    try:
        number = float(samples[chosen])
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def join_table(
    pack,
    mf4=None,
    offset: float = 0.0,
    signals: list[str] | None = None,
    frames=None,
    pack_channels: list[tuple[str, str]] | None = None,
    limit: int = 500,
    step: int | None = None,
) -> dict:
    """Build the joined table.

    ``pack_channels`` is a list of ``(channel, field_path)`` pairs; the field may
    be empty to show the whole decoded value.
    """
    if pack is None:
        return {"headers": [], "rows": [], "frames": [], "step": 1}
    times = list(pack.frame_times())
    total = len(times)
    if frames is None:
        selected = list(range(total))
    else:
        selected = sorted({int(f) for f in frames if 0 <= int(f) < total})
    if step is None:
        step = max(1, math.ceil(len(selected) / max(1, int(limit))))
    selected = selected[::max(1, int(step))]
    if len(selected) > max(1, int(limit)):
        selected = selected[: max(1, int(limit))]

    headers = ["frame", "pack_time_s", "mf4_time_s"]
    headers += [label for _key, label, _unit in _PACK_COLUMNS]
    headers += [f"pack {channel}.{field}" if field else f"pack {channel}"
                for channel, field in (pack_channels or [])]

    prepared: dict[str, tuple] = {}
    mf4_speed = None
    if mf4 is not None:
        mf4_speed, _channel = mf4_speed_series(mf4)
        headers.append("mf4 speed kph")
        for name in (signals or []):
            if name not in prepared:
                try:
                    prepared[name] = mf4.signal(name)
                except Exception:  # noqa: BLE001
                    prepared[name] = (None, None)
            headers.append(name)

    rows: list[list[str]] = []
    for index in selected:
        stamp = times[index] if 0 <= index < len(times) else None
        pack_time = None if stamp is None else float(stamp)
        mf4_time = None if pack_time is None else float(offset) + pack_time
        try:
            ego = pack.ego_at(index) or {}
        except Exception:  # noqa: BLE001
            ego = {}
        row = [
            str(index),
            _fmt(pack_time),
            _fmt(mf4_time),
        ]
        row += [_fmt(ego.get(key)) for key, _label, _unit in _PACK_COLUMNS]
        if pack_channels:
            decoded: dict[str, dict | None] = {}
            for channel, field in pack_channels:
                if channel not in decoded:
                    try:
                        decoded[channel] = pack.decode_channel(index, channel)
                    except Exception:  # noqa: BLE001
                        decoded[channel] = None
                value = decoded.get(channel)
                if field:
                    value = field_at(value or {}, field)
                if isinstance(value, (dict, list)):
                    value = str(value)
                row.append(_fmt(value))
        if mf4 is not None:
            speed = None
            if mf4_speed and mf4_time is not None:
                nearest = min(mf4_speed, key=lambda item: abs(item[0] - mf4_time))
                if abs(nearest[0] - mf4_time) <= 2.0:
                    speed = nearest[1]
            row.append(_fmt(speed))
            for name in (signals or []):
                ts, samples = prepared.get(name, (None, None))
                row.append(_fmt(_nearest(ts, samples, mf4_time) if mf4_time is not None else None))
        rows.append(row)

    return {
        "headers": headers,
        "rows": rows,
        "frames": selected,
        "step": step,
        "total_frames": total,
        "mf4": str(getattr(mf4, "path", "") or "") if mf4 is not None else "",
        "signals": list(signals or []),
    }


def write_csv(path: str | Path, table: dict) -> str:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(table.get("headers", []))
        writer.writerows(table.get("rows", []))
    return str(path)
