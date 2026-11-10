"""Channel payload extraction and typed adapters for Matrix ``.pack`` frames.

Every frame protobuf repeats a channel entry::

    field 7 (repeated) -> entry {
        field 1: channel name (raw bytes, sometimes nested by accident)
        field 3: sample { field 1: timestamp, field 2: payload bytes, ... }
    }

The payload is the channel's own protobuf message.  ``CHANNEL_TYPES`` maps the
channel names seen in recordings to the message types recovered from the Matrix
Client binaries (``schemas/schema.json``).
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from . import proto, schema
from .objects import PackBox, boxes_from_obstacles, dedupe_boxes

#: Channel name -> fully qualified protobuf message.
CHANNEL_TYPES = {
    "vehicle_result": "ObstacleProto.Obstacles",
    "ped_result": "ObstacleProto.Obstacles",
    "obstacles_raw": "ObstacleRawProto.ObstacleRaws",
    "boxes_3d_raw": "Box3DRawProto.Box3DRaws",
    "lane_result": "LaneProto.Lines",
    "laneline_v2": "line_v2.Lines",
    "odometry": "OdometryProto.OdometryFrame",
    "can": "CANProto.CANFrames",
    "aeb_flag": "AebFlagProtocol.AEBFlagResult",
    "cam_freespace": "FreespaceProto.CamContourPointsMsg",
    "image": "ImageProto.Image",
    "camera_runtime": "CameraProto.CameraParam",
    "camera_default": "CameraProto.CameraParam",
    "runtime": "RuntimeProto.Runtime",
    "runtime_env": "RuntimeEnvProto.RuntimeEnv",
    "online_calib": "OnlineCalibMsgProto.OnlineCalibMsg",
    "ihbc": "IHBCResultProto.IHBCResult",
    "contour_endpts": "ContourEndptsProto.ContourEndpts",
    "parsing": "ParsingProto.Parsing",
}

#: Channels whose messages contain obstacle lists, in draw order.
BOX_CHANNELS = ("vehicle_result", "ped_result")

#: Lane polylines are sampled out to this distance ahead of the ego vehicle.
LANE_RANGE_M = 80.0


@dataclass(frozen=True)
class ChannelSample:
    name: str
    payload: bytes
    timestamp: int | None = None

    def __len__(self) -> int:
        return len(self.payload)


def channel_name(field: proto.Field) -> str | None:
    """Return the ASCII channel name, ignoring a bogus nested parse."""
    raw = field.raw
    if raw and all(32 <= byte < 127 for byte in raw):
        return raw.decode("ascii")
    if isinstance(field.value, bytes):
        text = field.value.decode("utf-8", "replace").strip("\x00")
        return text or None
    return None


def channel_name_raw(raw: bytes) -> str | None:
    """Channel names are printable ASCII; anything else is not a name."""
    if raw and len(raw) <= 96 and all(32 <= byte < 127 for byte in raw):
        return raw.decode("ascii") or None
    return None


def extract_channels(fields: list[proto.Field]) -> dict[str, ChannelSample]:
    """Collect ``name -> sample`` from a frame message's generic field tree."""
    out: dict[str, ChannelSample] = {}
    for field in fields:
        if field.number != 7 or not isinstance(field.value, list):
            continue
        for entry in field.value:
            if entry.number != 4 or not isinstance(entry.value, list):
                continue
            name: str | None = None
            payload: bytes | None = None
            stamp: int | None = None
            for item in entry.value:
                if item.number == 1:
                    name = channel_name(item)
                elif item.number == 3 and isinstance(item.value, list):
                    for meta in item.value:
                        if meta.number == 1 and not isinstance(meta.value, list):
                            stamp = int(meta.value)
                        elif meta.number == 2:
                            payload = meta.raw
            if name and payload is not None:
                out[name] = ChannelSample(name, payload, stamp)
    return out


def extract_channels_raw(payload: bytes) -> dict[str, ChannelSample]:
    """Same as :func:`extract_channels` but walks the wire format directly.

    The frame message is ~44 KB of mostly channel payloads.  Building the full
    field tree just to read the channel entries wastes most of the pack open
    time, so this follows only the fields it needs and copies only the payloads.
    """
    out: dict[str, ChannelSample] = {}
    if not payload:
        return out
    try:
        for number, wire, _value, start, end in proto.iter_fields(payload):
            if number != 7 or wire != proto.WIRE_LEN:
                continue
            name: str | None = None
            body: bytes | None = None
            stamp: int | None = None
            for n2, w2, _v2, s2, e2 in proto.iter_fields(payload, start, end):
                if n2 != 4 or w2 != proto.WIRE_LEN:
                    continue
                for n3, w3, v3, s3, e3 in proto.iter_fields(payload, s2, e2):
                    if n3 == 1 and w3 == proto.WIRE_LEN:
                        name = channel_name_raw(payload[s3:e3])
                    elif n3 == 3 and w3 == proto.WIRE_LEN:
                        for n4, w4, v4, s4, e4 in proto.iter_fields(payload, s3, e3):
                            if n4 == 1 and w4 == proto.WIRE_VARINT:
                                stamp = int(v4)
                            elif n4 == 2 and w4 == proto.WIRE_LEN:
                                body = payload[s4:e4]
                if name and body is not None:
                    out[name] = ChannelSample(name, body, stamp)
    except proto.ProtoError:
        return out
    return out


def message_type(name: str) -> str | None:
    type_name = CHANNEL_TYPES.get(name)
    if not type_name:
        return None
    try:
        return type_name if schema.get_schema().has_message(type_name) else None
    except (OSError, ValueError, schema.SchemaError):
        return None


def decode_payload(name: str, payload: bytes, decoder: schema.Schema | None = None) -> dict | None:
    """Decode a channel payload, returning ``None`` when the type is unknown."""
    type_name = message_type(name)
    if type_name is None:
        return None
    try:
        decoder = decoder or schema.get_schema()
        return decoder.decode(type_name, payload)
    except (OSError, ValueError, schema.SchemaError):
        return None


def format_scalar(value) -> str:
    if value is None:
        return "-"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        if value == 0:
            return "0"
        if abs(value) >= 1e6 or abs(value) < 1e-4:
            return f"{value:.6g}"
        return f"{value:.6f}".rstrip("0").rstrip(".")
    if isinstance(value, bytes):
        return value.decode("utf-8", "replace").strip("\x00")
    return str(value)


def flatten_values(message, prefix: str = "", limit: int = 4000) -> list[tuple[str, str]]:
    """Flatten a decoded channel message into ``(field path, value text)`` rows.

    Dictionaries become dotted paths and arrays are summarised by their length
    (arrays of objects are expanded, scalars are joined).  ``limit`` keeps a
    frame's object list from producing tens of thousands of table rows.
    """
    rows: list[tuple[str, str]] = []

    def walk(value, path: str) -> None:
        if len(rows) >= limit:
            return
        if isinstance(value, dict):
            for key, child in value.items():
                walk(child, f"{path}.{key}" if path else str(key))
        elif isinstance(value, (list, tuple)):
            if not value:
                rows.append((path, "[]"))
            elif all(isinstance(item, dict) for item in value):
                rows.append((path, f"[{len(value)} items]"))
                for index, item in enumerate(value):
                    walk(item, f"{path}[{index}]")
            else:
                rows.append((path, ", ".join(format_scalar(v) for v in value)))
        else:
            rows.append((path, format_scalar(value)))

    walk(message, prefix)
    if len(rows) >= limit:
        rows.append(("...", f"truncated at {limit} rows"))
    return rows


# -- boxes ------------------------------------------------------------------


def boxes_from_channels(
    channels: dict[str, ChannelSample],
    source_size: tuple[float, float] | None = None,
) -> list[PackBox]:
    """Decode every obstacle channel and return the combined box list."""
    decoder = schema.get_schema()
    boxes: list[PackBox] = []
    for channel in BOX_CHANNELS:
        sample = channels.get(channel)
        if sample is None or not sample.payload:
            continue
        message = decode_payload(channel, sample.payload, decoder)
        if not message:
            continue
        boxes.extend(
            boxes_from_obstacles(message, channel, start=len(boxes), source_size=source_size)
        )
    return dedupe_boxes(boxes)


# -- lanes ------------------------------------------------------------------


def _poly(coeffs: list[float], x: float) -> float:
    value = 0.0
    for power, coeff in enumerate(coeffs):
        value += coeff * (x ** power)
    return value


def lanes_from_channels(
    channels: dict[str, ChannelSample],
    image_size: tuple[float, float] | None = None,
) -> list[dict]:
    """Sample lane boundaries into ``{side, points}`` polylines for the BEV.

    ``lane_result`` lines also carry the detector's own image-space contour.
    Keeping that contour lets the camera overlay draw exactly what the source
    saw instead of extrapolating a ground-plane polynomial through a homography
    fitted several metres ahead of the ego.
    """
    sample = channels.get("lane_result")
    if sample is not None and sample.payload:
        message = decode_payload("lane_result", sample.payload)
        if message:
            lanes = _lanes_from_lane_lines(
                message.get("lines") or [], image_size=image_size
            )
            if lanes:
                return lanes
    sample = channels.get("laneline_v2")
    if sample is not None and sample.payload:
        message = decode_payload("laneline_v2", sample.payload)
        if message:
            return _lanes_from_contours(message.get("lane_sample_points") or [])
    return []


def _lane_image_points(
    line: dict,
    image_size: tuple[float, float] | None = None,
) -> list[tuple[float, float]]:
    """Return the longest image-space contour belonging to one lane line.

    ``LaneProto.Line.contours`` normally contains a pixel contour and a
    vehicle-coordinate contour.  The order is not stable (the pixel contour can
    be first, second or absent), so classify by coordinate range rather than by
    list position.  A world contour has x <= ~100 m and |y| <= ~20 m; an image
    contour lands in hundreds of pixels.
    """
    width, height = image_size or (1824.0, 940.0)
    best: list[tuple[float, float]] = []
    for contour in line.get("contours") or []:
        points: list[tuple[float, float]] = []
        for point in contour.get("pts") or []:
            try:
                u = float(point.get("x"))
                v = float(point.get("y"))
            except (TypeError, ValueError):
                continue
            if not (math.isfinite(u) and math.isfinite(v)):
                continue
            points.append((u, v))
        if len(points) < 2:
            continue
        max_u = max(abs(u) for u, _v in points)
        max_v = max(abs(v) for _u, v in points)
        if max_u < max(120.0, width * 0.08) and max_v < max(80.0, height * 0.08):
            continue
        if not all(-0.25 * width <= u <= 1.25 * width and
                   -0.25 * height <= v <= 1.25 * height for u, v in points):
            continue
        if len(points) > len(best):
            best = points
    return best


def _lanes_from_lane_lines(
    lines: list[dict],
    image_size: tuple[float, float] | None = None,
) -> list[dict]:
    candidates: list[tuple[float, dict]] = []
    for line in lines:
        coeffs = [float(c) for c in (line.get("coeffs") or [])]
        if len(coeffs) < 2:
            continue
        offset = coeffs[0]
        if not math.isfinite(offset) or abs(offset) > 12.0:
            continue
        # Do not extrapolate a polynomial past the span the detector actually
        # reported; far beyond the end point it can cross the ego and paint a
        # lane through the middle of the car.
        end_x = 0.0
        for point in line.get("end_points") or []:
            try:
                end_x = max(end_x, float(point.get("x", 0.0)))
            except (TypeError, ValueError):
                continue
        limit = min(LANE_RANGE_M, end_x if end_x > 1.0 else LANE_RANGE_M)
        points = []
        for step in range(0, 33):
            x = 1.0 + step * (limit - 1.0) / 32.0
            y = _poly(coeffs, x)
            if not math.isfinite(y) or abs(y) > 40.0:
                break
            points.append((x, y))
        if len(points) < 4:
            continue
        width = float(line.get("width") or 0.0)
        image_points = _lane_image_points(line, image_size)
        candidates.append(
            (
                offset,
                {
                    "id": line.get("id"),
                    "side": "left" if offset >= 0 else "right",
                    "width": width,
                    "confidence": float(line.get("conf") or 0.0),
                    "position": line.get("position"),
                    "points": points,
                    "image_points": image_points,
                },
            )
        )
    # Keep the two boundaries nearest to the ego on each side.  The same track
    # id can appear twice with slightly different coefficients; keeping only the
    # nearest copy avoids a double-drawn line in the camera and BEV views.
    # However the duplicate copies are not equivalent: one may carry the
    # detector's image contour while the other only has the world-space fit.
    # Merge that contour into the kept record so the camera overlay uses the
    # exact pixels instead of extrapolating the polynomial through the
    # homography.
    candidates.sort(key=lambda item: abs(item[0]))
    kept: list[dict] = []
    sides = {"left": 0, "right": 0}
    seen_ids: dict = {}
    for _offset, lane in candidates:
        track_id = lane.get("id")
        if track_id is not None and track_id in seen_ids:
            kept_lane = seen_ids[track_id]
            image_points = lane.get("image_points") or []
            if image_points and len(image_points) > len(kept_lane.get("image_points") or []):
                kept_lane["image_points"] = image_points
            continue
        if sides[lane["side"]] >= 2:
            continue
        if track_id is not None:
            seen_ids[track_id] = lane
        sides[lane["side"]] += 1
        kept.append(lane)
    return kept


def _lanes_from_contours(contours: list[dict]) -> list[dict]:
    """Classify contour lanes by their lateral position and drop duplicates.

    The old version labelled every ``laneline_v2`` contour "left", which put
    every boundary on the same colour and made the camera/BEV picture wrong.
    Near-identical contours (the same physical boundary reported twice) are
    merged, and at most two boundaries per side are kept.
    """
    candidates: list[tuple[float, dict]] = []
    for contour in contours:
        points = []
        for point in contour.get("pts") or []:
            try:
                x = float(point.get("x", 0.0))
                y = float(point.get("y", 0.0))
            except (TypeError, ValueError):
                continue
            if not (math.isfinite(x) and math.isfinite(y)):
                continue
            if 0.0 <= x <= LANE_RANGE_M and abs(y) <= 12.0:
                points.append((x, y))
        if len(points) < 4:
            continue
        # Use the closest few samples for the side, not the far horizon.
        near = sorted(points, key=lambda p: p[0])[: max(4, len(points) // 3)]
        mean_y = sum(p[1] for p in near) / len(near)
        if mean_y > 0.45:
            side = "left"
        elif mean_y < -0.45:
            side = "right"
        else:
            side = "center"
        candidates.append(
            (
                abs(mean_y),
                {
                    "id": contour.get("id") or contour.get("type"),
                    "side": side,
                    "width": 0.0,
                    "confidence": 1.0,
                    "points": points,
                },
            )
        )

    candidates.sort(key=lambda item: item[0])
    kept: list[dict] = []
    sides = {"left": 0, "right": 0, "center": 0}
    last_y: dict[str, float] = {}
    for distance, lane in candidates:
        side = lane["side"]
        if sides[side] >= 2:
            continue
        # The same boundary can appear twice (two source contours); a 35 cm
        # separation is within the sampler noise for a 3.5 m lane.
        if side in last_y and abs(distance - last_y[side]) < 0.35:
            continue
        last_y[side] = distance
        sides[side] += 1
        kept.append(lane)
    return kept


# -- camera ground homography ------------------------------------------------


def _solve_linear(matrix: list[list[float]], vector: list[float]):
    """Solve a small dense linear system with partial pivoting."""
    n = len(vector)
    a = [list(matrix[i]) + [float(vector[i])] for i in range(n)]
    for col in range(n):
        pivot = max(range(col, n), key=lambda row: abs(a[row][col]))
        if abs(a[pivot][col]) < 1e-12:
            return None
        if pivot != col:
            a[col], a[pivot] = a[pivot], a[col]
        divisor = a[col][col]
        for j in range(col, n + 1):
            a[col][j] /= divisor
        for row in range(n):
            if row == col:
                continue
            factor = a[row][col]
            if factor == 0.0:
                continue
            for j in range(col, n + 1):
                a[row][j] -= factor * a[col][j]
    return [a[i][n] for i in range(n)]


def _normalise_points(points: list[tuple[float, float]]):
    n = max(1, len(points))
    cx = sum(p[0] for p in points) / n
    cy = sum(p[1] for p in points) / n
    mean = sum(math.hypot(p[0] - cx, p[1] - cy) for p in points) / n
    scale = math.sqrt(2.0) / mean if mean > 1e-9 else 1.0
    return [((x - cx) * scale, (y - cy) * scale) for x, y in points], (cx, cy, scale)


def _matmul(a: list[list[float]], b: list[list[float]]) -> list[list[float]]:
    return [[sum(a[i][k] * b[k][j] for k in range(3)) for j in range(3)] for i in range(3)]


def fit_homography(
    world_points: list[tuple[float, float]],
    image_points: list[tuple[float, float]],
) -> tuple[float, ...] | None:
    """Least-squares ground-plane -> image homography.

    Coordinates are normalised before solving, which keeps the normal equations
    well conditioned even though image pixels are in the hundreds and vehicle
    coordinates are only a few dozen metres.  Returns row-major 3x3 values.
    """
    if len(world_points) != len(image_points) or len(world_points) < 6:
        return None
    world, (wcx, wcy, ws) = _normalise_points(world_points)
    image, (icx, icy, ins) = _normalise_points(image_points)
    ata = [[0.0] * 8 for _ in range(8)]
    atb = [0.0] * 8
    for (x, y), (u, v) in zip(world, image):
        rows = (
            ([x, y, 1.0, 0.0, 0.0, 0.0, -u * x, -u * y], u),
            ([0.0, 0.0, 0.0, x, y, 1.0, -v * x, -v * y], v),
        )
        for row, target in rows:
            for i in range(8):
                atb[i] += row[i] * target
                for j in range(8):
                    ata[i][j] += row[i] * row[j]
    h = _solve_linear(ata, atb)
    if h is None:
        return None
    hn = [
        [h[0], h[1], h[2]],
        [h[3], h[4], h[5]],
        [h[6], h[7], 1.0],
    ]
    tw = [[ws, 0.0, -ws * wcx], [0.0, ws, -ws * wcy], [0.0, 0.0, 1.0]]
    ti_inv = [
        [1.0 / ins, 0.0, icx],
        [0.0, 1.0 / ins, icy],
        [0.0, 0.0, 1.0],
    ]
    full = _matmul(ti_inv, _matmul(hn, tw))
    if abs(full[2][2]) < 1e-12:
        return None
    scale = 1.0 / full[2][2]
    return tuple(float(full[i][j] * scale) for i in range(3) for j in range(3))


def project_ground(h, x: float, y: float) -> tuple[float, float] | None:
    """Project a ground-plane (x forward, y left) point through ``h``."""
    if not h or len(h) < 9:
        return None
    try:
        den = h[6] * x + h[7] * y + h[8]
        if abs(den) < 1e-10:
            return None
        u = (h[0] * x + h[1] * y + h[2]) / den
        v = (h[3] * x + h[4] * y + h[5]) / den
    except (TypeError, ValueError, ZeroDivisionError):
        return None
    if not (math.isfinite(u) and math.isfinite(v)):
        return None
    return float(u), float(v)


def camera_homography_diagnostics_from_channels(
    channels: dict[str, ChannelSample],
    image_size: tuple[float, float] | None = None,
) -> dict:
    """Fit the ground -> camera homography and return fit quality.

    The returned ``homography`` is ``None`` when the frame has too few paired
    ``cam_freespace`` points or the fit is inconsistent.  ``residual_px`` is the
    mean reprojection error of the accepted correspondences; the viewer uses it
    as a per-frame "camera projection may be weak" indicator.
    """
    result = {
        "homography": None,
        "residual_px": None,
        "pairs": 0,
        "world_x_min": None,
        "world_x_max": None,
        "reason": "no cam_freespace channel",
    }
    sample = channels.get("cam_freespace")
    if sample is None or not sample.payload:
        return result
    message = decode_payload("cam_freespace", sample.payload)
    if not message:
        result["reason"] = "cam_freespace did not decode"
        return result
    width, height = image_size or (4096.0, 4096.0)
    pairs: list[tuple[tuple[float, float], tuple[float, float]]] = []
    for contour in message.get("cam_contour_points") or []:
        base = contour.get("base_info") or {}
        vcs = base.get("pt_vcs") or {}
        image = contour.get("pt_im") or {}
        try:
            x = float(vcs.get("x"))
            y = float(vcs.get("y"))
            u = float(image.get("x"))
            v = float(image.get("y"))
        except (TypeError, ValueError):
            continue
        if not all(math.isfinite(value) for value in (x, y, u, v)):
            continue
        if not (0.3 <= x <= 120.0) or abs(y) > 30.0:
            continue
        if not (-8.0 <= u <= width + 8.0 and -8.0 <= v <= height + 8.0):
            continue
        pairs.append(((x, y), (u, v)))
    result["pairs"] = len(pairs)
    if len(pairs) < 6:
        result["reason"] = "fewer than six paired points"
        return result
    world = [pair[0] for pair in pairs]
    image = [pair[1] for pair in pairs]
    result["world_x_min"] = min(point[0] for point in world)
    result["world_x_max"] = max(point[0] for point in world)
    fitted = fit_homography(world, image)
    if fitted is None:
        result["reason"] = "homography solve failed"
        return result
    # A handful of bad correspondences can still solve, but the overlay would
    # drift metres away from the road.  Reject obviously inconsistent fits.
    residual = homography_residual(fitted, world, image)
    result["residual_px"] = residual
    if residual is None or residual > 2.0:
        result["reason"] = "fit residual above 2 px"
        return result
    result["homography"] = fitted
    result["reason"] = "ok"
    return result


def camera_homography_from_channels(
    channels: dict[str, ChannelSample],
    image_size: tuple[float, float] | None = None,
) -> tuple[float, ...] | None:
    """Fit the image homography from paired ``cam_freespace`` points.

    ``camera_runtime`` matrices are not consistent with the preview image, while
    ``cam_freespace`` contains the same road points in vehicle and image space.
    Those pairs give an exact overlay with a residual far below one pixel.
    """
    return camera_homography_diagnostics_from_channels(
        channels, image_size
    ).get("homography")


def homography_residual(
    h,
    world_points: list[tuple[float, float]],
    image_points: list[tuple[float, float]],
) -> float | None:
    if not h or len(world_points) != len(image_points) or not world_points:
        return None
    errors = []
    for (x, y), (u, v) in zip(world_points, image_points):
        projected = project_ground(h, x, y)
        if projected is None:
            continue
        errors.append(math.hypot(projected[0] - u, projected[1] - v))
    return sum(errors) / len(errors) if errors else None


# -- ego --------------------------------------------------------------------


#: ``Odometry.gear`` uses the ``GearPosition`` enum of the recovered schema.
GEAR_POSITION = {1: "P", 2: "R", 3: "N", 4: "D"}


def ego_from_channels(channels: dict[str, ChannelSample]) -> dict:
    """Ego motion of one frame from the pack ``odometry`` channel.

    The odometry speed sign is not reliable: on the reference recordings the
    speed goes negative for whole segments while ``Odometry.gear`` reports
    ``GEAR_POSITION_DRIVE`` (4) and the vehicle drives forward (MF4 speed and
    gear agree).  The lever position therefore decides the direction; the
    speed sign is only used when the gear field is missing or unknown.
    The odometry timestamp equals the camera image timestamp (0 ms apart on
    every frame of the 10 reference packs), so the value belongs to the frame.
    """
    sample = channels.get("odometry")
    if sample is None or not sample.payload:
        return {}
    message = decode_payload("odometry", sample.payload)
    if not message:
        return {}
    raw = float(message.get("speed") or 0.0)
    magnitude = abs(raw)
    try:
        lever = GEAR_POSITION.get(int(message.get("gear")))
    except (TypeError, ValueError):
        lever = None
    moving = magnitude > 0.05
    if lever in ("D", "R"):
        gear = lever
        speed = (-magnitude if lever == "R" else magnitude) if moving else 0.0
        source = "odometry gear"
    elif lever in ("P", "N"):
        gear = lever
        speed = raw
        source = "odometry gear"
    else:
        gear = "R" if raw < -0.05 else ("D" if raw > 0.05 else "N")
        speed = raw
        source = "speed sign"
    corrected = moving and (speed > 0) != (raw > 0)
    if not moving:
        direction = "standstill"
    elif speed < 0:
        direction = "reverse"
    else:
        direction = "forward"
    return {
        "speed_mps": speed,
        "speed_kph": speed * 3.6,
        "speed_abs_mps": magnitude,
        "speed_abs_kph": magnitude * 3.6,
        "speed_raw_mps": raw,
        "sign_corrected": bool(corrected),
        "gear": gear,
        "gear_source": source,
        "direction": direction,
        "yaw": float(message.get("yaw") or 0.0),
        "yaw_rate": float(message.get("yaw_rate") or 0.0),
        "x": float(message.get("x") or 0.0),
        "y": float(message.get("y") or 0.0),
        "ax": float(message.get("ax") or 0.0),
        "ay": float(message.get("ay") or 0.0),
        "time_stamp_ms": message.get("time_stamp"),
    }


def project_lane_points(homography, points, projection: dict | None = None,
                        image_size: tuple[float, float] = (1824.0, 936.0)) -> list:
    """Project world lane points with the cam_freespace homography, safely.

    The homography is fitted on ground points between ``world_x_min`` and
    ``world_x_max`` (typically 7..64 m).  Near the bumper it degenerates: at
    x = 1 m a point lands ~1400 px above the image, which drew lane lines into
    the sky.  Only points from 0.6 x the fitted minimum distance onwards that
    land on (or just around) the image are kept.
    """
    if not homography:
        return []
    info = projection or {}
    x_min = float(info.get("world_x_min") or 6.0)
    x_max = float(info.get("world_x_max") or 80.0)
    lo, hi = max(3.0, 0.6 * x_min), x_max * 1.3
    width, height = image_size
    out = []
    for x, y in points or []:
        try:
            x, y = float(x), float(y)
        except (TypeError, ValueError):
            continue
        if not (lo <= x <= hi):
            continue
        projected = project_ground(homography, x, y)
        if projected is None:
            continue
        u, v = projected
        if -0.5 * width <= u <= 1.5 * width and -0.05 * height <= v <= 1.25 * height:
            out.append((u, v))
    return out


#: Typical object heights (m) used to draw a projected ground-truth box when
#: the MF4 object carries no height.
GT_HEIGHTS = {"car": 1.5, "truck": 3.0, "bus": 3.0, "pedestrian": 1.7,
              "cyclist": 1.7, "motorcycle": 1.5}


def ground_truth_boxes(objects, homography, max_range: float = 120.0) -> list[dict]:
    """Project MF4 fusion objects into perception-image pixels.

    Each object's ground contact line (``x``, ``y`` ± width/2) is mapped with
    the per-frame ground->image homography fitted from ``cam_freespace``; the
    box height follows from the projected width and a typical object height.
    Validated on 9 synchronised runs: projected positions agree with the
    detector boxes within a few preview pixels (median horizontal error
    about 1 preview px).
    """
    if not homography:
        return []
    out: list[dict] = []
    for obj in objects or []:
        try:
            x = float(obj.dist_x)
            y = float(obj.dist_y)
            width = max(0.3, float(obj.width or 0.0) or 1.8)
        except (TypeError, ValueError, AttributeError):
            continue
        if not (1.0 < x <= max_range) or abs(y) > 40:
            continue
        left = project_ground(homography, x, y + width / 2.0)
        right = project_ground(homography, x, y - width / 2.0)
        if left is None or right is None:
            continue
        label = str(getattr(obj, "label", "") or "object")
        kind = label.split()[0].lower()
        height_m = next((h for key, h in GT_HEIGHTS.items() if key in kind), 1.5)
        u0, u1 = sorted((left[0], right[0]))
        bottom = (left[1] + right[1]) / 2.0
        span = max(1.0, u1 - u0)
        top = bottom - span * height_m / width
        out.append({
            "id": getattr(obj, "object_id", None),
            "label": label,
            "distance_m": round(math.hypot(x, y), 2),
            "x_m": round(x, 2),
            "y_m": round(y, 2),
            "rect": (u0, top, u1, bottom),
        })
    return out


def merge_ego_sources(pack_ego: dict, mf4_ego: dict | None) -> dict:
    """Combine MF4 motion values with pack-authoritative direction.

    The MF4 ``velocity.x`` sign can disagree with the pack odometry (notably in
    the reverse segment), while the pack's gear is the recording's authority for
    R/D/N.  MF4 therefore supplies the motion magnitudes, acceleration and yaw
    values, but the gear, direction and speed sign always come from the pack.
    Position also stays pack-derived because MF4 has no absolute path.
    """
    if not mf4_ego:
        return dict(pack_ego or {})
    merged = dict(mf4_ego)
    pack_ego = pack_ego or {}
    for key in ("x", "y", "gear", "direction"):
        if key in pack_ego and pack_ego[key] is not None:
            merged[key] = pack_ego[key]
    if "ax" not in merged and "accel_mps2" in merged:
        merged["ax"] = merged["accel_mps2"]
    if "yaw" not in merged and "yaw_rad" in merged:
        merged["yaw"] = merged["yaw_rad"]
    gear = pack_ego.get("gear")
    if gear in ("R", "D", "N"):
        sign = -1.0 if gear == "R" else (1.0 if gear == "D" else 0.0)
        speed_abs = merged.get("speed_abs_mps")
        if speed_abs is None:
            try:
                speed_abs = abs(float(merged.get("speed_mps") or 0.0))
            except (TypeError, ValueError):
                speed_abs = 0.0
        merged["speed_abs_mps"] = speed_abs
        merged["speed_abs_kph"] = speed_abs * 3.6
        merged["speed_mps"] = sign * speed_abs
        merged["speed_kph"] = sign * speed_abs * 3.6
        merged["gear"] = gear
        merged["direction"] = (
            "reverse" if gear == "R" else ("forward" if gear == "D" else "standstill")
        )
    merged["motion_source"] = "mf4"
    return merged


# -- event flags ------------------------------------------------------------


def _flag(message: dict, block: str, flag: str) -> bool:
    return bool((message.get(block) or {}).get(flag))


def events_from_channels(channels: dict[str, ChannelSample]) -> dict[str, bool]:
    """AEB / FCW flags from the ``aeb_flag`` channel (pack-native)."""
    sample = channels.get("aeb_flag")
    if sample is None or not sample.payload:
        return {}
    message = decode_payload("aeb_flag", sample.payload)
    if not message:
        return {}
    aeb = any(
        _flag(message, block, flag)
        for block, flag in (
            ("aeb_flag_partialbrake", "aeb_partialbrake"),
            ("aeb_flag_fullbrake", "aeb_fullbrake"),
            ("aeb_flag_eba", "aeb_eba"),
        )
    )
    fcw = any(
        _flag(message, block, flag)
        for block, flag in (
            ("aeb_flag_prewarn", "aeb_prewarn"),
            ("aeb_flag_latentwarn", "aeb_latentwarn"),
        )
    )
    return {"AEB": aeb, "FCW": fcw, "LDW": False}

