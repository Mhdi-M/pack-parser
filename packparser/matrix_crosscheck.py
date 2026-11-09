"""Cross-check Pack Parser output against a Matrix Client export.

The Matrix Client in this workspace is a GUI-only build today, so the command
line entry point reports that no automated export is available instead of
pretending a comparison happened.  The comparison itself is intentionally
format-agnostic: give it a JSON document with one entry per frame and it will
normalise the common field names used by Matrix tools.

Expected shape (any of these field aliases is accepted)::

    {"frames": [
      {"frame": 0, "ego": {"speed_kph": 10.6, "gear": "R"},
       "objects": [{"object_id": 7, "x": 12.3, "y": -1.0, "class": 1}],
       "lanes": [{"id": 3, "side": "left", "points": [[1, 2], [3, 4]]}]}
    ]}
"""

from __future__ import annotations

import json
import math
import subprocess
from dataclasses import dataclass
from pathlib import Path


def _number(value, default=0.0) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return number if math.isfinite(number) else default


def _point(value) -> tuple[float, float]:
    if isinstance(value, dict):
        return _number(value.get("x")), _number(value.get("y"))
    if isinstance(value, (list, tuple)) and len(value) >= 2:
        return _number(value[0]), _number(value[1])
    return 0.0, 0.0


def _objects(raw) -> list[dict]:
    out = []
    for item in raw or []:
        if not isinstance(item, dict):
            continue
        object_id = item.get("object_id", item.get("id", item.get("track_id")))
        if object_id is None:
            continue
        out.append({
            "object_id": int(_number(object_id, -1)),
            "class": int(_number(item.get("class", item.get("cls", item.get("type"))), -1)),
            "x": _number(item.get("x", item.get("dist_x", item.get("x_m")))),
            "y": _number(item.get("y", item.get("dist_y", item.get("y_m")))),
            "distance": _number(
                item.get("distance", item.get("distance_m", item.get("range")))
            ),
        })
    return out


def _lanes(raw) -> list[dict]:
    out = []
    for item in raw or []:
        if not isinstance(item, dict):
            continue
        points = [_point(point) for point in (item.get("points") or [])]
        out.append({
            "id": item.get("id", item.get("track_id")),
            "side": str(item.get("side") or ""),
            "confidence": _number(item.get("confidence", item.get("conf"))),
            "points": points,
        })
    return out


def _ego(raw) -> dict:
    raw = raw or {}
    speed_kph = raw.get("speed_abs_kph")
    if speed_kph is None:
        speed_kph = raw.get("speed_kph")
    if speed_kph is None:
        speed_kph = raw.get("speed_mps", raw.get("velocity", 0.0))
        speed_kph = abs(_number(speed_kph)) * 3.6
    return {
        "speed_kph": abs(_number(speed_kph)),
        "gear": str(raw.get("gear") or raw.get("direction") or ""),
    }


def normalise_frames(document) -> list[dict]:
    """Turn a Matrix export document into ``pack_snapshot``-shaped frames."""
    if isinstance(document, dict):
        raw_frames = document.get("frames", document.get("data", []))
    else:
        raw_frames = document or []
    out = []
    for position, frame in enumerate(raw_frames):
        if not isinstance(frame, dict):
            continue
        index = frame.get("frame", frame.get("index", frame.get("frame_id", position)))
        out.append({
            "frame": int(_number(index, position)),
            "objects": _objects(frame.get("objects", frame.get("object"))),
            "lanes": _lanes(frame.get("lanes", frame.get("lane"))),
            "ego": _ego(frame.get("ego", frame.get("odometry", frame.get("motion")))),
        })
    return out


def pack_snapshot(pack, frames=None) -> list[dict]:
    """Extract the same shape from a ``Pack`` for comparison."""
    if frames is None:
        indices = range(len(pack.frames))
    else:
        indices = frames
    times = pack.frame_times()
    out = []
    for index in indices:
        if not (0 <= int(index) < len(pack.frames)):
            continue
        index = int(index)
        ego = pack.ego_at(index) or {}
        out.append({
            "frame": index,
            "time": times[index] if index < len(times) else None,
            "objects": [
                {
                    "object_id": int(box.object_id),
                    "class": int(box.cls),
                    "x": float(box.dist_x),
                    "y": float(box.dist_y),
                    "distance": float(box.distance),
                }
                for box in pack.objects_at(index)
            ],
            "lanes": [
                {
                    "id": lane.get("id"),
                    "side": lane.get("side"),
                    "confidence": float(lane.get("confidence") or 0.0),
                    "points": [list(point) for point in lane.get("points") or []],
                }
                for lane in pack.lanes_at(index)
            ],
            "ego": _ego(ego),
        })
    return out


def compare_snapshots(
    expected: list[dict],
    actual: list[dict],
    *,
    position_tolerance_m: float = 0.35,
    speed_tolerance_kph: float = 0.5,
) -> dict:
    """Compare two normalised snapshots and return a machine-readable report."""
    expected_by_frame = {int(frame["frame"]): frame for frame in expected}
    actual_by_frame = {int(frame["frame"]): frame for frame in actual}
    common = sorted(set(expected_by_frame) & set(actual_by_frame))
    differences: list[dict] = []

    missing = sorted(set(expected_by_frame) - set(actual_by_frame))
    extra = sorted(set(actual_by_frame) - set(expected_by_frame))
    if missing:
        differences.append({"kind": "frame_missing", "frames": missing})
    if extra:
        differences.append({"kind": "frame_extra", "frames": extra})

    checked_objects = 0
    checked_lanes = 0
    for frame_id in common:
        want = expected_by_frame[frame_id]
        got = actual_by_frame[frame_id]

        want_objects = {
            int(item["object_id"]): item for item in want.get("objects") or []
        }
        got_objects = {
            int(item["object_id"]): item for item in got.get("objects") or []
        }
        object_missing = sorted(set(want_objects) - set(got_objects))
        object_extra = sorted(set(got_objects) - set(want_objects))
        if object_missing or object_extra:
            differences.append({
                "kind": "object_ids",
                "frame": frame_id,
                "missing": object_missing,
                "extra": object_extra,
            })
        for object_id in sorted(set(want_objects) & set(got_objects)):
            checked_objects += 1
            left, right = want_objects[object_id], got_objects[object_id]
            if left.get("class") != right.get("class"):
                differences.append({
                    "kind": "object_class",
                    "frame": frame_id,
                    "object_id": object_id,
                    "expected": left.get("class"),
                    "actual": right.get("class"),
                })
            error = math.hypot(left["x"] - right["x"], left["y"] - right["y"])
            if error > position_tolerance_m:
                differences.append({
                    "kind": "object_position",
                    "frame": frame_id,
                    "object_id": object_id,
                    "error_m": round(error, 4),
                })

        want_lanes = want.get("lanes") or []
        got_lanes = got.get("lanes") or []
        checked_lanes += min(len(want_lanes), len(got_lanes))
        if len(want_lanes) != len(got_lanes):
            differences.append({
                "kind": "lane_count",
                "frame": frame_id,
                "expected": len(want_lanes),
                "actual": len(got_lanes),
            })
        for position, (left, right) in enumerate(zip(want_lanes, got_lanes)):
            if str(left.get("side")) != str(right.get("side")):
                differences.append({
                    "kind": "lane_side",
                    "frame": frame_id,
                    "lane_index": position,
                    "expected": left.get("side"),
                    "actual": right.get("side"),
                })
            left_points = left.get("points") or []
            right_points = right.get("points") or []
            if left_points and right_points:
                error = max(
                    math.hypot(a[0] - b[0], a[1] - b[1])
                    for a, b in zip(left_points, right_points)
                )
                if error > position_tolerance_m:
                    differences.append({
                        "kind": "lane_points",
                        "frame": frame_id,
                        "lane_index": position,
                        "error_m": round(error, 4),
                    })

        want_ego = want.get("ego") or {}
        got_ego = got.get("ego") or {}
        speed_error = abs(
            _number(want_ego.get("speed_kph")) - _number(got_ego.get("speed_kph"))
        )
        if speed_error > speed_tolerance_kph:
            differences.append({
                "kind": "ego_speed",
                "frame": frame_id,
                "error_kph": round(speed_error, 3),
            })
        if want_ego.get("gear") and got_ego.get("gear") != want_ego.get("gear"):
            differences.append({
                "kind": "ego_gear",
                "frame": frame_id,
                "expected": want_ego.get("gear"),
                "actual": got_ego.get("gear"),
            })

    return {
        "ok": not differences,
        "frames_expected": len(expected),
        "frames_actual": len(actual),
        "frames_compared": len(common),
        "objects_compared": checked_objects,
        "lanes_compared": checked_lanes,
        "differences": differences[:500],
        "difference_count": len(differences),
    }


def load_matrix_export(path: str | Path) -> list[dict]:
    path = Path(path)
    if path.is_dir():
        for name in ("frames.json", "matrix_export.json", "export.json"):
            candidate = path / name
            if candidate.exists():
                path = candidate
                break
        else:
            raise FileNotFoundError(
                f"no frames.json / matrix_export.json / export.json in {path}"
            )
    return normalise_frames(json.loads(path.read_text(encoding="utf-8")))


@dataclass
class ProbeResult:
    status: str
    detail: str
    stdout: str = ""
    stderr: str = ""


def probe_matrix_client(executable: str | Path, timeout: float = 8.0) -> ProbeResult:
    """Ask a Matrix Client executable whether it exposes a CLI.

    This only runs ``--help`` (never a pack playback), so it is safe for a GUI
    binary.  A GUI-only build is reported as ``blocked`` rather than waiting for
    a window that cannot be scripted.
    """
    path = Path(executable)
    if not path.exists():
        return ProbeResult("blocked", f"Matrix Client not found: {path}")
    try:
        completed = subprocess.run(
            [str(path), "--help"],
            capture_output=True,
            text=True,
            timeout=max(0.5, float(timeout)),
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        return ProbeResult(
            "blocked",
            "Matrix Client did not return --help output before the timeout; "
            "this looks like a GUI-only build.",
            stdout=(exc.stdout or b"").decode("utf-8", "replace")
            if isinstance(exc.stdout, bytes) else (exc.stdout or ""),
            stderr=(exc.stderr or b"").decode("utf-8", "replace")
            if isinstance(exc.stderr, bytes) else (exc.stderr or ""),
        )
    except OSError as exc:
        return ProbeResult("blocked", f"could not start Matrix Client: {exc}")
    output = (completed.stdout or "") + (completed.stderr or "")
    lowered = output.lower()
    if "usage" in lowered or "--pack" in lowered or "export" in lowered:
        return ProbeResult(
            "cli-detected",
            "The executable printed command-line help; inspect the output and "
            "add its export command to the harness.",
            completed.stdout or "",
            completed.stderr or "",
        )
    return ProbeResult(
        "blocked",
        "No command-line pack export/decoder was reported. The shipped Matrix "
        "Client is GUI-only; provide --matrix-export from a decoder build to "
        "run an automated comparison.",
        completed.stdout or "",
        completed.stderr or "",
    )
