"""Traffic signs and lights from the pack's raw detector output.

``vehicle_result`` / ``ped_result`` only carry tracked road users.  Signs and
lights are in the raw detector list ``obstacles_raw``
(``ObstacleRawProto.ObstacleRaws``): every entry has an image rectangle in
perception-crop pixels (the same space as the vehicle boxes), a confidence and
a ``model`` (``ObstacleRawModelType``) that says what was detected.  There is
no track id and no world position, so signs are image-space detections only.

Measured on the 10 reference packs: 20 traffic-sign and 7 traffic-light
detections (the raw list also holds cars, pedestrians and cyclists, which the
tracked channels already show).

Position in the image
---------------------
``side`` says where the sign is seen from the driver's point of view:

* ``top``   - the box centre is in the upper part of the image
  (:data:`TOP_LIMIT`): an overhead / gantry sign above the road;
* ``left`` / ``right`` - otherwise, by the box centre against the image centre.
"""

from __future__ import annotations

from . import schema
from .channels import decode_payload

#: ``ObstacleRawModelType`` values shown as signs, with a display name.
SIGN_MODELS = {
    5: "Traffic sign",
    6: "Traffic light",
    10: "Road sign",
    18: "Speed camera",
    19: "Traffic light lens",
}

#: Box centre above this fraction of the image height = overhead ("top").
TOP_LIMIT = 0.30
#: Detections of the same kind closer than this (in frames and in image
#: fractions) are one sighting.
GROUP_GAP_FRAMES = 12
GROUP_MAX_JUMP = 0.12


def sign_side(norm_rect) -> str:
    """'top', 'left' or 'right' for a box given as 0..1 image fractions."""
    left, top, right, bottom = norm_rect
    cx = (left + right) / 2.0
    cy = (top + bottom) / 2.0
    if cy < TOP_LIMIT:
        return "top"
    return "left" if cx < 0.5 else "right"


def signs_from_channels(channels: dict, source_size=None) -> list[dict]:
    """Sign / light detections of one frame from its ``obstacles_raw`` channel."""
    sample = channels.get("obstacles_raw")
    if sample is None or not getattr(sample, "payload", None):
        return []
    message = decode_payload("obstacles_raw", sample.payload, schema.get_schema()) or {}
    sw, sh = source_size or (0.0, 0.0)
    out: list[dict] = []
    for obstacle in message.get("obstacle") or []:
        model = obstacle.get("model")
        if model not in SIGN_MODELS:
            continue
        rect = obstacle.get("rect") or {}
        try:
            box = (float(rect["left"]), float(rect["top"]),
                   float(rect["right"]), float(rect["bottom"]))
        except (KeyError, TypeError, ValueError):
            continue
        if box[2] <= box[0] or box[3] <= box[1]:
            continue
        entry = {
            "kind": SIGN_MODELS[model],
            "model": int(model),
            "rect": box,
            "width_px": round(box[2] - box[0], 1),
            "height_px": round(box[3] - box[1], 1),
            "conf": round(float(obstacle.get("conf") or 0.0), 3),
            "norm_rect": None,
            "side": None,
        }
        if sw > 0 and sh > 0:
            norm = (box[0] / sw, box[1] / sh, box[2] / sw, box[3] / sh)
            entry["norm_rect"] = norm
            entry["side"] = sign_side(norm)
            entry["x_pct"] = round(50.0 * (norm[0] + norm[2]), 1)
            entry["y_pct"] = round(50.0 * (norm[1] + norm[3]), 1)
        out.append(entry)
    return out


def traffic_sign_review(pack, progress=None) -> dict:
    """Every sign / light detection of a pack, grouped into sightings.

    A sighting is a run of detections of the same kind within
    :data:`GROUP_GAP_FRAMES` frames whose centre moves less than
    :data:`GROUP_MAX_JUMP` of the image per frame step.  ``side`` of a
    sighting is the most common side of its detections.
    """
    times = pack.frame_times()
    detections: list[dict] = []
    total = len(pack.frames)
    for index in range(total):
        if progress is not None and index % 100 == 0:
            progress(index, total)
        try:
            found = pack.signs_at(index)
        except Exception:  # noqa: BLE001 - one bad frame must not stop the review
            continue
        for sign in found:
            detections.append({**sign, "frame": index,
                               "pack_time_s": times[index] if index < len(times) else None})

    sightings: list[dict] = []
    open_runs: dict[str, dict] = {}
    for det in detections:
        if det.get("norm_rect") is None:
            continue
        cx = (det["norm_rect"][0] + det["norm_rect"][2]) / 2.0
        cy = (det["norm_rect"][1] + det["norm_rect"][3]) / 2.0
        run = open_runs.get(det["kind"])
        if run is not None and (
            det["frame"] - run["last_frame"] <= GROUP_GAP_FRAMES
            and abs(cx - run["_cx"]) <= GROUP_MAX_JUMP
            and abs(cy - run["_cy"]) <= GROUP_MAX_JUMP
        ):
            run["last_frame"] = det["frame"]
            run["last_time_s"] = det["pack_time_s"]
            run["detections"] += 1
            run["_sides"].append(det["side"])
            run["_cx"], run["_cy"] = cx, cy
            if det["width_px"] * det["height_px"] > run["max_width_px"] * run["max_height_px"]:
                run["max_width_px"], run["max_height_px"] = det["width_px"], det["height_px"]
                run["best_frame"] = det["frame"]
            continue
        run = {
            "kind": det["kind"],
            "first_frame": det["frame"],
            "last_frame": det["frame"],
            "best_frame": det["frame"],
            "first_time_s": det["pack_time_s"],
            "last_time_s": det["pack_time_s"],
            "detections": 1,
            "x_pct": det.get("x_pct"),
            "y_pct": det.get("y_pct"),
            "max_width_px": det["width_px"],
            "max_height_px": det["height_px"],
            "_sides": [det["side"]],
            "_cx": cx,
            "_cy": cy,
        }
        open_runs[det["kind"]] = run
        sightings.append(run)

    for run in sightings:
        sides = [s for s in run.pop("_sides") if s]
        run.pop("_cx", None)
        run.pop("_cy", None)
        run["side"] = max(set(sides), key=sides.count) if sides else None
        run["frame"] = run["first_frame"]

    by_side = {side: sum(1 for r in sightings if r["side"] == side)
               for side in ("left", "right", "top")}
    by_kind: dict[str, int] = {}
    for run in sightings:
        by_kind[run["kind"]] = by_kind.get(run["kind"], 0) + 1
    if progress is not None:
        progress(total, total)
    return {
        "sightings": sightings,
        "detections": len(detections),
        "by_side": by_side,
        "by_kind": by_kind,
        "source": "obstacles_raw (ObstacleRawProto) detector output",
    }
