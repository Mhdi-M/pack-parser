"""Universal pack <-> MF4 clock synchronisation.

Why a new method
----------------
The pack frame clock counts from an arbitrary boot epoch, and the MF4 time axis
starts at its own header time.  The offset between them is therefore different
for every pair of files and has to be measured, not assumed.

Measured on the reference recordings (``D:\\Pack MF4s files``):

* The pack *file name* carries the wall-clock time the recording started
  (``ADAS_YYYYMMDD-HHMMSS_mmm_N.pack``) and the MF4 header carries its own wall
  clock start.  Their difference is a good **prior**, accurate to about ±1 s
  (the MF4 header time is stored in whole seconds).  It is also the only way
  to notice that a pack and an MF4 do **not** belong together.
* The ego **speed magnitude** is the one signal both files share with the
  same meaning.  Minimising its RMSE around the prior gives a sharp, unique
  optimum (residual 0.2–0.4 km/h on every reference pair).  The pack speed
  sign is not used because the pack's direction can be wrong (a 10 km/h
  "reverse" while the vehicle drives forward in 3rd gear was observed).
* Longitudinal acceleration lags by ~0.25 s in the pack and pack AEB/FCW flags
  start 0.5–1.5 s after the MF4 decisions, so neither is used to place the
  offset.  They are reported as evidence only.

Algorithm
---------
1. ``recording_prior`` — offset from the file-name time and the MF4 header.
2. Speed-magnitude RMSE scan:
   * with a prior: ±``prior_window`` s around it, 10 ms resolution;
   * without a prior (renamed files): a global scan of every overlapping
     offset, accepted only when the optimum is unique and the residual small.
3. Quality gate.  The result is ``good`` / ``fair`` / ``poor`` with the
   residual, sharpness, overlap and prior agreement attached, so a user (or an
   agent) can see exactly why the offset is trusted.
4. When the prior says the files do not overlap and no strong unique signal
   match exists, the result is ``ok=False`` with ``mismatch=True``.
5. Camera clock (third, independent clue).  Every pack frame carries the
   camera clock (µs since the camera start) and the MF4 logs the same clock
   as ``fusion_req_j3_sync.sync_message_output_1.image_timestamp``.  The MF4
   time at which each pack frame's image was logged gives an offset that needs
   no signal matching.  It is a fixed pipeline latency
   (:data:`CAMERA_PIPELINE_S`) earlier than the speed offset on every reference
   pair (0.17–0.25 s), so it replaces the file clocks as the prior, confirms
   the speed match, and proves a mismatch when the clock ranges do not overlap
   (the camera restarted between the recordings).

``offset`` keeps the established meaning ``mf4_time = offset + pack_time``.
"""

from __future__ import annotations

import math
import re
from datetime import datetime, timedelta
from pathlib import Path

__all__ = [
    "recording_prior",
    "camera_clock",
    "speed_profiles",
    "synchronise",
    "direction_issues",
]

#: ``ADAS_20260910-110103_209_0.pack`` → date, time, milliseconds.
_PACK_TIME = re.compile(r"(\d{8})-(\d{6})_(\d{3})(?:_\d+)?\.pack$", re.IGNORECASE)

PRIOR_WINDOW_S = 3.0
FINE_STEP_S = 0.01
#: MF4 channel that logs the camera clock of the image fusion used (ms).
CAMERA_CLOCK_CHANNEL = "fusion_req_j3_sync.sync_message_output_1.image_timestamp"
#: Speed offset minus camera-clock offset on the 9 matching reference pairs:
#: mean 0.201 s, range 0.165–0.247 s (the MF4 ego speed is logged that much
#: later than fusion logs the image).
CAMERA_PIPELINE_S = 0.20
#: The speed offset must lie within this of camera offset + pipeline.
CAMERA_TOLERANCE_S = 0.15
COARSE_STEP_S = 0.1
MIN_MOTION_KPH = 3.0


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def pack_start_wallclock(path) -> datetime | None:
    """Wall-clock start encoded in a Matrix pack file name (naive local time)."""
    match = _PACK_TIME.search(Path(str(path)).name)
    if not match:
        return None
    try:
        base = datetime.strptime(match.group(1) + match.group(2), "%Y%m%d%H%M%S")
    except ValueError:
        return None
    return base + timedelta(milliseconds=int(match.group(3)))


def _mf4_start(mf4) -> datetime | None:
    value = getattr(mf4, "start_time", None)
    if callable(value):
        try:
            value = value()
        except Exception:  # noqa: BLE001
            value = None
    return value if isinstance(value, datetime) else None


def _duration(obj) -> float:
    try:
        value = obj.duration()
        return float(value) if value is not None else 0.0
    except Exception:  # noqa: BLE001
        return 0.0


def recording_prior(pack, mf4) -> dict | None:
    """Offset implied by the two recordings' wall clocks, or ``None``.

    The pack file name is local time without a zone; it is interpreted in the
    MF4 header's zone (both are written on the same test PC / logger setup).
    """
    pack_path = getattr(pack, "path", None)
    if pack_path is None:
        return None
    pack_start = pack_start_wallclock(pack_path)
    mf4_start = _mf4_start(mf4)
    if pack_start is None or mf4_start is None:
        return None
    if mf4_start.tzinfo is not None:
        pack_start = pack_start.replace(tzinfo=mf4_start.tzinfo)
    offset = (pack_start - mf4_start).total_seconds()
    pack_duration = _duration(pack)
    mf4_duration = _duration(mf4)
    overlap = min(offset + pack_duration, mf4_duration) - max(offset, 0.0)
    return {
        "offset": round(offset, 3),
        "pack_start": pack_start.isoformat(timespec="milliseconds"),
        "mf4_start": mf4_start.isoformat(timespec="milliseconds"),
        "pack_duration_s": round(pack_duration, 3),
        "mf4_duration_s": round(mf4_duration, 3),
        "overlap_s": round(overlap, 3),
        "accuracy_s": 1.0,
        "source": "pack file name + MF4 header start time",
    }


def camera_clock(pack, mf4) -> dict | None:
    """Offset from the camera clock shared by the pack frames and the MF4.

    ``image_offset_s`` = median over frames of (MF4 time at which the MF4 logged
    that frame's camera timestamp − pack time).  ``expected_offset_s`` adds the
    measured pipeline latency and is directly comparable with the speed offset.
    ``status`` is ``overlap`` or ``no-overlap``; ``None`` when either file has no
    camera clock.
    """
    import numpy as np

    try:
        raw = pack.frame_clocks()
    except Exception:  # noqa: BLE001
        return None
    clocks = np.array([np.nan if v is None else float(v) / 1e6 for v in raw], dtype=float)
    if not np.isfinite(clocks).any():
        return None
    try:
        if CAMERA_CLOCK_CHANNEL not in set(mf4.signal_names()):
            return None
        ts, values = mf4.signal(CAMERA_CLOCK_CHANNEL)
    except Exception:  # noqa: BLE001
        return None
    if ts is None or values is None or len(ts) < 5:
        return None
    ts = np.asarray(ts, dtype=float)
    values = np.asarray(values, dtype=float) / 1000.0  # ms -> s
    keep = np.isfinite(values) & (values > 0)
    ts, values = ts[keep], values[keep]
    if len(ts) < 5:
        return None
    order = np.argsort(values)
    ts, values = ts[order], values[order]
    first = float(np.nanmin(clocks))
    result = {
        "channel": CAMERA_CLOCK_CHANNEL,
        "pack_clock_s": [round(first, 3), round(float(np.nanmax(clocks)), 3)],
        "mf4_clock_s": [round(float(values[0]), 3), round(float(values[-1]), 3)],
        "pipeline_s": CAMERA_PIPELINE_S,
    }
    inside = np.isfinite(clocks) & (clocks >= values[0]) & (clocks <= values[-1])
    result["frames_matched"] = int(inside.sum())
    result["frames"] = int(np.isfinite(clocks).sum())
    if inside.sum() < 3:
        result["status"] = "no-overlap"
        return result
    offsets = np.interp(clocks[inside], values, ts) - (clocks[inside] - first)
    image_offset = float(np.median(offsets))
    result.update({
        "status": "overlap",
        "image_offset_s": round(image_offset, 3),
        "expected_offset_s": round(image_offset + CAMERA_PIPELINE_S, 3),
        "spread_s": round(float(np.percentile(offsets, 95) - np.percentile(offsets, 5)), 3),
    })
    return result


def _camera_text(camera: dict) -> str:
    p0, p1 = camera["pack_clock_s"]
    m0, m1 = camera["mf4_clock_s"]
    return (
        f"The camera clocks do not overlap: pack frames {p0:.1f}-{p1:.1f} s, MF4 "
        f"{m0:.1f}-{m1:.1f} s after the camera start (the camera restarted "
        "between the two recordings)."
    )


def speed_profiles(pack, mf4):
    """``(pack_t, pack_|v|, mf4_t, mf4_|v|, mf4_channel)`` in km/h, or ``None``."""
    import numpy as np

    from .align import mf4_speed_series, pack_speed_series

    pack_series = pack_speed_series(pack)
    mf4_series, channel = mf4_speed_series(mf4)
    if len(pack_series) < 5 or len(mf4_series) < 5:
        return None
    pt = np.array([t for t, _v in pack_series], dtype=float)
    pv = np.abs(np.array([v for _t, v in pack_series], dtype=float))
    mt = np.array([t for t, _v in mf4_series], dtype=float)
    mv = np.abs(np.array([v for _t, v in mf4_series], dtype=float))
    order = np.argsort(mt)
    return pt, pv, mt[order], mv[order], channel


def _rmse_curve(pt, pv, mt, mv, offsets, min_overlap: float):
    """RMSE, overlap seconds and in-overlap motion for each candidate offset."""
    import numpy as np

    rmse = np.full(len(offsets), np.inf)
    overlap = np.zeros(len(offsets))
    motion = np.zeros(len(offsets))
    mt0, mt1 = mt[0], mt[-1]
    for i, off in enumerate(offsets):
        x = pt + off
        ok = (x >= mt0) & (x <= mt1)
        if ok.sum() < 5:
            continue
        span = float(pt[ok][-1] - pt[ok][0])
        if span < min_overlap:
            continue
        a = pv[ok]
        b = np.interp(x[ok], mt, mv)
        rmse[i] = float(np.sqrt(np.mean((a - b) ** 2)))
        overlap[i] = span
        motion[i] = float(max(a.max() - a.min(), b.max() - b.min()))
    return rmse, overlap, motion


def _refine(pt, pv, mt, mv, centre: float, half: float, min_overlap: float):
    import numpy as np

    offsets = np.arange(centre - half, centre + half + FINE_STEP_S / 2, FINE_STEP_S)
    rmse, overlap, motion = _rmse_curve(pt, pv, mt, mv, offsets, min_overlap)
    if not np.isfinite(rmse).any():
        return None
    i = int(np.nanargmin(np.where(np.isfinite(rmse), rmse, np.nan)))
    best = float(offsets[i])
    # Sub-step refinement with a parabola through the three lowest points.
    if 0 < i < len(offsets) - 1 and np.isfinite(rmse[i - 1]) and np.isfinite(rmse[i + 1]):
        y0, y1, y2 = rmse[i - 1], rmse[i], rmse[i + 1]
        denom = y0 - 2 * y1 + y2
        if denom > 1e-12:
            best += 0.5 * (y0 - y2) / denom * FINE_STEP_S
    k = max(1, int(round(0.2 / FINE_STEP_S)))
    side = [rmse[j] for j in (i - k, i + k) if 0 <= j < len(rmse) and np.isfinite(rmse[j])]
    sharpness = (sum(side) / len(side)) / max(rmse[i], 1e-6) if side else 1.0
    return {
        "offset": best,
        "rmse": float(rmse[i]),
        "overlap": float(overlap[i]),
        "motion": float(motion[i]),
        "sharpness": float(sharpness),
        "curve": (offsets, rmse),
    }


def _quality(rmse: float, sharpness: float, coverage: float) -> tuple[str, float]:
    if rmse <= 1.5 and sharpness >= 1.5 and coverage >= 0.6:
        conf = 0.9 + 0.1 * max(0.0, min(1.0, (1.5 - rmse) / 1.5))
        return "good", round(min(1.0, conf), 3)
    if rmse <= 3.0 and sharpness >= 1.15 and coverage >= 0.4:
        return "fair", 0.65
    return "poor", 0.3


# ---------------------------------------------------------------------------
# public
# ---------------------------------------------------------------------------


def synchronise(pack, mf4, prior_window: float = PRIOR_WINDOW_S) -> dict | None:
    """Measure the pack→MF4 offset.  ``None`` when there is no speed to compare
    and no prior (callers then fall back to event matching)."""
    import numpy as np

    prior = recording_prior(pack, mf4)
    profiles = speed_profiles(pack, mf4)
    camera = camera_clock(pack, mf4)
    base = {
        "prior": prior,
        "method": "",
        "evidence": [],
        "warnings": [],
        "event_checks": {},
        "camera_clock": camera,
    }
    camera_ok = camera is not None and camera.get("status") == "overlap"

    if profiles is None:
        if camera_ok:
            return {
                **base,
                "ok": True,
                "mismatch": False,
                "offset": camera["expected_offset_s"],
                "confidence": 0.8,
                "score": None,
                "quality": "fair",
                "method": "camera clock (no shared speed signal)",
                "warnings": base["warnings"] + [
                    "no shared speed signal; the offset comes from the camera clock "
                    f"plus the typical {CAMERA_PIPELINE_S:.2f} s pipeline latency"
                ],
            }
        if prior is None:
            return None
        ok = prior["overlap_s"] > 0
        result = {
            **base,
            "ok": ok,
            "offset": prior["offset"],
            "confidence": 0.5 if ok else 0.0,
            "score": None,
            "quality": "clock-only" if ok else "mismatch",
            "mismatch": not ok,
            "method": "recording clocks (no shared speed signal)",
        }
        result["warnings"].append(
            "no shared speed signal; the offset comes from the file clocks "
            "and is accurate to about ±1 s"
        )
        if not ok:
            result["reason"] = _mismatch_text(prior)
        if camera is not None and camera.get("status") == "no-overlap":
            result.update({"ok": False, "mismatch": True, "quality": "mismatch",
                           "confidence": 0.0})
            result["reason"] = (result.get("reason") + " " if result.get("reason") else "") + _camera_text(camera)
        return result

    pt, pv, mt, mv, channel = profiles
    pack_duration = float(pt[-1] - pt[0])
    mf4_span = float(mt[-1] - mt[0])
    short = max(1e-6, min(pack_duration, mf4_span))
    min_overlap = min(5.0, 0.3 * short)

    # -- global scan (always, cheap): used without a prior and as a
    #    cross-check that the prior's optimum is the unique best one.
    lo = float(mt[0] - pt[-1] + min_overlap)
    hi = float(mt[-1] - pt[0] - min_overlap)
    global_best = None
    unique_ratio = None
    if hi > lo:
        offsets = np.arange(lo, hi + COARSE_STEP_S / 2, COARSE_STEP_S)
        rmse, overlap, motion = _rmse_curve(pt, pv, mt, mv, offsets, min_overlap)
        valid = np.isfinite(rmse) & (motion >= MIN_MOTION_KPH)
        if valid.any():
            scored = np.where(valid, rmse, np.inf)
            i = int(np.argmin(scored))
            far = np.abs(offsets - offsets[i]) > 1.5
            others = scored[far & valid]
            unique_ratio = (float(others.min()) / max(scored[i], 1e-6)) if others.size else None
            global_best = float(offsets[i])

    centre = None
    window = prior_window
    used_prior = False
    used_camera = False
    if camera_ok:
        # The camera clock is shared by both files: a far better prior than the
        # file names (which were 4.6 s apart on one reference run).
        centre = camera["expected_offset_s"]
        window = 1.0
        used_camera = True
        if prior is not None and abs(prior["offset"] - centre) > 1.5:
            base["warnings"].append(
                f"the file clocks suggest {prior['offset']:+.2f} s but the camera clock "
                f"shared by both files gives {centre:+.2f} s; the PC and logger clocks "
                f"disagree by {centre - prior['offset']:+.1f} s"
            )
            base["clock_disagreement_s"] = round(centre - prior["offset"], 3)
    elif prior is not None:
        centre = prior["offset"]
        used_prior = True
    elif global_best is not None:
        centre = global_best
        window = 1.0
    if centre is None:
        return None

    fine = _refine(pt, pv, mt, mv, centre, window, min_overlap)
    prior_mismatch = (not used_camera and prior is not None
                      and prior["overlap_s"] < min_overlap)
    if camera is not None and camera.get("status") == "no-overlap":
        # Proof of different recordings: the camera restarted in between.
        reason = _camera_text(camera)
        if prior is not None and prior["overlap_s"] < min_overlap:
            reason = _mismatch_text(prior) + " " + reason
        return {
            **base,
            "ok": False,
            "mismatch": True,
            "offset": prior["offset"] if prior is not None else 0.0,
            "confidence": 0.0,
            "score": None,
            "quality": "mismatch",
            "method": "camera clock",
            "reason": reason,
            "speed_rmse_kph": None,
        }

    if prior_mismatch:
        # The clocks say the files do not overlap.  Accept a signal match only
        # if it is unique and very strong; otherwise report the mismatch.
        strong = None
        if global_best is not None:
            strong = _refine(pt, pv, mt, mv, global_best, 1.0, min_overlap)
        if (
            strong is not None
            and strong["rmse"] <= 1.0
            and strong["sharpness"] >= 2.0
            and strong["motion"] >= MIN_MOTION_KPH
            and (unique_ratio or 0) >= 2.0
            and strong["overlap"] >= 0.6 * short
        ):
            fine = strong
            used_prior = False
            base["warnings"].append(
                f"the file clocks place the pack {prior['offset']:+.1f} s from the "
                "MF4 start (no overlap), but the speed profiles match uniquely at "
                f"{strong['offset']:+.2f} s; check the PC/logger clocks"
            )
        else:
            return {
                **base,
                "ok": False,
                "mismatch": True,
                "offset": prior["offset"],
                "confidence": 0.0,
                "score": None,
                "quality": "mismatch",
                "method": "recording clocks",
                "reason": _mismatch_text(prior),
                "speed_rmse_kph": None,
            }
    elif used_prior and global_best is not None and fine is not None:
        # The file clocks overlap, but they are only a prior: on one reference
        # run (AEB-FP 40 km/h) the PC and logger clocks disagreed by 4.6 s.
        # When the global speed match is clearly better, unique and sharp, the
        # speed evidence wins and the clock disagreement is reported.
        strong = _refine(pt, pv, mt, mv, global_best, 1.0, min_overlap)
        if (
            strong is not None
            and abs(strong["offset"] - fine["offset"]) > 0.5
            and strong["rmse"] <= 1.5
            and strong["rmse"] < 0.6 * fine["rmse"]
            and strong["sharpness"] >= 1.5
            and strong["motion"] >= MIN_MOTION_KPH
            and (unique_ratio or 0) >= 3.0
            and strong["overlap"] >= 0.6 * short
        ):
            base["warnings"].append(
                f"the file clocks suggest {prior['offset']:+.2f} s but the speed "
                f"profiles match uniquely at {strong['offset']:+.2f} s "
                f"(residual {strong['rmse']:.2f} vs {fine['rmse']:.2f} km/h); the PC "
                f"and logger clocks disagree by {strong['offset'] - prior['offset']:+.1f} s"
            )
            base["clock_disagreement_s"] = round(strong["offset"] - prior["offset"], 3)
            fine = strong
            used_prior = False

    if fine is None:
        return None
    coverage = fine["overlap"] / short
    quality, confidence = _quality(fine["rmse"], fine["sharpness"], coverage)
    if fine["motion"] < MIN_MOTION_KPH:
        quality, confidence = ("clock-only", 0.5) if used_prior else ("poor", 0.2)
        if used_prior:
            fine["offset"] = prior["offset"]
            base["warnings"].append(
                "the vehicle barely moves in the overlap; the offset comes from "
                "the file clocks (±1 s)"
            )
    pack_edges = standstill_edges(pt, pv)
    mf4_edges = standstill_edges(mt, mv)
    anchored = False
    if not used_prior and unique_ratio is not None and unique_ratio < 1.5:
        # No file clocks and an ambiguous speed match: let the stop/start
        # transitions choose between the candidate offsets.
        anchor = _anchor_on_standstill(pt, pv, mt, mv, pack_edges, mf4_edges, min_overlap)
        if anchor is not None:
            fine = anchor
            anchored = True
            base["warnings"].append(
                "the speed profile alone was ambiguous; the standstill transitions "
                "(vehicle stopping / moving off) picked the offset"
            )
        else:
            quality, confidence = "poor", min(confidence, 0.3)
            base["warnings"].append(
                "several offsets match the speed profile about equally well; "
                "no file-clock prior is available to choose between them"
            )
    if used_prior and abs(fine["offset"] - prior["offset"]) > prior_window - 0.05:
        base["warnings"].append(
            "the best speed match sits at the edge of the file-clock window; "
            "the clocks may disagree by more than expected"
        )
        quality, confidence = "poor", min(confidence, 0.3)

    if used_camera and fine["motion"] < MIN_MOTION_KPH:
        fine["offset"] = camera["expected_offset_s"]
        quality, confidence = "fair", 0.8
        base["warnings"].append(
            "the vehicle barely moves in the overlap; the offset comes from the "
            f"camera clock plus the typical {CAMERA_PIPELINE_S:.2f} s pipeline latency"
        )
    standstill = standstill_check(pack_edges, mf4_edges, float(fine["offset"]))
    if standstill["status"] == "disagree" and quality == "good":
        quality, confidence = "fair", min(confidence, 0.65)
        base["warnings"].append(
            "the stop/start transitions disagree with the speed match by more than "
            f"{STANDSTILL_TOLERANCE_S} s ({standstill['summary']}); check the offset"
        )
    if anchored:
        quality, confidence = _quality(fine["rmse"], fine["sharpness"], fine["overlap"] / short)
    if camera_ok:
        residual = float(fine["offset"]) - camera["expected_offset_s"]
        camera["residual_s"] = round(residual, 3)
        camera["check"] = "confirmed" if abs(residual) <= CAMERA_TOLERANCE_S else "disagree"
        if camera["check"] == "disagree" and fine["motion"] >= MIN_MOTION_KPH and quality == "good":
            quality, confidence = "fair", min(confidence, 0.65)
            base["warnings"].append(
                f"the speed match is {residual:+.2f} s from the camera clock "
                f"(+{CAMERA_PIPELINE_S:.2f} s pipeline); expected within "
                f"±{CAMERA_TOLERANCE_S:.2f} s — check the offset"
            )

    corr = None
    try:
        x = pt + fine["offset"]
        ok_mask = (x >= mt[0]) & (x <= mt[-1])
        if ok_mask.sum() > 5:
            corr = float(np.corrcoef(pv[ok_mask], np.interp(x[ok_mask], mt, mv))[0, 1])
    except Exception:  # noqa: BLE001
        corr = None

    method = "speed-magnitude match"
    if used_camera:
        method += " around camera-clock prior"
    elif used_prior:
        method += " around file-clock prior"
    elif anchored:
        method += " anchored on standstill transitions"
    else:
        method += " (global search)"
    if standstill["status"] == "confirmed":
        method += " + standstill check"
    if camera_ok and camera.get("check") == "confirmed":
        method += " + camera clock check"
    evidence = [{
        "signal": "speed",
        "channel": channel,
        "rmse_kph": round(fine["rmse"], 3),
        "correlation": None if corr is None else round(corr, 4),
        "sharpness": round(fine["sharpness"], 2),
        "overlap_s": round(fine["overlap"], 2),
        "samples": int(len(pt)),
    }]
    result = {
        **base,
        "ok": quality in ("good", "fair", "clock-only"),
        "mismatch": False,
        "offset": round(float(fine["offset"]), 3),
        "confidence": confidence,
        "score": round(1.0 / (1.0 + fine["rmse"]), 4),
        "quality": quality,
        "method": method,
        "evidence": evidence,
        "speed_corr": None if corr is None else round(corr, 4),
        "speed_rmse_kph": round(fine["rmse"], 3),
        "sharpness": round(fine["sharpness"], 2),
        "overlap_s": round(fine["overlap"], 2),
        "coverage": round(coverage, 3),
        "global_offset": None if global_best is None else round(global_best, 2),
        "unique_ratio": None if unique_ratio is None else round(unique_ratio, 2),
        "mf4_signal": channel,
        "mf4_signals": {"speed": channel},
        "standstill": standstill,
    }
    if used_camera and fine["motion"] < MIN_MOTION_KPH:
        result["method"] = "camera clock (vehicle not moving)"
    if prior is not None:
        result["prior_delta_s"] = round(result["offset"] - prior["offset"], 3)
    if quality == "poor" and not result.get("reason"):
        result["reason"] = (
            f"speed residual {fine['rmse']:.2f} km/h, sharpness "
            f"{fine['sharpness']:.2f}; verify the offset by hand"
        )
    return result


# ---------------------------------------------------------------------------
# standstill transitions (second, independent clue)
# ---------------------------------------------------------------------------

#: A stop/start must line up within this many seconds to confirm the offset.
STANDSTILL_TOLERANCE_S = 0.5


def standstill_edges(times, speeds, low: float = 0.3, high: float = 1.5,
                     level: float = 0.5) -> list[tuple[str, float]]:
    """Moments the vehicle comes to rest (``stop``) or moves off (``start``).

    Hysteresis between ``low`` and ``high`` km/h ignores noise around zero;
    the transition time is interpolated where the speed crosses ``level``.
    """
    out: list[tuple[str, float]] = []
    state = None
    n = len(speeds)
    for i in range(1, n):
        value = float(speeds[i])
        if value >= high:
            current = "move"
        elif value <= low:
            current = "rest"
        else:
            continue
        if state is not None and current != state:
            j = i
            while j > 0 and not ((speeds[j - 1] - level) * (speeds[j] - level) <= 0):
                j -= 1
            if j > 0 and speeds[j] != speeds[j - 1]:
                t = float(times[j - 1] + (level - speeds[j - 1]) * (times[j] - times[j - 1])
                          / (speeds[j] - speeds[j - 1]))
            else:
                t = float(times[i])
            out.append(("stop" if current == "rest" else "start", t))
        state = current
    return out


def standstill_check(pack_edges, mf4_edges, offset: float, window: float = 1.5) -> dict:
    """Do the pack's stops/starts land on the MF4's at ``offset``?

    Measured on the reference runs: the MF4 reaches 0 km/h 0.06-0.26 s after
    the pack and leaves 0 km/h 0.07-0.12 s before it (the wheel-speed odometry
    reads 0 below a few km/h).  The mean of the stop and start residuals is
    therefore the unbiased estimate; single residuals up to
    :data:`STANDSTILL_TOLERANCE_S` are expected.
    """
    pairs = []
    for kind, t in pack_edges:
        target = t + offset
        candidates = [tm for k, tm in mf4_edges if k == kind and abs(tm - target) <= window]
        if candidates:
            best = min(candidates, key=lambda tm: abs(tm - target))
            pairs.append({"kind": kind, "pack_s": round(t, 3), "mf4_s": round(best, 3),
                          "residual_s": round(best - target, 3)})
    result = {
        "pack_transitions": len(pack_edges),
        "mf4_transitions": len(mf4_edges),
        "matched": pairs,
        "status": "unavailable",
        "summary": "no stop or start of the vehicle in both recordings",
    }
    if not pairs:
        return result
    stops = [p["residual_s"] for p in pairs if p["kind"] == "stop"]
    starts = [p["residual_s"] for p in pairs if p["kind"] == "start"]
    worst = max(abs(p["residual_s"]) for p in pairs)
    estimate = None
    if stops and starts:
        estimate = round((sum(stops) / len(stops) + sum(starts) / len(starts)) / 2.0, 3)
    result.update({
        "stop_residual_s": round(sum(stops) / len(stops), 3) if stops else None,
        "start_residual_s": round(sum(starts) / len(starts), 3) if starts else None,
        "bias_free_residual_s": estimate,
        "worst_residual_s": round(worst, 3),
        "status": "confirmed" if worst <= STANDSTILL_TOLERANCE_S else "disagree",
    })
    parts = [f"{len(pairs)} transition(s) matched"]
    if stops:
        parts.append(f"stops {result['stop_residual_s']:+.2f} s")
    if starts:
        parts.append(f"starts {result['start_residual_s']:+.2f} s")
    if estimate is not None:
        parts.append(f"stop/start mean {estimate:+.2f} s")
    result["summary"] = ", ".join(parts)
    return result


def _anchor_on_standstill(pt, pv, mt, mv, pack_edges, mf4_edges, min_overlap):
    """Speed match near the offset implied by matching stop/start transitions."""
    candidates = []
    for kind, tp in pack_edges:
        for k2, tm in mf4_edges:
            if k2 == kind:
                candidates.append(tm - tp)
    best = None
    for offset in candidates:
        support = standstill_check(pack_edges, mf4_edges, offset, window=0.5)
        if not support["matched"]:
            continue
        refined = _refine(pt, pv, mt, mv, offset, 0.5, min_overlap)
        if refined is None:
            continue
        key = (-len(support["matched"]), refined["rmse"])
        if best is None or key < best[0]:
            best = (key, refined)
    return None if best is None else best[1]


def _mismatch_text(prior: dict) -> str:
    pack_start = prior.get("pack_start", "?")
    mf4_start = prior.get("mf4_start", "?")
    return (
        "the pack and the MF4 do not overlap in time: the pack starts "
        f"{pack_start} ({prior['pack_duration_s']:.1f} s long), the MF4 starts "
        f"{mf4_start} ({prior['mf4_duration_s']:.1f} s long). They are probably "
        "from different test runs."
    )


def direction_issues(pack, min_kph: float = 3.0) -> list[dict]:
    """Frames where the pack speed flips sign while the vehicle is moving.

    A real change of direction passes through standstill; an instant jump from
    -9 km/h to +9 km/h means the pack's direction (R/D) is unreliable there.
    """
    from .align import pack_speed_series

    series = pack_speed_series(pack)
    issues: list[dict] = []
    for (t0, v0), (t1, v1) in zip(series, series[1:]):
        if v0 * v1 < 0 and abs(v0) >= min_kph and abs(v1) >= min_kph:
            issues.append({
                "time_s": round(t1, 3),
                "from_kph": round(v0, 2),
                "to_kph": round(v1, 2),
            })
    return issues


def _is_finite(value) -> bool:
    try:
        return math.isfinite(float(value))
    except (TypeError, ValueError):
        return False
