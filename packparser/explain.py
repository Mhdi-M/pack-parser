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
                  reviews: dict | None = None, code=None) -> dict:
    """Build a JSON-serialisable explanation for one event.

    ``code`` is an optional :class:`packparser.code_link.CodeProject`.  When it
    is connected, the explanation adds the code trigger/inhibit references and
    the MF4 values of the signals those references could be matched to.
    """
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
    stop = {}
    if pack is not None:
        try:
            stop = pack.stop_distance()
        except Exception:  # noqa: BLE001
            stop = {}
    code_evidence = {}
    if code is not None:
        try:
            code_evidence = code.evidence(kind, mf4, start, end)
        except Exception as exc:  # noqa: BLE001
            code_evidence = {
                "connected": True,
                "error": f"{type(exc).__name__}: {exc}",
                "verdict": "the code link could not be read",
            }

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
    if stop.get("found"):
        target = stop.get("target") or {}
        why.append(
            f"The vehicle stopped at frame {stop.get('stop_frame')} "
            f"({stop.get('stop_time_s')} s); the nearest forward target "
            f"({target.get('label', 'target')}) had a nearest edge "
            f"{stop.get('stop_distance_cm')} cm from the ego origin "
            f"(target centre {stop.get('distance_cm')} cm) "
            + ("(likely contact)." if stop.get("likely_impact")
               else "(no contact detected).")
        )
    if code_evidence:
        verdict = code_evidence.get("verdict")
        if verdict:
            why.append(f"Code check: {verdict}")
        for hit in (code_evidence.get("triggers") or [])[:2]:
            why.append(
                f"Code trigger ({hit.get('path')}:{hit.get('line')}): "
                f"{str(hit.get('text', ''))[:220]}"
            )
        for hit in (code_evidence.get("inhibits") or [])[:2]:
            why.append(
                f"Code inhibition ({hit.get('path')}:{hit.get('line')}): "
                f"{str(hit.get('text', ''))[:220]}"
            )
        for item in (code_evidence.get("signals") or [])[:4]:
            if item.get("error"):
                continue
            role = item.get("role", "related")
            active = "active" if item.get("active") else "inactive"
            why.append(
                f"MF4 {role} signal {item.get('signal')}: "
                f"{item.get('at_value')} at the trigger, range "
                f"{item.get('min')}..{item.get('max')} ({active})."
            )
        for item in (code_evidence.get("conditions") or [])[:4]:
            why.append(
                f"Code condition for {item.get('signal')}: "
                f"{item.get('operator')} {item.get('value')} "
                f"(MF4 value {item.get('at_value')}, "
                f"{'met' if item.get('condition_met') else 'not met' if item.get('condition_met') is not None else 'not comparable'})."
            )
        conclusion = code_evidence.get("conclusion") or {}
        if conclusion:
            why.append(
                f"Conclusion: {conclusion.get('headline') or 'Not enough data to conclude.'}"
            )
            for missing in (conclusion.get("missing") or [])[:3]:
                why.append(f"Missing data: {missing}")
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
        "stop_distance": stop,
        "code": code_evidence,
        "review": review,
        "why": why,
    }


def summary_text(result: dict) -> str:
    lines = [f"{result.get('kind', '?')} — why flagged"]
    lines += [f"• {line}" for line in result.get("why", [])]
    return "\n".join(lines)
