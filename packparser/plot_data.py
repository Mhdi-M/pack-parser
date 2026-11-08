"""Small, Qt-free helpers that turn recordings into plot-ready series.

The plots tab uses these helpers so the data preparation can be tested without
starting a GUI.  Every series is returned as two plain Python lists with a
finite timestamp on the same x-axis as the rest of the viewer:

* MF4 signals keep their own measurement timestamps.
* Pack metrics are shifted by the MF4/pack offset (if an MF4 is loaded) so
  both sources can be drawn on one shared time axis.
"""

from __future__ import annotations

import math
from typing import Iterable, Sequence

#: key -> (display label, unit).  Keep this list short and meaningful; users
#: can mix these with any MF4 channel in the plots tab.
PACK_METRICS: dict[str, tuple[str, str]] = {
    "speed_kph": ("Pack speed", "km/h"),
    "yaw": ("Pack yaw", "rad"),
    "yaw_rate": ("Pack yaw rate", "rad/s"),
    "object_count": ("Pack objects", "count"),
}


def finite_series(
    timestamps: Iterable | None,
    samples: Iterable | None,
) -> tuple[list[float], list[float]]:
    """Return finite ``(times, values)`` pairs, skipping gaps and bad samples."""
    times: list[float] = []
    values: list[float] = []
    if timestamps is None or samples is None:
        return times, values
    try:
        pairs = zip(timestamps, samples)
    except TypeError:
        return times, values
    for stamp, value in pairs:
        try:
            t = float(stamp)
            v = float(value)
        except (TypeError, ValueError):
            continue
        if math.isfinite(t) and math.isfinite(v):
            times.append(t)
            values.append(v)
    return times, values


def pack_metric_series(
    pack,
    key: str,
    offset: float = 0.0,
) -> tuple[list[float], list[float]]:
    """Read one pack metric for every frame, optionally shifted by ``offset``."""
    times: list[float] = []
    values: list[float] = []
    if pack is None or key not in PACK_METRICS:
        return times, values
    try:
        frame_times = list(pack.frame_times())
    except Exception:  # noqa: BLE001 - plots must never break the viewer
        return times, values
    for index, stamp in enumerate(frame_times):
        if stamp is None:
            continue
        try:
            t = float(stamp) + float(offset)
        except (TypeError, ValueError):
            continue
        value = None
        try:
            if key == "object_count":
                value = len(pack.objects_at(index))
            else:
                ego = pack.ego_at(index) or {}
                value = ego.get(key)
        except Exception:  # noqa: BLE001 - skip a single bad frame
            value = None
        try:
            if value is None:
                continue
            v = float(value)
        except (TypeError, ValueError):
            continue
        if math.isfinite(t) and math.isfinite(v):
            times.append(t)
            values.append(v)
    return times, values


def decimate(
    times: Sequence[float],
    values: Sequence[float],
    max_points: int = 2000,
) -> tuple[list[float], list[float]]:
    """Reduce a series for painting while keeping the first and last sample."""
    count = min(len(times), len(values))
    if count <= 2 or max_points < 3:
        return list(times[:count]), list(values[:count])
    step = max(1, math.ceil(count / max(1, int(max_points))))
    out_t = [float(times[i]) for i in range(0, count, step)]
    out_v = [float(values[i]) for i in range(0, count, step)]
    last = count - 1
    if out_t and out_t[-1] != float(times[last]):
        out_t.append(float(times[last]))
        out_v.append(float(values[last]))
    return out_t, out_v
