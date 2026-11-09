"""ASAM MDF (.mf4) support: signals, object boxes and safety events.

The reference recording (`Recorder_2026-09-08_08-40-37.MF4`) contains 5240
channels produced by the same ADAS stack as the pack: a fusion object list with
geometry/kinematics, the safety decision block (AEB/FCW/LDW) and the ego motion.

`asammdf` is an optional dependency: importing this module does nothing until a
recording is opened.
"""

from __future__ import annotations

import math
import threading
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

OBJECT_ROOT = "fusion_pro_object_list.objects"
OBJECT_COUNT = 16

#: Classification values are numeric in the file (no value-to-text table), so
#: these labels are inferred from the observed geometry in the reference
#: recording (class 1 → ~4.2-5.3 m × 1.8-2.1 m, class 5 → ~1.4 m × 0.46 m).
CLASS_LABELS = {
    0: "unknown",
    1: "car",
    2: "truck",
    3: "unknown",
    4: "large-veh",
    5: "ped/bike",
}

#: Built-in event definitions: SM decision outputs only.
#:
#: The camera status words (``cam2_st_fcwstatus``, ``cam2_st_ldwstatus``) are
#: level/state fields, not per-event triggers: they sit at 2 or 3 for the whole
#: recording, so treating "non-zero" as "active" paints nearly every frame as an
#: event.  ``aeb_pre_fill`` is likewise a pre-charge stage, not an activation.
#: Only the safety/lateral decision outputs below describe real interventions.
EVENT_SIGNALS: dict[str, list[str]] = {
    "AEB": [
        "sm_pro_state_machine_can_out.aeb_aeb_act",
        "sm_req_safety_decision.intervention_decision",
    ],
    "FCW": [
        "sm_req_safety_decision.warning_decision",
    ],
    "LDW": [
        "sm_req_lateral_decision.ldw_trigger_side",
    ],
}

#: Per-signal activation rules: ``signal -> (operator, threshold)``.
#: Signals not listed fall back to "non-zero means active" (or > 0.5 for floats).
EVENT_RULES: dict[str, tuple[str, float]] = {
    "sm_pro_state_machine_can_out.aeb_aeb_act": (">=", 1),
    "sm_req_safety_decision.intervention_decision": (">=", 1),
    "sm_req_safety_decision.warning_decision": (">=", 1),
    # ``ldw_trigger_side`` is a side enum (0 = no trigger), so any non-zero
    # value is a trigger regardless of which side is encoded.
    "sm_req_lateral_decision.ldw_trigger_side": ("!=", 0),
    # Status levels, kept for explicit/custom use only.  They are deliberately
    # not in the default candidate lists above.
    "sm_pro_state_machine_can_out.cam2_st_fcwstatus": (">=", 3),
    "sm_pro_state_machine_can_out.cam2_st_ldwstatus": (">=", 3),
    "sm_pro_state_machine_can_out.camera_ldw_lamp": (">=", 1),
}

#: Event detection defaults.  A single-sample spike cannot form an event, and
#: anything shorter than 200 ms or split by less than 500 ms is ignored.
EVENT_MIN_GAP = 0.5
EVENT_MIN_DURATION = 0.2
EVENT_MIN_SAMPLES = 2


@dataclass
class SignalInfo:
    name: str
    unit: str = ""
    samples: int = 0
    group: int = 0

    def to_dict(self) -> dict:
        return {"name": self.name, "unit": self.unit, "samples": self.samples}


@dataclass
class ObjectBox:
    index: int
    object_id: int
    cls: int
    length: float
    width: float
    dist_x: float
    dist_y: float
    points: list[tuple[float, float]] = field(default_factory=list)
    heading: float = 0.0  # radians, object frame vs ego frame

    @property
    def label(self) -> str:
        name = CLASS_LABELS.get(self.cls, f"class {self.cls}")
        return f"{name} #{self.object_id}"

    @property
    def distance(self) -> float:
        return math.hypot(self.dist_x, self.dist_y)

    def outline(self) -> list[tuple[float, float]]:
        """Corners in ego coordinates (x forward, y left), heading applied."""
        pts = list(self.points)
        if len(pts) < 3:
            hx, hy = self.length / 2, self.width / 2
            pts = [(hx, hy), (hx, -hy), (-hx, -hy), (-hx, hy)]
        cos_h, sin_h = math.cos(self.heading), math.sin(self.heading)
        out = []
        for px, py in pts:
            out.append(
                (
                    self.dist_x + px * cos_h - py * sin_h,
                    self.dist_y + px * sin_h + py * cos_h,
                )
            )
        return out

    def to_dict(self) -> dict:
        return {
            "index": self.index,
            "id": self.object_id,
            "class": self.cls,
            "label": self.label,
            "length": round(self.length, 3),
            "width": round(self.width, 3),
            "dist_x": round(self.dist_x, 3),
            "dist_y": round(self.dist_y, 3),
            "distance": round(self.distance, 3),
            "heading": round(self.heading, 3),
            "points": [(round(x, 3), round(y, 3)) for x, y in self.points],
        }


@dataclass
class Event:
    kind: str
    source: str
    start: float
    end: float
    peak: float = 0.0
    samples: int = 0
    frame: int | None = None

    @property
    def duration(self) -> float:
        return self.end - self.start

    def to_dict(self) -> dict:
        return {
            "kind": self.kind,
            "source": self.source,
            "start": round(self.start, 4),
            "end": round(self.end, 4),
            "duration": round(self.duration, 3),
            "peak": self.peak,
            "samples": self.samples,
            "frame": self.frame,
        }


class MdfRecording:
    """Read-only view over an .mf4 measurement."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        import asammdf  # optional dependency, imported on demand

        self._mdf = asammdf.MDF(str(self.path), raise_on_multiple_occurrences=False)
        self._names = [n for n in self._mdf.channels_db]
        self._infos: dict[str, SignalInfo] | None = None
        self._object_fields: dict[str, dict[str, str]] | None = None
        self._cache: dict[str, tuple] = {}
        self._loaded_all: dict[str, tuple] | None = None
        self._units: dict[str, str] = {}
        self._event_cache: list[Event] | None = None
        self._duration: float | None = None
        #: asammdf channels are read from worker threads too (Signals tab), so
        #: every channel load goes through this lock.
        self._load_lock = threading.Lock()

    # -- metadata -----------------------------------------------------------

    @property
    def start_time(self) -> datetime | None:
        return self._mdf.header.start_time

    def duration(self) -> float:
        if self._duration is not None:
            return self._duration
        best = 0.0
        for name in ("fusion_int_time.system_timestamp", "sm_req_systemtime"):
            ts, _ = self.signal(name)
            if ts is not None and len(ts):
                best = max(best, float(ts[-1]))
        if best == 0.0:
            best = float(getattr(self._mdf.header, "duration", 0) or 0)
        self._duration = best
        return best

    def close(self) -> None:
        try:
            self._mdf.close()
        except Exception:  # noqa: BLE001
            pass

    def signal_names(self, query: str = "") -> list[str]:
        q = query.lower().strip()
        if not q:
            return list(self._names)
        return [n for n in self._names if q in n.lower()]

    def infos(self) -> dict[str, SignalInfo]:
        if self._infos is None:
            out: dict[str, SignalInfo] = {}
            for name, entries in self._mdf.channels_db.items():
                out[name] = SignalInfo(
                    name=name,
                    group=entries[0][0] if entries else 0,
                )
            self._infos = out
        return self._infos

    def summary(self) -> dict:
        return {
            "path": str(self.path),
            "start_time": self.start_time.isoformat() if self.start_time else None,
            "duration": round(self.duration(), 3),
            "channels": len(self._names),
        }

    # -- signal data --------------------------------------------------------

    def signal(self, name: str):
        """Return (timestamps, samples) as numpy arrays, cached and thread-safe."""
        if name in self._cache:
            return self._cache[name]
        with self._load_lock:
            if name in self._cache:
                return self._cache[name]
            try:
                s = self._mdf.get(name)
            except Exception:  # noqa: BLE001
                s = None
            if s is None:
                self._cache[name] = (None, None)
            else:
                self._cache[name] = (s.timestamps, s.samples)
                unit = getattr(s, "unit", "") or ""
                if unit:
                    self._units[name] = unit
        return self._cache[name]

    def value_at(self, name: str, t: float):
        ts, samples = self.signal(name)
        if ts is None or len(ts) == 0:
            return None
        i = _nearest(ts, t)
        try:
            return _scalar(samples[i])
        except Exception:  # noqa: BLE001
            return None

    def refresh_infos(self) -> None:
        """Fill per-signal sample counts (reads every channel once)."""
        infos = self.infos()
        for name in self._names:
            if infos[name].samples:
                continue
            ts, samples = self.signal(name)
            if ts is not None:
                infos[name].samples = len(ts)
                infos[name].unit = self._units.get(name, "")

    # -- object boxes -------------------------------------------------------

    def _objects_index(self) -> dict[str, dict[str, str]]:
        if self._object_fields is not None:
            return self._object_fields
        idx: dict[str, dict[str, str]] = {}
        prefix = OBJECT_ROOT + "._"
        for name in self._names:
            if not name.startswith(prefix):
                continue
            try:
                rest = name[len(prefix):]
                num, tail = rest.split("_.", 1)
                int(num)
            except ValueError:
                continue
            if num not in idx:
                idx[num] = {}
            idx[num][tail] = name
        self._object_fields = idx
        return idx

    def objects_at(self, t: float) -> list[ObjectBox]:
        boxes: list[ObjectBox] = []
        for num, fields in self._objects_index().items():
            cls = self._obj_value(fields, "attribute.classification", t)
            length = self._obj_value(fields, "geometry.length", t)
            width = self._obj_value(fields, "geometry.width", t)
            dist_x = self._obj_value(fields, "kinematic.dist_x.value", t)
            dist_y = self._obj_value(fields, "kinematic.dist_y.value", t)
            obj_id = self._obj_value(fields, "general.id", t)
            heading = self._obj_value(fields, "kinematic.heading.value", t)
            if cls is None or length is None:
                continue
            try:
                cls_f = float(cls)
                length_f = float(length)
                width_f = float(width or 0.0)
                dist_x_f = float(dist_x or 0.0)
                dist_y_f = float(dist_y or 0.0)
            except (TypeError, ValueError):
                continue
            if not all(math.isfinite(v) for v in (
                cls_f, length_f, width_f, dist_x_f, dist_y_f
            )):
                continue
            if cls_f <= 0 or length_f <= 0.05 or width_f <= 0.05:
                continue
            if abs(dist_x_f) > 300.0 or abs(dist_y_f) > 100.0:
                continue
            points = []
            for k in range(8):
                px = self._obj_value(fields, f"geometry.shape_points._{k}_.pos_x", t)
                py = self._obj_value(fields, f"geometry.shape_points._{k}_.pos_y", t)
                if px is None or py is None:
                    continue
                if px == 0 and py == 0:
                    continue
                points.append((float(px), float(py)))
            boxes.append(
                ObjectBox(
                    index=int(num),
                    object_id=int(obj_id or 0),
                    cls=int(cls_f),
                    length=length_f,
                    width=width_f,
                    dist_x=dist_x_f,
                    dist_y=dist_y_f,
                    points=points,
                    heading=float(heading or 0.0),
                )
            )
        boxes.sort(key=lambda b: b.distance)
        # A fusion slot can retain a stale copy of a track after the object moves
        # to another slot.  Keep the nearest copy of each track id.
        unique: list[ObjectBox] = []
        seen_ids: set[int] = set()
        for box in boxes:
            if box.object_id in seen_ids:
                continue
            seen_ids.add(box.object_id)
            unique.append(box)
        return unique

    def _obj_value(self, fields: dict[str, str], tail: str, t: float):
        name = fields.get(tail)
        if name is None:
            return None
        ts, samples = self.signal(name)
        if ts is None or len(ts) == 0:
            return None
        return _scalar(samples[_nearest(ts, t)])

    # -- events -------------------------------------------------------------

    def find_signal(self, candidates: list[str]) -> str | None:
        for c in candidates:
            if c in self._mdf.channels_db:
                return c
        return None

    def detect_events(
        self,
        kinds=("AEB", "FCW", "LDW"),
        min_gap: float = EVENT_MIN_GAP,
        min_duration: float = EVENT_MIN_DURATION,
        min_samples: int = EVENT_MIN_SAMPLES,
    ) -> list[Event]:
        """Find AEB/FCW/LDW interventions from the SM decision signals.

        Each event carries the signal it came from (``source``) and the number
        of active samples, so the UI can show why something is listed.
        """
        events: list[Event] = []
        for kind in kinds:
            name = self.find_signal(EVENT_SIGNALS.get(kind, []))
            if name is None:
                continue
            ts, samples = self.signal(name)
            if ts is None or len(ts) == 0:
                continue
            mask = _active_mask(samples, EVENT_RULES.get(name))
            events.extend(
                _runs(kind, name, ts, samples, mask, min_gap, min_duration,
                      min_samples)
            )
        events.sort(key=lambda e: e.start)
        return events

    def custom_events(self, signal: str, threshold: float = 0.5,
                      min_gap: float = 0.4) -> list[Event]:
        ts, samples = self.signal(signal)
        if ts is None or len(ts) == 0:
            return []
        mask = samples > threshold
        return _runs(signal.split(".")[-1], signal, ts, samples, mask, min_gap,
                     0.0, 1)

    # -- ego, lanes and live event state ------------------------------------

    def _first_value(self, candidates: tuple[str, ...], t: float):
        for name in candidates:
            if name in self._mdf.channels_db:
                value = self.value_at(name, t)
                if value is not None:
                    return value
        return None

    def ego_at(self, t: float) -> dict:
        """Ego motion: speed (m/s and km/h), longitudinal accel and yaw rate."""
        speed = self._first_value(
            ("sm_req_ego_motion.velocity.x.value", "sm_req_ego_motion.velocity.x"), t
        )
        accel = self._first_value(
            ("sm_req_ego_motion.acceleration.x.value",
             "sm_req_can_in_chassis.lng_accel_val"), t
        )
        yaw = self._first_value(
            ("sm_req_ego_motion.angle.yaw.value",), t
        )
        yaw_rate = self._first_value(
            ("sm_req_ego_motion.angular_velocity.z.value",
             "sm_req_ego_motion.angle.yaw_rate"), t
        )
        speed_mps = None if speed is None else float(speed)
        gear = (
            "N" if speed_mps is None or abs(speed_mps) <= 0.05
            else ("R" if speed_mps < 0 else "D")
        )
        out = {
            "speed_mps": None if speed_mps is None else round(speed_mps, 3),
            "speed_kph": None if speed_mps is None else round(speed_mps * 3.6, 1),
            "speed_abs_mps": None if speed_mps is None else round(abs(speed_mps), 3),
            "speed_abs_kph": None if speed_mps is None else round(abs(speed_mps) * 3.6, 1),
            "gear": gear,
            "direction": "reverse" if gear == "R" else ("forward" if gear == "D" else "standstill"),
            "accel_mps2": None if accel is None else round(float(accel), 3),
            "yaw_rad": None if yaw is None else round(float(yaw), 4),
            "yaw_rate": None if yaw_rate is None else round(float(yaw_rate), 4),
        }
        return out

    LANE_ROOTS = (
        ("left", "sm_req_ldw_lane_model.left_boundary"),
        ("right", "sm_req_ldw_lane_model.right_boundary"),
        ("center", "sm_req_ldw_lane_model.center_line"),
        ("j3_left", "fusion_req_j3_lane.lka_left_lane_b"),
        ("j3_right", "fusion_req_j3_lane.lka_right_lane_b"),
    )

    @staticmethod
    def _poly(coeffs, x: float) -> float:
        c0, c1, c2, c3 = coeffs
        return c0 + c1 * x + c2 * x * x + c3 * x * x * x

    def lanes_at(self, t: float, forward: float = 60.0, step: float = 2.0) -> list[dict]:
        """Lane boundaries at time t: polynomial (ISO 11270) + sampled points."""
        lanes: list[dict] = []
        seen: set[str] = set()
        for side, root in self.LANE_ROOTS:
            prefix = root.replace("lka_", "").replace("_b", "")
            if prefix in seen:
                continue
            coeff_names = [f"{root}.poly_line.c{i}" for i in range(4)]
            if not all(n in self._mdf.channels_db for n in coeff_names):
                coeff_names = [f"{root}.lane_model_c{i}" for i in range(4)]
            if not all(n in self._mdf.channels_db for n in coeff_names):
                continue
            coeffs = [self.value_at(n, t) for n in coeff_names]
            if any(c is None for c in coeffs):
                continue
            confidence = self.value_at(f"{root}.confidence", t)
            if confidence is None:
                confidence = self.value_at(f"{root}.lane_confidence", t)
            end = self.value_at(f"{root}.general.long_end_dist", t)
            start = self.value_at(f"{root}.general.long_start_dist", t)
            end = forward if end in (None, 0.0) else min(float(end), forward)
            start = 0.0 if start is None else max(0.0, float(start))
            if end < 5.0:
                continue
            if confidence is not None and float(confidence) < 20:
                continue
            if all(abs(float(c)) < 1e-9 for c in coeffs):
                continue
            points = []
            x = start
            while x <= end + 1e-9:
                points.append((x, self._poly(coeffs, x)))
                x += step
            if len(points) < 2:
                continue
            seen.add(prefix)
            lanes.append({
                "side": side,
                "source": root,
                "confidence": None if confidence is None else float(confidence),
                "c0": float(coeffs[0]),
                "start": start,
                "end": end,
                "points": points,
            })
        return lanes

    def lane_margins(self, lanes: list[dict]) -> dict:
        """Free space between the ego (0.9 m half width) and each boundary."""
        out = {"left_m": None, "right_m": None}
        for lane in lanes:
            if lane["side"] in ("left", "center", "j3_left") and out["left_m"] is None:
                out["left_m"] = round(lane["c0"] - 0.9, 2)
            if lane["side"] in ("right", "j3_right") and out["right_m"] is None:
                out["right_m"] = round(-lane["c0"] - 0.9, 2)
        return out

    def active_events(self, t: float) -> dict[str, bool]:
        """Which AEB/FCW/LDW events cover time t (cached detection)."""
        if self._event_cache is None:
            self._event_cache = self.detect_events(("AEB", "FCW", "LDW"))
        return {
            kind: any(
                event.kind == kind and event.start <= t <= event.end
                for event in self._event_cache
            )
            for kind in ("AEB", "FCW", "LDW")
        }

    def event_windows(self) -> dict[str, list]:
        if self._event_cache is None:
            self._event_cache = self.detect_events(("AEB", "FCW", "LDW"))
        out: dict[str, list] = {"AEB": [], "FCW": [], "LDW": []}
        for event in self._event_cache:
            out.setdefault(event.kind, []).append(event)
        return out

    def unit(self, name: str) -> str:
        return self._units.get(name, "")

    # -- snapshots ----------------------------------------------------------

    def signals_bulk(self, names: list[str] | None = None) -> dict[str, tuple]:
        """Read many channels in one ``asammdf.MDF.select`` call.

        Calling ``MDF.get`` once per channel costs tens of seconds for a 5k
        channel measurement.  ``select`` walks the record list once and returns
        all requested signals together, which makes a full MF4 export practical.
        Falls back to the per-channel path if the installed asammdf build does
        not return the expected objects.
        """
        wanted = list(names if names is not None else self._names)
        if not wanted:
            return {}
        out: dict[str, tuple] = {}
        with self._load_lock:
            try:
                selected = self._mdf.select(wanted)
            except Exception:  # noqa: BLE001 - fall back to MDF.get
                selected = []
            for signal in selected:
                name = getattr(signal, "name", None)
                if name is None:
                    continue
                samples = getattr(signal, "samples", None)
                timestamps = getattr(signal, "timestamps", None)
                if samples is None or timestamps is None:
                    continue
                out[name] = (timestamps, samples)
                self._cache[name] = (timestamps, samples)
                unit = getattr(signal, "unit", "") or ""
                if unit:
                    self._units[name] = unit
        if len(out) < len(wanted):
            for name in wanted:
                if name not in out:
                    ts, samples = self.signal(name)
                    if ts is not None:
                        out[name] = (ts, samples)
        return out

    def load_all(self) -> dict[str, tuple]:
        """Load every channel once (needed for 'all signals' exports)."""
        if self._loaded_all is not None:
            return self._loaded_all
        out = self.signals_bulk(self._names)
        self._loaded_all = out
        return out

    def snapshot(self, t: float, names: list[str] | None = None,
                 preloaded: dict[str, tuple] | None = None) -> dict:
        data = preloaded if preloaded is not None else self.load_all()
        out: dict[str, object] = {}
        for name in (names if names is not None else data.keys()):
            entry = data.get(name)
            if entry is None:
                continue
            ts, samples = entry
            if ts is None or len(ts) == 0:
                continue
            out[name] = _scalar(samples[_nearest(ts, t)])
        return out

    # -- events -> pack frames ---------------------------------------------

    def to_json(self) -> dict:
        return self.summary()


def _nearest(ts, t: float) -> int:
    import numpy as np

    i = int(np.searchsorted(ts, t))
    if i <= 0:
        return 0
    if i >= len(ts):
        return len(ts) - 1
    before, after = i - 1, i
    return before if abs(ts[before] - t) <= abs(ts[after] - t) else after


def _scalar(v):
    try:
        if hasattr(v, "item"):
            return v.item()
        if isinstance(v, bytes):
            return v.decode("utf-8", "replace").strip("\x00")
        if hasattr(v, "__len__") and not isinstance(v, str):
            return None
        return v
    except Exception:  # noqa: BLE001
        return None


def _active_mask(samples, rule: tuple[str, float] | None = None):
    import numpy as np

    arr = np.asarray(samples)
    if rule is not None:
        op, threshold = rule
        if op == ">=":
            return arr >= threshold
        if op == ">":
            return arr > threshold
        if op == "!=":
            return arr != threshold
        if op == "==":
            return arr == threshold
    if arr.dtype.kind in "f":
        return arr > 0.5
    return arr != 0


def _runs(kind: str, source: str, ts, samples, mask, min_gap: float,
          min_duration: float, min_samples: int = 1) -> list[Event]:
    import numpy as np

    ts = np.asarray(ts)
    mask = np.asarray(mask, dtype=bool)
    events: list[Event] = []
    if not mask.any():
        return events
    idx = np.flatnonzero(mask)
    start_i = idx[0]
    prev_i = idx[0]
    runs: list[tuple[int, int]] = []
    for i in idx[1:]:
        if ts[i] - ts[prev_i] > min_gap:
            runs.append((start_i, prev_i))
            start_i = i
        prev_i = i
    runs.append((start_i, prev_i))
    for a, b in runs:
        count = int(np.count_nonzero(mask[a:b + 1]))
        if count < min_samples:
            continue
        start, end = float(ts[a]), float(ts[b])
        if end - start + 1e-9 < min_duration:
            continue
        try:
            peak = float(np.max(np.asarray(samples[a:b + 1])))
        except Exception:  # noqa: BLE001
            peak = 1.0
        events.append(Event(kind=kind, source=source, start=start, end=end,
                            peak=peak, samples=count))
    return events
