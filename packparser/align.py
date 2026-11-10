"""Automatic clock alignment between a pack and an MF4 recording.

Pack frame timestamps and MF4 timestamps come from unrelated clocks.  A single
signal is not enough to prove that two recordings are synchronised: a flat speed
plateau, a red light or a stopped vehicle can all correlate by accident.  This
module therefore uses every motion signal both files share:

* ego speed          (pack ``odometry.speed`` / MF4 ``velocity.x``)
* yaw rate           (pack ``odometry.yaw_rate`` / MF4 ``angular_velocity.z``)
* longitudinal accel (pack ``odometry.ax`` / MF4 ``acceleration.x``)
* lateral accel      (pack ``odometry.ay`` / MF4 ``acceleration.y``)

The best offset is the one that aligns all available profiles at the same time.
When both files contain AEB/FCW/LDW windows, the event positions are an
independent check.  The returned dictionary keeps the old ``offset`` /
``confidence`` / ``method`` keys and adds per-signal evidence, the allowed
offset range (which can be negative) and a pack-event check so the UI can say
whether a discovered MF4 event really exists in the pack or is MF4-only.

``offset`` is the MF4 time that corresponds to pack time 0::

    mf4_time = offset + pack_time

A negative offset is valid: it means the pack started before the MF4
recording.  Callers must not clamp it to zero.
"""

from __future__ import annotations

import math

__all__ = [
    "pack_speed_series",
    "pack_motion_series",
    "mf4_speed_series",
    "auto_align",
    "offset_bounds",
    "pack_event_windows",
    "match_events",
    "nearest_frame",
    "frame_at_time",
]

MF4_SPEED_CANDIDATES = (
    ("sm_req_ego_motion.velocity.x.value", 3.6),
    ("sm_req_ego_motion.velocity.x", 3.6),
    ("sm_req_can_in_chassis.veh_spd", 1.0),
    ("sm_req_can_in_chassis.vehicle_speed", 1.0),
    ("sm_req_can_in_chassis.veh_spd_kph", 1.0),
)

MF4_YAW_RATE_CANDIDATES = (
    "sm_req_ego_motion.angular_velocity.z.value",
    "sm_req_ego_motion.angle.yaw_rate",
    "sm_req_can_in_chassis.yaw_rate",
)

MF4_ACCEL_X_CANDIDATES = (
    "sm_req_ego_motion.acceleration.x.value",
    "sm_req_can_in_chassis.lng_accel_val",
    "sm_req_can_in_chassis.long_accel",
)

MF4_ACCEL_Y_CANDIDATES = (
    "sm_req_ego_motion.acceleration.y.value",
    "sm_req_can_in_chassis.lat_accel_val",
    "sm_req_can_in_chassis.lat_accel",
)

#: metric key -> (pack ego field, weight, MF4 candidates, display label)
_MOTION_METRICS = (
    ("speed", "speed_kph", 0.45, "speed", "ego speed"),
    ("yaw_rate", "yaw_rate", 0.22, "yaw_rate", "yaw rate"),
    ("accel_x", "ax", 0.20, "accel_x", "longitudinal acceleration"),
    ("accel_y", "ay", 0.13, "accel_y", "lateral acceleration"),
)

EVENT_KINDS = ("AEB", "FCW", "LDW")


# ---------------------------------------------------------------------------
# pack profiles
# ---------------------------------------------------------------------------


def pack_motion_series(pack) -> dict[str, list[tuple[float, float]]]:
    """Return all usable pack motion profiles in one pass over the frames."""
    out: dict[str, list[tuple[float, float]]] = {
        key: [] for key, _field, _weight, _kind, _label in _MOTION_METRICS
    }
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
            ego = pack.ego_at(index) or {}
        except Exception:  # noqa: BLE001
            continue
        for key, field, _weight, _kind, _label in _MOTION_METRICS:
            try:
                value = float(ego.get(field))
            except (TypeError, ValueError):
                continue
            if math.isfinite(value):
                out[key].append((float(stamp), value))
    return out


def pack_speed_series(pack) -> list[tuple[float, float]]:
    """Return ``[(pack_time_s, speed_kph)]`` from the pack's odometry."""
    return pack_motion_series(pack).get("speed", [])


# ---------------------------------------------------------------------------
# MF4 profiles
# ---------------------------------------------------------------------------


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


def _mf4_series_by_names(mf4, candidates, scale: float) -> tuple[list[tuple[float, float]], str]:
    if mf4 is None:
        return [], ""
    try:
        names = set(mf4.signal_names())
    except Exception:  # noqa: BLE001
        return [], ""
    for name in candidates:
        if name not in names:
            continue
        ts, samples = mf4.signal(name)
        times, values = _numeric(ts, samples)
        if times is None or len(times) < 3:
            continue
        actual_scale = scale
        try:
            unit = (mf4.unit(name) or "").lower()
        except Exception:  # noqa: BLE001
            unit = ""
        if scale == 3.6 and ("m/s" in unit or "mps" in unit):
            actual_scale = 3.6
        elif scale == 3.6 and ("km" in unit or "kph" in unit):
            actual_scale = 1.0
        return [(float(t), float(v) * actual_scale) for t, v in zip(times, values)], name
    return [], ""


def mf4_speed_series(mf4) -> tuple[list[tuple[float, float]], str]:
    """Return ``([(mf4_time_s, speed_kph)], channel)`` or ``([], "")``."""
    return _mf4_series_by_names(
        mf4, [name for name, _scale in MF4_SPEED_CANDIDATES], 3.6
    )


def _mf4_motion_series(mf4) -> tuple[dict[str, list[tuple[float, float]]], dict[str, str]]:
    profiles: dict[str, list[tuple[float, float]]] = {}
    channels: dict[str, str] = {}
    speed, speed_name = mf4_speed_series(mf4)
    if speed:
        profiles["speed"] = speed
        channels["speed"] = speed_name
    for key, candidates in (
        ("yaw_rate", MF4_YAW_RATE_CANDIDATES),
        ("accel_x", MF4_ACCEL_X_CANDIDATES),
        ("accel_y", MF4_ACCEL_Y_CANDIDATES),
    ):
        series, name = _mf4_series_by_names(mf4, candidates, 1.0)
        if series:
            profiles[key] = series
            channels[key] = name
    return profiles, channels


# ---------------------------------------------------------------------------
# offset search
# ---------------------------------------------------------------------------


def offset_bounds(pack_duration: float, mf4_duration: float,
                  mf4_start: float = 0.0,
                  min_overlap: float | None = None) -> tuple[float, float]:
    """Allowed values for ``offset`` where the two recordings still overlap.

    The bounds are deliberately wider than ``0 .. mf4_duration - pack_duration``
    so a pack that starts before the MF4 (negative offset) or ends after it can
    still be aligned and displayed.
    """
    pack_duration = max(0.0, float(pack_duration))
    mf4_duration = max(0.0, float(mf4_duration))
    if min_overlap is None:
        min_overlap = min(5.0, max(0.25, pack_duration * 0.2))
    min_overlap = max(0.0, min(float(min_overlap), pack_duration))
    low = float(mf4_start) - (pack_duration - min_overlap)
    high = float(mf4_start) + mf4_duration - min_overlap
    if high < low:
        high = low
    return round(low, 3), round(high, 3)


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


def _profile_grid(pack_profiles: dict, rate: float) -> tuple:
    import numpy as np

    valid = [series for series in pack_profiles.values() if len(series) >= 5]
    if not valid:
        return None
    start = min(series[0][0] for series in valid)
    end = max(series[-1][0] for series in valid)
    if end <= start:
        return None
    duration = end - start
    count = max(5, int(duration * rate) + 1)
    grid = np.linspace(start, end, count)
    out: dict[str, object] = {}
    for key, series in pack_profiles.items():
        if len(series) < 5:
            continue
        times = np.asarray([p[0] for p in series], dtype=float)
        values = np.asarray([p[1] for p in series], dtype=float)
        out[key] = np.interp(grid, times, values)
    return grid, out, start, end


def _score_offset(pack_grid, pack_profiles, mf4_profiles, offset: float,
                  rate: float, min_overlap_fraction: float = 0.35) -> dict:
    """Score one candidate offset using every shared motion signal."""
    import numpy as np

    grid, pack_interp, pack_start, pack_end = pack_grid
    mf4_grid = np.asarray(grid, dtype=float) + float(offset)
    total_weight = 0.0
    score = 0.0
    evidence: list[dict] = []
    overlap = 1.0
    for key, pack_values in pack_interp.items():
        mf4_pairs = mf4_profiles.get(key) or []
        if len(mf4_pairs) < 5:
            continue
        mf4_times = np.asarray([p[0] for p in mf4_pairs], dtype=float)
        mf4_values = np.asarray([p[1] for p in mf4_pairs], dtype=float)
        valid = (
            (mf4_grid >= mf4_times[0])
            & (mf4_grid <= mf4_times[-1])
            & np.isfinite(mf4_grid)
        )
        count = int(valid.sum())
        if count < 5 or count < min_overlap_fraction * len(grid):
            continue
        fraction = count / max(1, len(grid))
        overlap = min(overlap, fraction)
        mf4_interp = np.interp(mf4_grid[valid], mf4_times, mf4_values)
        corr = _corr(pack_values[valid], mf4_interp)
        if not math.isfinite(corr):
            continue
        weight = _metric_weight(key)
        # Speed must have the same sign.  Yaw rate and lateral acceleration can
        # legitimately be recorded with opposite sign conventions, so their
        # shape is what matters there.
        quality = max(0.0, corr) if key == "speed" else abs(corr)
        score += weight * quality * fraction
        total_weight += weight * fraction
        evidence.append({
            "signal": key,
            "correlation": round(float(corr), 4),
            "quality": round(float(quality), 4),
            "weight": weight,
            "overlap_s": round(float(count / max(1e-9, rate)), 2),
        })
    if total_weight <= 0.0:
        return {
            "score": float("-inf"),
            "correlations": {},
            "evidence": [],
            "overlap": 0.0,
        }
    final_score = score / total_weight
    # A periodic speed profile (for example a long sine) can correlate equally
    # well one period away.  Prefer an offset that keeps the whole pack inside
    # the MF4 when the correlation is otherwise tied; a genuinely better match
    # outside that window still wins because the bonus is deliberately small.
    mf4_min = min(
        (series[0][0] for series in mf4_profiles.values() if series),
        default=0.0,
    )
    mf4_max = max(
        (series[-1][0] for series in mf4_profiles.values() if series),
        default=0.0,
    )
    if float(offset) + pack_start >= mf4_min - 0.05 and float(offset) + pack_end <= mf4_max + 0.05:
        final_score += 0.02
    return {
        "score": final_score,
        "correlations": {item["signal"]: item["correlation"] for item in evidence},
        "evidence": evidence,
        "overlap": overlap,
    }


def _metric_weight(key: str) -> float:
    for metric, _field, weight, _kind, _label in _MOTION_METRICS:
        if metric == key:
            return weight
    return 0.1


def _coarse_fine_search(pack_profiles, mf4_profiles, low: float, high: float,
                        coarse_step: float, fine_step: float,
                        rate: float) -> dict | None:
    import numpy as np

    pack_grid = _profile_grid(pack_profiles, rate)
    if pack_grid is None:
        return None
    if high < low:
        return None
    coarse = np.arange(low, high + 1e-9, max(0.05, coarse_step))
    # Include the ends even when the step does not divide the range.
    if len(coarse) == 0 or coarse[-1] < high - 1e-9:
        coarse = np.append(coarse, high)

    best_offset = float(low)
    best = _score_offset(pack_grid, pack_profiles, mf4_profiles, best_offset, rate)
    for offset in coarse[1:]:
        current = _score_offset(pack_grid, pack_profiles, mf4_profiles, float(offset), rate)
        if current["score"] > best["score"]:
            best_offset, best = float(offset), current

    if math.isfinite(best["score"]):
        fine_low = max(low, best_offset - max(fine_step, coarse_step))
        fine_high = min(high, best_offset + max(fine_step, coarse_step))
        fine = np.arange(fine_low, fine_high + 1e-9, max(0.005, fine_step))
        if len(fine) == 0 or fine[-1] < fine_high - 1e-9:
            fine = np.append(fine, fine_high)
        for offset in fine:
            current = _score_offset(pack_grid, pack_profiles, mf4_profiles, float(offset), rate)
            if current["score"] > best["score"]:
                best_offset, best = float(offset), current
    best["offset"] = round(best_offset, 4)
    return best


# ---------------------------------------------------------------------------
# events
# ---------------------------------------------------------------------------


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


def _event_offset_candidates(pack, mf4) -> tuple[list[dict], dict[str, dict]]:
    """Offsets implied by matching pack event windows to MF4 event windows."""
    try:
        mf4_events = mf4.detect_events(EVENT_KINDS) if mf4 is not None else []
    except Exception:  # noqa: BLE001
        mf4_events = []
    by_kind: dict[str, list] = {kind: [] for kind in EVENT_KINDS}
    for event in mf4_events:
        kind = str(getattr(event, "kind", "")).upper()
        if kind in by_kind:
            by_kind[kind].append(event)

    checks: dict[str, dict] = {}
    for kind in EVENT_KINDS:
        checks[kind] = {
            "kind": kind,
            "pack_windows": len(pack_event_windows(pack, kind)) if pack is not None else 0,
            "mf4_events": len(by_kind[kind]),
            "matched": 0,
            "missed": 0,
        }

    candidates: list[dict] = []
    for kind in EVENT_KINDS:
        runs = pack_event_windows(pack, kind) if pack is not None else []
        events = by_kind[kind]
        if not runs or not events:
            checks[kind]["missed"] = len(events)
            continue
        # Try every pack-run / MF4-event pair and keep the offset with the most
        # event matches.  A single event is weak evidence; two or more are
        # strong.
        for run in runs:
            for event in events:
                offset = float(event.start) - float(run[0])
                matched = []
                for other in events:
                    target = float(other.start) - offset
                    if any(
                        start - 0.75 <= target <= end + 0.75
                        for start, end, _samples in runs
                    ):
                        matched.append(other)
                if not matched:
                    continue
                candidates.append({
                    "kind": kind,
                    "offset": offset,
                    "matched": len(matched),
                    "mf4_events": len(events),
                    "pack_windows": len(runs),
                })
    if candidates:
        best = max(candidates, key=lambda item: (item["matched"], -abs(item["offset"])))
        for kind in EVENT_KINDS:
            if kind == best["kind"]:
                checks[kind]["matched"] = best["matched"]
                checks[kind]["missed"] = max(0, checks[kind]["mf4_events"] - best["matched"])
            else:
                checks[kind]["missed"] = checks[kind]["mf4_events"]
    return candidates, checks


def _event_fallback(pack, mf4, reason: str) -> dict:
    """Match pack-native events to MF4 events of the same kind."""
    if pack is None or mf4 is None:
        return {
            "ok": False, "offset": 0.0, "reason": reason,
            "method": "event match", "event_checks": {},
        }
    candidates, checks = _event_offset_candidates(pack, mf4)
    if not candidates:
        return {
            "ok": False, "offset": 0.0, "reason": reason,
            "method": "event match", "event_checks": checks,
        }
    best = max(candidates, key=lambda item: (item["matched"], -abs(item["offset"])))
    matched = int(best["matched"])
    return {
        "ok": True,
        "offset": round(float(best["offset"]), 3),
        "score": round(float(matched), 3),
        "confidence": round(min(1.0, 0.35 + 0.15 * matched), 3),
        "speed_corr": None,
        "overlap_s": 0.0,
        "method": f"event match ({best['kind']})",
        "matched_events": matched,
        "event_checks": checks,
        "reason": reason,
    }


# ---------------------------------------------------------------------------
# public alignment
# ---------------------------------------------------------------------------


def auto_align(pack, mf4, max_offset: float | None = None,
               coarse_step: float = 0.5, fine_step: float = 0.05,
               rate: float = 10.0) -> dict:
    """Find the MF4 time that corresponds to pack frame 0.

    The universal method lives in :mod:`packparser.sync`: a wall-clock prior
    from the pack file name and MF4 header, refined by matching the ego speed
    magnitude (see that module for the measurements behind it).  It also
    reports when the two files do not belong together.  The older
    multi-signal/event search is kept as a fallback for recordings without a
    clock prior *and* without a shared speed signal.

    Returns a dictionary with ``ok``, ``offset``, ``score``, ``confidence``,
    ``quality``, ``method``, per-signal ``evidence``, allowed ``offset_range``,
    ``event_checks``, ``warnings`` and, for unrelated files, ``mismatch``.
    """
    from .sync import direction_issues, synchronise

    try:
        result = synchronise(pack, mf4)
    except Exception as exc:  # noqa: BLE001 - never break the app on sync
        result = None
        sync_error = f"{type(exc).__name__}: {exc}"
    else:
        sync_error = ""
    if result is None:
        result = _legacy_auto_align(
            pack, mf4, max_offset, coarse_step, fine_step, rate
        )
        result.setdefault("quality", (
            "good" if (result.get("confidence") or 0) >= 0.6
            else "fair" if (result.get("confidence") or 0) >= 0.3 else "poor"
        ))
        result.setdefault("mismatch", False)
        if sync_error:
            result.setdefault("warnings", []).append(
                f"speed synchronisation failed ({sync_error}); used the fallback"
            )
        return result

    # Context the UI and exports rely on.
    pack_duration = _safe_duration(pack)
    mf4_duration = _safe_duration(mf4)
    if pack_duration > 0 and mf4_duration > 0:
        low, high = offset_bounds(pack_duration, mf4_duration)
        if result.get("ok"):
            low = min(low, float(result["offset"]))
            high = max(high, float(result["offset"]))
        result["offset_range"] = {"min": round(low, 3), "max": round(high, 3)}
    else:
        result["offset_range"] = {"min": -10000.0, "max": 10000.0}
    result["pack_duration_s"] = round(pack_duration, 2)
    result["mf4_duration_s"] = round(mf4_duration, 2)
    try:
        _candidates, checks = _event_offset_candidates(pack, mf4)
    except Exception:  # noqa: BLE001
        checks = {}
    result["event_checks"] = checks
    warnings = result.setdefault("warnings", [])
    for kind, check in checks.items():
        if check.get("mf4_events") and check.get("pack_windows") == 0:
            warnings.append(
                f"{kind} occurs in the MF4 but the pack has no {kind} flag; "
                "its position comes from the clock synchronisation"
            )
    try:
        flips = direction_issues(pack)
    except Exception:  # noqa: BLE001
        flips = []
    if flips:
        first = flips[0]
        result["direction_issues"] = flips
        warnings.append(
            f"the pack speed changes sign while moving ({first['from_kph']:+.1f} -> "
            f"{first['to_kph']:+.1f} km/h at {first['time_s']:.2f} s); the pack "
            "R/D direction is unreliable there, so the sync uses speed magnitude"
        )
    return result


def _safe_duration(obj) -> float:
    try:
        value = obj.duration() if obj is not None else 0.0
        return float(value) if value is not None else 0.0
    except Exception:  # noqa: BLE001
        return 0.0


def _legacy_auto_align(pack, mf4, max_offset: float | None = None,
                       coarse_step: float = 0.5, fine_step: float = 0.05,
                       rate: float = 10.0) -> dict:
    """Pre-0.11 multi-signal correlation + event search (fallback only)."""
    pack_profiles = pack_motion_series(pack)
    mf4_profiles, mf4_channels = _mf4_motion_series(mf4)

    def _empty_range() -> dict:
        try:
            pack_duration = float(pack.duration()) if pack is not None else 0.0
            mf4_duration = float(mf4.duration()) if mf4 is not None else 0.0
            if pack_duration <= 0.0 or mf4_duration <= 0.0:
                # Without a measurable duration the recordings may still overlap
                # (the test fixtures and some streamed MF4 files report zero), so
                # do not trap an event-derived offset at 0 s.
                return {"min": -10000.0, "max": 10000.0}
            low, high = offset_bounds(pack_duration, mf4_duration)
            return {"min": round(low, 3), "max": round(high, 3)}
        except Exception:  # noqa: BLE001
            return {"min": -10000.0, "max": 10000.0}

    def _clamp_fallback(fallback: dict, bounds: dict) -> dict:
        fallback["offset_range"] = bounds
        if fallback.get("ok"):
            fallback["offset"] = round(
                max(bounds["min"], min(bounds["max"], float(fallback["offset"]))),
                3,
            )
        return fallback

    pack_series = [series for series in pack_profiles.values() if len(series) >= 5]
    if not pack_series or not mf4_profiles:
        fallback = _event_fallback(pack, mf4, "no shared motion profiles")
        fallback["evidence"] = []
        return _clamp_fallback(fallback, _empty_range())

    pack_start = min(series[0][0] for series in pack_series)
    pack_end = max(series[-1][0] for series in pack_series)
    pack_duration = max(0.0, pack_end - pack_start)
    mf4_times = [p[0] for series in mf4_profiles.values() for p in series]
    if not mf4_times:
        fallback = _event_fallback(pack, mf4, "the MF4 has no motion samples")
        fallback["evidence"] = []
        fallback["mf4_signals"] = mf4_channels
        return _clamp_fallback(fallback, _empty_range())
    mf4_start = min(mf4_times)
    mf4_end = max(mf4_times)
    mf4_duration = max(0.0, mf4_end - mf4_start)

    low, high = offset_bounds(pack_duration, mf4_duration, mf4_start)
    if max_offset is not None:
        # Kept for callers that still pass one maximum; interpret it as a
        # symmetric bound so negative offsets remain possible.
        high = min(high, float(max_offset))
        low = max(low, -float(max_offset))
    if high < low:
        fallback = _event_fallback(pack, mf4, "the recordings do not overlap")
        fallback["offset_range"] = {"min": round(low, 3), "max": round(high, 3)}
        fallback["evidence"] = []
        fallback["mf4_signals"] = mf4_channels
        fallback["pack_duration_s"] = round(pack_duration, 2)
        fallback["mf4_duration_s"] = round(mf4_duration, 2)
        return fallback

    best = _coarse_fine_search(
        pack_profiles, mf4_profiles, low, high,
        coarse_step, fine_step, rate,
    )
    event_candidates, event_checks = _event_offset_candidates(pack, mf4)
    event_best = None
    if event_candidates:
        if best is not None and math.isfinite(best["score"]):
            # Several pack windows can carry the same kind of flag (for example
            # FCW stays on through a longer warning).  With equal match counts
            # prefer the run that agrees with the shared motion signals; a truly
            # contradictory event is still reported below when the closest run
            # is more than the tolerance away.
            motion_offset = float(best["offset"])
            event_best = max(
                event_candidates,
                key=lambda item: (
                    item["matched"],
                    -abs(float(item["offset"]) - motion_offset),
                ),
            )
        else:
            event_best = max(
                event_candidates,
                key=lambda item: (item["matched"], -abs(item["offset"])),
            )

    result: dict = {
        "ok": False,
        "offset": 0.0,
        "score": None,
        "confidence": None,
        "speed_corr": None,
        "overlap_s": 0.0,
        "pack_duration_s": round(pack_duration, 2),
        "mf4_duration_s": round(mf4_duration, 2),
        "pack_samples": max((len(series) for series in pack_profiles.values()), default=0),
        "mf4_samples": max((len(series) for series in mf4_profiles.values()), default=0),
        "mf4_signal": mf4_channels.get("speed", ""),
        "mf4_signals": mf4_channels,
        "offset_range": {"min": round(low, 3), "max": round(high, 3)},
        "event_checks": event_checks,
        "method": "multi-signal cross-correlation",
        "evidence": [],
        "warnings": [],
    }

    if best is not None and math.isfinite(best["score"]):
        offset = float(best["offset"])
        confidence = max(0.0, min(1.0, float(best["score"])))
        speed_corr = best["correlations"].get("speed")
        result.update({
            "ok": confidence >= 0.30,
            "offset": round(offset, 3),
            "score": round(float(best["score"]), 4),
            "confidence": round(confidence, 3),
            "speed_corr": speed_corr,
            "overlap_s": round(float(best["overlap"]) * pack_duration, 2),
            "evidence": best["evidence"],
            "method": "multi-signal cross-correlation",
        })
        if len(best["evidence"]) > 1:
            names = ", ".join(item["signal"] for item in best["evidence"])
            result["method"] = f"multi-signal cross-correlation ({names})"
        if event_best is not None:
            event_offset = float(event_best["offset"])
            delta = abs(offset - event_offset)
            if delta <= 1.5:
                # Reinforce the shared-signal offset with the event evidence.
                result["event_match"] = {
                    "kind": event_best["kind"],
                    "offset": round(event_offset, 3),
                    "matched": int(event_best["matched"]),
                    "delta_s": round(delta, 3),
                }
                result["method"] += f" + {event_best['kind']} event check"
                result["confidence"] = round(
                    min(1.0, confidence + 0.05 * int(event_best["matched"])), 3
                )
            else:
                result["warnings"].append(
                    f"event match suggests {event_offset:.2f} s but the shared "
                    f"signals suggest {offset:.2f} s"
                )
        if result["confidence"] < 0.30 and event_best is not None:
            # The shared profiles are too flat or ambiguous.  A matched event is
            # a stronger anchor than a weak correlation.
            event_offset = float(event_best["offset"])
            result.update({
                "ok": True,
                "offset": round(event_offset, 3),
                "score": round(float(event_best["matched"]), 3),
                "confidence": round(min(1.0, 0.35 + 0.15 * int(event_best["matched"])), 3),
                "method": f"event match ({event_best['kind']}) + weak motion check",
                "matched_events": int(event_best["matched"]),
                "reason": "shared motion profiles are ambiguous; using event timing",
            })
            result["warnings"].append(
                "shared motion profiles were ambiguous; the offset comes from "
                f"the {event_best['kind']} event positions"
            )
        elif result["confidence"] < 0.45:
            result["warnings"].append(
                "weak shared-signal correlation; verify the event positions by hand"
            )
    elif event_best is not None:
        offset = float(event_best["offset"])
        result.update({
            "ok": True,
            "offset": round(offset, 3),
            "score": round(float(event_best["matched"]), 3),
            "confidence": round(min(1.0, 0.35 + 0.15 * int(event_best["matched"])), 3),
            "method": f"event match ({event_best['kind']})",
            "matched_events": int(event_best["matched"]),
            "reason": "shared motion profiles are too weak; using event timing",
        })
    else:
        result["reason"] = (
            "no shared motion signal correlated and no pack event matched an "
            "MF4 event; set the offset by hand"
        )

    # Explain when an MF4 event has no pack flag: this is the case the user must
    # never silently trust.
    for kind, check in event_checks.items():
        if check["mf4_events"] and check["pack_windows"] == 0:
            result["warnings"].append(
                f"{kind} occurs in the MF4 but the pack has no {kind} flag; "
                "its position comes from the shared-signal alignment"
            )
    return result


# ---------------------------------------------------------------------------
# event -> pack frame evidence
# ---------------------------------------------------------------------------


def nearest_frame(pack, pack_time: float) -> int | None:
    """Nearest pack frame index to a pack-relative time, or ``None``."""
    if pack is None:
        return None
    try:
        times = pack.frame_times()
    except Exception:  # noqa: BLE001
        return None
    best = None
    for index, stamp in enumerate(times):
        if stamp is None:
            continue
        delta = abs(float(stamp) - float(pack_time))
        if best is None or delta < best[0]:
            best = (delta, index)
    return None if best is None else int(best[1])


def frame_at_time(pack, pack_time: float) -> int | None:
    """Pack frame shown at ``pack_time`` using the real frame timestamps.

    Packs do not run at a perfectly constant rate (frames without timestamps,
    jitter), so ``round(t * fps)`` drifts by many frames over a recording.
    Returns ``None`` when the time lies outside the recorded frames.
    """
    import bisect

    if pack is None:
        return None
    try:
        times = pack.frame_times()
    except Exception:  # noqa: BLE001
        return None
    pairs = [(float(t), i) for i, t in enumerate(times) if t is not None]
    if not pairs:
        return None
    pairs.sort()
    stamps = [t for t, _ in pairs]
    gap = (stamps[-1] - stamps[0]) / max(1, len(stamps) - 1) if len(stamps) > 1 else 0.04
    t = float(pack_time)
    if t < stamps[0] - gap or t > stamps[-1] + gap:
        return None
    pos = bisect.bisect_left(stamps, t)
    candidates = [p for p in (pos - 1, pos) if 0 <= p < len(pairs)]
    best = min(candidates, key=lambda p: abs(stamps[p] - t))
    return int(pairs[best][1])


def match_events(pack, mf4, offset: float,
                 tolerance: float = 0.75, events=None) -> list[dict]:
    """Check every MF4 event against the pack and map it to a pack frame.

    Each entry says whether the pack itself contains a matching flag window.
    ``in_pack`` is false for LDW (the pack has no LDW flag) and for any AEB/FCW
    window that only exists in the MF4; the UI can then show the event at the
    synchronised position without pretending it came from the pack.
    """
    if mf4 is None:
        return []
    if events is None:
        try:
            events = mf4.detect_events(EVENT_KINDS)
        except Exception:  # noqa: BLE001
            return []
    pack_windows = {
        kind: pack_event_windows(pack, kind) if pack is not None else []
        for kind in EVENT_KINDS
    }
    out: list[dict] = []
    for event in events:
        kind = str(getattr(event, "kind", "")).upper()
        start = float(getattr(event, "start", 0.0) or 0.0)
        end = float(getattr(event, "end", start) or start)
        pack_start = start - float(offset)
        pack_end = end - float(offset)
        runs = pack_windows.get(kind, [])
        matched = [
            run for run in runs
            if not (
                run[1] < pack_start - tolerance
                or run[0] > pack_end + tolerance
            )
        ]
        # None when the event lies outside the recorded pack frames.
        frame = frame_at_time(pack, pack_start)
        out.append({
            "kind": kind,
            "start": round(start, 4),
            "end": round(end, 4),
            "source": str(getattr(event, "source", "") or ""),
            "samples": int(getattr(event, "samples", 0) or 0),
            "pack_start": round(pack_start, 4),
            "pack_end": round(pack_end, 4),
            "frame": frame,
            "in_pack": bool(matched),
            "pack_matches": len(matched),
            "pack_flag_available": bool(runs),
        })
    return out
