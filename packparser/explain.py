"""Plain-language explanation of an AEB / FCW / LDW window.

The Events tab answers *when*; this module answers *why*: which decision signal
fired, for how long, what the ego was doing and what object/lane geometry was in
front of the vehicle at the trigger.
"""

from __future__ import annotations

import math

from .mf4 import EVENT_RULES, _active_mask
from .session import review_for

__all__ = ["event_frame", "explain_event", "summary_text"]


def event_frame(pack, event, offset: float = 0.0) -> int | None:
    """Nearest pack frame to the event start, or ``None``."""
    if pack is None:
        return None
    try:
        times = pack.frame_times()
    except Exception:  # noqa: BLE001
        return None
    target = float(event.start) - float(offset)
    best_index = None
    best_delta = None
    for index, stamp in enumerate(times):
        if stamp is None:
            continue
        delta = abs(float(stamp) - target)
        if best_delta is None or delta < best_delta:
            best_index, best_delta = index, delta
    return best_index


def _frames_in_window(pack, event, offset: float) -> list[int]:
    if pack is None:
        return []
    try:
        times = pack.frame_times()
    except Exception:  # noqa: BLE001
        return []
    out = []
    for index, stamp in enumerate(times):
        if stamp is None:
            continue
        t = float(offset) + float(stamp)
        if float(event.start) - 1e-9 <= t <= float(event.end) + 1e-9:
            out.append(index)
    return out


def _lane_margins(lanes: list[dict]) -> dict:
    out = {"left_m": None, "right_m": None}
    for lane in lanes or []:
        points = lane.get("points") or []
        if not points:
            continue
        # Boundary offset at x = 0 (or the closest sampled point).
        y = min(points, key=lambda p: abs(float(p[0])))[1]
        side = str(lane.get("side", ""))
        if side in ("left", "center", "j3_left") and out["left_m"] is None:
            out["left_m"] = round(float(y) - 0.9, 2)
        elif side in ("right", "j3_right") and out["right_m"] is None:
            out["right_m"] = round(-float(y) - 0.9, 2)
    return out


def _signal_evidence(mf4, event) -> dict:
    source = str(getattr(event, "source", "") or "")
    if mf4 is None or not source:
        return {}
    try:
        ts, samples = mf4.signal(source)
    except Exception:  # noqa: BLE001
        return {}
    if ts is None or len(ts) == 0:
        return {}
    mask = _active_mask(samples, EVENT_RULES.get(source))
    active = 0
    peak = None
    for index, stamp in enumerate(ts):
        if float(event.start) - 1e-9 <= float(stamp) <= float(event.end) + 1e-9:
            if bool(mask[index]):
                active += 1
            try:
                value = float(samples[index])
            except (TypeError, ValueError):
                continue
            peak = value if peak is None else max(peak, value)
    return {
        "signal": source,
        "active_samples": active,
        "peak_value": peak,
        "rule": list(EVENT_RULES.get(source, ("non-zero", 0))),
    }


def explain_event(pack, mf4, event, offset: float = 0.0,
                  reviews: dict | None = None) -> dict:
    """Build a JSON-serialisable explanation for one event."""
    kind = str(getattr(event, "kind", "") or "").upper()
    start = float(getattr(event, "start", 0.0) or 0.0)
    end = float(getattr(event, "end", 0.0) or 0.0)
    frame = event_frame(pack, event, offset)
    frames = _frames_in_window(pack, event, offset)

    ego: dict = {}
    boxes: list = []
    lanes: list = []
    margins: dict = {}
    if pack is not None and frame is not None:
        try:
            ego = pack.ego_at(frame) or {}
        except Exception:  # noqa: BLE001
            ego = {}
        try:
            boxes = pack.objects_at(frame)
        except Exception:  # noqa: BLE001
            boxes = []
        try:
            lanes = pack.lanes_at(frame)
        except Exception:  # noqa: BLE001
            lanes = []
        margins = _lane_margins(lanes)

    mf4_time = offset + (float(pack.frame_times()[frame]) if (
        pack is not None and frame is not None
        and pack.frame_times()[frame] is not None
    ) else start)
    if mf4 is not None and not boxes:
        try:
            boxes = mf4.objects_at(mf4_time)
        except Exception:  # noqa: BLE001
            boxes = []
    if mf4 is not None and not lanes:
        try:
            lanes = mf4.lanes_at(mf4_time)
            margins = mf4.lane_margins(lanes)
        except Exception:  # noqa: BLE001
            pass

    lead = None
    if boxes:
        nearest = min(boxes, key=lambda box: float(getattr(box, "distance", 1e9)))
        lead = {
            "id": getattr(nearest, "object_id", None),
            "label": getattr(nearest, "label", ""),
            "class": getattr(nearest, "cls", None),
            "distance_m": round(float(getattr(nearest, "distance", 0.0)), 2),
            "dist_x_m": round(float(getattr(nearest, "dist_x", 0.0)), 2),
            "dist_y_m": round(float(getattr(nearest, "dist_y", 0.0)), 2),
            "length_m": round(float(getattr(nearest, "length", 0.0)), 2),
            "width_m": round(float(getattr(nearest, "width", 0.0)), 2),
        }

    evidence = _signal_evidence(mf4, event)
    review = review_for(reviews or {}, event)

    why: list[str] = []
    source = str(getattr(event, "source", "") or "the pack event flag")
    active = evidence.get("active_samples") or getattr(event, "samples", 0) or 0
    why.append(
        f"{kind} was flagged by {source}: {active} active sample(s) from "
        f"{start:.2f} s to {end:.2f} s ({max(0.0, end - start):.2f} s)."
    )
    if frame is not None:
        why.append(f"The trigger maps to pack frame {frame}.")
    speed = ego.get("speed_kph")
    if speed is not None:
        why.append(f"Ego speed at the trigger was {float(speed):.1f} km/h.")
    if lead is not None:
        why.append(
            f"The nearest object was {lead['label']} at {lead['distance_m']:.2f} m "
            f"({lead['dist_x_m']:.2f} m ahead, {lead['dist_y_m']:.2f} m lateral)."
        )
    if margins.get("left_m") is not None or margins.get("right_m") is not None:
        why.append(
            "Lane margins: left "
            f"{margins.get('left_m') if margins.get('left_m') is not None else '-'} m, "
            "right "
            f"{margins.get('right_m') if margins.get('right_m') is not None else '-'} m."
        )
    if kind == "LDW" and margins:
        side = "left" if (margins.get("left_m") or 99) < (margins.get("right_m") or 99) else "right"
        why.append(f"The vehicle was closer to the {side} lane boundary.")
    if review.get("reviewed"):
        why.append("A reviewer marked this window as reviewed.")
    if review.get("note"):
        why.append(f"Reviewer note: {review['note']}")

    return {
        "kind": kind,
        "source": source,
        "start": round(start, 3),
        "end": round(end, 3),
        "duration": round(max(0.0, end - start), 3),
        "samples": int(getattr(event, "samples", 0) or 0),
        "peak": getattr(event, "peak", None),
        "frame": frame,
        "frames_in_window": len(frames),
        "frame_range": [frames[0], frames[-1]] if frames else [],
        "mf4_time": round(mf4_time, 3),
        "ego": ego,
        "lead": lead,
        "margins": margins,
        "evidence": evidence,
        "review": review,
        "why": why,
    }


def summary_text(result: dict) -> str:
    lines = [f"{result.get('kind', '?')} — why flagged"]
    lines += [f"• {line}" for line in result.get("why", [])]
    return "\n".join(lines)
