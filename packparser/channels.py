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
from .objects import PackBox, boxes_from_obstacles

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
    return boxes


# -- lanes ------------------------------------------------------------------


def _poly(coeffs: list[float], x: float) -> float:
    value = 0.0
    for power, coeff in enumerate(coeffs):
        value += coeff * (x ** power)
    return value


def lanes_from_channels(channels: dict[str, ChannelSample]) -> list[dict]:
    """Sample lane boundaries into ``{side, points}`` polylines for the BEV."""
    sample = channels.get("lane_result")
    if sample is not None and sample.payload:
        message = decode_payload("lane_result", sample.payload)
        if message:
            lanes = _lanes_from_lane_lines(message.get("lines") or [])
            if lanes:
                return lanes
    sample = channels.get("laneline_v2")
    if sample is not None and sample.payload:
        message = decode_payload("laneline_v2", sample.payload)
        if message:
            return _lanes_from_contours(message.get("lane_sample_points") or [])
    return []


def _lanes_from_lane_lines(lines: list[dict]) -> list[dict]:
    candidates: list[tuple[float, dict]] = []
    for line in lines:
        coeffs = [float(c) for c in (line.get("coeffs") or [])]
        if len(coeffs) < 2:
            continue
        offset = coeffs[0]
        if not math.isfinite(offset) or abs(offset) > 12.0:
            continue
        points = []
        for step in range(0, 33):
            x = 1.0 + step * (LANE_RANGE_M - 1.0) / 32.0
            y = _poly(coeffs, x)
            if not math.isfinite(y) or abs(y) > 40.0:
                break
            points.append((x, y))
        if len(points) < 4:
            continue
        width = float(line.get("width") or 0.0)
        candidates.append(
            (offset, {"side": "left" if offset >= 0 else "right", "width": width, "points": points})
        )
    # Keep the two boundaries nearest to the ego on each side.
    candidates.sort(key=lambda item: abs(item[0]))
    kept: list[dict] = []
    sides = {"left": 0, "right": 0}
    for _offset, lane in candidates:
        if sides[lane["side"]] >= 2:
            continue
        sides[lane["side"]] += 1
        kept.append(lane)
    return kept


def _lanes_from_contours(contours: list[dict]) -> list[dict]:
    out: list[dict] = []
    for contour in contours:
        points = []
        for point in contour.get("pts") or []:
            x, y = float(point.get("x", 0.0)), float(point.get("y", 0.0))
            if 0.0 <= x <= LANE_RANGE_M and abs(y) <= 12.0:
                points.append((x, y))
        if len(points) >= 4:
            out.append({"side": "left", "width": 0.0, "points": points})
    return out


# -- ego --------------------------------------------------------------------


def ego_from_channels(channels: dict[str, ChannelSample]) -> dict:
    sample = channels.get("odometry")
    if sample is None or not sample.payload:
        return {}
    message = decode_payload("odometry", sample.payload)
    if not message:
        return {}
    speed = float(message.get("speed") or 0.0)
    return {
        "speed_mps": speed,
        "speed_kph": speed * 3.6,
        "yaw": float(message.get("yaw") or 0.0),
        "yaw_rate": float(message.get("yaw_rate") or 0.0),
        "x": float(message.get("x") or 0.0),
        "y": float(message.get("y") or 0.0),
        "ax": float(message.get("ax") or 0.0),
        "ay": float(message.get("ay") or 0.0),
    }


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

