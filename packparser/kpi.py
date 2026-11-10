"""ADAS event KPIs, delay measurements, lane/LDW review and run summaries.

All times use the MF4 clock unless a key says ``pack_*``; the pack <-> MF4
offset comes from :mod:`packparser.sync` (``mf4_time = offset + pack_time``).

Signals (first available name wins):

* decisions: ``sm_req_safety_decision.warning_decision.fcw_activate``,
  ``…intervention_decision.aeb_activate`` / ``aeb_deceleration`` /
  ``prefill_activate``; CAN output ``sm_pro_state_machine_can_out.aeb_aeb_act``
* ego: speed from the sync speed channel, ``sm_req_ego_motion.acceleration.x``
* target: ``fusion_req_j3_obstacle.obstacle_header.cipv_ttc`` (+ ``_valid``),
  ``sm_req_emergency_target.kinematic.frenet_dist_front_to_near_x`` /
  ``frenet_vel_rel_x``
* lanes: ``sm_req_ldw_lane_model.{left,right}_boundary.poly_line.c0`` and
  ``.confidence``; LDW trigger ``sm_req_lateral_decision.ldw_trigger_side``

The pass/fail criteria are review aids with adjustable thresholds
(:data:`DEFAULT_CRITERIA`), not a certification procedure.
"""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np

FCW_DECISION = ("sm_req_safety_decision.warning_decision.fcw_activate",)
AEB_DECISION = ("sm_req_safety_decision.intervention_decision.aeb_activate",)
AEB_DECEL_REQUEST = ("sm_req_safety_decision.intervention_decision.aeb_deceleration",)
PREFILL = ("sm_req_safety_decision.intervention_decision.prefill_activate",)
AEB_CAN = ("sm_pro_state_machine_can_out.aeb_aeb_act",)
ACCEL_X = ("sm_req_ego_motion.acceleration.x.value", "sm_req_can_in_chassis.lng_accel_val")
CIPV_TTC = ("fusion_req_j3_obstacle.obstacle_header.cipv_ttc",)
CIPV_TTC_VALID = ("fusion_req_j3_obstacle.obstacle_header.cipv_ttc_valid",)
TARGET_DIST = ("sm_req_emergency_target.kinematic.frenet_dist_front_to_near_x",)
TARGET_REL_V = ("sm_req_emergency_target.kinematic.frenet_vel_rel_x",)
LANE_C0 = {
    "left": ("sm_req_ldw_lane_model.left_boundary.poly_line.c0",
             "fusion_req_j3_lane.lka_left_lane_b.lane_model_c0"),
    "right": ("sm_req_ldw_lane_model.right_boundary.poly_line.c0",
              "fusion_req_j3_lane.lka_right_lane_b.lane_model_c0"),
}
LANE_CONF = {
    "left": ("sm_req_ldw_lane_model.left_boundary.confidence",
             "fusion_req_j3_lane.lka_left_lane_a.lane_confidence"),
    "right": ("sm_req_ldw_lane_model.right_boundary.confidence",
              "fusion_req_j3_lane.lka_right_lane_a.lane_confidence"),
}
LDW_TRIGGER = ("sm_req_lateral_decision.ldw_trigger_side",)

#: Review thresholds; every UI shows them and lets the user change them.
#: ``None`` disables a timing check until the user sets a project value.
DEFAULT_CRITERIA = {
    "min_fcw_lead_s": None,     # e.g. 0.6: warning at least this long before AEB
    "max_brake_delay_s": None,  # e.g. 1.0: AEB decision -> ego decel below -1 m/s²
    "min_gap_m": 0.0,           # remaining distance must stay above this
    "ego_half_width_m": 0.95,   # distance-to-line = |c0| - half width
    "min_ldw_lead_s": 0.0,      # LDW must come before the line crossing
    "min_lane_confidence": 50,  # MF4 lane confidence (0-100) below this = lane lost
    "crossing_margin_m": 0.10,  # a crossing must go this far over the line …
    "crossing_min_s": 0.30,     # … for at least this long (no flicker on the line)
}


def _f(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _r(value, digits=3):
    value = _f(value)
    return None if value is None else round(value, digits)


class Signals:
    """Cached numeric MF4 series with name fallbacks."""

    def __init__(self, mf4):
        self.mf4 = mf4
        self._cache: dict = {}
        try:
            self._names = set(mf4.signal_names()) if mf4 is not None else set()
        except Exception:  # noqa: BLE001
            self._names = set()

    def get(self, candidates):
        key = tuple(candidates)
        if key in self._cache:
            return self._cache[key]
        found = None
        for name in candidates:
            if name not in self._names:
                continue
            try:
                ts, values = self.mf4.signal(name)
            except Exception:  # noqa: BLE001
                continue
            if ts is None or values is None or not len(ts):
                continue
            try:
                t = np.asarray(ts, dtype=float)
                v = np.asarray(values, dtype=float)
            except (TypeError, ValueError):
                continue
            good = np.isfinite(t) & np.isfinite(v)
            if good.sum() < 2:
                continue
            order = np.argsort(t[good])
            found = (t[good][order], v[good][order], name)
            break
        self._cache[key] = found
        return found

    def at(self, candidates, t):
        series = self.get(candidates)
        if series is None or t is None:
            return None
        ts, vs, _ = series
        if t < ts[0] or t > ts[-1]:
            return None
        return float(np.interp(t, ts, vs))

    def speed(self):
        if "speed" not in self._cache:
            from .align import mf4_speed_series

            series, name = mf4_speed_series(self.mf4)
            if series:
                t = np.array([a for a, _ in series], dtype=float)
                v = np.abs(np.array([b for _, b in series], dtype=float))
                order = np.argsort(t)
                self._cache["speed"] = (t[order], v[order], name)
            else:
                self._cache["speed"] = None
        return self._cache["speed"]


def _speed_at(speed, t):
    if speed is None or t is None:
        return None
    ts, vs, _ = speed
    if t < ts[0] or t > ts[-1]:
        return None
    return float(np.interp(t, ts, vs))


def _first(ts, vs, start, end, predicate):
    mask = (ts >= start) & (ts <= end)
    idx = np.nonzero(mask & predicate(vs))[0]
    return float(ts[idx[0]]) if idx.size else None


def _window(series, start, end):
    if series is None:
        return None, None
    ts, vs, _ = series
    mask = (ts >= start) & (ts <= end)
    if not mask.any():
        return None, None
    return ts[mask], vs[mask]


# ---------------------------------------------------------------------------
# events and delays
# ---------------------------------------------------------------------------


def event_kpis(pack, mf4, offset: float, criteria: dict | None = None) -> dict:
    """KPIs and delay measurements for every AEB / FCW event of a run."""
    from .align import frame_at_time, pack_event_windows

    criteria = {**DEFAULT_CRITERIA, **(criteria or {})}
    out = {"events": [], "criteria": criteria, "signals": {}, "run": {}}
    if mf4 is None:
        out["reason"] = "an MF4 is needed for event KPIs"
        return out
    sig = Signals(mf4)
    try:
        events = mf4.detect_events(("AEB", "FCW"))
    except Exception:  # noqa: BLE001
        events = []
    speed = sig.speed()
    accel = sig.get(ACCEL_X)
    out["signals"] = {
        "speed": speed[2] if speed else None,
        "accel_x": accel[2] if accel else None,
        "aeb_decision": (sig.get(AEB_DECISION) or (None, None, None))[2],
        "aeb_can": (sig.get(AEB_CAN) or (None, None, None))[2],
        "ttc": (sig.get(CIPV_TTC) or (None, None, None))[2],
        "target_distance": (sig.get(TARGET_DIST) or (None, None, None))[2],
    }
    pack_runs = {kind: pack_event_windows(pack, kind) for kind in ("AEB", "FCW")}
    fcw_starts = sorted(float(e.start) for e in events if e.kind == "FCW")
    for event in sorted(events, key=lambda e: float(e.start)):
        start, end = float(event.start), float(event.end)
        pack_t = start - float(offset)
        entry = {
            "kind": event.kind,
            "source": getattr(event, "source", ""),
            "mf4_start_s": _r(start),
            "mf4_end_s": _r(end),
            "duration_s": _r(end - start),
            "pack_time_s": _r(pack_t),
            "frame": frame_at_time(pack, pack_t),
            "speed_kph": _r(_speed_at(speed, start), 2),
        }
        # time to collision and distance at the decision
        ttc = sig.at(CIPV_TTC, start)
        valid = sig.at(CIPV_TTC_VALID, start)
        dist = sig.at(TARGET_DIST, start)
        rel_v = sig.at(TARGET_REL_V, start)
        if ttc is not None and (valid is None or valid > 0.5) and 0 < ttc < 50:
            entry["ttc_s"] = _r(ttc, 2)
            entry["ttc_source"] = "cipv_ttc"
        elif dist is not None and rel_v is not None and rel_v < -0.1 and dist > 0:
            entry["ttc_s"] = _r(dist / -rel_v, 2)
            entry["ttc_source"] = "distance / closing speed"
        entry["target_distance_m"] = _r(dist, 2) if dist is not None and dist > 0 else None
        # camera flag lag
        runs = pack_runs.get(event.kind) or []
        if runs:
            lag = min((run[0] - pack_t for run in runs), key=abs)
            entry["pack_flag_lag_s"] = _r(lag, 3) if abs(lag) < 5 else None
        else:
            entry["pack_flag_lag_s"] = None
        if event.kind == "AEB":
            before = [s for s in fcw_starts if start - 6.0 <= s <= start + 0.05]
            entry["fcw_lead_s"] = _r(start - before[-1], 3) if before else None
            can = sig.get(AEB_CAN)
            if can is not None:
                t_can = _first(can[0], can[1], start - 0.5, end + 1.0, lambda v: v > 0.5)
                entry["can_output_delay_s"] = _r(t_can - start, 3) if t_can is not None else None
            prefill = sig.get(PREFILL)
            if prefill is not None:
                t_pre = _first(prefill[0], prefill[1], start - 3.0, end, lambda v: v > 0.5)
                entry["prefill_lead_s"] = _r(start - t_pre, 3) if t_pre is not None else None
            req_t, req_v = _window(sig.get(AEB_DECEL_REQUEST), start, end + 0.5)
            if req_v is not None and req_v.size:
                peak_request = float(req_v.min()) if req_v.min() < 0 else -float(req_v.max())
                entry["requested_decel_mps2"] = _r(peak_request, 2)
            acc_t, acc_v = _window(accel, start - 0.2, end + 1.5)
            if acc_v is not None and acc_v.size:
                onset = _first(acc_t, acc_v, start, end + 1.5, lambda v: v <= -1.0)
                entry["brake_onset_delay_s"] = _r(onset - start, 3) if onset is not None else None
                entry["peak_decel_mps2"] = _r(float(acc_v.min()), 2)
                target = entry.get("requested_decel_mps2")
                if target is not None and target < -1.0:
                    reach = _first(acc_t, acc_v, start, end + 1.5, lambda v: v <= 0.5 * target)
                    entry["decel_50pct_delay_s"] = _r(reach - start, 3) if reach is not None else None
            sp_t, sp_v = _window(speed, start, end + 3.0)
            if sp_v is not None and sp_v.size and entry["speed_kph"] is not None:
                entry["speed_reduction_kph"] = _r(entry["speed_kph"] - float(sp_v.min()), 2)
                entry["stopped"] = bool(float(sp_v.min()) < 0.5)
            dist_t, dist_v = _window(sig.get(TARGET_DIST), start, end + 3.0)
            if dist_v is not None and dist_v.size:
                positive = dist_v[dist_v > -50]
                entry["min_gap_m"] = _r(float(positive.min()), 2) if positive.size else None
        out["events"].append(entry)

    # run-level evidence
    try:
        stop = pack.stop_distance() or {}
    except Exception:  # noqa: BLE001
        stop = {}
    out["run"]["pack_stop_distance_m"] = (
        _r(stop.get("distance_cm") / 100.0, 2) if stop.get("distance_cm") is not None else None
    )
    out["run"]["pack_accel_lag_s"] = _accel_lag(pack, accel, offset)
    lags = [e["pack_flag_lag_s"] for e in out["events"] if e.get("pack_flag_lag_s") is not None]
    out["run"]["pack_flag_lag_median_s"] = _r(float(np.median(lags)), 3) if lags else None
    for entry in out["events"]:
        entry["checks"] = _checks(entry, criteria, out["run"])
    return out


def _accel_lag(pack, accel, offset):
    from .align import pack_motion_series

    if accel is None:
        return None
    series = pack_motion_series(pack).get("accel_x") or []
    if len(series) < 20:
        return None
    pt = np.array([t for t, _ in series])
    pv = np.array([v for _, v in series])
    mt, mv, _ = accel
    best = None
    for lag in np.arange(-0.8, 0.81, 0.02):
        x = pt + offset + lag
        ok = (x >= mt[0]) & (x <= mt[-1])
        if ok.sum() < 20 or np.std(pv[ok]) < 1e-6:
            continue
        c = float(np.corrcoef(pv[ok], np.interp(x[ok], mt, mv))[0, 1])
        if best is None or c > best[1]:
            best = (float(lag), c)
    return _r(best[0], 2) if best and best[1] > 0.4 else None


def _checks(entry: dict, criteria: dict, run: dict) -> dict:
    checks: dict[str, bool | None] = {}
    if entry["kind"] == "AEB":
        lead = entry.get("fcw_lead_s")
        checks["warning_before_brake"] = None if lead is None else lead >= 0.0
        if criteria.get("min_fcw_lead_s") is not None:
            checks["warning_lead_ok"] = None if lead is None else lead >= criteria["min_fcw_lead_s"]
        delay = entry.get("brake_onset_delay_s")
        if criteria.get("max_brake_delay_s") is not None:
            checks["brake_response_ok"] = None if delay is None else delay <= criteria["max_brake_delay_s"]
        gap = entry.get("min_gap_m")
        if gap is None:
            gap = run.get("pack_stop_distance_m")
        checks["collision_avoided"] = None if gap is None else gap > criteria["min_gap_m"]
    known = [value for value in checks.values() if value is not None]
    checks["verdict"] = None if not known else all(known)
    return checks


# ---------------------------------------------------------------------------
# lanes and LDW
# ---------------------------------------------------------------------------


def lane_review(pack, mf4, offset: float, criteria: dict | None = None,
                step: int = 1) -> dict:
    """Distance to line, LDW events, crossings without warning, lane quality."""
    from .align import frame_at_time

    criteria = {**DEFAULT_CRITERIA, **(criteria or {})}
    half = float(criteria["ego_half_width_m"])
    out: dict = {"criteria": criteria, "series": {}, "ldw": [], "crossings": [], "stats": {}}
    times = pack.frame_times()
    frames = [i for i in range(0, len(times), max(1, step)) if times[i] is not None]
    t_pack = np.array([float(times[i]) for i in frames])
    # pack lanes: lateral offset at x≈0 and confidence
    pack_y = {"left": [], "right": []}
    pack_conf = {"left": [], "right": []}
    for index in frames:
        lanes = pack.lanes_at(index) or []
        for side in ("left", "right"):
            candidates = [lane for lane in lanes if lane.get("side") == side and lane.get("points")]
            if not candidates:
                pack_y[side].append(np.nan)
                pack_conf[side].append(np.nan)
                continue
            lane = min(candidates, key=lambda l: abs(_y_at(l["points"], 0.0) or 99))
            pack_y[side].append(_y_at(lane["points"], 0.0) or np.nan)
            pack_conf[side].append(_f(lane.get("confidence")) or np.nan)
    out["series"]["pack_time_s"] = t_pack.tolist()
    for side in ("left", "right"):
        out["series"][f"pack_offset_{side}_m"] = [None if np.isnan(v) else round(float(v), 3) for v in pack_y[side]]
        out["series"][f"pack_conf_{side}"] = [None if np.isnan(v) else round(float(v), 3) for v in pack_conf[side]]
    if mf4 is None:
        out["reason"] = "an MF4 is needed for the LDW review"
        return out

    sig = Signals(mf4)
    t_mf4 = t_pack + float(offset)
    dlc = {}
    agreement = {}
    for side in ("left", "right"):
        series = sig.get(LANE_C0[side])
        conf = sig.get(LANE_CONF[side])
        if series is None:
            continue
        ts, vs, name = series
        inside = (t_mf4 >= ts[0]) & (t_mf4 <= ts[-1])
        c0 = np.where(inside, np.interp(t_mf4, ts, vs), np.nan)
        # A lost lane reports confidence 0 and an offset collapsing to 0 m;
        # those samples are not the vehicle on the line.
        valid = np.isfinite(c0) & (np.abs(c0) > 0.05)
        if conf is not None:
            # nearest sample, not interpolation: confidence steps 98 -> 0
            idx = np.clip(np.searchsorted(conf[0], t_mf4), 0, len(conf[0]) - 1)
            valid &= conf[1][idx] >= float(criteria.get("min_lane_confidence") or 0)
        c0 = np.where(valid, c0, np.nan)
        dlc[side] = np.abs(c0) - half
        out["series"][f"dlc_{side}_m"] = [None if not np.isfinite(v) else round(float(v), 3) for v in dlc[side]]
        if conf is not None:
            cv = np.where(inside, np.interp(t_mf4, conf[0], conf[1]), np.nan)
            out["series"][f"mf4_conf_{side}"] = [None if not np.isfinite(v) else round(float(v), 3) for v in cv]
        # Compare only lines that correspond: the pack can report a far road
        # edge as "left" (7 m away) where the MF4 models the ego lane line.
        both = np.abs(np.abs(np.array(pack_y[side])) - np.abs(c0))
        both = both[np.isfinite(both)]
        matched = both[both < 1.5]
        if both.size:
            agreement[side] = {
                "median_m": round(float(np.median(matched)), 3) if matched.size else None,
                "p90_m": round(float(np.percentile(matched, 90)), 3) if matched.size else None,
                "matched_frames": int(matched.size),
                "frames": int(both.size),
                "match_rate": round(float(matched.size / both.size), 3),
                "signal": name,
            }
    out["stats"]["pack_vs_mf4_offset"] = agreement

    try:
        windows = [e for e in mf4.detect_events(("LDW",)) if e.kind == "LDW"]
    except Exception:  # noqa: BLE001
        windows = []
    ldw_active = np.zeros_like(t_mf4, dtype=bool)
    for event in windows:
        start, end = float(event.start), float(event.end)
        ldw_active |= (t_mf4 >= start) & (t_mf4 <= end)
        k = int(np.argmin(np.abs(t_mf4 - start)))
        sides = {s: float(dlc[s][k]) for s in dlc if np.isfinite(dlc[s][k])}
        side = min(sides, key=sides.get) if sides else None
        trigger = sig.at(LDW_TRIGGER, start + 0.05)
        entry = {
            "mf4_start_s": _r(start), "mf4_end_s": _r(end), "duration_s": _r(end - start),
            "pack_time_s": _r(start - offset), "frame": frame_at_time(pack, start - offset),
            "side": side, "trigger_value": _r(trigger, 0),
            "dlc_m": _r(sides.get(side)) if side else None,
        }
        if side:
            d = dlc[side]
            j0 = max(0, k - max(1, int(round(0.5 / max(1e-3, np.median(np.diff(t_mf4)) if len(t_mf4) > 1 else 0.04)))))
            dt = t_mf4[k] - t_mf4[j0]
            if dt > 0 and np.isfinite(d[j0]) and np.isfinite(d[k]):
                lat = (d[j0] - d[k]) / dt  # positive = moving towards the line
                entry["lateral_speed_mps"] = _r(lat, 3)
                entry["tlc_s"] = _r(d[k] / lat, 2) if lat > 0.02 and d[k] > 0 else None
            crossing = np.nonzero((t_mf4 >= start) & (d < 0))[0]
            if crossing.size:
                tc = float(t_mf4[crossing[0]])
                entry["crossing_mf4_s"] = _r(tc)
                entry["warning_lead_s"] = _r(tc - start, 3)
            conf = out["series"].get(f"mf4_conf_{side}")
            if conf and conf[k] is not None:
                entry["lane_confidence"] = conf[k]
            lead = entry.get("warning_lead_s")
            entry["checks"] = {
                "warning_before_crossing": None if lead is None else lead >= criteria["min_ldw_lead_s"],
            }
        out["ldw"].append(entry)

    # crossings without a warning (lane changes or misses — for review)
    margin = float(criteria.get("crossing_margin_m") or 0.0)
    min_len = float(criteria.get("crossing_min_s") or 0.0)
    for side, d in dlc.items():
        outside = np.isfinite(d) & (d < -margin)
        # a crossing is a transition from a valid "inside" sample, never a
        # jump after a gap (lost lane) in the line data
        inside_before = np.isfinite(d[:-1]) & (d[:-1] >= -margin)
        edges = np.nonzero(outside[1:] & inside_before)[0] + 1
        for e in edges:
            stop = e
            while stop + 1 < len(outside) and outside[stop + 1]:
                stop += 1
            if t_mf4[stop] - t_mf4[e] < min_len:
                continue
            tc = float(t_mf4[e])
            warned = any(abs(tc - float(w.start)) < 2.0 or float(w.start) <= tc <= float(w.end) + 0.5
                         for w in windows)
            if not warned:
                out["crossings"].append({
                    "side": side, "mf4_s": _r(tc), "pack_time_s": _r(tc - offset),
                    "frame": frames[e] if e < len(frames) else None,
                    "note": "line crossed without an LDW window (lane change or miss)",
                })
    out["series"]["ldw_active"] = [bool(v) for v in ldw_active]
    out["stats"]["ldw_events"] = len(out["ldw"])
    out["stats"]["crossings_without_ldw"] = len(out["crossings"])
    for side in ("left", "right"):
        values = [v for v in out["series"].get(f"pack_conf_{side}", []) if v is not None]
        out["stats"][f"pack_conf_{side}_median"] = round(float(np.median(values)), 3) if values else None
    return out


def _y_at(points, x0: float):
    pts = sorted((float(x), float(y)) for x, y in points)
    if not pts:
        return None
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    if x0 <= xs[0]:
        if len(pts) >= 2 and xs[1] != xs[0]:
            slope = (ys[1] - ys[0]) / (xs[1] - xs[0])
            return ys[0] + slope * (x0 - xs[0]) if xs[0] - x0 < 15 else ys[0]
        return ys[0]
    return float(np.interp(x0, xs, ys))


# ---------------------------------------------------------------------------
# run summaries, compare and batch
# ---------------------------------------------------------------------------

SUMMARY_FIELDS = [
    ("run", "Run"), ("verdict", "Verdict"), ("sync_quality", "Sync"),
    ("offset_s", "Offset s"), ("speed_rmse_kph", "Sync residual km/h"),
    ("frames", "Frames"), ("duration_s", "Duration s"), ("max_speed_kph", "Max speed km/h"),
    ("fcw", "FCW"), ("aeb", "AEB"), ("ldw", "LDW"),
    ("aeb_speed_kph", "Speed at AEB km/h"), ("aeb_ttc_s", "TTC at AEB s"),
    ("fcw_lead_s", "FCW lead s"), ("brake_onset_delay_s", "Brake delay s"),
    ("can_output_delay_s", "CAN delay s"), ("peak_decel_mps2", "Peak decel m/s²"),
    ("requested_decel_mps2", "Requested decel m/s²"), ("speed_reduction_kph", "Speed reduction km/h"),
    ("min_gap_m", "Min gap m"), ("pack_stop_distance_m", "Pack stop distance m"),
    ("pack_flag_lag_s", "Camera flag lag s"), ("pack_accel_lag_s", "Pack accel lag s"),
    ("crossings_without_ldw", "Crossings w/o LDW"), ("validation_ok", "Pack valid"),
]


def run_summary(pack, mf4, sync: dict | None = None, criteria: dict | None = None) -> dict:
    """One row of KPIs per run, used by Compare and the Batch dashboard."""
    from .align import auto_align

    summary: dict = {
        "run": Path(str(pack.path)).parent.name or Path(str(pack.path)).stem,
        "pack": str(pack.path),
        "mf4": str(getattr(mf4, "path", "")) if mf4 is not None else None,
        "frames": len(pack.frames),
        "duration_s": _r(pack.duration(), 2),
    }
    try:
        validation = pack.validation(deep=True)
        summary["validation_ok"] = bool(validation.get("ok"))
        summary["validation_warnings"] = len(validation.get("warnings") or [])
    except Exception:  # noqa: BLE001
        summary["validation_ok"] = None
    speeds = []
    for index in range(0, len(pack.frames), 5):
        try:
            speeds.append(float((pack.ego_at(index) or {}).get("speed_abs_kph") or 0.0))
        except Exception:  # noqa: BLE001
            continue
    summary["max_speed_kph"] = _r(max(speeds), 1) if speeds else None
    if mf4 is None:
        summary.update({"sync_quality": "no MF4", "verdict": "n/a"})
        return summary
    if sync is None:
        sync = auto_align(pack, mf4)
    summary["sync_quality"] = sync.get("quality") or ("mismatch" if sync.get("mismatch") else None)
    summary["offset_s"] = _r(sync.get("offset"))
    summary["speed_rmse_kph"] = _r(sync.get("speed_rmse_kph"))
    if not sync.get("ok"):
        summary["verdict"] = "files do not match" if sync.get("mismatch") else "not synchronised"
        return summary
    offset = float(sync["offset"])
    kpis = event_kpis(pack, mf4, offset, criteria)
    events = kpis["events"]
    summary["fcw"] = sum(1 for e in events if e["kind"] == "FCW")
    summary["aeb"] = sum(1 for e in events if e["kind"] == "AEB")
    aeb = next((e for e in events if e["kind"] == "AEB"), None)
    if aeb:
        for key, field in (("aeb_speed_kph", "speed_kph"), ("aeb_ttc_s", "ttc_s"),
                           ("fcw_lead_s", "fcw_lead_s"), ("brake_onset_delay_s", "brake_onset_delay_s"),
                           ("can_output_delay_s", "can_output_delay_s"),
                           ("peak_decel_mps2", "peak_decel_mps2"),
                           ("requested_decel_mps2", "requested_decel_mps2"),
                           ("speed_reduction_kph", "speed_reduction_kph"),
                           ("min_gap_m", "min_gap_m"), ("aeb_frame", "frame")):
            summary[key] = aeb.get(field)
        verdict = (aeb.get("checks") or {}).get("verdict")
        summary["verdict"] = "pass" if verdict else ("fail" if verdict is False else "n/a")
        summary["checks"] = aeb.get("checks")
    else:
        summary["verdict"] = "no AEB"
    summary["pack_stop_distance_m"] = kpis["run"].get("pack_stop_distance_m")
    summary["pack_flag_lag_s"] = kpis["run"].get("pack_flag_lag_median_s")
    summary["pack_accel_lag_s"] = kpis["run"].get("pack_accel_lag_s")
    try:
        lanes = lane_review(pack, mf4, offset, criteria, step=2)
        summary["ldw"] = lanes["stats"].get("ldw_events")
        summary["crossings_without_ldw"] = lanes["stats"].get("crossings_without_ldw")
    except Exception:  # noqa: BLE001
        summary["ldw"] = None
    summary["events"] = events
    return summary


def compare_summaries(a: dict, b: dict) -> list[dict]:
    """Metric-by-metric comparison of two run summaries."""
    rows = []
    for key, label in SUMMARY_FIELDS:
        va, vb = a.get(key), b.get(key)
        delta = None
        if isinstance(va, (int, float)) and isinstance(vb, (int, float)) and not isinstance(va, bool):
            delta = round(float(vb) - float(va), 3)
        rows.append({"key": key, "metric": label, "a": va, "b": vb, "delta": delta})
    return rows


def find_pairs(folder: str | Path) -> list[tuple[Path, Path | None]]:
    """``(pack, mf4)`` per recording: a folder with one pack, or packs in place."""
    folder = Path(folder)
    pairs: list[tuple[Path, Path | None]] = []
    candidates = [folder] + sorted(p for p in folder.iterdir() if p.is_dir())
    for sub in candidates:
        packs = sorted(sub.glob("*.pack"))
        mf4s = sorted(q for q in sub.iterdir() if q.is_file() and q.suffix.lower() in (".mf4", ".mdf"))
        for pack in packs:
            mf4 = mf4s[0] if len(packs) == 1 and len(mf4s) == 1 else None
            pairs.append((pack, mf4))
    return pairs


def batch_analyse(folder, criteria: dict | None = None, progress=None, cancelled=None) -> list[dict]:
    """Run summaries for every recording under ``folder``."""
    from .mf4 import MdfRecording
    from .pack import open_pack

    rows: list[dict] = []
    if isinstance(folder, (list, tuple)):
        pairs = [(Path(a), Path(b) if b else None) for a, b in folder]
    else:
        pairs = find_pairs(folder)
    for number, (pack_path, mf4_path) in enumerate(pairs, 1):
        if cancelled is not None and cancelled():
            break
        if progress is not None:
            progress(number - 1, len(pairs), pack_path.parent.name)
        mf4 = None
        try:
            pack = open_pack(pack_path)
            mf4 = MdfRecording(mf4_path) if mf4_path else None
            row = run_summary(pack, mf4, criteria=criteria)
        except Exception as exc:  # noqa: BLE001
            row = {"run": pack_path.parent.name, "pack": str(pack_path),
                   "mf4": str(mf4_path) if mf4_path else None,
                   "verdict": "error", "error": f"{type(exc).__name__}: {exc}"}
        finally:
            if mf4 is not None:
                try:
                    mf4.close()
                except Exception:  # noqa: BLE001
                    pass
        rows.append(row)
    if progress is not None:
        progress(len(pairs), len(pairs), "done")
    return rows


def write_batch_csv(rows: list[dict], path: str | Path) -> Path:
    import csv

    path = Path(path)
    keys = [key for key, _ in SUMMARY_FIELDS] + ["pack", "mf4"]
    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow([label for _, label in SUMMARY_FIELDS] + ["Pack", "MF4"])
        for row in rows:
            writer.writerow(["" if row.get(k) is None else row.get(k) for k in keys])
    return path


def write_batch_html(rows: list[dict], path: str | Path, criteria: dict | None = None) -> Path:
    import html

    criteria = {**DEFAULT_CRITERIA, **(criteria or {})}
    colours = {"pass": "#1a7f37", "fail": "#c62f2f"}
    head = "".join(f"<th>{html.escape(label)}</th>" for _, label in SUMMARY_FIELDS)
    body = []
    for row in rows:
        cells = []
        for key, _ in SUMMARY_FIELDS:
            value = row.get(key)
            text = "—" if value is None else html.escape(str(value))
            style = f" style='color:{colours[value]};font-weight:600'" if key == "verdict" and value in colours else ""
            cells.append(f"<td{style}>{text}</td>")
        body.append("<tr>" + "".join(cells) + "</tr>")
    passed = sum(1 for r in rows if r.get("verdict") == "pass")
    failed = sum(1 for r in rows if r.get("verdict") == "fail")
    page = (
        "<!doctype html><meta charset='utf-8'><title>Pack Parser batch dashboard</title>"
        "<style>body{font-family:Segoe UI,Arial,sans-serif;margin:24px;color:#1c2026}"
        "table{border-collapse:collapse;font-size:13px}th,td{border:1px solid #d5d9e0;padding:5px 8px;"
        "text-align:left}th{background:#f1f3f6}</style>"
        f"<h1>Batch dashboard</h1><p>{len(rows)} runs · {passed} pass · {failed} fail. "
        f"Criteria: {html.escape(str(criteria))} (review aids, not certification).</p>"
        f"<table><tr>{head}</tr>{''.join(body)}</table>"
    )
    path = Path(path)
    path.write_text(page, encoding="utf-8")
    return path
