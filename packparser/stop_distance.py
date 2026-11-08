"""Distance to the detected target when the ego vehicle comes to a stop.

The pack stores ego speed in ``odometry`` and target geometry in the object
channels (``vehicle_result`` / ``ped_result``).  This module deliberately uses
only pack-native data: no MF4 and no image processing are required.

The reported number is the centre-to-centre distance between the ego origin and
the selected object.  It also reports the longitudinal/lateral components and a
rough nearest-edge distance.  When the target is closer than a small threshold
the result is marked as a likely contact instead of pretending to be a clean
stop-distance measurement.
"""

from __future__ import annotations

import math

__all__ = ["stop_target_distance", "stop_distance_text"]

#: Objects that can realistically be the collision target.  Signs, lights,
#: lanes and road markings are excluded.
TARGET_TYPES = {
    0, 1, 2, 18, 22, 50, 51, 52, 53, 54, 55,
}

TARGET_WORDS = (
    "vehicle", "pedestrian", "person", "cyclist", "bicycle", "animal", "unknown",
)


def _speed_kph(ego: dict | None) -> float | None:
    if not isinstance(ego, dict):
        return None
    value = ego.get("speed_kph")
    if value is None:
        value = ego.get("speed_mps")
        if value is not None:
            return float(value) * 3.6
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _is_target(box) -> bool:
    type_id = getattr(box, "type_id", None)
    if type_id is not None:
        try:
            if int(type_id) in TARGET_TYPES:
                return True
        except (TypeError, ValueError):
            pass
    name = f"{getattr(box, 'type_name', '')} {getattr(box, 'label', '')}".lower()
    return any(word in name for word in TARGET_WORDS)


def _nearest_edge_m(box) -> float | None:
    """Distance from the ego origin to the object outline, in metres."""
    try:
        points = box.outline()
    except Exception:  # noqa: BLE001
        return None
    if len(points) < 2:
        return None
    best = None
    for (x1, y1), (x2, y2) in zip(points, points[1:] + points[:1]):
        dx, dy = x2 - x1, y2 - y1
        denom = dx * dx + dy * dy
        if denom <= 1e-12:
            px, py = x1, y1
        else:
            t = max(0.0, min(1.0, -(x1 * dx + y1 * dy) / denom))
            px, py = x1 + t * dx, y1 + t * dy
        distance = math.hypot(px, py)
        best = distance if best is None else min(best, distance)
    return best


def _candidate(box, frame: int, speed_kph: float | None,
               max_lateral_m: float, max_distance_m: float) -> dict | None:
    try:
        dist_x = float(getattr(box, "dist_x", 0.0))
        dist_y = float(getattr(box, "dist_y", 0.0))
        centre = float(getattr(box, "distance", math.hypot(dist_x, dist_y)))
    except (TypeError, ValueError):
        return None
    if not math.isfinite(centre) or centre > max_distance_m:
        return None
    if abs(dist_y) > max_lateral_m:
        return None
    # Objects behind the ego are not the stop target.
    if dist_x < -1.5:
        return None
    edge = _nearest_edge_m(box)
    return {
        "frame": frame,
        "id": getattr(box, "object_id", None),
        "uid": getattr(box, "uid", None),
        "label": getattr(box, "label", ""),
        "type": getattr(box, "type_name", ""),
        "channel": getattr(box, "channel", ""),
        "confidence": round(float(getattr(box, "conf", 0.0) or 0.0), 3),
        "distance_m": round(centre, 3),
        "distance_cm": int(round(centre * 100.0)),
        "dist_x_m": round(dist_x, 3),
        "dist_y_m": round(dist_y, 3),
        "dist_x_cm": int(round(dist_x * 100.0)),
        "dist_y_cm": int(round(dist_y * 100.0)),
        "nearest_edge_m": None if edge is None else round(edge, 3),
        "nearest_edge_cm": None if edge is None else int(round(edge * 100.0)),
        "length_m": round(float(getattr(box, "length", 0.0) or 0.0), 3),
        "width_m": round(float(getattr(box, "width", 0.0) or 0.0), 3),
        "speed_kph": None if speed_kph is None else round(float(speed_kph), 3),
    }


def stop_target_distance(
    pack,
    stop_kph: float = 0.3,
    min_moving_kph: float = 2.0,
    lookback_s: float = 2.5,
    max_lateral_m: float = 3.0,
    max_distance_m: float = 35.0,
    impact_m: float = 0.7,
) -> dict:
    """Find stops after motion and the nearest forward target at each stop.

    A recording can contain more than one stop (for example a short halt during
    setup and the real braking test).  The primary result is the last stop that
    has a detected forward target; every stop is also listed in ``stops`` so the
    caller can see targetless stops.  Everything is derived from the pack, so a
    pack without odometry or object channels returns a clear reason instead of
    raising.
    """
    if pack is None:
        return {"found": False, "reason": "no pack loaded"}
    try:
        frames = len(pack.frames)
        times = list(pack.frame_times())
    except Exception as exc:  # noqa: BLE001
        return {"found": False, "reason": f"frame timing unavailable: {exc}"}
    if frames == 0:
        return {"found": False, "reason": "the pack has no frames"}

    speeds: list[float | None] = []
    for index in range(frames):
        try:
            speeds.append(_speed_kph(pack.ego_at(index)))
        except Exception:  # noqa: BLE001
            speeds.append(None)

    moving = False
    stop_events: list[tuple[int, float]] = []
    for index, speed in enumerate(speeds):
        if speed is None:
            continue
        if speed > min_moving_kph:
            moving = True
        elif moving and speed <= stop_kph:
            stop_events.append((index, speed))
            moving = False

    if not stop_events:
        return {
            "found": False,
            "reason": (
                "no stop was found (ego speed never dropped to "
                f"{stop_kph:.1f} km/h after moving above {min_moving_kph:.1f} km/h)"
            ),
            "max_speed_kph": round(max((s for s in speeds if s is not None), default=0.0), 2),
        }

    records: list[dict] = []
    for stop_index, stop_speed in stop_events:
        stop_time = times[stop_index] if stop_index < len(times) else None
        stop_time = float(stop_time) if stop_time is not None else None

        # Search a short window ending at the stop.  If the target disappears
        # in the last frames (a contact) the last reliable detection is useful.
        lookback_frames = 1
        if stop_time is not None:
            for index in range(stop_index - 1, -1, -1):
                stamp = times[index] if index < len(times) else None
                if stamp is None:
                    continue
                if stop_time - float(stamp) > lookback_s:
                    break
                lookback_frames = stop_index - index + 1
        else:
            lookback_frames = min(stop_index + 1, 50)

        best: dict | None = None
        best_rank = None
        nearest_seen = None
        for index in range(max(0, stop_index - lookback_frames + 1), stop_index + 1):
            try:
                boxes = pack.objects_at(index)
            except Exception:  # noqa: BLE001
                continue
            for box in boxes:
                if not _is_target(box):
                    continue
                candidate = _candidate(
                    box, index, speeds[index] if index < len(speeds) else None,
                    max_lateral_m, max_distance_m,
                )
                if candidate is None:
                    continue
                if candidate["nearest_edge_m"] is not None:
                    edge = candidate["nearest_edge_m"]
                    nearest_seen = edge if nearest_seen is None else min(nearest_seen, edge)
                # Prefer a detection at the stop frame, then forward objects
                # close to the lane centre, then the nearest object.
                rank = (
                    0 if index == stop_index else 1,
                    abs(candidate["dist_y_m"]) if abs(candidate["dist_y_m"]) <= 3.0 else 9.0,
                    candidate["distance_m"],
                )
                if best_rank is None or rank < best_rank:
                    best, best_rank = candidate, rank

        record = {
            "stop_frame": stop_index,
            "stop_time_s": None if stop_time is None else round(stop_time, 3),
            "speed_kph": None if stop_speed is None else round(float(stop_speed), 3),
            "found": best is not None,
            "reason": "" if best is not None
            else "no forward target was detected in the pack objects",
        }
        if best is not None:
            likely_impact = False
            if best["distance_m"] <= impact_m:
                likely_impact = True
            if nearest_seen is not None and nearest_seen <= impact_m:
                likely_impact = True
            record.update({
                "target": best,
                "distance_m": best["distance_m"],
                "distance_cm": best["distance_cm"],
                "nearest_edge_m": best["nearest_edge_m"],
                "nearest_edge_cm": best["nearest_edge_cm"],
                "stop_distance_m": (
                    best["nearest_edge_m"]
                    if best["nearest_edge_m"] is not None
                    else best["distance_m"]
                ),
                "stop_distance_cm": (
                    best["nearest_edge_cm"]
                    if best["nearest_edge_cm"] is not None
                    else best["distance_cm"]
                ),
                "likely_impact": likely_impact,
            })
        records.append(record)

    with_target = [record for record in records if record["found"]]
    if not with_target:
        first = records[0]
        return {
            "found": False,
            "reason": (
                f"{len(records)} stop(s) found but no forward target was "
                "detected in the pack objects"
            ),
            "stop_frame": first["stop_frame"],
            "stop_time_s": first["stop_time_s"],
            "speed_kph": first["speed_kph"],
            "stops": records,
        }

    # Use the last stop with a target: in test recordings that is the final
    # braking/stop event, not a setup pause.  The full list remains available.
    result = dict(with_target[-1])
    result["found"] = True
    result["reason"] = ""
    result["stop_count"] = len(records)
    result["target_stop_count"] = len(with_target)
    result["impact_threshold_m"] = impact_m
    result["stops"] = records
    result["method"] = (
        "pack odometry speed + nearest forward object at each stop; "
        "distance is centre-to-centre, nearest edge is measured from the "
        "ego origin to the target box outline"
    )
    return result


def stop_distance_text(result: dict | None) -> str:
    """Short human-readable line for the UI/agent."""
    if not result:
        return "stop distance unavailable"
    if not result.get("found"):
        return f"stop distance unavailable: {result.get('reason', 'no data')}"
    target = result.get("target") or {}
    label = target.get("label") or "target"
    edge = result.get("stop_distance_cm")
    line = (
        f"{edge} cm to {label} edge at frame {result['stop_frame']} "
        f"(ego {result.get('speed_kph', 0):.1f} km/h)"
    )
    if result.get("distance_cm") is not None:
        line += f", target centre {result['distance_cm']} cm"
    if result.get("likely_impact"):
        line += " — likely contact"
    else:
        line += " — no contact detected"
    return line
