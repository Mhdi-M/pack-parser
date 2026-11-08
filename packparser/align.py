"""Automatic clock alignment between a pack and an MF4 recording.

Pack frame timestamps and MF4 timestamps come from unrelated clocks.  The user
could always nudge the offset by hand; this module finds a good starting point
by cross-correlating the ego-speed profile recorded in both files.

The pack stores speed in ``odometry`` (m/s, published as ``speed_kph``).  The
MF4 ego-motion block stores ``sm_req_ego_motion.velocity.x.value`` in m/s.  A
chassis CAN speed channel is used as a fallback and is assumed to be km/h.
"""

from __future__ import annotations

import math

__all__ = [
    "pack_speed_series",
    "mf4_speed_series",
    "auto_align",
    "pack_event_windows",
]

MF4_SPEED_CANDIDATES = (
    ("sm_req_ego_motion.velocity.x.value", "m/s"),
    ("sm_req_ego_motion.velocity.x", "m/s"),
    ("sm_req_can_in_chassis.veh_spd", "km/h"),
    ("sm_req_can_in_chassis.vehicle_speed", "km/h"),
    ("sm_req_can_in_chassis.veh_spd_kph", "km/h"),
)


def pack_speed_series(pack) -> list[tuple[float, float]]:
    """Return ``[(pack_time_s, speed_kph)]`` from the pack's odometry."""
    out: list[tuple[float, float]] = []
    if pack is None:
        return out
    try:
        times = pack.frame_times()
    except Exception:  # noqa: BLE001
        return out
    for index, stamp in enumerate(times):
        if stamp is None:
            continue
        try:
            speed = (pack.ego_at(index) or {}).get("speed_kph")
            speed = float(speed)
        except (TypeError, ValueError, AttributeError):
            continue
        if math.isfinite(speed):
            out.append((float(stamp), speed))
    return out


def _numeric(ts, samples):
    import numpy as np

    if ts is None or samples is None:
        return None, None
    try:
        times = np.asarray(ts, dtype=float)
    except (TypeError, ValueError):
        return None, None
    values: list[float] = []
    for value in samples:
        try:
            number = float(value)
        except (TypeError, ValueError):
            number = math.nan
        values.append(number)
    arr = np.asarray(values, dtype=float)
    good = np.isfinite(times) & np.isfinite(arr)
    if not good.any():
        return None, None
    return times[good], arr[good]


def mf4_speed_series(mf4) -> tuple[list[tuple[float, float]], str]:
    """Return ``([(mf4_time_s, speed_kph)], channel)`` or ``([], "")``."""
    if mf4 is None:
        return [], ""
    try:
        names = set(mf4.signal_names())
    except Exception:  # noqa: BLE001
        return [], ""
    for name, unit in MF4_SPEED_CANDIDATES:
        if name not in names:
            continue
        ts, samples = mf4.signal(name)
        times, values = _numeric(ts, samples)
        if times is None or len(times) < 3:
            continue
        scale = 3.6 if unit == "m/s" else 1.0
        observed = (mf4.unit(name) or "").lower()
        if "m/s" in observed or "mps" in observed:
            scale = 3.6
        elif "km" in observed or "kph" in observed:
            scale = 1.0
        return [(float(t), float(v) * scale) for t, v in zip(times, values)], name
    return [], ""


def pack_event_windows(pack, kind: str, min_gap: float = 0.5,
                       min_samples: int = 2) -> list[tuple[float, float, int]]:
    """Runs of a pack-native event flag as ``(start, end, samples)``."""
    if pack is None:
        return []
    try:
        times = pack.frame_times()
    except Exception:  # noqa: BLE001
        return []
    active: list[tuple[float, int]] = []
    for index, stamp in enumerate(times):
        if stamp is None:
            continue
        try:
            on = bool((pack.events_at(index) or {}).get(kind))
        except Exception:  # noqa: BLE001
            on = False
        if on:
            active.append((float(stamp), index))
    if not active:
        return []
    runs: list[tuple[float, float, int]] = []
    start_t, prev_t, count = active[0][0], active[0][0], 1
    for stamp, _index in active[1:]:
        if stamp - prev_t > min_gap:
            if count >= min_samples:
                runs.append((start_t, prev_t, count))
            start_t, count = stamp, 1
        else:
            count += 1
        prev_t = stamp
    if count >= min_samples:
        runs.append((start_t, prev_t, count))
    return runs


def _corr(a, b) -> float:
    import numpy as np

    if len(a) < 5 or len(b) != len(a):
        return float("-inf")
    a = np.asarray(a, dtype=float)
    b = np.asarray(b, dtype=float)
    if np.std(a) < 1e-9 or np.std(b) < 1e-9:
        return float("-inf")
    value = float(np.corrcoef(a, b)[0, 1])
    return value if math.isfinite(value) else float("-inf")


def _interp(pairs: list[tuple[float, float]], grid):
    import numpy as np

    times = np.asarray([p[0] for p in pairs], dtype=float)
    values = np.asarray([p[1] for p in pairs], dtype=float)
    return np.interp(grid, times, values, left=np.nan, right=np.nan), times


def _profile_score(pack_prof, mf4_pairs, offset: float, rate: float = 10.0) -> tuple[float, float, float]:
    """Score one candidate offset.  Returns ``(score, speed_corr, overlap_s)``."""
    import numpy as np

    duration = (len(pack_prof) - 1) / rate
    grid = np.arange(0.0, duration + 1e-9, 1.0 / rate)
    mf4_grid = offset + grid
    mf4_times = np.asarray([p[0] for p in mf4_pairs], dtype=float)
    mf4_values = np.asarray([p[1] for p in mf4_pairs], dtype=float)
    valid = (mf4_grid >= mf4_times[0]) & (mf4_grid <= mf4_times[-1])
    if int(valid.sum()) < max(5, int(0.35 * len(grid))):
        return float("-inf"), float("-inf"), 0.0
    mf4_profile = np.interp(mf4_grid[valid], mf4_times, mf4_values)
    pack_part = np.asarray(pack_prof)[valid]
    speed_corr = _corr(pack_part, mf4_profile)
    if not math.isfinite(speed_corr):
        return float("-inf"), float("-inf"), float(valid.sum()) / rate
    # A speed profile alone can be flat; the derivative (acceleration) breaks
    # ties between plateaus and is a useful independent check.
    if len(pack_part) >= 3:
        accel_corr = _corr(np.diff(pack_part), np.diff(mf4_profile))
    else:
        accel_corr = float("-inf")
    if not math.isfinite(accel_corr):
        score = speed_corr
    else:
        score = 0.7 * speed_corr + 0.3 * accel_corr
    return score, speed_corr, float(valid.sum()) / rate


def auto_align(pack, mf4, max_offset: float | None = None,
               coarse_step: float = 0.5, fine_step: float = 0.05,
               rate: float = 10.0) -> dict:
    """Find the MF4 time that corresponds to pack frame 0.

    Returns a dictionary with ``ok``, ``offset``, ``score``, ``confidence``,
    ``method`` and diagnostics.  ``confidence`` is the positive speed
    correlation (0..1); very low values mean the two recordings do not show a
    matching speed profile and the caller should keep its current offset.
    """
    pack_pairs = pack_speed_series(pack)
    mf4_pairs, mf4_channel = mf4_speed_series(mf4)
    if len(pack_pairs) < 5 or len(mf4_pairs) < 5:
        return _event_fallback(pack, mf4, "speed profile is too short")

    pack_duration = pack_pairs[-1][0] - pack_pairs[0][0]
    mf4_duration = mf4_pairs[-1][0]
    allowed = mf4_duration - pack_duration if max_offset is None else float(max_offset)
    allowed = max(0.0, allowed)
    if allowed <= 0:
        return {
            "ok": False,
            "offset": 0.0,
            "reason": "the MF4 is not longer than the pack",
            "method": "speed cross-correlation",
        }

    # Resample the pack speed onto a regular grid starting at pack time 0.
    import numpy as np

    pack_times = np.asarray([p[0] for p in pack_pairs], dtype=float)
    pack_values = np.asarray([p[1] for p in pack_pairs], dtype=float)
    grid = np.arange(0.0, pack_duration + 1e-9, 1.0 / rate)
    pack_prof = np.interp(grid, pack_times, pack_values)

    coarse_offsets = np.arange(0.0, allowed + 1e-9, max(0.05, coarse_step))
    best_offset, best_score, best_corr, best_overlap = 0.0, float("-inf"), float("-inf"), 0.0
    for offset in coarse_offsets:
        score, corr, overlap = _profile_score(pack_prof, mf4_pairs, float(offset), rate)
        if score > best_score:
            best_offset, best_score, best_corr, best_overlap = (
                float(offset), score, corr, overlap,
            )

    if math.isfinite(best_score):
        fine_offsets = np.arange(
            max(0.0, best_offset - max(0.05, coarse_step)),
            min(allowed, best_offset + max(0.05, coarse_step)) + 1e-9,
            max(0.01, fine_step),
        )
        for offset in fine_offsets:
            score, corr, overlap = _profile_score(pack_prof, mf4_pairs, float(offset), rate)
            if score > best_score:
                best_offset, best_score, best_corr, best_overlap = (
                    float(offset), score, corr, overlap,
                )

    result = {
        "ok": math.isfinite(best_score),
        "offset": round(best_offset, 3),
        "score": None if not math.isfinite(best_score) else round(best_score, 4),
        "confidence": None if not math.isfinite(best_corr) else round(max(0.0, best_corr), 3),
        "speed_corr": None if not math.isfinite(best_corr) else round(best_corr, 4),
        "overlap_s": round(best_overlap, 2),
        "pack_duration_s": round(pack_duration, 2),
        "mf4_signal": mf4_channel,
        "method": "speed cross-correlation",
        "pack_samples": len(pack_pairs),
        "mf4_samples": len(mf4_pairs),
    }
    if not result["ok"] or (result["confidence"] or 0.0) < 0.3:
        fallback = _event_fallback(pack, mf4, "speed correlation is weak")
        if fallback.get("ok"):
            fallback["speed_result"] = result
            return fallback
        result["reason"] = "the speed profiles do not correlate well; set the offset by hand"
    return result


def _event_fallback(pack, mf4, reason: str) -> dict:
    """Match the first pack-native event to the first MF4 event of the same kind."""
    if pack is None or mf4 is None:
        return {"ok": False, "offset": 0.0, "reason": reason, "method": "event match"}
    try:
        mf4_events = mf4.detect_events(("AEB", "FCW", "LDW"))
    except Exception:  # noqa: BLE001
        mf4_events = []
    if not mf4_events:
        return {"ok": False, "offset": 0.0, "reason": reason, "method": "event match"}
    best = None
    for kind in ("AEB", "FCW", "LDW"):
        runs = pack_event_windows(pack, kind)
        if not runs:
            continue
        candidates = [event for event in mf4_events if event.kind == kind]
        for run in runs:
            for event in candidates:
                offset = event.start - run[0]
                if offset < 0:
                    continue
                # Score by how many MF4 events of this kind line up afterwards.
                matched = 0
                for other in candidates:
                    target = other.start - offset
                    if any(abs(target - r[0]) <= 0.75 for r in runs):
                        matched += 1
                score = (matched, -abs(offset))
                if best is None or score > best[0]:
                    best = (score, kind, offset, matched)
    if best is None:
        return {"ok": False, "offset": 0.0, "reason": reason, "method": "event match"}
    _score, kind, offset, matched = best
    return {
        "ok": True,
        "offset": round(max(0.0, offset), 3),
        "score": round(float(matched), 3),
        "confidence": round(min(1.0, 0.35 + 0.15 * matched), 3),
        "overlap_s": 0.0,
        "method": f"event match ({kind})",
        "matched_events": matched,
        "reason": reason,
    }
