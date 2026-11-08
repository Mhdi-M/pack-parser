"""Statistics and crossing search for numeric signal series.

Used by the Signals tab, the reports and the agent tools.  Everything works on
``(timestamps, samples)`` pairs as returned by :class:`packparser.mf4.MdfRecording`.
"""

from __future__ import annotations

import bisect
import math

__all__ = ["nearest_index", "numeric_pairs", "stats", "crossings", "resample"]


def nearest_index(times, t: float) -> int | None:
    if times is None or len(times) == 0:
        return None
    import numpy as np

    index = int(np.searchsorted(times, t))
    if index <= 0:
        return 0
    if index >= len(times):
        return len(times) - 1
    before, after = index - 1, index
    return before if abs(float(times[before]) - t) <= abs(float(times[after]) - t) else after


def numeric_pairs(ts, samples, start: float | None = None,
                  end: float | None = None) -> list[tuple[float, float]]:
    """Finite ``(time, value)`` pairs, optionally clipped to a window."""
    out: list[tuple[float, float]] = []
    if ts is None or samples is None:
        return out
    for stamp, value in zip(ts, samples):
        try:
            stamp = float(stamp)
            number = float(value)
        except (TypeError, ValueError):
            continue
        if not (math.isfinite(stamp) and math.isfinite(number)):
            continue
        if start is not None and stamp < start:
            continue
        if end is not None and stamp > end:
            continue
        out.append((stamp, number))
    return out


def stats(ts, samples, start: float | None = None, end: float | None = None) -> dict:
    """min / max / mean / median / std / rms of a numeric series."""
    pairs = numeric_pairs(ts, samples, start, end)
    if not pairs:
        return {"count": 0}
    values = sorted(value for _, value in pairs)
    count = len(values)
    middle = count // 2
    median = values[middle] if count % 2 else (values[middle - 1] + values[middle]) / 2
    mean = sum(values) / count
    variance = sum((value - mean) ** 2 for value in values) / count
    low_time = min(pairs, key=lambda item: item[1])
    high_time = max(pairs, key=lambda item: item[1])
    return {
        "count": count,
        "min": low_time[1],
        "min_time": low_time[0],
        "max": high_time[1],
        "max_time": high_time[0],
        "mean": mean,
        "median": median,
        "std": math.sqrt(variance),
        "rms": math.sqrt(sum(value * value for value in values) / count),
        "start": pairs[0][0],
        "end": pairs[-1][0],
    }


def crossings(ts, samples, target: float, start: float | None = None,
              end: float | None = None, limit: int = 100,
              tolerance: float = 0.0) -> list[dict]:
    """Times where the signal crosses ``target``.

    A crossing is reported when consecutive samples sit on opposite sides of the
    target (or one equals it, within ``tolerance``).  The time is linearly
    interpolated.  ``direction`` is ``"up"`` or ``"down"``.
    """
    pairs = numeric_pairs(ts, samples, start, end)
    target = float(target)
    tolerance = abs(float(tolerance))
    out: list[dict] = []
    previous: tuple[float, float] | None = None
    for stamp, value in pairs:
        if previous is not None:
            t0, v0 = previous
            a = v0 - target
            b = value - target
            crossed = False
            direction = "up"
            crossing_time = stamp
            if a == 0.0:
                crossed = True
                direction = "up" if b > 0 else "down"
                crossing_time = t0
            elif b == 0.0:
                crossed = True
                direction = "up" if a < 0 else "down"
            elif (a < 0 < b) or (b < 0 < a):
                crossed = True
                direction = "up" if b > a else "down"
                span = value - v0
                crossing_time = t0 if span == 0 else t0 + (target - v0) * (stamp - t0) / span
            elif tolerance and abs(value - target) <= tolerance:
                crossed = True
                direction = "up" if b >= 0 else "down"
            if crossed:
                entry = {
                    "time": float(crossing_time),
                    "direction": direction,
                    "before": v0,
                    "after": value,
                    "index": len(out),
                }
                out.append(entry)
                if len(out) >= max(1, int(limit)):
                    break
        previous = (stamp, value)
    return out


def resample(ts, samples, grid, limit: int = 200000):
    """Nearest-neighbour resampling of a numeric series onto ``grid``."""
    pairs = numeric_pairs(ts, samples)
    if not pairs:
        return [None] * len(grid)
    if len(grid) > limit:
        step = max(1, len(grid) // limit)
        grid = list(grid)[::step]
    times = [pair[0] for pair in pairs]
    values = [pair[1] for pair in pairs]
    out: list[float | None] = []
    for t in grid:
        index = bisect.bisect_left(times, t)
        if index <= 0:
            chosen = 0
        elif index >= len(times):
            chosen = len(times) - 1
        else:
            chosen = index - 1 if abs(times[index - 1] - t) <= abs(times[index] - t) else index
        out.append(values[chosen])
    return out
