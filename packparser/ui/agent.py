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

from PySide6.QtCore import QSettings, Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from .. import channels as channel_data
from .. import export as exporter
from ..pack import Pack

#: There is no built-in API address.  Every person connects their own
#: OpenAI-compatible endpoint, so no company or private gateway is shipped in
#: the repository.  ``https://api.deepseek.com`` is offered only as an optional
#: public example preset.
PUBLIC_BASE = "https://api.deepseek.com"
PUBLIC_MODEL = "deepseek-chat"
PUBLIC_SIGNUP = "https://platform.deepseek.com/sign_up"
PUBLIC_KEYS = "https://platform.deepseek.com/api_keys"

DEFAULT_BASE = ""
DEFAULT_MODEL = PUBLIC_MODEL
MODELS = [
    PUBLIC_MODEL,
    "deepseek-reasoner",
    "gpt-4o-mini",
    "qwen2.5-72b-instruct",
]

#: The company the app belongs to; shown after the user's name.
COMPANY = "SWMotion"

#: QSettings keys.  ``api_key``/``base_url`` are only written when the user
#: ticks "Remember on this PC" — by default a key lives in memory for the
#: session only, so pulling the repository can never reach somebody's account.
SETTING_REMEMBER = "remember_credentials"
SETTING_KEY = "api_key"
SETTING_BASE = "base_url"
SETTING_MODEL = "model"
SETTING_NAME = "user_name"


def load_credentials(settings):
    """Return ``(key, base, remember)`` and wipe stored secrets when not opted in.

    Older versions always saved the key and address.  On the first launch of a
    version that does not, the values are loaded for the current session and
    then removed from disk, so the upgrade does not force a retype but stops the
    persistence immediately.
    """
    remember = bool(settings.value(SETTING_REMEMBER, False, type=bool))
    key = settings.value(SETTING_KEY, "", type=str) or ""
    base = settings.value(SETTING_BASE, "", type=str) or ""
    if not remember and (key or base):
        settings.remove(SETTING_KEY)
        settings.remove(SETTING_BASE)
        settings.sync()
    return key, base, remember


def save_credentials(settings, key: str, base: str, model: str, name: str,
                     remember: bool) -> None:
    """Persist preferences; persist the key/address only with explicit consent."""
    settings.setValue(SETTING_MODEL, model)
    settings.setValue(SETTING_NAME, name)
    settings.setValue(SETTING_REMEMBER, bool(remember))
    if remember:
        settings.setValue(SETTING_KEY, key)
        settings.setValue(SETTING_BASE, base)
    else:
        settings.remove(SETTING_KEY)
        settings.remove(SETTING_BASE)
    settings.sync()


def default_user_name() -> str:
    """Best guess for the operator's name: env override, then the OS account."""
    value = ""
    for key in ("PACKPARSER_USER", "USERNAME", "USER"):
        value = (os.environ.get(key) or "").strip()
        if value:
            break
    if not value:
        return "User"
    if value.islower():
        value = value[:1].upper() + value[1:]
    return value


def signup_url(base: str) -> str:
    """Where to create a key for this address, or an empty string if unknown."""
    value = (base or "").lower()
    if "deepseek.com" in value:
        return PUBLIC_SIGNUP
    return ""


# -- frame conditions -------------------------------------------------------

_OPERATORS = {
    "==": lambda a, b: a == b,
    "=": lambda a, b: a == b,
    "!=": lambda a, b: a != b,
    ">": lambda a, b: a > b,
    ">=": lambda a, b: a >= b,
    "<": lambda a, b: a < b,
    "<=": lambda a, b: a <= b,
}


def field_at(message, path: str):
    """Read ``a.b.0.c`` from a decoded protobuf dict."""
    node = message
    for part in str(path).split("."):
        if isinstance(node, dict):
            node = node.get(part)
        elif isinstance(node, list):
            try:
                node = node[int(part)]
            except (ValueError, IndexError):
                return None
        else:
            return None
        if node is None:
            return None
    return node


def compare(value: float, op: str, target: float) -> bool:
    return _OPERATORS.get(str(op), _OPERATORS["=="])(value, target)


def as_dict(value) -> dict:
    """Accept a dict or a JSON object string from a tool call."""
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError:
            return {}
        return parsed if isinstance(parsed, dict) else {}
    return {}


def match_where(pack, index: int, where: dict | None, tolerance: float = 0.5):
    """Check one frame against a condition dict; return (matched, measured)."""
    if not where:
        return True, {}
    measured: dict = {}
    object_id = where.get("object_id")
    want_class = where.get("class")

    for flag, kind in (("aeb", "AEB"), ("fcw", "FCW"), ("ldw", "LDW")):
        if flag in where:
            active = bool(pack.events_at(index).get(kind))
            measured[kind] = active
            if active != bool(where[flag]):
                return False, measured

    speed_keys = [
        key for key in where if key in (
            "speed_kph", "speed_mps", "speed_kph_min", "speed_kph_max",
            "speed_mps_min", "speed_mps_max",
        )
    ]
    if speed_keys:
        ego = pack.ego_at(index)
        for key in speed_keys:
            base = key.replace("_min", "").replace("_max", "")
            value = float(ego.get(base) or 0.0)
            measured[base] = round(value, 3)
            target = float(where[key])
            if key.endswith("_min") and value < target:
                return False, measured
            if key.endswith("_max") and value > target:
                return False, measured
            if not key.endswith(("_min", "_max")) and abs(value - target) > tolerance:
                return False, measured

    distance_keys = [
        key for key in where
        if key.startswith("distance_") or key == "object_count_min"
    ]
    if distance_keys or object_id is not None or want_class:
        boxes = pack.objects_at(index)
        if object_id is not None:
            boxes = [box for box in boxes if box.object_id == int(object_id)]
        if want_class:
            wanted = str(want_class).lower()
            boxes = [box for box in boxes if wanted in box.type_name.lower()]
        if "object_count_min" in where:
            measured["object_count"] = len(boxes)
            if len(boxes) < int(where["object_count_min"]):
                return False, measured
        if distance_keys:
            if not boxes:
                return False, measured
            nearest = min(boxes, key=lambda box: box.distance)
            distance = nearest.distance
            measured["distance_m"] = round(distance, 3)
            measured["object"] = nearest.label
            if "distance_m" in where and abs(distance - float(where["distance_m"])) > tolerance:
                return False, measured
            if "distance_m_min" in where and distance < float(where["distance_m_min"]):
                return False, measured
            if "distance_m_max" in where and distance > float(where["distance_m_max"]):
                return False, measured

    if "channel" in where:
        name = str(where["channel"])
        path = str(where.get("field") or "")
        message = pack.decode_channel(index, name)
        value = field_at(message, path) if path else message
        try:
            value = float(value)
        except (TypeError, ValueError):
            value = None
        measured[f"{name}.{path}" if path else name] = value
        if value is None:
            return False, measured
        if "value" in where and not compare(
            value, str(where.get("op", "==")), float(where["value"])
        ):
            return False, measured

    return True, measured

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

You can drive the app, and you must do it yourself instead of describing the clicks:
- goto_frame(index=… | time_s=… | event="AEB"|"FCW"|"LDW" | where={…}) jumps the viewer.
  Conditions: {"speed_kph": 20}, {"distance_m": 3}, {"distance_m_max": 5},
  {"object_id": 7, "distance_m": 3}, {"class": "Vehicle", "distance_m_max": 10},
  {"channel": "odometry", "field": "speed", "op": ">", "value": 5}, {"aeb": true},
  {"object_count_min": 2}; keys are ANDed, tolerance defaults to 0.5.
  Needed examples: goto_frame(event="AEB"); goto_frame(where={"speed_kph": 20});
  goto_frame(where={"distance_m": 3}); goto_frame(where={"object_id": 7,
  "distance_m": 3}) -> always follow with a short confirmation of the frame.
  If no frame matches exactly, goto_frame jumps to the closest frame and returns
  "nearest": true with the measured value — say what the value actually was
  (for example “the closest distance in this pack is 4.19 m, frame 270”).
- find_frames returns every match with the measured value and frame time; then use
  goto_frame(index=…). It also accepts event=… and where={…}.
- app_action: camera/can/objects/bev/3d/signals/message/pack/odometry, play, pause, toggle_play,
  select_object/hide_object/show_object with value=<uid from objects_at>,
  show_all_boxes, hide_all_boxes, home, open_export, open_events, open_explain,
  open_code, load_mf4,
  left_channels, left_frames, left_mf4.
- open_path opens a .pack/.mf4/folder in the app; list_packs finds recordings.
- pack_stats and signal_stats calculate count/min/max/mean/median (and the frames of
  the extremes) over a frame or time range.
- export, export_events, export_can, save_frame and save_text write data to disk;
  save_text can write any report/CSV the user asks for.
- can_values returns every decoded pack channel value for a frame (ego speed/yaw,
  objects, lanes, flags); export_can writes those rows to CSV.
- app_action tabs include can for the decoded-values panel.

Project code (optional, only when the user connects a source tree in the Code tab):
- the link is read-only; it can read a local checkout or a GitLab project at any
  branch/tag/commit without checking anything out or cloning credentials;
- code_info, code_versions, code_search, code_read, show_code and code_explain
  expose the trigger/inhibit logic for AEB/FCW/LDW;
- when the user asks to see, show or open a code part, call show_code with the
  repository-relative path and start/end lines (or contains="unique snippet").
  It opens a dedicated code subpage with the full path at the top and the block
  highlighted, so do not dump the whole file into chat;
- use code_explain before answering "why did AEB/FCW/LDW trigger or not trigger?";
  cite the file:line references, the inhibitor conditions and the matched MF4
  signal values at the event window. If no signal matches, say that clearly.

Rules:
- You are also a general assistant: answer any question, even when no pack or MF4 is
  open, using your own knowledge.
- Use tools whenever an answer depends on file contents. app_state, objects_at,
  can_values, pack_channel, signal_value, signal_series and find_signals cover most
  data questions; goto_frame, find_frames and app_action operate the app;
  code_info/code_search/code_read/code_explain inspect the connected source tree;
  export_events, export_can, save_frame, save_text and export write files. Never
  tell the user to click or navigate manually when a tool can do it.
- After you change the view or jump to a frame, say which frame/time it is and why.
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
    {
        "type": "function",
        "function": {
            "name": "goto_frame",
            "description": "Move the viewer to a frame and stop the replay. Use index, time_s, an "
                           "event (first frame where AEB/FCW/LDW is active — MF4-detected "
                           "windows when an MF4 is loaded, otherwise the pack's own flags), "
                           "or a condition: "
                           "where {\"speed_kph\": 20}, {\"distance_m\": 3}, "
                           "{\"object_id\": 7, \"distance_m\": 3}, {\"class\": \"Vehicle\", "
                           "\"distance_m_max\": 5}, {\"channel\": \"odometry\", \"field\": "
                           "\"speed\", \"op\": \">\", \"value\": 5}, {\"aeb\": true}. "
                           "Jumps to the first matching frame; use find_frames to see them all.",
            "parameters": {
                "type": "object",
                "properties": {
                    "index": {"type": "integer"},
                    "time_s": {"type": "number", "description": "pack-relative seconds"},
                    "event": {"type": "string", "enum": ["AEB", "FCW", "LDW"]},
                    "where": {"type": "object", "description": "condition dict, keys ANDed"},
                    "tolerance": {"type": "number", "default": 0.5},
                    "step": {"type": "integer", "default": 0},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "find_frames",
            "description": "Search the whole pack and return the frames that match a condition, with "
                           "the measured values. Same condition keys as goto_frame. Example: "
                           "{\"event\": \"AEB\"} or {\"where\": {\"speed_kph\": 20, \"tolerance\": 1}}. "
                           "count is a page size (default 20); total is how many frames match. "
                           "Event searches report \"source\": \"mf4\" (detected windows, when an "
                           "MF4 is loaded) or \"pack\" (the pack's own flags).",
            "parameters": {
                "type": "object",
                "properties": {
                    "event": {"type": "string", "enum": ["AEB", "FCW", "LDW"]},
                    "where": {"type": "object", "description": "condition dict, keys ANDed"},
                    "tolerance": {"type": "number", "default": 0.5},
                    "start": {"type": "integer", "default": 0},
                    "count": {"type": "integer", "default": 20},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "app_action",
            "description": "Control the app: switch tab (camera, objects, bev, 3d, signals, message, "
                           "pack), left panel tab (left_channels, left_frames, left_mf4), "
                           "play/pause/toggle_play, select_object (value = uid from "
                           "objects_at), clear_selection, hide_object/show_object (value = uid), "
                           "show_all_boxes, hide_all_boxes, home (start screen), open_export, "
                           "open_events, open_explain, open_code, load_mf4 (opens the file picker).",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": [
                            "camera", "objects", "bev", "3d", "signals", "message", "pack",
                            "odometry",
                            "left_channels", "left_frames", "left_mf4",
                            "play", "pause", "toggle_play", "select_object",
                            "clear_selection", "hide_object", "show_object",
                            "show_all_boxes", "hide_all_boxes", "home", "open_export",
                            "open_events", "open_explain", "open_code", "load_mf4",
                        ],
                    },
                    "value": {"description": "uid for select_object/hide_object/show_object"},
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "open_path",
            "description": "Open a .pack or .mf4 file, or a folder of packs, in the app.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "absolute file or folder path"},
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_packs",
            "description": "List the .pack files in a directory (default: the open pack's folder).",
            "parameters": {
                "type": "object",
                "properties": {
                    "directory": {"type": "string"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "pack_stats",
            "description": "Calculate statistics over a frame range from the pack: count, min, max, "
                           "mean, median and the frames of the extremes. metric: speed_kph, "
                           "speed_mps, distance_m (nearest object, optional object_id/class), "
                           "object_count, or channel with field (e.g. channel odometry, field "
                           "speed). Answers “what was the maximum speed”, “when was the car "
                           "closest”, “how long was AEB active” (use find_frames for events).",
            "parameters": {
                "type": "object",
                "properties": {
                    "metric": {
                        "type": "string",
                        "enum": ["speed_kph", "speed_mps", "distance_m", "object_count", "channel"],
                    },
                    "channel": {"type": "string"},
                    "field": {"type": "string"},
                    "start": {"type": "integer", "default": 0},
                    "end": {"type": "integer", "description": "inclusive, default last frame"},
                    "object_id": {"type": "integer"},
                    "class": {"type": "string"},
                },
                "required": ["metric"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "signal_stats",
            "description": "Statistics for one MF4 signal over a time window: count, min, max, mean, "
                           "median and the times of the extremes. Needs an MF4.",
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "start": {"type": "number", "default": 0},
                    "end": {"type": "number", "description": "default: end of recording"},
                },
                "required": ["name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "can_values",
            "description": "Every decoded pack channel value at a frame, flattened "
                           "to channel/field/value rows. Includes ego speed and yaw.",
            "parameters": {
                "type": "object",
                "properties": {
                    "frame": {"type": "integer"},
                    "query": {"type": "string"},
                    "limit": {"type": "integer", "default": 400},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "export_can",
            "description": "Write the decoded pack CAN/ego values for one frame to "
                           "CSV (channel, field, value). Optional channels/query filter.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "frame": {"type": "integer"},
                    "channels": {"type": "array", "items": {"type": "string"}},
                    "query": {"type": "string"},
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "save_text",
            "description": "Write a text, CSV or Markdown file (report, table, notes) to disk and "
                           "return its path. Creates parent folders.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "text": {"type": "string"},
                },
                "required": ["path", "text"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "auto_align",
            "description": "Cross-correlate the pack ego-speed profile with the MF4 speed to find "
                           "the clock offset. Returns offset, confidence and method; optionally apply it.",
            "parameters": {
                "type": "object",
                "properties": {
                    "apply": {"type": "boolean", "description": "Apply the offset in the viewer"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "derived_signal",
            "description": "Evaluate a safe arithmetic expression over MF4 channels, for example "
                           "'speed_mps * 3.6' with variables {'speed_mps': '<channel>'}. Returns t/v.",
            "parameters": {
                "type": "object",
                "properties": {
                    "expression": {"type": "string"},
                    "variables": {
                        "type": "object",
                        "additionalProperties": {"type": "string"},
                        "description": "Expression variable -> MF4 channel name",
                    },
                    "start": {"type": "number"},
                    "end": {"type": "number"},
                    "step": {"type": "number"},
                    "limit": {"type": "integer"},
                },
                "required": ["expression"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "export_html_report",
            "description": "Write a self-contained HTML report of the detected event windows "
                           "(explanation, objects, decision signal, embedded frames).",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "max_images": {"type": "integer"},
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "batch_detect",
            "description": "Detect AEB/FCW/LDW windows for every .pack in a folder and optionally "
                           "write a CSV summary. Uses one MF4 if given, else pack flags.",
            "parameters": {
                "type": "object",
                "properties": {
                    "folder": {"type": "string"},
                    "out_csv": {"type": "string"},
                    "mf4": {"type": "string"},
                    "kinds": {"type": "array", "items": {"type": "string"}},
                    "limit": {"type": "integer"},
                    "auto_align": {"type": "boolean"},
                },
                "required": ["folder"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "save_view",
            "description": "Save the current pack/MF4/offset/frame/tabs/compare/favourites as a "
                           "shareable JSON session file.",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string"}},
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "load_view",
            "description": "Open a view/session JSON file saved by save_view.",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string"}},
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "signal_crossings",
            "description": "Times where an MF4 signal crosses a target value (linearly interpolated).",
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "target": {"type": "number"},
                    "start": {"type": "number"},
                    "end": {"type": "number"},
                    "limit": {"type": "integer"},
                },
                "required": ["name", "target"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "explain_event",
            "description": "Explain why one event window was flagged: decision signal, ego speed, "
                           "nearest object, lane margins and reviewer note.",
            "parameters": {
                "type": "object",
                "properties": {
                    "kind": {"type": "string"},
                    "start": {"type": "number"},
                    "event_index": {"type": "integer"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "code_info",
            "description": "Describe the connected project source link: root, version/ref, "
                           "commit and whether it is a git repository.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "code_versions",
            "description": "List selectable code versions (working tree, branches, tags "
                           "and recent commits) of the connected local or GitLab project.",
            "parameters": {
                "type": "object",
                "properties": {"limit": {"type": "integer", "default": 80}},
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "code_search",
            "description": "Search the connected source version for text or a regular "
                           "expression (for example AEB trigger, inhibit, ttc, ldw).",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                    "regex": {"type": "boolean", "default": False},
                    "limit": {"type": "integer", "default": 40},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "code_read",
            "description": "Read a repository-relative source file at the connected version.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "max_chars": {"type": "integer", "default": 20000},
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "show_code",
            "description": "Open a dedicated code subpage for a repository file. "
                           "Use this when the user says show me / open / display a code "
                           "part. The subpage shows the full path at the top and "
                           "highlights start..end (1-based).",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "start": {"type": "integer"},
                    "end": {"type": "integer"},
                    "contains": {"type": "string",
                                 "description": "Unique snippet to locate when line "
                                                "numbers are unknown."},
                    "note": {"type": "string"},
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "code_explain",
            "description": "Code-aware explanation: find AEB/FCW/LDW trigger and inhibit "
                           "references in the connected source version, map identifiers to "
                           "MF4 signals and compare their values in a time window.",
            "parameters": {
                "type": "object",
                "properties": {
                    "kind": {"type": "string", "enum": ["AEB", "FCW", "LDW"]},
                    "start": {"type": "number"},
                    "end": {"type": "number"},
                    "limit": {"type": "integer", "default": 10},
                },
                "required": ["kind"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "stop_distance",
            "description": "Pack-native stop analysis: stops after motion, nearest "
                           "forward target, centre/edge distance in cm and likely contact.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "compare_packs",
            "description": "Compare two .pack files: frames, speed, yaw, object counts and event "
                           "windows. Returns a metric table and speed series.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path_a": {"type": "string"},
                    "path_b": {"type": "string"},
                },
                "required": ["path_a", "path_b"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "join_signals",
            "description": "One row per pack frame with pack speed/yaw plus selected MF4 signals "
                           "sampled at offset + frame time.",
            "parameters": {
                "type": "object",
                "properties": {
                    "signals": {"type": "array", "items": {"type": "string"}},
                    "start": {"type": "integer"},
                    "end": {"type": "integer"},
                    "limit": {"type": "integer"},
                },
                "required": ["signals"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "review_event",
            "description": "Mark an event window reviewed/not reviewed and store an optional note "
                           "in <pack>.review.json.",
            "parameters": {
                "type": "object",
                "properties": {
                    "kind": {"type": "string"},
                    "start": {"type": "number"},
                    "end": {"type": "number"},
                    "reviewed": {"type": "boolean"},
                    "note": {"type": "string"},
                },
                "required": ["kind", "start", "end", "reviewed"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "track_history",
            "description": "Track history and age of one object uid: previous positions in the "
                           "current ego frame over the last seconds.",
            "parameters": {
                "type": "object",
                "properties": {
                    "uid": {"type": "integer"},
                    "frame": {"type": "integer"},
                    "seconds": {"type": "number"},
                },
                "required": ["uid"],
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
        self.code = None
        self.offset: float = 0.0
        self.current_frame: int = 0
        self.on_show_frame = None
        self.on_set_offset = None
        self.on_show_event = None
        self.on_event_frames = None
        self.on_open_path = None
        self.on_action = None
        self.on_show_code = None

    def _current_time(self):
        pack = self.pack
        if pack is None:
            return None
        times = pack.frame_times()
        index = self.current_frame
        if 0 <= index < len(times) and times[index] is not None:
            return self.offset + times[index]
        return None

    # -- navigation helpers -------------------------------------------------

    def _show(self, index: int) -> int:
        if self.pack is None:
            return 0
        index = max(0, min(len(self.pack.frames) - 1, int(index)))
        if self.on_show_frame is not None:
            self.on_show_frame(index)
        self.current_frame = index
        return index

    def _nearest_frame(self, seconds: float) -> int:
        best, best_delta = 0, None
        for index, frame_time in enumerate(self.pack.frame_times()):
            if frame_time is None:
                continue
            delta = abs(float(frame_time) - seconds)
            if best_delta is None or delta < best_delta:
                best, best_delta = index, delta
        return best

    def _matches(
        self,
        where: dict,
        tolerance: float = 0.5,
        start: int = 0,
        limit: int = 20,
        event: str | None = None,
        event_frames: set[int] | None = None,
    ) -> list[dict]:
        pack = self.pack
        times = pack.frame_times()
        out: list[dict] = []
        for index in range(max(0, start), len(pack.frames)):
            if event:
                if event_frames is not None:
                    if index not in event_frames:
                        continue
                elif not pack.events_at(index).get(event):
                    continue
            matched, measured = match_where(pack, index, where, tolerance)
            if not matched:
                continue
            frame_time = times[index] if index < len(times) else None
            out.append({
                "frame": index,
                "time_s": None if frame_time is None else round(float(frame_time), 3),
                **measured,
            })
            if len(out) >= max(1, limit):
                break
        return out

    def _first_match(self, where: dict, tolerance: float = 0.5):
        pack = self.pack
        times = pack.frame_times()
        for index in range(len(pack.frames)):
            matched, measured = match_where(pack, index, where, tolerance)
            if matched:
                frame_time = times[index] if index < len(times) else None
                return index, {
                    "frame": index,
                    "time_s": None if frame_time is None else round(float(frame_time), 3),
                    **measured,
                }
        return None, {}

    def _closest(self, where: dict):
        """Nearest frame for a single exact-value condition (3 m may never occur)."""
        if not where:
            return None, {}
        scalar = [
            key for key in ("speed_kph", "speed_mps", "distance_m") if key in where
        ]
        channel = "channel" in where and where.get("value") is not None
        if len(scalar) > 1 or (scalar and channel):
            return None, {}
        metric = scalar[0] if scalar else None
        if metric is None and not channel:
            return None, {}
        if channel and str(where.get("op", "==")) not in ("==", "="):
            return None, {}
        target = float(where[metric] if metric else where["value"])
        object_id, want_class = where.get("object_id"), where.get("class")
        best = None
        for index in range(len(self.pack.frames)):
            if metric == "distance_m":
                boxes = self.pack.objects_at(index)
                if object_id is not None:
                    boxes = [b for b in boxes if b.object_id == int(object_id)]
                if want_class:
                    wanted = str(want_class).lower()
                    boxes = [b for b in boxes if wanted in b.type_name.lower()]
                distances = [b.distance for b in boxes]
                value = min(distances) if distances else None
            elif metric is not None:
                value = self.pack.ego_at(index).get(metric)
            else:
                name = str(where["channel"])
                field = str(where.get("field") or "")
                decoded = self.pack.decode_channel(index, name)
                value = field_at(decoded, field) if field else decoded
            try:
                value = float(value)
            except (TypeError, ValueError):
                continue
            deviation = abs(value - target)
            if best is None or deviation < best[1]:
                best = (index, deviation, value)
        if best is None:
            return None, {}
        index, deviation, value = best
        times = self.pack.frame_times()
        found = {
            "frame": index,
            "time_s": None if times[index] is None else round(float(times[index]), 3),
            "nearest": True,
            "note": "no exact match in this pack; this is the closest frame",
            "deviation": round(deviation, 3),
        }
        if metric is not None:
            found[metric] = round(value, 3)
        else:
            found["value"] = round(value, 3)
        return index, found

    def can_rows(self, index: int) -> list[tuple[str, str, str]]:
        """Flatten one frame's decoded channels into channel/field/value rows."""
        rows: list[tuple[str, str, str]] = []
        if self.pack is None:
            return rows
        index = max(0, min(len(self.pack.frames) - 1, int(index)))
        ego = self.pack.ego_at(index) or {}
        for key in ("speed_kph", "speed_mps", "yaw", "yaw_rate", "ax", "ay", "x", "y"):
            if key in ego:
                rows.append(("ego", key, channel_data.format_scalar(ego[key])))
        channels = self.pack.channels_at(index)
        for name in sorted(channels):
            decoded = self.pack.decode_channel(index, name)
            if decoded:
                for field, value in channel_data.flatten_values(decoded):
                    rows.append((name, field, value))
            else:
                rows.append((name, "<undecoded>", f"{len(channels[name].payload)} bytes"))
        return rows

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
            if name == "can_values":
                if pack is None:
                    return "no pack open"
                idx = int(args.get("frame", self.current_frame))
                idx = max(0, min(len(pack.frames) - 1, idx))
                rows = self.can_rows(idx)
                query = str(args.get("query", "")).strip().lower()
                if query:
                    rows = [r for r in rows if query in " ".join(r).lower()]
                limit = max(1, int(args.get("limit", 400)))
                return json.dumps({
                    "frame": idx,
                    "rows": len(rows),
                    "truncated": len(rows) > limit,
                    "values": [
                        {"channel": channel, "field": field, "value": value}
                        for channel, field, value in rows[:limit]
                    ],
                }, indent=2)
            if name == "export_can":
                if pack is None:
                    return "no pack open"
                import csv
                from pathlib import Path as _Path

                idx = int(args.get("frame", self.current_frame))
                idx = max(0, min(len(pack.frames) - 1, idx))
                rows = self.can_rows(idx)
                wanted = args.get("channels")
                if wanted:
                    keep = {str(item) for item in wanted}
                    rows = [row for row in rows if row[0] in keep]
                query = str(args.get("query", "")).strip().lower()
                if query:
                    rows = [row for row in rows if query in " ".join(row).lower()]
                path = _Path(str(args["path"])).expanduser()
                path.parent.mkdir(parents=True, exist_ok=True)
                with open(path, "w", encoding="utf-8", newline="") as handle:
                    writer = csv.writer(handle)
                    writer.writerow(["channel", "field", "value"])
                    writer.writerows(rows)
                return json.dumps({
                    "path": str(path),
                    "frame": idx,
                    "rows": len(rows),
                    "bytes": path.stat().st_size,
                })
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
                idx = self._show(int(args["index"]))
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
                from ..align import frame_at_time

                frames = [
                    frame_at_time(pack, event.start - self.offset)
                    for event in windows[kind]
                ]
                frames = [f for f in frames if f is not None]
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
            if name == "goto_frame":
                if pack is None:
                    return "no pack open"
                total = len(pack.frames)
                detail: dict = {}
                if args.get("index") is not None:
                    target = int(args["index"])
                    detail["index"] = target
                elif args.get("time_s") is not None:
                    target = self._nearest_frame(float(args["time_s"]))
                    detail["time_s"] = float(args["time_s"])
                elif args.get("event"):
                    kind = str(args["event"]).upper()
                    frames: list[int] = []
                    source = "pack"
                    if self.mf4 is not None and self.on_event_frames is not None:
                        frames = list(self.on_event_frames(kind))   # MF4 is the authority
                        source = "mf4"
                    if not frames:
                        frames = [
                            index for index in range(total)
                            if pack.events_at(index).get(kind)
                        ]
                        source = "pack"
                    if not frames:
                        return f"no {kind} event in this pack"
                    target = frames[0]
                    detail.update({
                        "kind": kind, "source": source, "event_total": len(frames),
                    })
                elif as_dict(args.get("where")):
                    where = as_dict(args["where"])
                    tolerance = float(args.get("tolerance", 0.5))
                    target, found = self._first_match(where, tolerance)
                    if target is None:
                        target, found = self._closest(where)
                        if target is None:
                            return json.dumps({"found": False, "where": where})
                    detail.update({"where": where, **found})
                else:
                    return "give index, time_s, event or where"
                target = self._show(int(target) + int(args.get("step") or 0))
                detail.update({"shown": target, "of": total})
                return json.dumps(detail, default=str)
            if name == "find_frames":
                if pack is None:
                    return "no pack open"
                where = as_dict(args.get("where"))
                event = str(args.get("event") or "").upper() or None
                if event not in (None, "AEB", "FCW", "LDW"):
                    return f"unknown event {event}"
                if not where and not event:
                    return "give where and/or event"
                event_frames = None
                source = None
                if event:
                    if self.mf4 is not None and self.on_event_frames is not None:
                        event_frames = set(self.on_event_frames(event))
                        source = "mf4"
                    if not event_frames:
                        event_frames = None
                        source = "pack"
                matches = self._matches(
                    where, float(args.get("tolerance", 0.5)),
                    int(args.get("start", 0)), len(pack.frames), event,
                    event_frames,
                )
                limit = max(1, int(args.get("count", 20)))
                frames = matches[:limit]
                payload = {
                    "count": len(frames),
                    "total": len(matches),
                    "truncated": len(matches) > len(frames),
                    "of": len(pack.frames),
                    "frames": frames,
                }
                if source:
                    payload["source"] = source
                return json.dumps(payload, indent=2, default=str)
            if name == "app_action":
                action = str(args.get("action", "")).strip()
                if not action:
                    return "give an action"
                if self.on_action is None:
                    return "app control is not available"
                return str(self.on_action(action, args.get("value")))
            if name == "open_path":
                if self.on_open_path is None:
                    return "opening files is not available"
                return str(self.on_open_path(str(args["path"])))
            if name == "list_packs":
                from pathlib import Path as _Path

                if args.get("directory"):
                    folder = _Path(str(args["directory"])).expanduser()
                elif pack is not None:
                    folder = pack.path.parent
                else:
                    folder = _Path.cwd()
                if not folder.is_dir():
                    return f"not a folder: {folder}"
                packs = sorted(folder.glob("*.pack"))
                return json.dumps({
                    "directory": str(folder),
                    "count": len(packs),
                    "packs": [
                        {"name": p.name, "mb": round(p.stat().st_size / 1048576, 1)}
                        for p in packs[:200]
                    ],
                }, indent=2)
            if name == "pack_stats":
                if pack is None:
                    return "no pack open"
                metric = str(args["metric"])
                start = max(0, int(args.get("start", 0)))
                end = min(len(pack.frames) - 1, int(args.get("end", len(pack.frames) - 1)))
                object_id, want_class = args.get("object_id"), args.get("class")
                values: list[tuple[int, float]] = []
                for index in range(start, end + 1):
                    if metric in ("speed_kph", "speed_mps"):
                        value = pack.ego_at(index).get(metric)
                    elif metric == "distance_m":
                        boxes = pack.objects_at(index)
                        if object_id is not None:
                            boxes = [b for b in boxes if b.object_id == int(object_id)]
                        if want_class:
                            wanted = str(want_class).lower()
                            boxes = [b for b in boxes if wanted in b.type_name.lower()]
                        distances = [b.distance for b in boxes]
                        value = min(distances) if distances else None
                    elif metric == "object_count":
                        value = len(pack.objects_at(index))
                    elif metric == "channel":
                        decoded = pack.decode_channel(index, str(args.get("channel", "")))
                        value = field_at(decoded, str(args.get("field") or ""))
                    else:
                        return f"unknown metric {metric}"
                    try:
                        values.append((index, float(value)))
                    except (TypeError, ValueError):
                        continue
                if not values:
                    return "no numeric samples in that frame range"
                numbers = [value for _, value in values]
                ordered = sorted(numbers)
                count = len(numbers)
                middle = count // 2
                median = (
                    ordered[middle] if count % 2
                    else (ordered[middle - 1] + ordered[middle]) / 2
                )
                low_frame, low = min(values, key=lambda item: item[1])
                high_frame, high = max(values, key=lambda item: item[1])
                return json.dumps({
                    "metric": metric, "start": start, "end": end, "count": count,
                    "min": round(low, 3) + 0.0, "min_frame": low_frame,
                    "max": round(high, 3) + 0.0, "max_frame": high_frame,
                    "mean": round(sum(numbers) / count, 3) + 0.0,
                    "median": round(median, 3) + 0.0,
                }, indent=2)
            if name == "signal_stats":
                if mf4 is None:
                    return "no MF4 loaded"
                signal_name = str(args["name"])
                times, samples = mf4.signal(signal_name)
                if times is None:
                    return f"signal not found: {signal_name}"
                start = float(args.get("start", 0.0))
                end = float(args.get("end", mf4.duration()))
                pairs: list[tuple[float, float]] = []
                for stamp, value in zip(times, samples):
                    try:
                        stamp = float(stamp)
                        value = float(value)
                    except (TypeError, ValueError):
                        continue
                    if start <= stamp <= end:
                        pairs.append((stamp, value))
                if not pairs:
                    return "no numeric samples in that window"
                numbers = [value for _, value in pairs]
                ordered = sorted(numbers)
                count = len(numbers)
                middle = count // 2
                median = (
                    ordered[middle] if count % 2
                    else (ordered[middle - 1] + ordered[middle]) / 2
                )
                low_time, low = min(pairs, key=lambda item: item[1])
                high_time, high = max(pairs, key=lambda item: item[1])
                return json.dumps({
                    "signal": signal_name, "unit": mf4.unit(signal_name),
                    "start": round(start, 3), "end": round(end, 3), "count": count,
                    "min": round(low, 4) + 0.0, "min_time": round(low_time, 3),
                    "max": round(high, 4) + 0.0, "max_time": round(high_time, 3),
                    "mean": round(sum(numbers) / count, 4) + 0.0,
                    "median": round(median, 4) + 0.0,
                }, indent=2)
            if name == "save_text":
                from pathlib import Path as _Path

                path = _Path(str(args["path"])).expanduser()
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(str(args["text"]), encoding="utf-8")
                return json.dumps({"path": str(path), "bytes": path.stat().st_size})
            if name == "auto_align":
                if pack is None or mf4 is None:
                    return "open a pack and load an MF4 first"
                from ..align import auto_align as run_align

                result = run_align(pack, mf4)
                if args.get("apply") and result.get("ok") and self.on_set_offset is not None:
                    self.on_set_offset(float(result.get("offset", 0.0)))
                    result["applied"] = True
                return json.dumps(result, indent=2)
            if name == "derived_signal":
                if mf4 is None:
                    return "no MF4 loaded"
                from ..derived import derived_series

                result = derived_series(
                    mf4,
                    str(args["expression"]),
                    args.get("variables") or {},
                    start=float(args.get("start", 0.0)),
                    end=args.get("end"),
                    step=float(args.get("step", 0.05)),
                    limit=int(args.get("limit", 2000)),
                )
                return json.dumps(result, indent=2)
            if name == "export_html_report":
                if pack is None:
                    return "no pack open"
                from ..report import export_html_report as write_report
                from ..session import load_reviews

                events = mf4.detect_events() if mf4 is not None else []
                result = write_report(
                    pack, mf4, events, str(args["path"]),
                    offset=self.offset,
                    reviews=load_reviews(pack.path),
                    max_images=int(args.get("max_images", 2)),
                )
                return json.dumps(result, indent=2)
            if name == "batch_detect":
                from ..batch import batch_detect as run_batch
                from ..mf4 import MdfRecording

                folder = str(args["folder"])
                mdf = mf4
                owned = None
                if args.get("mf4"):
                    if mf4 is None or str(mf4.path) != str(args["mf4"]):
                        owned = MdfRecording(str(args["mf4"]))
                        mdf = owned
                try:
                    result = run_batch(
                        folder,
                        mdf,
                        kinds=args.get("kinds") or ("AEB", "FCW", "LDW"),
                        out_csv=args.get("out_csv"),
                        limit=int(args.get("limit", 100)),
                        offset=self.offset,
                        auto_align_mf4=bool(args.get("auto_align", False)),
                    )
                finally:
                    if owned is not None:
                        owned.close()
                return json.dumps(result, indent=2)
            if name == "save_view":
                if self.on_action is None:
                    return "no UI context"
                return self.on_action("save_view", str(args["path"]))
            if name == "load_view":
                if self.on_action is None:
                    return "no UI context"
                return self.on_action("load_view", str(args["path"]))
            if name == "signal_crossings":
                if mf4 is None:
                    return "no MF4 loaded"
                from ..signal_tools import crossings

                signal_name = str(args["name"])
                ts, samples = mf4.signal(signal_name)
                if ts is None:
                    return f"signal not found: {signal_name}"
                entries = crossings(
                    ts, samples, float(args["target"]),
                    start=args.get("start"), end=args.get("end"),
                    limit=int(args.get("limit", 100)),
                )
                return json.dumps({"signal": signal_name, "target": args["target"],
                                   "crossings": entries}, indent=2)
            if name == "code_info":
                if self.code is None:
                    return "no project code connected; use the Code tab first"
                out = self.code.to_dict()
                out["versions"] = [v.to_dict() for v in self.code.versions(30)]
                return json.dumps(out, indent=2)
            if name == "code_versions":
                if self.code is None:
                    return "no project code connected; use the Code tab first"
                limit = max(1, min(250, int(args.get("limit", 80))))
                return json.dumps(
                    [v.to_dict() for v in self.code.versions(limit)], indent=2
                )
            if name == "code_search":
                if self.code is None:
                    return "no project code connected; use the Code tab first"
                hits = self.code.search(
                    str(args["query"]),
                    limit=int(args.get("limit", 40)),
                    regex=bool(args.get("regex", False)),
                )
                return json.dumps([hit.to_dict() for hit in hits], indent=2)
            if name == "code_read":
                if self.code is None:
                    return "no project code connected; use the Code tab first"
                text = self.code.read_file(
                    str(args["path"]), max_chars=int(args.get("max_chars", 20000))
                )
                return text
            if name == "show_code":
                if self.code is None:
                    return "no project code connected; use the Code tab first"
                if self.on_show_code is None:
                    return "the code subpage is not available in this window"
                path = str(args.get("path", "")).strip()
                if not path:
                    return "show_code needs a repository-relative path"
                text = self.code.read_file(path, max_chars=2_500_000)
                start = args.get("start")
                end = args.get("end")
                needle = str(args.get("contains") or "").strip()
                if needle:
                    position = text.find(needle)
                    if position < 0:
                        return f"could not find that snippet in {path}"
                    first = text.count("\n", 0, position) + 1
                    last = first + needle.count("\n")
                    start = first
                    end = last
                note = str(args.get("note") or "")
                return str(self.on_show_code(path, text, start, end, note))
            if name == "code_explain":
                if self.code is None:
                    return "no project code connected; use the Code tab first"
                result = self.code.evidence(
                    str(args["kind"]),
                    mf4,
                    start=args.get("start"),
                    end=args.get("end"),
                    limit=int(args.get("limit", 10)),
                )
                return json.dumps(result, indent=2)
            if name == "stop_distance":
                if pack is None:
                    return "no pack open"
                return json.dumps(pack.stop_distance(), indent=2)
            if name == "explain_event":
                from ..explain import explain_event as explain
                from ..session import load_reviews

                events = []
                if mf4 is not None:
                    events = list(mf4.detect_events())
                if not events and pack is not None:
                    from types import SimpleNamespace
                    from ..align import pack_event_windows

                    for kind in ("AEB", "FCW", "LDW"):
                        for start, end, samples in pack_event_windows(pack, kind):
                            events.append(SimpleNamespace(
                                kind=kind, start=start, end=end,
                                source="pack flags", samples=samples,
                            ))
                if not events:
                    return "no event windows available"
                chosen = None
                if args.get("event_index") is not None:
                    index = int(args["event_index"])
                    if 0 <= index < len(events):
                        chosen = events[index]
                if chosen is None:
                    kind = str(args.get("kind", "")).upper()
                    start = args.get("start")
                    for event in events:
                        if kind and event.kind.upper() != kind:
                            continue
                        if start is not None and abs(float(event.start) - float(start)) > 0.05:
                            continue
                        chosen = event
                        break
                if chosen is None:
                    return "no matching event window"
                reviews = load_reviews(pack.path) if pack is not None else {}
                result = explain(
                    pack, mf4, chosen, self.offset, reviews, self.code
                )
                return json.dumps(result, indent=2)
            if name == "compare_packs":
                from ..compare import compare_packs as run_compare

                a = open_pack(str(args["path_a"]))
                b = open_pack(str(args["path_b"]))
                result = run_compare(a, b)
                return json.dumps(result, indent=2)
            if name == "join_signals":
                if pack is None:
                    return "no pack open"
                from ..joined import join_table

                frames = None
                start = args.get("start")
                end = args.get("end")
                if start is not None or end is not None:
                    count = len(pack.frames)
                    first = max(0, int(start or 0))
                    last = min(count - 1, int(end if end is not None else count - 1))
                    frames = list(range(first, last + 1))
                result = join_table(
                    pack, mf4, self.offset,
                    [str(name_) for name_ in (args.get("signals") or [])],
                    frames=frames,
                    limit=int(args.get("limit", 200)),
                )
                return json.dumps(result, indent=2)
            if name == "review_event":
                if pack is None:
                    return "no pack open"
                from datetime import datetime
                from types import SimpleNamespace
                from ..session import load_reviews, review_key, save_reviews

                event = SimpleNamespace(
                    kind=str(args["kind"]).upper(),
                    start=float(args["start"]),
                    end=float(args["end"]),
                )
                reviews = load_reviews(pack.path)
                key = review_key(event)
                entry = dict(reviews.get(key, {}))
                entry.update({
                    "reviewed": bool(args["reviewed"]),
                    "note": str(args.get("note", "") or ""),
                    "kind": event.kind,
                    "start": event.start,
                    "end": event.end,
                    "updated": datetime.now().isoformat(timespec="seconds"),
                })
                if not entry["reviewed"] and not entry["note"]:
                    reviews.pop(key, None)
                else:
                    reviews[key] = entry
                save_reviews(pack.path, reviews)
                if self.on_action is not None:
                    self.on_action("reviews_changed", reviews)
                return json.dumps({"key": key, "reviewed": bool(args["reviewed"]),
                                   "note": entry["note"]}, indent=2)
            if name == "track_history":
                if pack is None:
                    return "no pack open"
                from ..tracks import TrackIndex

                uid = int(args["uid"])
                index = int(args.get("frame", self.current_frame))
                seconds = float(args.get("seconds", 3.0))
                tracks = TrackIndex(pack)
                history = tracks.history(index, seconds)
                points = history.get(uid, [])
                return json.dumps({
                    "uid": uid,
                    "frame": index,
                    "age_s": tracks.age_seconds(index, uid),
                    "history": points,
                }, indent=2)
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
    # Deliberately no fallback address: the user must enter their own endpoint.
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


class NonJsonResponse(Exception):
    """The server answered 200 but with a web page instead of API JSON."""


def _request(url: str, key: str, payload: dict | None = None, timeout: int = 30):
    headers = {"Content-Type": "application/json"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(url, data=data, headers=headers,
                                 method="POST" if data else "GET")
    with _opener().open(req, timeout=timeout) as resp:
        body = resp.read().decode("utf-8", "replace")
    try:
        return json.loads(body)
    except json.JSONDecodeError as exc:
        head = body.lstrip()[:200].lower()
        if head.startswith("<!doctype") or "<html" in head:
            raise NonJsonResponse(
                f"{url} answered with a web page, not the API. "
                "Check the address (the API usually ends in /v1)."
            ) from exc
        raise NonJsonResponse(
            f"{url} answered with something that is not JSON."
        ) from exc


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
        except NonJsonResponse as exc:
            last = str(exc)
            continue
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
        saved_key, saved_base, remember = load_credentials(self.settings)
        self.context = AgentContext()
        self._status_kind = "hint"
        self._status_text = ""
        self.connected = False

        title = QLabel("Agent")
        title.setObjectName("sectionTitle")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.model_box = QComboBox()
        self.model_box.setEditable(True)
        self.model_box.addItems(MODELS)
        self.model_box.setCurrentText(
            self.settings.value(SETTING_MODEL, DEFAULT_MODEL, type=str)
        )
        self.model_box.setMinimumWidth(170)

        # identity row: state dot + "Hello <name>@SWMotion"
        self.dot = QLabel()
        self.dot.setFixedSize(10, 10)
        self.dot.setToolTip("connection state")
        self.hello = QLabel("Not connected")
        self.hello.setStyleSheet("font-weight: 600; color: #9aa2ad;")
        self.hello.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred
        )
        identity = QHBoxLayout()
        identity.setContentsMargins(0, 0, 0, 0)
        identity.setSpacing(8)
        identity.addWidget(self.dot)
        identity.addWidget(self.hello, 1)

        self.status = QLabel("")
        self.status.setObjectName("muted")
        self.status.setWordWrap(True)

        self.base_edit = QLineEdit(saved_base)
        self.base_edit.setPlaceholderText(
            "your OpenAI-compatible API base, e.g. https://api.deepseek.com"
        )
        self.base_edit.setToolTip(
            "Your own API base address (usually ending in /v1). No address is "
            "built into the app; it is not saved unless you tick “Remember on "
            "this PC”."
        )
        self.key_edit = QLineEdit()
        self.key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.key_edit.setPlaceholderText("your personal API key (sk-...)")
        self.key_edit.setClearButtonEnabled(True)
        self.key_edit.setToolTip(
            "Your own key. It stays in memory for this session; tick “Remember on "
            "this PC” if you want it stored for next time."
        )
        self.key_edit.setText(saved_key or os.environ.get("DEEPSEEK_API_KEY", ""))
        self.name_edit = QLineEdit(
            self.settings.value(SETTING_NAME, default_user_name(), type=str)
        )
        self.name_edit.setPlaceholderText("your name")
        self.name_edit.setToolTip("Shown as “Hello <name>@SWMotion” once connected.")
        self.name_edit.textChanged.connect(self._refresh_identity)

        self.btn_show = QPushButton("Show")
        self.btn_show.setCheckable(True)
        self.btn_show.setFixedWidth(58)
        self.btn_show.setToolTip("Reveal or hide the key text")
        self.btn_show.toggled.connect(self._toggle_key_visible)

        self.btn_settings = QPushButton("Change")
        self.btn_settings.setFixedWidth(64)
        self.btn_settings.setVisible(False)
        self.btn_settings.setToolTip("Show the connection form again")
        self.btn_settings.clicked.connect(self._toggle_form)
        identity.addWidget(self.btn_settings)

        key_row = QHBoxLayout()
        key_row.setContentsMargins(0, 0, 0, 0)
        key_row.setSpacing(6)
        key_row.addWidget(self.key_edit, 1)
        key_row.addWidget(self.btn_show)

        self.btn_public = QPushButton("DeepSeek example")
        self.btn_public.setToolTip(
            "Optional public example: fill https://api.deepseek.com and deepseek-chat"
        )
        self.btn_public.clicked.connect(lambda: self._preset(PUBLIC_BASE, PUBLIC_MODEL))
        self.btn_get_key = QPushButton("Provider key page")
        self.btn_get_key.setToolTip(
            "Open the provider's key page for the current address when known"
        )
        self.btn_get_key.clicked.connect(self._get_key)
        self.btn_forget = QPushButton("Forget key")
        self.btn_forget.setToolTip("Remove this key from this Windows account")
        self.btn_forget.clicked.connect(self._forget_key)
        self.btn_connect = QPushButton("Connect")
        self.btn_connect.setObjectName("primary")
        self.btn_connect.setToolTip(
            "Verify the address, key and model, then start the assistant"
        )
        self.btn_connect.clicked.connect(self.connect_agent)
        self.base_edit.returnPressed.connect(self.connect_agent)
        self.key_edit.returnPressed.connect(self.connect_agent)

        preset_row = QHBoxLayout()
        preset_row.setContentsMargins(0, 0, 0, 0)
        preset_row.setSpacing(6)
        preset_row.addWidget(self.btn_public)
        preset_row.addWidget(self.btn_get_key)
        preset_row.addStretch(1)

        action_row = QHBoxLayout()
        action_row.setContentsMargins(0, 0, 0, 0)
        action_row.setSpacing(6)
        action_row.addWidget(self.btn_forget)
        action_row.addStretch(1)
        action_row.addWidget(self.btn_connect)

        form = QFormLayout()
        form.setContentsMargins(0, 0, 0, 0)
        form.setSpacing(5)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        form.addRow("address", self.base_edit)
        form.addRow("key", key_row)
        form.addRow("name", self.name_edit)
        form.addRow("model", self.model_box)
        self.remember_box = QCheckBox("Remember key on this PC")
        self.remember_box.setToolTip(
            "Off by default. When off, the key and address stay in memory for this "
            "session only and are erased when the app closes."
        )
        self.remember_box.setChecked(remember)
        self.remember_box.toggled.connect(self._remember_toggled)
        form.addRow("privacy", self.remember_box)

        form_box = QWidget()
        form_lay = QVBoxLayout(form_box)
        form_lay.setContentsMargins(0, 0, 0, 0)
        form_lay.setSpacing(6)
        form_lay.addLayout(form)
        form_lay.addLayout(preset_row)
        form_lay.addLayout(action_row)
        self.form_box = form_box

        card = QFrame()
        card.setObjectName("panel")
        card_lay = QVBoxLayout(card)
        card_lay.setContentsMargins(10, 8, 10, 10)
        card_lay.setSpacing(6)
        card_lay.addLayout(identity)
        card_lay.addWidget(self.status)
        card_lay.addWidget(form_box)
        self.connect_card = card

        self.chat = QTextBrowser()
        self.chat.setOpenExternalLinks(True)
        self.chat.setStyleSheet("QTextBrowser { padding: 8px; }")
        self.chat.setHtml(
            "<p style='color:#9aa2ad'>Enter <b>your own</b> OpenAI-compatible API "
            "address and key above, then press <b>Connect</b>. No address or key "
            "ships with the app. Nothing is saved unless you tick <b>Remember on "
            "this PC</b>; <b>Forget key</b> erases it. The agent can read every "
            "pack and MF4 value, inspect a connected source tree, move the viewer, "
            "switch tabs, select or hide objects, search frames by condition, "
            "calculate statistics and write files.</p>"
        )

        self.input = QPlainTextEdit()
        self.input.setPlaceholderText(
            "Ask anything about the pack or the MF4…  (Enter sends, Shift+Enter adds a line)"
        )
        self.input.setFixedHeight(58)
        self.input.installEventFilter(self)

        self.btn_send = QPushButton("Send")
        self.btn_send.setObjectName("primary")
        self.btn_send.setToolTip("Send the message (Enter); Shift+Enter adds a line")
        self.btn_send.clicked.connect(self.send)
        self.btn_reset = QPushButton("Clear")
        self.btn_reset.setToolTip("Clear the chat history")
        self.btn_reset.clicked.connect(self.reset)

        send_row = QHBoxLayout()
        send_row.addWidget(self.btn_reset)
        send_row.addStretch(1)
        send_row.addWidget(self.btn_send)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(8)
        lay.addWidget(title)
        lay.addWidget(card)
        lay.addWidget(self.chat, 1)
        lay.addWidget(self.input)
        lay.addLayout(send_row)

        self._paint_dot()

        self._update_ready()
        QTimer.singleShot(150, self._auto_connect)

    # -- lifecycle ---------------------------------------------------------

    def _auto_connect(self) -> None:
        """Verify a saved key on startup so the panel never looks disconnected."""
        if self.connected or self.connector is not None:
            return
        key, base = normalize_endpoint(self.key_edit.text(), self.base_edit.text())
        if key and base:
            self.connect_agent()

    def eventFilter(self, obj, event):  # noqa: N802
        if obj is self.input and event.type() == event.Type.KeyPress:
            if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                if event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
                    return False  # Shift+Enter inserts a new line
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

    def set_code(self, code) -> None:
        """Share the connected source version with the agent tools."""
        self.context.code = code
        if code is not None:
            self.chat.append(
                f"<p style='color:#9aa2ad'>Project code connected: "
                f"{code.display_name}"
                + (f", commit {code.commit}" if getattr(code, "commit", "") else "")
                + (f", {code.commit_date}" if getattr(code, "commit_date", "") else "")
                + " (read-only). Ask me to check AEB/FCW/LDW trigger and inhibit "
                "logic against the MF4.</p>"
            )

    def set_offset(self, offset: float) -> None:
        self.context.offset = offset

    def set_current_frame(self, index: int) -> None:
        self.context.current_frame = index

    def _toggle_key_visible(self, visible: bool) -> None:
        self.key_edit.setEchoMode(
            QLineEdit.EchoMode.Normal if visible else QLineEdit.EchoMode.Password
        )
        self.btn_show.setText("Hide" if visible else "Show")

    def _preset(self, base: str, model: str) -> None:
        self.base_edit.setText(base)
        self.model_box.setCurrentText(model)
        self.form_box.setVisible(True)
        self._status_kind = "hint"
        self._update_ready()
        self._set_status(f"preset: {model} @ {base} — paste your key and press Connect")

    def _paint_dot(self) -> None:
        color = {
            "ok": "#3fb950",
            "error": "#f85149",
            "busy": "#d29922",
        }.get(self._status_kind, "#5a6270")
        self.dot.setStyleSheet(f"background: {color}; border-radius: 5px;")

    def _toggle_form(self) -> None:
        shown = not self.form_box.isVisible()
        self.form_box.setVisible(shown)
        self.btn_settings.setText("Done" if shown else "Change")
        if shown:
            self.key_edit.setFocus()

    def _open_url(self, url: str) -> None:
        if QDesktopServices.openUrl(QUrl(url)):
            self._set_status(
                f"opened {url} — sign in, copy your personal token and paste it here"
            )
        else:
            self._set_status(f"could not open a browser; visit {url}", "error")

    def _get_key(self) -> None:
        url = signup_url(self.base_edit.text())
        if url:
            self._open_url(url)
        else:
            self._set_status(
                "open your provider's dashboard, create a key and paste it in the key field"
            )

    def _forget_key(self) -> None:
        self.key_edit.clear()
        self.settings.remove(SETTING_KEY)
        if not self.remember_box.isChecked():
            self.settings.remove(SETTING_BASE)
        self.settings.sync()
        self.connected = False
        self.form_box.setVisible(True)
        self.btn_settings.setVisible(False)
        self._update_ready()
        self._set_status(
            "key removed from this PC — paste your own key to connect again"
        )

    def _remember_toggled(self, checked: bool) -> None:
        """Erase stored credentials the moment the opt-in is switched off."""
        self.settings.setValue(SETTING_REMEMBER, bool(checked))
        if not checked:
            self.settings.remove(SETTING_KEY)
            self.settings.remove(SETTING_BASE)
        self.settings.sync()
        if checked:
            self._set_status(
                "the key will be remembered on this PC after you press Connect"
            )
        else:
            self._set_status(
                "the key stays in memory for this session only — nothing is saved"
            )

    def _no_key_help(self) -> None:
        box = QMessageBox(self)
        box.setWindowTitle("Connect your own API key")
        box.setIcon(QMessageBox.Icon.Information)
        box.setText(
            "No API key yet — every person connects their own endpoint.\n\n"
            "Enter the API base address from your provider (usually ending in "
            "/v1) and the matching key. The optional DeepSeek example is public "
            "and uses your own DeepSeek account key."
        )
        free = box.addButton("DeepSeek signup", QMessageBox.ButtonRole.ActionRole)
        box.addButton("Cancel", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() is free:
            self._open_url(PUBLIC_SIGNUP)

    def _refresh_identity(self) -> None:
        name = self.name_edit.text().strip() or default_user_name()
        self.btn_settings.setVisible(self.connected)
        if self.connected:
            self.hello.setText(f"Hello {name}@{COMPANY}")
            self.hello.setStyleSheet("font-weight: 600; color: #7bd88f;")
            self.hello.setToolTip(f"connected as {name} ({COMPANY})")
        else:
            self.hello.setText("Not connected")
            self.hello.setStyleSheet("font-weight: 600; color: #9aa2ad;")
            self.hello.setToolTip("paste the API key and press Connect")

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
        self._paint_dot()

    def _update_ready(self) -> None:
        busy = self.worker is not None or self.connector is not None
        self.btn_send.setEnabled(not busy)
        self.btn_connect.setEnabled(not busy)
        self.btn_public.setEnabled(not busy)
        self._refresh_identity()
        if self.connected:
            self._set_status(
                f"connected · {self.model_box.currentText()} @ "
                f"{self.base_edit.text().rstrip('/')}",
                "ok",
            )
            return
        if self._status_kind not in ("hint", "busy"):
            return
        key, base = normalize_endpoint(self.key_edit.text(), self.base_edit.text())
        local = any(h in base for h in ("127.0.0.1", "localhost", "0.0.0.0"))
        if not base:
            self._set_status(
                "enter your own API address (and key), then press Connect"
            )
        elif not key and not local:
            self._set_status(
                "paste your own API key — or press the provider key page button"
            )
        else:
            self._set_status(f"ready · press Connect ({base})")

    # -- actions -----------------------------------------------------------

    def connect_agent(self) -> None:
        if self.connector is not None or self.worker is not None:
            return
        raw_key = self.key_edit.text()
        key, base = normalize_endpoint(raw_key, self.base_edit.text())
        moved = bool(key == "" and raw_key.strip().strip("\"' ").startswith(("http://", "https://")))
        self.key_edit.setText(key)
        self.base_edit.setText(base)
        if not base:
            self._set_status(
                "enter your own API base address (the provider URL, usually ending "
                "in /v1) before connecting",
                "error",
            )
            self.form_box.setVisible(True)
            return
        save_credentials(
            self.settings,
            key,
            base,
            self.model_box.currentText(),
            self.name_edit.text().strip(),
            self.remember_box.isChecked(),
        )
        local = any(h in base for h in ("127.0.0.1", "localhost", "0.0.0.0"))
        if not key and not local:
            self._set_status(
                "paste your own API key, or use the provider key page button", "error"
            )
            self.form_box.setVisible(True)
            self._no_key_help()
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
            self.form_box.setVisible(True)
            self.btn_settings.setVisible(False)
        else:
            self._set_status(
                f"connected · {self.model_box.currentText()} @ {self.base_edit.text()}", "ok"
            )
            self.form_box.setVisible(False)
            self._welcome()
        self._update_ready()

    def _welcome(self) -> None:
        name = self.name_edit.text().strip() or default_user_name()
        safe = name.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        self.chat.append(
            f"<p style='color:#7bd88f;margin:6px 0'>Hello <b>{safe}@{COMPANY}</b> — connected "
            f"to {self.model_box.currentText()} at {self.base_edit.text()}.<br>"
            "<span style='color:#9aa2ad'>Ask me to jump to an event, find the frame where a "
            "speed or distance matches, switch the view, or write a report.</span></p>"
        )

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
        name = self.name_edit.text().strip() or default_user_name()
        text = SYSTEM_PROMPT
        text += (
            "\n\nRuntime — this is true and must never be denied:"
            f"\n- You are the model `{self.model_box.currentText()}` served by the user's own "
            f"OpenAI-compatible endpoint at {self.base_edit.text()}."
            "\n- You run inside the Pack Parser desktop app. Your tools are local Python"
            " functions over the files the user opened; they are not external network calls."
            f"\n- The user is {name} from SW Motion; address them as {name}. If they ask "
            f"whether you are connected, answer that you are connected and greet them with "
            f"“Hello {name}@SWMotion”."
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
        if self.context.code is not None:
            code = self.context.code
            text += (
                f"\nConnected project code: {code.root} at {code.ref_label}"
                + (f" (commit {code.commit})" if code.commit else "")
                + (f", commit date {code.commit_date}" if getattr(code, "commit_date", "") else "")
                + f" [{getattr(code, 'mode', 'local')}]"
                + ". Use code_search/code_read/code_explain when the question is about "
                "trigger or inhibit logic."
            )
        return text

    def send(self) -> None:
        if self.worker is not None or self.connector is not None:
            return
        text = self.input.toPlainText().strip()
        if not text:
            return
        key, base = normalize_endpoint(self.key_edit.text(), self.base_edit.text())
        local = any(h in base for h in ("127.0.0.1", "localhost", "0.0.0.0"))
        if not base:
            self._set_status(
                "enter your own API address in the connection card first", "error"
            )
            self.form_box.setVisible(True)
            return
        if not key and not local:
            self._set_status(
                "paste your own API key, or use the provider key page button", "error"
            )
            self._no_key_help()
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
