"""Right-hand agent panel: a DeepSeek (or OpenAI-compatible) chat that can read
the open pack and the loaded MF4 recording.

The model gets tools, so answers are grounded in the files instead of the prompt.
"""

from __future__ import annotations

import json
import os
import socket
import ssl
import urllib.error
import urllib.parse
import urllib.request

from PySide6.QtCore import QSettings, Qt, QThread, QTimer, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from .. import export as exporter
from ..pack import Pack

DEFAULT_BASE = "https://api.deepseek.com"
DEFAULT_MODEL = "deepseek-chat"
MODELS = [
    "deepseek-chat",
    "deepseek-reasoner",
    "deepseek/deepseek-flash",
    "deepseek/deepseek-v4-flash",
    "deepseek/deepseek-v4-pro",
]

SYSTEM_PROMPT = """You are the assistant inside pack-parser, a tool that reads Matrix
Client `.pack` recordings and, optionally, ASAM MDF (.mf4) measurements.

The pack (primary source):
- records are [u32 tag][u32 length][payload]; payloads are JPEG camera previews
  or protobuf messages;
- every frame message repeats one entry per channel: name plus a sample with a
  timestamp and the channel's protobuf payload;
- the protobuf schema was recovered from the Matrix Client binaries and is bundled
  (schemas/schema.json); channels decode to named fields;
- vehicle_result / ped_result carry ObstacleProto.Obstacles: pixel rectangle
  (img_info.rect), eight image-space 3D corners (img_info.box) and ego-frame
  position/size/yaw (world_info); pixel size = rect width x height;
- lane_result (LaneProto.Lines coeffs), laneline_v2 (line_v2.Lines), odometry
  (OdometryProto.OdometryFrame) and aeb_flag (AebFlagProtocol.AEBFlagResult)
  decode too. Use objects_at, lanes_at, ego_at and pack_channel.

The MF4 (optional, only when the user loads one):
- channels such as fusion_pro_object_list.objects._N_.* (geometry, kinematics,
  classification), sm_req_safety_decision.* (AEB/FCW/LDW decisions) and
  sm_pro_state_machine_can_out.*;
- boxes can be read at a time, and events (AEB/FCW/LDW) can be detected and
  exported with frame pictures plus CSV snapshots;
- ego speed: sm_req_ego_motion.velocity.x.value (m/s); lanes and LD margins:
  sm_req_ldw_lane_model.left_boundary / right_boundary (poly_line.c0..c3).

The app shows: Camera (pack boxes drawn over the image with pixel sizes), Objects
(click a row or a box to select, untick to hide), BEV (top view with lanes), 3D
(perspective with ego, lanes, speed), Signals (MF4 only), Message and Pack.
AEB/FCW buttons light up from the pack's aeb_flag channel; LDW needs the MF4.

Rules:
- You are also a general assistant: answer any question, even when no pack or MF4 is
  open, using your own knowledge.
- Use tools whenever an answer depends on file contents. app_state, objects_at,
  pack_channel, signal_value, signal_series and find_signals cover most data
  questions; show_frame, show_event and set_offset control what the user sees;
  export_events and save_frame write files.
- Be concrete: quote frame indices, times, distances, sizes, pixel sizes.
- Never invent data. If it is not decoded yet, say so.
- Keep replies short unless the user asks for detail.
"""

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "pack_info",
            "description": "Summary of the open pack (frames, sizes, channels, timing).",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_channels",
            "description": "Channel names found in the recording header with frame counts.",
            "parameters": {
                "type": "object",
                "properties": {"limit": {"type": "integer", "default": 60}},
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_frames",
            "description": "List frames with offsets and byte sizes.",
            "parameters": {
                "type": "object",
                "properties": {
                    "start": {"type": "integer", "default": 0},
                    "count": {"type": "integer", "default": 20},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_frame",
            "description": "Details of one frame: sizes, resolution, message strings.",
            "parameters": {
                "type": "object",
                "properties": {"index": {"type": "integer"}},
                "required": ["index"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_message",
            "description": "Generic decoded protobuf for a frame (can be very large).",
            "parameters": {
                "type": "object",
                "properties": {"index": {"type": "integer"}},
                "required": ["index"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search",
            "description": "Search decoded strings across frame messages.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                    "limit": {"type": "integer", "default": 30},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "export",
            "description": "Export pack channels/frames to a directory.",
            "parameters": {
                "type": "object",
                "properties": {
                    "out_dir": {"type": "string"},
                    "channels": {
                        "type": "array",
                        "items": {"type": "string", "enum": list(exporter.CHANNELS)},
                    },
                    "frames": {"type": "array", "items": {"type": "integer"}},
                },
                "required": ["out_dir"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "mf4_info",
            "description": "Summary of the loaded MF4 recording (channels, duration, start time).",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_signals",
            "description": "Search MF4 signal names.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                    "limit": {"type": "integer", "default": 40},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "objects_at",
            "description": "Bounding boxes at a pack frame: pixel rectangle, pixel size, "
                           "class, size, position. Decoded from the pack itself; pass "
                           "'time' to sample the optional MF4 instead.",
            "parameters": {
                "type": "object",
                "properties": {
                    "frame": {"type": "integer"},
                    "time": {"type": "number"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "pack_channel",
            "description": "Decode one packet channel at a frame (vehicle_result, ped_result, "
                           "lane_result, laneline_v2, odometry, aeb_flag, can, ...).",
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "frame": {"type": "integer"},
                    "limit": {"type": "integer", "default": 2000},
                },
                "required": ["name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "detect_events",
            "description": "Detect AEB/FCW/LDW events in the MF4 recording.",
            "parameters": {
                "type": "object",
                "properties": {
                    "kinds": {
                        "type": "array",
                        "items": {"type": "string", "enum": ["AEB", "FCW", "LDW"]},
                    }
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "frame_time",
            "description": "MF4 time mapped to a pack frame (uses the current sync offset).",
            "parameters": {
                "type": "object",
                "properties": {"frame": {"type": "integer"}},
                "required": ["frame"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "show_frame",
            "description": "Jump the viewer to a pack frame so the user sees it.",
            "parameters": {
                "type": "object",
                "properties": {"index": {"type": "integer"}},
                "required": ["index"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "app_state",
            "description": "Current app state: open pack, frame, MF4, sync offset, selected object.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "signal_value",
            "description": "MF4 signal values at a time (default: the frame on screen). "
                           "Accepts exact names or a name fragment.",
            "parameters": {
                "type": "object",
                "properties": {
                    "names": {"type": "array", "items": {"type": "string"}},
                    "time": {"type": "number"},
                },
                "required": ["names"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "signal_series",
            "description": "Time series (samples) of one MF4 signal over a time window.",
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "start": {"type": "number"},
                    "end": {"type": "number"},
                    "limit": {"type": "integer", "default": 200},
                },
                "required": ["name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "find_signals",
            "description": "Search signal names, optionally keeping only those whose value "
                           "at the current time is inside [min, max].",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                    "min": {"type": "number"},
                    "max": {"type": "number"},
                    "time": {"type": "number"},
                    "limit": {"type": "integer", "default": 40},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "lanes_at",
            "description": "Lane boundaries and LD margins at an MF4 time.",
            "parameters": {
                "type": "object",
                "properties": {"time": {"type": "number"}},
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "ego_at",
            "description": "Ego speed (m/s, km/h) and acceleration at an MF4 time.",
            "parameters": {
                "type": "object",
                "properties": {"time": {"type": "number"}},
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "show_event",
            "description": "Jump to the first AEB/FCW/LDW event frame.",
            "parameters": {
                "type": "object",
                "properties": {"kind": {"type": "string", "enum": ["AEB", "FCW", "LDW"]}},
                "required": ["kind"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "set_offset",
            "description": "Change the sync offset (MF4 time of pack frame 0), in seconds.",
            "parameters": {
                "type": "object",
                "properties": {"offset": {"type": "number"}},
                "required": ["offset"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "export_events",
            "description": "Export every AEB/FCW/LDW event: frames + signals.csv + objects.csv.",
            "parameters": {
                "type": "object",
                "properties": {
                    "out_dir": {"type": "string"},
                    "kinds": {
                        "type": "array",
                        "items": {"type": "string", "enum": ["AEB", "FCW", "LDW"]},
                    },
                    "pre": {"type": "number", "default": 1.5},
                    "post": {"type": "number", "default": 1.5},
                    "signals": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["out_dir"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "save_frame",
            "description": "Write one camera frame as a JPEG file.",
            "parameters": {
                "type": "object",
                "properties": {
                    "index": {"type": "integer"},
                    "path": {"type": "string"},
                },
                "required": ["index", "path"],
            },
        },
    },
]

MAX_TOOL_CHARS = 6000


class AgentContext:
    """What the tools operate on: the pack, the MF4 and the sync offset."""

    def __init__(self):
        self.pack: Pack | None = None
        self.mf4 = None
        self.offset: float = 0.0
        self.current_frame: int = 0
        self.on_show_frame = None
        self.on_set_offset = None
        self.on_show_event = None

    def _current_time(self):
        pack = self.pack
        if pack is None:
            return None
        times = pack.frame_times()
        index = self.current_frame
        if 0 <= index < len(times) and times[index] is not None:
            return self.offset + times[index]
        return None

    def execute(self, name: str, args: dict) -> str:
        pack, mf4 = self.pack, self.mf4
        try:
            if name == "pack_info":
                if pack is None:
                    return "no pack open"
                out = pack.summary()
                out["fps"] = round(pack.fps(), 3)
                out["duration_s"] = round(pack.duration(), 3)
                return json.dumps(out, indent=2)
            if name == "list_channels":
                if pack is None:
                    return "no pack open"
                limit = int(args.get("limit", 60))
                return json.dumps([c.to_dict() for c in pack.channels()[:limit]], indent=2)
            if name == "list_frames":
                if pack is None:
                    return "no pack open"
                start = int(args.get("start", 0))
                count = int(args.get("count", 20))
                return json.dumps([f.to_dict() for f in pack.frames[start:start + count]], indent=2)
            if name == "get_frame":
                if pack is None:
                    return "no pack open"
                idx = int(args["index"])
                frame = pack.frame(idx)
                out = frame.to_dict()
                out["image_size"] = pack.image_size(idx) if frame.image else None
                out["message"] = pack.message_summary(idx) if frame.message else None
                return json.dumps(out, indent=2)
            if name == "get_message":
                if pack is None:
                    return "no pack open"
                return pack.message_json(int(args["index"]))
            if name == "search":
                if pack is None:
                    return "no pack open"
                return json.dumps(pack.search(str(args["query"]), int(args.get("limit", 30))), indent=2)
            if name == "export":
                if pack is None:
                    return "no pack open"
                manifest = exporter.export(
                    pack, args["out_dir"], args.get("channels"), args.get("frames")
                )
                return json.dumps(manifest, indent=2)
            if name == "mf4_info":
                if mf4 is None:
                    return "no MF4 loaded"
                out = mf4.summary()
                out["sync_offset"] = self.offset
                return json.dumps(out, indent=2)
            if name == "search_signals":
                if mf4 is None:
                    return "no MF4 loaded"
                limit = int(args.get("limit", 40))
                names = mf4.signal_names(str(args.get("query", "")))
                return json.dumps({"count": len(names), "signals": names[:limit]}, indent=2)
            if name == "objects_at":
                if args.get("time") is not None:
                    if mf4 is None:
                        return "no MF4 loaded"
                    boxes = mf4.objects_at(float(args["time"]))
                    return json.dumps([b.to_dict() for b in boxes], indent=2)
                if pack is None:
                    return "no pack open"
                idx = int(args.get("frame", self.current_frame))
                idx = max(0, min(len(pack.frames) - 1, idx))
                boxes = pack.objects_at(idx)
                return json.dumps({
                    "frame": idx,
                    "count": len(boxes),
                    "boxes": [b.to_dict() for b in boxes],
                }, indent=2)
            if name == "pack_channel":
                if pack is None:
                    return "no pack open"
                channel = str(args["name"])
                idx = int(args.get("frame", self.current_frame))
                idx = max(0, min(len(pack.frames) - 1, idx))
                sample = pack.channel_sample(idx, channel)
                if sample is None:
                    return f"no channel {channel!r} in frame {idx}"
                decoded = pack.decode_channel(idx, channel)
                limit = max(200, int(args.get("limit", 2000)))
                body = json.dumps(decoded, indent=2, default=str) if decoded is not None else ""
                if len(body) > limit:
                    body = body[:limit] + "\n... (truncated)"
                return json.dumps({
                    "frame": idx,
                    "channel": channel,
                    "bytes": len(sample.payload),
                    "decoded": decoded is not None,
                }, indent=2) + "\n" + body
            if name == "detect_events":
                kinds = args.get("kinds") or ["AEB", "FCW", "LDW"]
                if mf4 is not None:
                    events = mf4.detect_events(kinds)
                    return json.dumps([e.to_dict() for e in events], indent=2)
                if pack is None:
                    return "no pack open"
                out = []
                for kind in kinds:
                    frames = [
                        index for index in range(len(pack.frames))
                        if pack.events_at(index).get(kind)
                    ]
                    out.append({
                        "kind": kind,
                        "count": len(frames),
                        "first_frame": frames[0] if frames else None,
                    })
                return json.dumps(out, indent=2)
            if name == "frame_time":
                if pack is None:
                    return "no pack open"
                idx = int(args["frame"])
                times = pack.frame_times()
                t = times[idx] if 0 <= idx < len(times) else None
                return json.dumps({
                    "frame": idx,
                    "pack_time_s": t,
                    "mf4_time_s": None if t is None else round(self.offset + t, 3),
                    "offset": self.offset,
                })
            if name == "show_frame":
                if pack is None:
                    return "no pack open"
                idx = int(args["index"])
                idx = max(0, min(len(pack.frames) - 1, idx))
                if self.on_show_frame is not None:
                    self.on_show_frame(idx)
                self.current_frame = idx
                return json.dumps({"shown": idx, "of": len(pack.frames)})
            if name == "app_state":
                out: dict = {
                    "frame": self.current_frame,
                    "offset": round(self.offset, 3),
                    "mf4_time": None,
                }
                t = self._current_time()
                out["mf4_time"] = None if t is None else round(t, 3)
                if pack is not None:
                    out["pack"] = {
                        "name": pack.path.name,
                        "frames": len(pack.frames),
                        "fps": round(pack.fps(), 2),
                        "channels": pack.channel_names(),
                        "objects_on_frame": len(pack.objects_at(self.current_frame)),
                        "ego": pack.ego_at(self.current_frame),
                        "active_events": pack.events_at(self.current_frame),
                    }
                if mf4 is not None:
                    out["mf4"] = {
                        "name": mf4.path.name,
                        "duration": round(mf4.duration(), 2),
                        "channels": len(mf4.signal_names()),
                    }
                    out["events"] = {
                        k: len(v) for k, v in mf4.event_windows().items()
                    }
                    if t is not None:
                        out["active_events"] = mf4.active_events(t)
                        out["ego"] = mf4.ego_at(t)
                return json.dumps(out, indent=2)
            if name == "signal_value":
                if mf4 is None:
                    return "no MF4 loaded"
                t = args.get("time")
                t = self._current_time() if t is None else float(t)
                if t is None:
                    return "no time given and this frame has no clock"
                names: list[str] = []
                for query in args.get("names") or []:
                    matches = mf4.signal_names(str(query))
                    names.extend([query] if query in matches else matches[:5])
                values = {
                    n: {"value": mf4.value_at(n, t), "unit": mf4.unit(n)}
                    for n in names[:60]
                }
                return json.dumps(
                    {"time": round(t, 3), "values": values}, indent=2, default=str
                )
            if name == "signal_series":
                if mf4 is None:
                    return "no MF4 loaded"
                name_ = str(args["name"])
                ts, samples = mf4.signal(name_)
                if ts is None:
                    return f"signal not found: {name_}"
                start = float(args.get("start", 0.0))
                end = float(args.get("end", mf4.duration()))
                limit = max(2, int(args.get("limit", 200)))
                idx = [i for i, value in enumerate(ts) if start <= value <= end]
                if not idx:
                    return "no samples in that window"
                step_ = max(1, len(idx) // limit)
                idx = idx[::step_][:limit]
                vals = []
                for i in idx:
                    try:
                        vals.append(float(samples[i]))
                    except Exception:  # noqa: BLE001
                        vals.append(str(samples[i]))
                return json.dumps({
                    "name": name_,
                    "unit": mf4.unit(name_),
                    "t": [round(float(ts[i]), 3) for i in idx],
                    "v": vals,
                })
            if name == "find_signals":
                if mf4 is None:
                    return "no MF4 loaded"
                query = str(args.get("query", ""))
                limit = int(args.get("limit", 40))
                candidates = mf4.signal_names(query)
                low, high = args.get("min"), args.get("max")
                if low is None and high is None:
                    return json.dumps({"count": len(candidates), "signals": candidates[:limit]})
                t = args.get("time")
                t = self._current_time() if t is None else float(t)
                if t is None:
                    return "no time given and this frame has no clock"
                values = mf4.snapshot(t, preloaded=mf4.load_all())
                hits = []
                for name_ in candidates:
                    value = values.get(name_)
                    if not isinstance(value, (int, float)):
                        continue
                    if low is not None and value < float(low):
                        continue
                    if high is not None and value > float(high):
                        continue
                    hits.append({"signal": name_, "value": value, "unit": mf4.unit(name_)})
                    if len(hits) >= limit:
                        break
                return json.dumps({"time": round(t, 3), "count": len(hits), "signals": hits},
                                  indent=2)
            if name == "lanes_at":
                if args.get("time") is not None:
                    if mf4 is None:
                        return "no MF4 loaded"
                    t = float(args["time"])
                    lanes = mf4.lanes_at(t)
                    summary = [
                        {"side": lane["side"], "c0": round(lane.get("c0", 0.0), 3),
                         "confidence": lane.get("confidence"),
                         "points": [[round(x, 2), round(y, 3)] for x, y in lane["points"][::4]]}
                        for lane in lanes
                    ]
                    return json.dumps({"time": round(t, 3), "lanes": summary,
                                       "margins": mf4.lane_margins(lanes)}, indent=2)
                if pack is None:
                    return "no pack open"
                idx = int(args.get("frame", self.current_frame))
                idx = max(0, min(len(pack.frames) - 1, idx))
                lanes = pack.lanes_at(idx)
                summary = [
                    {"side": lane["side"], "width": round(lane.get("width", 0.0), 3),
                     "points": [[round(x, 2), round(y, 3)] for x, y in lane["points"][::4]]}
                    for lane in lanes
                ]
                return json.dumps({"frame": idx, "lanes": summary}, indent=2)
            if name == "ego_at":
                if args.get("time") is not None:
                    if mf4 is None:
                        return "no MF4 loaded"
                    return json.dumps(mf4.ego_at(float(args["time"])), indent=2)
                if pack is None:
                    return "no pack open"
                idx = int(args.get("frame", self.current_frame))
                idx = max(0, min(len(pack.frames) - 1, idx))
                return json.dumps({"frame": idx, "ego": pack.ego_at(idx)}, indent=2)
            if name == "show_event":
                kind = str(args["kind"]).upper()
                if self.mf4 is None:
                    if pack is None:
                        return "no pack open"
                    frames = [
                        index for index in range(len(pack.frames))
                        if pack.events_at(index).get(kind)
                    ]
                    if not frames:
                        return f"no {kind} event in this pack"
                    if self.on_show_event is not None:
                        self.on_show_event(kind)
                        return json.dumps({
                            "kind": kind,
                            "frame": self.current_frame,
                            "events": len(frames),
                        })
                    self.current_frame = frames[0]
                    return json.dumps({"kind": kind, "frames": frames[:20]})
                if pack is None:
                    return "no pack/MF4 open"
                windows = self.mf4.event_windows()
                if not windows.get(kind):
                    return f"no {kind} event in this recording"
                if self.on_show_event is not None:
                    self.on_show_event(kind)
                    # the viewer emits frameChanged, which updates current_frame
                    return json.dumps({
                        "kind": kind,
                        "frame": self.current_frame,
                        "events": len(windows[kind]),
                    })
                fps = pack.fps() or 25.0
                frames = [
                    int(round((event.start - self.offset) * fps))
                    for event in windows[kind]
                ]
                frames = [f for f in frames if 0 <= f < len(pack.frames)]
                if not frames:
                    return f"no {kind} event maps into this pack"
                self.current_frame = frames[0]
                return json.dumps({"kind": kind, "frames": frames})
            if name == "set_offset":
                if self.mf4 is None:
                    return "no MF4 loaded"
                value = float(args["offset"])
                lo, hi = 0.0, self.mf4.duration()
                if pack is not None:
                    hi = max(lo, hi - pack.duration())
                value = max(lo, min(hi, value))
                if self.on_set_offset is not None:
                    self.on_set_offset(value)
                self.offset = value
                return json.dumps({"offset": round(value, 3)})
            if name == "export_events":
                if self.mf4 is None or pack is None:
                    return "no pack/MF4 open"
                from ..event_export import export_events as do_export

                kinds = args.get("kinds") or ["AEB", "FCW", "LDW"]
                events = self.mf4.detect_events(kinds)
                if not events:
                    return "no events found"
                manifest = do_export(
                    pack, self.mf4, events, args["out_dir"],
                    offset=self.offset,
                    pre=float(args.get("pre", 1.5)),
                    post=float(args.get("post", 1.5)),
                    signals=args.get("signals"),
                )
                return json.dumps(manifest, indent=2)
            if name == "save_frame":
                if pack is None:
                    return "no pack open"
                index = max(0, min(len(pack.frames) - 1, int(args["index"])))
                frame = pack.frame(index)
                if frame.image is None:
                    return f"frame {index} has no camera image"
                from pathlib import Path as _Path

                path = _Path(str(args["path"]))
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(frame.image.payload)
                return json.dumps({"frame": index, "path": str(path),
                                   "bytes": len(frame.image.payload)})
            return f"error: unknown tool {name}"
        except Exception as exc:  # noqa: BLE001
            return f"error: {type(exc).__name__}: {exc}"


def normalize_endpoint(key: str, base: str) -> tuple[str, str]:
    """Accept keys pasted with quotes/Bearer, or a URL pasted into the key field."""
    key = (key or "").strip().strip('"').strip("'")
    base = (base or "").strip().strip('"').strip("'")
    if key.lower().startswith("bearer "):
        key = key[7:].strip()
    if key.startswith(("http://", "https://")):
        # The user pasted the address into the key box: treat it as the base.
        if not base or base == DEFAULT_BASE:
            base = key
        key = ""
    if not base:
        base = DEFAULT_BASE
    base = base.rstrip("/")
    if base.endswith("/chat/completions"):
        base = base[: -len("/chat/completions")]
    return key, base


def describe_error(exc: Exception, base: str) -> str:
    if isinstance(exc, urllib.error.HTTPError):
        detail = ""
        try:
            body = exc.read().decode("utf-8", "replace")
            payload = json.loads(body)
            detail = (
                payload.get("error", {}).get("message")
                or payload.get("message")
                or body[:200]
            )
        except Exception:  # noqa: BLE001
            pass
        hints = {
            401: "the API key was rejected (401). Check you pasted the key, not the address, "
                 "and that it is active.",
            403: "access denied (403). The key may lack permission for this endpoint.",
            404: f"endpoint not found (404) at {base}. If your provider uses /v1, set the "
                 f"base URL to {base}/v1.",
            429: "rate limited (429). Wait a moment or check your quota.",
            402: "insufficient balance (402) on this API key.",
        }
        hint = hints.get(exc.code, f"HTTP {exc.code}")
        return f"{hint} [{detail}]" if detail else hint
    if isinstance(exc, urllib.error.URLError):
        reason = getattr(exc, "reason", exc)
        if isinstance(reason, socket.gaierror):
            return f"DNS lookup failed for {base}: {reason}"
        if isinstance(reason, ssl.SSLError):
            return f"TLS error talking to {base}: {reason}"
        if isinstance(reason, socket.timeout):
            return f"timeout talking to {base}"
        return f"network error talking to {base}: {reason}"
    if isinstance(exc, socket.timeout):
        return f"timeout talking to {base}"
    return f"{type(exc).__name__}: {exc}"


def _opener():
    proxy = (
        os.environ.get("PROXY_URL")
        or os.environ.get("HTTPS_PROXY")
        or os.environ.get("https_proxy")
        or os.environ.get("HTTP_PROXY")
        or os.environ.get("http_proxy")
    )
    if proxy:
        return urllib.request.build_opener(
            urllib.request.ProxyHandler({"http": proxy, "https": proxy})
        )
    return urllib.request.build_opener()


def _request(url: str, key: str, payload: dict | None = None, timeout: int = 30):
    headers = {"Content-Type": "application/json"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(url, data=data, headers=headers,
                                 method="POST" if data else "GET")
    with _opener().open(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def probe_connection(key: str, base: str, model: str = "") -> str:
    """Return an empty string on success, otherwise a human-readable error."""
    key, base = normalize_endpoint(key, base)
    candidates = [base + "/models"]
    if not base.endswith("/v1"):
        candidates.append(base + "/v1/models")
    last = ""
    for url in candidates:
        try:
            _request(url, key, timeout=20)
            return ""
        except urllib.error.HTTPError as exc:
            last = describe_error(exc, base)
            if exc.code == 404:
                continue
            return last
        except Exception as exc:  # noqa: BLE001
            return describe_error(exc, base)
    # Some gateways do not implement /models; a tiny chat request still proves
    # that the address, key and model work together.
    if model:
        try:
            _request(
                base + "/chat/completions",
                key,
                {
                    "model": model,
                    "messages": [{"role": "user", "content": "ping"}],
                    "max_tokens": 8,
                },
                timeout=45,
            )
            return ""
        except urllib.error.HTTPError as exc:
            return describe_error(exc, base)
        except Exception as exc:  # noqa: BLE001
            return describe_error(exc, base)
    return last or "could not reach the API"


class ConnectWorker(QThread):
    done = Signal(str)  # empty string on success

    def __init__(self, key: str, base: str, model: str = "", parent=None):
        super().__init__(parent)
        self.key = key
        self.base = base
        self.model = model

    def run(self) -> None:
        self.done.emit(probe_connection(self.key, self.base, self.model))


class ChatWorker(QThread):
    """Runs the tool-calling loop off the UI thread."""

    toolUsed = Signal(str, str)
    assistantText = Signal(str)
    failed = Signal(str)
    finishedWith = Signal(list)

    def __init__(self, key: str, base: str, model: str, messages: list,
                 context: AgentContext, parent=None):
        super().__init__(parent)
        self.key, self.base = normalize_endpoint(key, base)
        self.model = model
        self.messages = messages
        self.context = context

    def _send(self, use_tools: bool) -> dict:
        payload = {"model": self.model, "messages": self.messages}
        if use_tools:
            payload["tools"] = TOOLS
            payload["tool_choice"] = "auto"
        return _request(self.base + "/chat/completions", self.key, payload, timeout=180)

    def run(self) -> None:
        use_tools = True
        try:
            for _ in range(6):
                try:
                    reply = self._send(use_tools)
                except urllib.error.HTTPError as exc:
                    body = ""
                    try:
                        body = exc.read().decode("utf-8", "replace")
                    except Exception:  # noqa: BLE001
                        pass
                    if use_tools and exc.code in (400, 404, 422) and "tool" in body.lower():
                        # Endpoint/model does not support function calling.
                        use_tools = False
                        reply = self._send(False)
                    else:
                        raise
                choice = reply["choices"][0]["message"]
                text = choice.get("content") or ""
                calls = choice.get("tool_calls") or []
                if text:
                    self.assistantText.emit(text)
                assistant = {"role": "assistant", "content": text}
                if calls:
                    assistant["tool_calls"] = calls
                self.messages.append(assistant)
                if not calls:
                    break
                for call in calls:
                    fn = call.get("function") or {}
                    name = fn.get("name", "")
                    try:
                        args = json.loads(fn.get("arguments") or "{}")
                    except json.JSONDecodeError:
                        args = {}
                    result = self.context.execute(name, args)
                    shown = result if len(result) <= 600 else result[:600] + " ...(truncated)"
                    self.toolUsed.emit(name, shown)
                    self.messages.append({
                        "role": "tool",
                        "tool_call_id": call.get("id", ""),
                        "content": result[:MAX_TOOL_CHARS],
                    })
            else:
                self.failed.emit("stopped after 6 tool rounds")
        except urllib.error.HTTPError as exc:
            self.failed.emit(describe_error(exc, self.base))
        except Exception as exc:  # noqa: BLE001
            self.failed.emit(describe_error(exc, self.base))
        finally:
            self.finishedWith.emit(self.messages)


class AgentPanel(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("panel")
        self.pack: Pack | None = None
        self.messages: list = []
        self.worker: ChatWorker | None = None
        self.connector: ConnectWorker | None = None
        self.settings = QSettings("pack-parser", "pack-parser")
        self.context = AgentContext()
        self._status_kind = "hint"
        self._status_text = ""
        self.connected = False

        title = QLabel("Agent")
        title.setObjectName("sectionTitle")
        self.status = QLabel("no pack open")
        self.status.setObjectName("muted")
        self.status.setWordWrap(True)

        self.model_box = QComboBox()
        self.model_box.setEditable(True)
        self.model_box.addItems(MODELS)
        self.model_box.setCurrentText(self.settings.value("model", DEFAULT_MODEL, type=str))

        head = QHBoxLayout()
        head.addWidget(title)
        head.addStretch(1)
        head.addWidget(self.model_box)

        self.base_edit = QLineEdit(self.settings.value("base_url", DEFAULT_BASE, type=str))
        self.base_edit.setPlaceholderText("API base URL, e.g. https://api.deepseek.com")
        self.key_edit = QLineEdit()
        self.key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.key_edit.setPlaceholderText("API key (sk-...)")
        self.key_edit.setText(
            self.settings.value("api_key", "", type=str) or os.environ.get("DEEPSEEK_API_KEY", "")
        )
        self.btn_connect = QPushButton("Connect")
        self.btn_connect.clicked.connect(self.connect_agent)

        form = QFormLayout()
        form.setContentsMargins(0, 0, 0, 0)
        form.setSpacing(4)
        form.addRow("address", self.base_edit)
        key_row = QHBoxLayout()
        key_row.addWidget(self.key_edit, 1)
        key_row.addWidget(self.btn_connect)
        form.addRow("key", key_row)

        self.chat = QTextBrowser()
        self.chat.setOpenExternalLinks(True)
        self.chat.setStyleSheet("QTextBrowser { padding: 8px; }")
        self.chat.setHtml(
            "<p style='color:#9aa2ad'>Connect an OpenAI-compatible API (DeepSeek by default), "
            "then ask about the pack or the MF4. The agent can inspect frames, channels, "
            "bounding boxes, detect events and run exports.</p>"
        )

        self.input = QPlainTextEdit()
        self.input.setPlaceholderText("Ask anything: the pack, the MF4, or general questions...  (Ctrl+Enter to send)")
        self.input.setFixedHeight(76)
        self.input.installEventFilter(self)

        self.btn_send = QPushButton("Send")
        self.btn_send.setObjectName("primary")
        self.btn_send.clicked.connect(self.send)
        self.btn_reset = QPushButton("Clear")
        self.btn_reset.clicked.connect(self.reset)

        send_row = QHBoxLayout()
        send_row.addWidget(self.btn_reset)
        send_row.addStretch(1)
        send_row.addWidget(self.btn_send)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(8)
        lay.addLayout(head)
        lay.addWidget(self.status)
        lay.addLayout(form)
        lay.addWidget(self.chat, 1)
        lay.addWidget(self.input)
        lay.addLayout(send_row)

        self._update_ready()
        QTimer.singleShot(150, self._auto_connect)

    # -- lifecycle ---------------------------------------------------------

    def _auto_connect(self) -> None:
        """Verify a saved key on startup so the panel never looks disconnected."""
        if self.connected or self.connector is not None:
            return
        key, _ = normalize_endpoint(self.key_edit.text(), self.base_edit.text())
        if key:
            self.connect_agent()

    def eventFilter(self, obj, event):  # noqa: N802
        if obj is self.input and event.type() == event.Type.KeyPress:
            if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and (
                event.modifiers() & Qt.KeyboardModifier.ControlModifier
            ):
                self.send()
                return True
        return super().eventFilter(obj, event)

    def set_pack(self, pack: Pack) -> None:
        self.pack = pack
        self.context.pack = pack
        self.messages = []
        self.chat.setHtml(
            f"<p style='color:#9aa2ad'>Pack loaded: <b>{pack.path.name}</b><br>"
            f"{len(pack.frames)} frames, {len(pack.channels())} channels.<br>"
            "Ask “summarise this pack”, “what channels are present?”, or load an MF4 "
            "and ask about AEB/FCW events.</p>"
        )
        self._update_ready()

    def set_mf4(self, mf4, offset: float) -> None:
        self.context.mf4 = mf4
        self.context.offset = offset
        if mf4 is not None:
            self.chat.append(
                f"<p style='color:#9aa2ad'>MF4 loaded: {mf4.path.name} "
                f"({len(mf4.signal_names())} channels, {mf4.duration():.1f}s)</p>"
            )

    def set_offset(self, offset: float) -> None:
        self.context.offset = offset

    def set_current_frame(self, index: int) -> None:
        self.context.current_frame = index

    def _set_status(self, text: str, kind: str = "hint") -> None:
        """Show a status line. Only idle/hint states may be replaced by a refresh."""
        self._status_kind = kind
        self._status_text = text
        self.status.setText(text)
        color = {
            "error": "#ff7b72",
            "ok": "#7bd88f",
            "busy": "#e3b341",
        }.get(kind)
        self.status.setStyleSheet(f"color: {color};" if color else "")

    def _update_ready(self) -> None:
        busy = self.worker is not None or self.connector is not None
        self.btn_send.setEnabled(not busy)
        self.btn_connect.setEnabled(not busy)
        if self._status_kind not in ("hint", "busy"):
            return
        key, base = normalize_endpoint(self.key_edit.text(), self.base_edit.text())
        local = any(h in base for h in ("127.0.0.1", "localhost", "0.0.0.0"))
        if not key and not local:
            self._set_status(
                "paste an API key and press Connect — or put a custom address above "
                "(the key field also accepts a URL if you paste the address by mistake)"
            )
        elif self.connected:
            self._set_status(
                f"connected · {self.model_box.currentText()} @ {base}", "ok"
            )
        elif self.pack is None:
            self._set_status(f"key set · press Connect to verify ({base})")
        else:
            self._set_status(f"key set · press Connect ({base})")

    # -- actions -----------------------------------------------------------

    def connect_agent(self) -> None:
        raw_key = self.key_edit.text()
        key, base = normalize_endpoint(raw_key, self.base_edit.text())
        moved = bool(key == "" and raw_key.strip().strip("\"' ").startswith(("http://", "https://")))
        self.key_edit.setText(key)
        self.base_edit.setText(base)
        self.settings.setValue("api_key", key)
        self.settings.setValue("base_url", base)
        self.settings.setValue("model", self.model_box.currentText())
        if not key and "api.deepseek.com" in base:
            self._set_status(
                "enter an API key first (platform.deepseek.com → API keys), then press Connect",
                "error",
            )
            self._update_ready()
            return
        self._set_status(f"checking {base} ...", "busy")
        self.connector = ConnectWorker(key, base, self.model_box.currentText(), self)
        self.connector.done.connect(self._connected)
        self.connector.start()
        self.btn_connect.setEnabled(False)
        self.btn_send.setEnabled(False)
        self._moved_address = moved

    def _connected(self, error: str) -> None:
        self.connector = None
        self.connected = not error
        if error:
            hint = ""
            if getattr(self, "_moved_address", False):
                hint = " The address you pasted was used as the API base — now paste the key itself."
            self._set_status("connection failed: " + error + hint, "error")
        else:
            self._set_status(
                f"connected · {self.model_box.currentText()} @ {self.base_edit.text()}", "ok"
            )
        self._update_ready()

    def reset(self) -> None:
        self.messages = []
        if self.pack is not None:
            self.set_pack(self.pack)

    def _append(self, role: str, text: str, color: str) -> None:
        safe = (
            text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace("\n", "<br>")
        )
        self.chat.append(
            f"<div style='margin:8px 0'><span style='color:{color};font-weight:600'>{role}</span>"
            f"<div style='color:#e6e8ea'>{safe}</div></div>"
        )
        self.chat.verticalScrollBar().setValue(self.chat.verticalScrollBar().maximum())

    def _system_message(self) -> str:
        pack = self.pack
        text = SYSTEM_PROMPT
        text += (
            "\n\nRuntime — this is true and must never be denied:"
            f"\n- You are the model `{self.model_box.currentText()}` served by the user's own "
            f"OpenAI-compatible endpoint at {self.base_edit.text()}."
            "\n- You run inside the Pack Parser desktop app. Your tools are local Python"
            " functions over the files the user opened; they are not external network calls."
            "\n- If the user asks whether you are connected to their API or which model you are,"
            " answer with that endpoint and model. Do not claim to have no API access."
            " Never print the API key."
            "\n- General questions are allowed even when no pack or MF4 is open."
        )
        if pack is not None:
            text += (
                f"\n\nOpen pack: {pack.path.name}; {len(pack.frames)} frames, "
                f"{round(pack.fps(), 2)} fps, {round(pack.duration(), 2)} s, "
                f"{len(pack.channels())} channels."
                f"\nThe viewer currently shows frame {self.context.current_frame}."
            )
        if self.context.mf4 is not None:
            m = self.context.mf4
            text += (
                f"\nLoaded MF4: {m.path.name}; {len(m.signal_names())} channels, "
                f"{round(m.duration(), 2)} s. Sync offset: {self.context.offset:.3f} s "
                f"(MF4 time of pack frame 0)."
            )
        return text

    def send(self) -> None:
        if self.worker is not None or self.connector is not None:
            return
        text = self.input.toPlainText().strip()
        if not text:
            return
        key, base = normalize_endpoint(self.key_edit.text(), self.base_edit.text())
        if not key and "api.deepseek.com" in base:
            self._set_status("enter an API key first, then press Connect", "error")
            return
        self.input.clear()
        self._append("you", text, "#4f9cf9")

        if not self.messages:
            self.messages.append({"role": "system", "content": self._system_message()})
        self.messages.append({"role": "user", "content": text})

        self.worker = ChatWorker(
            key, base, self.model_box.currentText(), self.messages, self.context, self
        )
        self.worker.assistantText.connect(lambda t: self._append("agent", t, "#7bd88f"))
        self.worker.toolUsed.connect(self._tool_used)
        self.worker.failed.connect(self._failed)
        self.worker.finishedWith.connect(self._done)
        self.btn_send.setEnabled(False)
        self._set_status(f"thinking · {self.model_box.currentText()}", "busy")
        self.worker.start()

    def _failed(self, message: str) -> None:
        if len(message) > 400:
            message = message[:400] + " ..."
        self._append("error", message, "#ff7b72")
        self._set_status("request failed: " + message, "error")

    def _tool_used(self, name: str, result: str) -> None:
        first = result.splitlines()[0] if result else ""
        self.chat.append(
            f"<div style='margin:2px 0;color:#9aa2ad;font-size:11px'>"
            f"tool {name} &rarr; {first[:120]}</div>"
        )

    def _done(self, messages: list) -> None:
        self.messages = messages
        self.worker = None
        if self._status_kind == "busy":
            self._set_status("", "hint")
        self._update_ready()
