"""ASAM MDF (.mf4) support: signals, object boxes and safety events.

The reference recording (`Recorder_2026-09-08_08-40-37.MF4`) contains 5240
channels produced by the same ADAS stack as the pack: a fusion object list with
geometry/kinematics, the safety decision block (AEB/FCW/LDW) and the ego motion.

`asammdf` is an optional dependency: importing this module does nothing until a
recording is opened.
"""

from __future__ import annotations

import math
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

#: Built-in event definitions: (kind, signal candidates in priority order).
EVENT_SIGNALS: dict[str, list[str]] = {
    "AEB": [
        "sm_pro_state_machine_can_out.aeb_aeb_act",
        "sm_pro_state_machine_can_out.aeb_pre_fill",
        "sm_req_safety_decision.intervention_decision",
    ],
    "FCW": [
        "sm_req_safety_decision.warning_decision",
        "sm_pro_state_machine_can_out.cam2_st_fcwstatus",
    ],
    "LDW": [
        "sm_req_lateral_decision.ldw_trigger_side",
        "sm_pro_state_machine_can_out.cam2_st_ldwstatus",
        "sm_pro_state_machine_can_out.camera_ldw_lamp",
    ],
}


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

    # -- metadata -----------------------------------------------------------

    @property
    def start_time(self) -> datetime | None:
        return self._mdf.header.start_time

    def duration(self) -> float:
        best = 0.0
        for name in ("fusion_int_time.system_timestamp", "sm_req_systemtime"):
            try:
                s = self._mdf.get(name)
            except Exception:  # noqa: BLE001
                continue
            if s is not None and len(s.timestamps):
                best = max(best, float(s.timestamps[-1]))
        if best == 0.0:
            best = float(getattr(self._mdf.header, "duration", 0) or 0)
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
        """Return (timestamps, samples) as numpy arrays, cached."""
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
                try:
                    info = self._mdf.get(name)
                    infos[name].unit = getattr(info, "unit", "") or ""
                except Exception:  # noqa: BLE001
                    pass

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
            if not cls or not length:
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
                    cls=int(cls),
                    length=float(length or 0),
                    width=float(width or 0),
                    dist_x=float(dist_x or 0),
                    dist_y=float(dist_y or 0),
                    points=points,
                    heading=float(heading or 0.0),
                )
            )
        boxes.sort(key=lambda b: b.distance)
        return boxes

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
        min_gap: float = 0.4,
        min_duration: float = 0.0,
    ) -> list[Event]:
        events: list[Event] = []
        for kind in kinds:
            name = self.find_signal(EVENT_SIGNALS.get(kind, []))
            if name is None:
                continue
            ts, samples = self.signal(name)
            if ts is None or len(ts) == 0:
                continue
            mask = _active_mask(samples)
            events.extend(_runs(kind, name, ts, samples, mask, min_gap, min_duration))
        events.sort(key=lambda e: e.start)
        return events

    def custom_events(self, signal: str, threshold: float = 0.5,
                      min_gap: float = 0.4) -> list[Event]:
        ts, samples = self.signal(signal)
        if ts is None or len(ts) == 0:
            return []
        mask = samples > threshold
        return _runs(signal.split(".")[-1], signal, ts, samples, mask, min_gap, 0.0)

    # -- snapshots ----------------------------------------------------------

    def load_all(self) -> dict[str, tuple]:
        """Load every channel once (needed for 'all signals' exports)."""
        if self._loaded_all is not None:
            return self._loaded_all
        out: dict[str, tuple] = {}
        for name in self._names:
            ts, samples = self.signal(name)
            if ts is not None:
                out[name] = (ts, samples)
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


def _active_mask(samples):
    import numpy as np

    arr = np.asarray(samples)
    if arr.dtype.kind in "f":
        return arr > 0.5
    return arr != 0


def _runs(kind: str, source: str, ts, samples, mask, min_gap: float,
          min_duration: float) -> list[Event]:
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
        start, end = float(ts[a]), float(ts[b])
        if end - start < min_duration:
            continue
        try:
            peak = float(np.max(np.asarray(samples[a:b + 1])))
        except Exception:  # noqa: BLE001
            peak = 1.0
        events.append(Event(kind=kind, source=source, start=start, end=end, peak=peak))
    return events
