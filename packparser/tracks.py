"""Stable object identity, time-in-view and motion trails.

Pack obstacle messages are published per frame, but each object carries a
``uid`` that stays constant while the object is tracked.  This module uses that
id to answer two questions the UI could not answer before:

* how long has this object been visible (``age_seconds``);
* where was it over the last few seconds (``history`` / ``trail``).

Previous positions are expressed in the pack's ego frame at each past frame;
they are transformed into the current ego frame using the odometry pose, so a
trail stays attached to the road as the ego vehicle moves.
"""

from __future__ import annotations

import math

__all__ = ["track_uid", "TrackIndex"]


def track_uid(box) -> int:
    return int(getattr(box, "uid", getattr(box, "object_id", -1)))


class TrackIndex:
    """Lazily built per-frame object positions with ego-motion compensation."""

    def __init__(self, pack, max_history: float = 4.0):
        self.pack = pack
        self.max_history = float(max_history)
        self._positions: dict[int, dict[int, tuple[float, float]]] = {}
        self._history_cache: dict[tuple[int, int], dict[int, list[tuple[float, float, float]]]] = {}

    # -- data --------------------------------------------------------------

    def _frame_positions(self, index: int) -> dict[int, tuple[float, float]]:
        cached = self._positions.get(index)
        if cached is not None:
            return cached
        out: dict[int, tuple[float, float]] = {}
        if self.pack is None:
            return out
        try:
            boxes = self.pack.objects_at(index)
        except Exception:  # noqa: BLE001
            boxes = []
        for box in boxes:
            uid = track_uid(box)
            if uid < 0:
                continue
            try:
                out[uid] = (float(box.dist_x), float(box.dist_y))
            except (TypeError, ValueError, AttributeError):
                continue
        self._positions[index] = out
        return out

    def _ego(self, index: int) -> tuple[float, float, float] | None:
        if self.pack is None:
            return None
        try:
            ego = self.pack.ego_at(index) or {}
        except Exception:  # noqa: BLE001
            return None
        if not all(key in ego for key in ("x", "y", "yaw")):
            return None
        try:
            return (float(ego["x"]), float(ego["y"]), float(ego["yaw"]))
        except (TypeError, ValueError):
            return None

    def _to_current(self, point: tuple[float, float], index: int,
                    current: int) -> tuple[float, float, float]:
        """Transform an object position from frame ``index`` to frame ``current``."""
        pose = self._ego(index)
        cur = self._ego(current)
        if pose is None or cur is None:
            return (point[0], point[1], 0.0)
        ex, ey, yaw = pose
        cx, cy, cyaw = cur
        x, y = point
        # Ego frame -> global.
        gx = ex + math.cos(yaw) * x - math.sin(yaw) * y
        gy = ey + math.sin(yaw) * x + math.cos(yaw) * y
        # Global -> current ego frame.
        dx, dy = gx - cx, gy - cy
        rx = math.cos(cyaw) * dx + math.sin(cyaw) * dy
        ry = -math.sin(cyaw) * dx + math.cos(cyaw) * dy
        return (rx, ry, 0.0)

    def times(self) -> list:
        if self.pack is None:
            return []
        try:
            return self.pack.frame_times()
        except Exception:  # noqa: BLE001
            return []

    def history(self, index: int, seconds: float | None = None,
                step: int = 1) -> dict[int, list[tuple[float, float, float]]]:
        """``uid -> [(pack_time, x, y)]`` for the last ``seconds`` of frames."""
        seconds = self.max_history if seconds is None else max(0.0, float(seconds))
        step = max(1, int(step))
        key = (int(index), int(round(seconds * 10)))
        cached = self._history_cache.get(key)
        if cached is not None:
            return cached
        times = self.times()
        if not times or not (0 <= index < len(times)) or times[index] is None:
            return {}
        end_time = float(times[index])
        history: dict[int, list[tuple[float, float, float]]] = {}
        cursor = index
        while cursor >= 0:
            stamp = times[cursor]
            if stamp is None:
                break
            if end_time - float(stamp) > seconds + 1e-9:
                break
            if (index - cursor) % step == 0 or cursor == index:
                for uid, point in self._frame_positions(cursor).items():
                    x, y, _ = self._to_current(point, cursor, index)
                    history.setdefault(uid, []).append(
                        (round(float(stamp), 4), round(x, 4), round(y, 4))
                    )
            cursor -= 1
        for uid in history:
            history[uid].reverse()
        self._history_cache[key] = history
        return history

    def trail(self, index: int, uid: int, seconds: float = 2.0,
              step: int = 2) -> list[tuple[float, float]]:
        points = self.history(index, seconds, step).get(int(uid), [])
        return [(x, y) for _t, x, y in points]

    def age_seconds(self, index: int, uid: int, max_seconds: float = 15.0) -> float | None:
        """How long ``uid`` has been continuously present, in seconds."""
        times = self.times()
        if not times or not (0 <= index < len(times)) or times[index] is None:
            return None
        end_time = float(times[index])
        cursor = index
        first_time = end_time
        seen = False
        while cursor >= 0:
            stamp = times[cursor]
            if stamp is None:
                break
            if end_time - float(stamp) > max_seconds + 1e-9:
                break
            if uid in self._frame_positions(cursor):
                seen = True
                first_time = float(stamp)
            elif seen:
                break
            cursor -= 1
        if not seen:
            return None
        return round(end_time - first_time, 2)
