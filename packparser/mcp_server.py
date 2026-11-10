"""Minimal MCP (Model Context Protocol) server over stdio.

Only the standard library is used: the transport is newline-delimited JSON-RPC
2.0, so no SDK is required. Agents (OpenCode, Claude, anything MCP-capable) see
the pack through these tools.
"""

from __future__ import annotations

import base64
import json
import os
import sys
import traceback
from pathlib import Path

from . import export as exporter
from .event_export import export_events
from .mf4 import MdfRecording
from .pack import Pack, open_pack

PROTOCOL_VERSION = "2024-11-05"
SERVER_INFO = {"name": "pack-parser", "version": "0.10.4"}


TOOLS = [
    {
        "name": "pack_open",
        "description": "Open a Matrix .pack recording. Must be called before any other pack tool.",
        "inputSchema": {
            "type": "object",
            "properties": {"path": {"type": "string", "description": "Absolute path to a .pack file"}},
            "required": ["path"],
        },
    },
    {
        "name": "list_packs",
        "description": "List .pack files in a directory (recursive, depth 2).",
        "inputSchema": {
            "type": "object",
            "properties": {"directory": {"type": "string"}},
            "required": ["directory"],
        },
    },
    {
        "name": "pack_info",
        "description": "Summary of the open pack: frame count, sizes, channel count, opaque bytes.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "list_channels",
        "description": "Channel / message-type names advertised by the recording header, with frame counts.",
        "inputSchema": {
            "type": "object",
            "properties": {"limit": {"type": "integer", "default": 200}},
        },
    },
    {
        "name": "pack_channel",
        "description": "Decode one channel at a frame with the recovered protobuf schema "
                       "(vehicle_result, ped_result, lane_result, odometry, aeb_flag, can, ...).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "name": {"type": "string"},
                "frame": {"type": "integer", "default": 0},
                "limit": {"type": "integer", "default": 20000},
            },
            "required": ["name"],
        },
    },
    {
        "name": "pack_objects",
        "description": "Bounding boxes decoded from the pack itself at a frame: pixel "
                       "rectangle, pixel width x height, ego-frame position/size/yaw and "
                       "the eight image-space box corners.",
        "inputSchema": {
            "type": "object",
            "properties": {"frame": {"type": "integer", "default": 0}},
        },
    },
    {
        "name": "pack_lanes",
        "description": "Lane boundaries decoded from the pack (LaneProto.Lines) as polylines.",
        "inputSchema": {
            "type": "object",
            "properties": {"frame": {"type": "integer", "default": 0}},
        },
    },
    {
        "name": "pack_ego",
        "description": "Ego motion decoded from the pack odometry channel (speed, yaw, x/y).",
        "inputSchema": {
            "type": "object",
            "properties": {"frame": {"type": "integer", "default": 0}},
        },
    },
    {
        "name": "pack_events",
        "description": "Pack-native AEB/FCW flags from the aeb_flag channel: counts and first frames.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "kinds": {
                    "type": "array",
                    "items": {"type": "string", "enum": ["AEB", "FCW", "LDW"]},
                },
            },
        },
    },
    {
        "name": "list_frames",
        "description": "List frames with their byte sizes and file offsets.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "start": {"type": "integer", "default": 0},
                "count": {"type": "integer", "default": 20},
            },
        },
    },
    {
        "name": "get_frame",
        "description": "One frame: offsets, sizes, decoded message summary and strings.",
        "inputSchema": {
            "type": "object",
            "properties": {"index": {"type": "integer"}},
            "required": ["index"],
        },
    },
    {
        "name": "get_message",
        "description": "Full generically-decoded protobuf message for a frame (field numbers, wire types, values).",
        "inputSchema": {
            "type": "object",
            "properties": {"index": {"type": "integer"}},
            "required": ["index"],
        },
    },
    {
        "name": "get_image",
        "description": "Return the camera JPEG of a frame as an image content block.",
        "inputSchema": {
            "type": "object",
            "properties": {"index": {"type": "integer"}},
            "required": ["index"],
        },
    },
    {
        "name": "save_image",
        "description": "Write the camera JPEG of a frame to disk and return the path.",
        "inputSchema": {
            "type": "object",
            "properties": {"index": {"type": "integer"}, "out_path": {"type": "string"}},
            "required": ["index", "out_path"],
        },
    },
    {
        "name": "search",
        "description": "Search decoded strings in frame messages (case-insensitive).",
        "inputSchema": {
            "type": "object",
            "properties": {"query": {"type": "string"}, "limit": {"type": "integer", "default": 50}},
            "required": ["query"],
        },
    },
    {
        "name": "export",
        "description": "Export selected channels and frames to a directory; returns the manifest.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "out_dir": {"type": "string"},
                "channels": {
                    "type": "array",
                    "items": {"type": "string", "enum": list(exporter.CHANNELS)},
                },
                "frames": {
                    "type": "array",
                    "items": {"type": "integer"},
                    "description": "Frame indices; omit for all frames",
                },
            },
            "required": ["out_dir"],
        },
    },
    {
        "name": "mf4_open",
        "description": "Open an ASAM MDF4 (.mf4) recording next to the pack. Returns channel count and duration.",
        "inputSchema": {
            "type": "object",
            "properties": {"path": {"type": "string", "description": "Absolute path to a .mf4 file"}},
            "required": ["path"],
        },
    },
    {
        "name": "mf4_info",
        "description": "Summary of the loaded MF4: path, start time, duration, channel count, sync offset.",
        "inputSchema": {
            "type": "object",
            "properties": {},
        },
    },
    {
        "name": "mf4_signals",
        "description": "Search MF4 channel names (e.g. 'aeb', 'lane', 'objects._0_.geometry').",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "default": ""},
                "limit": {"type": "integer", "default": 100},
            },
        },
    },
    {
        "name": "mf4_objects",
        "description": "Bounding boxes at an MF4 time: id, class, inferred label, length/width, distance and corners.",
        "inputSchema": {
            "type": "object",
            "properties": {"time": {"type": "number", "description": "MF4 time in seconds"}},
            "required": ["time"],
        },
    },
    {
        "name": "mf4_events",
        "description": "Detect AEB / FCW / LDW events and map them to pack frames using a sync offset "
                       "(MF4 time of pack frame 0).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "kinds": {
                    "type": "array",
                    "items": {"type": "string", "enum": ["AEB", "FCW", "LDW"]},
                },
                "offset": {"type": "number", "default": 0},
            },
        },
    },
    {
        "name": "mf4_export_events",
        "description": "Export each event as a folder: camera frames, signals.csv (all or selected "
                       "signals), objects.csv (box sizes/labels) and event.json.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "out_dir": {"type": "string"},
                "kinds": {
                    "type": "array",
                    "items": {"type": "string", "enum": ["AEB", "FCW", "LDW"]},
                },
                "offset": {"type": "number", "default": 0,
                           "description": "MF4 time that corresponds to pack frame 0"},
                "pre": {"type": "number", "default": 1.5},
                "post": {"type": "number", "default": 1.5},
                "signals": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Omit for every MF4 signal",
                },
            },
            "required": ["out_dir"],
        },
    },
    {
        "name": "auto_align",
        "description": "Find the MF4 time that corresponds to pack frame 0 by cross-correlating the "
                       "ego-speed profiles. Returns offset and confidence.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "apply": {"type": "boolean", "default": False,
                          "description": "Store the found offset for later tools"},
            },
        },
    },
    {
        "name": "derived_signal",
        "description": "Evaluate a safe arithmetic expression over MF4 channels.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "expression": {"type": "string"},
                "variables": {
                    "type": "object",
                    "additionalProperties": {"type": "string"},
                },
                "start": {"type": "number"},
                "end": {"type": "number"},
                "step": {"type": "number"},
                "limit": {"type": "integer"},
            },
            "required": ["expression"],
        },
    },
    {
        "name": "export_html_report",
        "description": "Write a self-contained HTML report of the detected event windows.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "out_path": {"type": "string"},
                "kinds": {"type": "array", "items": {"type": "string"}},
                "offset": {"type": "number"},
                "max_images": {"type": "integer"},
            },
            "required": ["out_path"],
        },
    },
    {
        "name": "batch_detect",
        "description": "Detect events for every .pack in a folder and optionally write a CSV.",
        "inputSchema": {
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
    {
        "name": "save_view",
        "description": "Save the current pack/MF4/offset as a shareable JSON session file.",
        "inputSchema": {
            "type": "object",
            "properties": {"path": {"type": "string"}},
            "required": ["path"],
        },
    },
    {
        "name": "load_view",
        "description": "Open a view/session JSON file saved by save_view.",
        "inputSchema": {
            "type": "object",
            "properties": {"path": {"type": "string"}},
            "required": ["path"],
        },
    },
    {
        "name": "signal_crossings",
        "description": "Times where an MF4 signal crosses a target value.",
        "inputSchema": {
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
    {
        "name": "explain_event",
        "description": "Explain why one event window was flagged.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "kind": {"type": "string"},
                "start": {"type": "number"},
                "event_index": {"type": "integer"},
                "offset": {"type": "number"},
            },
        },
    },
    {
        "name": "stop_distance",
        "description": "Pack-native stop analysis: stops after motion, nearest forward "
                       "target, centre/edge distance in cm and likely contact.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "code_open",
        "description": "Connect code read-only. Use root for a local checkout, or "
                       "url/project/token for GitLab. ref may be a branch, tag, commit "
                       "or empty for the working tree / default branch. The GitLab "
                       "token is used for this session only and is never stored.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "root": {"type": "string"},
                "url": {"type": "string"},
                "username": {"type": "string"},
                "token": {"type": "string"},
                "project": {"type": "string"},
                "ref": {"type": "string"},
            },
        },
    },
    {
        "name": "code_versions",
        "description": "List selectable versions (working tree, branches, tags and "
                       "recent commits) of the connected local or GitLab code.",
        "inputSchema": {
            "type": "object",
            "properties": {"limit": {"type": "integer", "default": 80}},
        },
    },
    {
        "name": "code_search",
        "description": "Search the connected source version for text or a regular expression.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "regex": {"type": "boolean", "default": False},
                "limit": {"type": "integer", "default": 40},
            },
            "required": ["query"],
        },
    },
    {
        "name": "code_read",
        "description": "Read a repository-relative source file at the connected version.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "max_chars": {"type": "integer", "default": 20000},
            },
            "required": ["path"],
        },
    },
    {
        "name": "code_explain",
        "description": "Find AEB/FCW/LDW trigger and inhibit references and compare matched "
                       "MF4 signals in a time window.",
        "inputSchema": {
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
    {
        "name": "compare_packs",
        "description": "Compare two .pack files: metrics, speed series and event windows.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path_a": {"type": "string"},
                "path_b": {"type": "string"},
            },
            "required": ["path_a", "path_b"],
        },
    },
    {
        "name": "review_event",
        "description": "Mark an event window reviewed and store a note next to the pack.",
        "inputSchema": {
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
    {
        "name": "app_help",
        "description": "List every method of the running Pack Parser desktop app "
                       "(read and action methods) with parameters. Use app_call to "
                       "invoke one. The app must be running.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "app_call",
        "description": "Call any method of the running desktop app, e.g. "
                       "app.open {path}, mf4.open {path}, sync.auto, sync.status, "
                       "frame.set {frame}, frame.synced, view.show {view}, "
                       "panel.show {panel}, export.run {preset, frames, label}, "
                       "export.status. Loads and saves are asynchronous: poll "
                       "state.busy / export.status.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "method": {"type": "string"},
                "params": {"type": "object", "default": {}},
            },
            "required": ["method"],
        },
    },
    {
        "name": "app_state",
        "description": "Live state of the running Pack Parser desktop app: open "
                       "pack/MF4, frame and times, sync quality, view, panels, "
                       "playback, busy flags and the last save.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "app_query",
        "description": "Alias of app_call kept for older agents (read methods such "
                       "as pack.summary, frame.objects, mf4.values, sync.status).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "method": {"type": "string"},
                "params": {"type": "object", "default": {}},
            },
            "required": ["method"],
        },
    },
    {
        "name": "app_action",
        "description": "Agent-panel actions by name (camera, objects, bev, 3d, can, "
                       "message, pack, odometry, signals, plots, compare, join, "
                       "events, explain, goto_frame, play, pause, open, load_mf4, "
                       "save_data, auto_align). Prefer app_call for new agents.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string"},
                "value": {},
            },
            "required": ["action"],
        },
    },
]


class PackServer:
    def __init__(self) -> None:
        self.pack: Pack | None = None
        self.mf4: MdfRecording | None = None
        self.code = None
        self.offset: float = 0.0

    # -- helpers ------------------------------------------------------------

    def _require_pack(self) -> Pack:
        if self.pack is None:
            raise RuntimeError("no pack open; call pack_open first")
        return self.pack

    def _require_mf4(self) -> MdfRecording:
        if self.mf4 is None:
            raise RuntimeError("no MF4 open; call mf4_open first")
        return self.mf4

    def _text(self, value) -> dict:
        if not isinstance(value, str):
            value = json.dumps(value, indent=2)
        return {"content": [{"type": "text", "text": value}]}

    # -- tools --------------------------------------------------------------

    def _ipc_call(self, method: str, params: dict | None = None):
        """Call the live desktop app (this PC, or a remote one via env vars)."""
        from .ipc import request

        try:
            port = os.environ.get("PACK_PARSER_IPC_PORT")
            return request(
                method, params or {},
                port=int(port) if port and os.environ.get("PACK_PARSER_IPC_CLIENT_HOST") else None,
                timeout=30,
            )
        except ConnectionError as exc:
            raise RuntimeError(
                "the Pack Parser desktop app is not running or not reachable; "
                f"start it first ({exc})"
            ) from exc

    def call_tool(self, name: str, args: dict) -> dict:
        if name == "app_help":
            return self._text(self._ipc_call("help"))
        if name == "app_call":
            return self._text(
                self._ipc_call(str(args["method"]), args.get("params") or {})
            )
        if name == "app_state":
            return self._text(self._ipc_call("state"))
        if name == "app_query":
            return self._text(
                self._ipc_call(str(args["method"]), args.get("params") or {})
            )
        if name == "app_action":
            return self._text(
                self._ipc_call(
                    "action",
                    {"action": str(args["action"]), "value": args.get("value")},
                )
            )
        pack = self.pack
        if name == "pack_open":
            self.pack = open_pack(args["path"])
            return self._text(self.pack.summary())
        if name == "list_packs":
            root = Path(args["directory"])
            found = sorted(str(p) for p in root.glob("*.pack"))
            found += sorted(str(p) for p in root.glob("*/*.pack"))
            return self._text({"directory": str(root), "packs": found[:500], "count": len(found)})
        if name == "pack_info":
            p = self._require_pack()
            out = p.summary()
            out["fps"] = round(p.fps(), 3)
            out["duration_s"] = round(p.duration(), 3)
            out["channels"] = p.channel_names()
            return self._text(out)
        if name == "list_channels":
            limit = int(args.get("limit", 200))
            chans = self._require_pack().channels()
            return self._text({"channels": [c.to_dict() for c in chans[:limit]], "count": len(chans)})
        if name == "pack_channel":
            p = self._require_pack()
            index = int(args.get("frame", 0))
            channel = str(args["name"])
            sample = p.channel_sample(index, channel)
            if sample is None:
                raise RuntimeError(f"no channel {channel!r} in frame {index}")
            decoded = p.decode_channel(index, channel)
            limit = max(500, int(args.get("limit", 20000)))
            body = json.dumps(decoded, indent=2, default=str) if decoded is not None else "null"
            if len(body) > limit:
                body = body[:limit] + "\n... (truncated)"
            return self._text(
                json.dumps({"frame": index, "channel": channel,
                            "bytes": len(sample.payload), "decoded": decoded is not None},
                           indent=2) + "\n" + body
            )
        if name == "pack_objects":
            p = self._require_pack()
            index = int(args.get("frame", 0))
            boxes = p.objects_at(index)
            return self._text({
                "frame": index,
                "count": len(boxes),
                "objects": [b.to_dict() for b in boxes],
            })
        if name == "pack_lanes":
            p = self._require_pack()
            index = int(args.get("frame", 0))
            lanes = p.lanes_at(index)
            return self._text({
                "frame": index,
                "count": len(lanes),
                "lanes": [
                    {"side": lane["side"], "width": round(lane.get("width", 0.0), 3),
                     "points": [[round(x, 2), round(y, 3)] for x, y in lane["points"][::4]]}
                    for lane in lanes
                ],
            })
        if name == "pack_ego":
            p = self._require_pack()
            index = int(args.get("frame", 0))
            return self._text({"frame": index, "ego": p.ego_at(index)})
        if name == "pack_events":
            p = self._require_pack()
            kinds = args.get("kinds") or ["AEB", "FCW", "LDW"]
            out = []
            for kind in kinds:
                frames = [
                    index for index in range(len(p.frames))
                    if p.events_at(index).get(kind)
                ]
                out.append({
                    "kind": kind,
                    "count": len(frames),
                    "first_frame": frames[0] if frames else None,
                    "frames": frames[:50],
                })
            return self._text(out)
        if name == "list_frames":
            p = self._require_pack()
            start = int(args.get("start", 0))
            count = int(args.get("count", 20))
            frames = p.frames[start:start + count]
            return self._text({"start": start, "count": len(frames),
                               "frames": [f.to_dict() for f in frames]})
        if name == "get_frame":
            p = self._require_pack()
            idx = int(args["index"])
            f = p.frame(idx)
            out = f.to_dict()
            out["image_size"] = p.image_size(idx) if f.image else None
            out["message"] = p.message_summary(idx) if f.message else None
            return self._text(out)
        if name == "get_message":
            p = self._require_pack()
            return self._text(p.message_dict(int(args["index"])))
        if name == "get_image":
            p = self._require_pack()
            data = p.image_bytes(int(args["index"]))
            return {"content": [{
                "type": "image",
                "data": base64.b64encode(data).decode("ascii"),
                "mimeType": "image/jpeg",
            }]}
        if name == "save_image":
            p = self._require_pack()
            out = Path(args["out_path"])
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(p.image_bytes(int(args["index"])))
            return self._text({"path": str(out), "bytes": out.stat().st_size})
        if name == "search":
            p = self._require_pack()
            hits = p.search(str(args["query"]), int(args.get("limit", 50)))
            return self._text({"query": args["query"], "hits": hits, "count": len(hits)})
        if name == "export":
            p = self._require_pack()
            manifest = exporter.export(
                p,
                args["out_dir"],
                channels=args.get("channels"),
                frames=args.get("frames"),
            )
            return self._text(manifest)
        if name == "mf4_open":
            if self.mf4 is not None:
                self.mf4.close()
            self.mf4 = MdfRecording(args["path"])
            return self._text(self.mf4.summary())
        if name == "mf4_info":
            m = self._require_mf4()
            out = m.summary()
            out["sync_offset"] = self.offset
            return self._text(out)
        if name == "mf4_signals":
            m = self._require_mf4()
            names = m.signal_names(str(args.get("query", "")))
            limit = int(args.get("limit", 100))
            return self._text({"count": len(names), "signals": names[:limit]})
        if name == "mf4_objects":
            m = self._require_mf4()
            boxes = m.objects_at(float(args["time"]))
            return self._text({
                "time": args["time"],
                "count": len(boxes),
                "objects": [b.to_dict() for b in boxes],
            })
        if name == "mf4_events":
            m = self._require_mf4()
            kinds = args.get("kinds") or ["AEB", "FCW", "LDW"]
            self.offset = float(args.get("offset", self.offset))
            events = m.detect_events(kinds)
            p = self.pack
            for event in events:
                if p is None:
                    continue
                from .align import frame_at_time

                event.frame = frame_at_time(p, event.start - self.offset)
            return self._text([e.to_dict() for e in events])
        if name == "mf4_export_events":
            p = self._require_pack()
            m = self._require_mf4()
            kinds = args.get("kinds") or ["AEB", "FCW", "LDW"]
            events = m.detect_events(kinds)
            if not events:
                return self._text({"events": [], "message": "no events found"})
            manifest = export_events(
                p, m, events, args["out_dir"],
                offset=float(args.get("offset", self.offset)),
                pre=float(args.get("pre", 1.5)),
                post=float(args.get("post", 1.5)),
                signals=args.get("signals"),
            )
            return self._text(manifest)
        if name == "auto_align":
            from .align import auto_align as run_align

            p = self._require_pack()
            m = self._require_mf4()
            result = run_align(p, m)
            if args.get("apply") and result.get("ok"):
                self.offset = float(result.get("offset", 0.0))
                result["applied"] = True
            return self._text(result)
        if name == "derived_signal":
            from .derived import derived_series

            m = self._require_mf4()
            return self._text(derived_series(
                m,
                str(args["expression"]),
                args.get("variables") or {},
                start=float(args.get("start", 0.0)),
                end=args.get("end"),
                step=float(args.get("step", 0.05)),
                limit=int(args.get("limit", 2000)),
            ))
        if name == "export_html_report":
            from .report import export_html_report as write_report
            from .session import load_reviews

            p = self._require_pack()
            m = self._require_mf4()
            kinds = args.get("kinds") or ["AEB", "FCW", "LDW"]
            offset = float(args.get("offset", self.offset))
            events = m.detect_events(kinds)
            result = write_report(
                p, m, events, args["out_path"],
                offset=offset,
                reviews=load_reviews(p.path),
                max_images=int(args.get("max_images", 2)),
            )
            return self._text(result)
        if name == "batch_detect":
            from .batch import batch_detect as run_batch

            m = self.mf4
            owned = None
            if args.get("mf4"):
                if m is None or str(m.path) != str(args["mf4"]):
                    owned = MdfRecording(str(args["mf4"]))
                    m = owned
            try:
                result = run_batch(
                    args["folder"],
                    m,
                    kinds=args.get("kinds") or ("AEB", "FCW", "LDW"),
                    out_csv=args.get("out_csv"),
                    limit=int(args.get("limit", 100)),
                    offset=self.offset,
                    auto_align_mf4=bool(args.get("auto_align", False)),
                )
            finally:
                if owned is not None:
                    owned.close()
            return self._text(result)
        if name == "save_view":
            from .session import Session, save_session

            p = self._require_pack()
            session = Session(
                pack=str(p.path),
                mf4=str(self.mf4.path) if self.mf4 is not None else "",
                offset=self.offset,
            )
            save_session(args["path"], session)
            return self._text({"path": str(args["path"]), "pack": session.pack,
                               "mf4": session.mf4, "offset": session.offset})
        if name == "load_view":
            from .session import load_session

            session = load_session(args["path"])
            if session.pack:
                self.pack = open_pack(session.pack)
            if session.mf4:
                if self.mf4 is not None:
                    self.mf4.close()
                self.mf4 = MdfRecording(session.mf4)
            self.offset = float(session.offset)
            return self._text({
                "pack": session.pack,
                "mf4": session.mf4,
                "offset": self.offset,
                "frames": len(self.pack.frames) if self.pack is not None else 0,
            })
        if name == "signal_crossings":
            from .signal_tools import crossings

            m = self._require_mf4()
            ts, samples = m.signal(str(args["name"]))
            if ts is None:
                raise RuntimeError(f"signal not found: {args['name']}")
            entries = crossings(
                ts, samples, float(args["target"]),
                start=args.get("start"), end=args.get("end"),
                limit=int(args.get("limit", 100)),
            )
            return self._text({"signal": args["name"], "target": args["target"],
                               "crossings": entries})
        if name == "explain_event":
            from types import SimpleNamespace

            from .align import pack_event_windows
            from .explain import explain_event as explain
            from .session import load_reviews

            p = self._require_pack()
            events = []
            if self.mf4 is not None:
                events = list(self.mf4.detect_events())
            if not events:
                for kind in ("AEB", "FCW", "LDW"):
                    for start, end, samples in pack_event_windows(p, kind):
                        events.append(SimpleNamespace(
                            kind=kind, start=start, end=end,
                            source="pack flags", samples=samples,
                        ))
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
                raise RuntimeError("no matching event window")
            offset = float(args.get("offset", self.offset))
            return self._text(explain(p, self.mf4, chosen, offset,
                                      load_reviews(p.path), self.code))
        if name == "stop_distance":
            return self._text(self._require_pack().stop_distance())
        if name == "code_open":
            ref = str(args.get("ref", "") or "")
            if args.get("url") or args.get("project"):
                from .gitlab_link import connect_gitlab

                url = str(args.get("url", "") or "")
                project = str(args.get("project", "") or "")
                token = str(args.get("token", "") or "")
                if not url or not project or not token:
                    raise RuntimeError(
                        "GitLab code_open needs url, project and token"
                    )
                self.code = connect_gitlab(
                    url,
                    token,
                    project,
                    ref,
                    username=str(args.get("username", "") or ""),
                )
            else:
                from .code_link import connect_code

                root = str(args.get("root", "") or "")
                if not root:
                    raise RuntimeError("code_open needs root or GitLab url/project")
                self.code = connect_code(root, ref)
            return self._text(self.code.to_dict())
        if name == "code_versions":
            if self.code is None:
                raise RuntimeError("no project code open; call code_open first")
            return self._text([v.to_dict() for v in self.code.versions(
                int(args.get("limit", 80)))])
        if name == "code_search":
            if self.code is None:
                raise RuntimeError("no project code open; call code_open first")
            hits = self.code.search(
                str(args["query"]),
                limit=int(args.get("limit", 40)),
                regex=bool(args.get("regex", False)),
            )
            return self._text([hit.to_dict() for hit in hits])
        if name == "code_read":
            if self.code is None:
                raise RuntimeError("no project code open; call code_open first")
            return self._text(self.code.read_file(
                str(args["path"]), max_chars=int(args.get("max_chars", 20000))
            ))
        if name == "code_explain":
            if self.code is None:
                raise RuntimeError("no project code open; call code_open first")
            return self._text(self.code.evidence(
                str(args["kind"]), self.mf4,
                start=args.get("start"), end=args.get("end"),
                limit=int(args.get("limit", 10)),
            ))
        if name == "compare_packs":
            from .compare import compare_packs as run_compare

            return self._text(run_compare(
                open_pack(args["path_a"]), open_pack(args["path_b"])
            ))
        if name == "review_event":
            from datetime import datetime
            from types import SimpleNamespace

            from .session import load_reviews, review_key, save_reviews

            p = self._require_pack()
            event = SimpleNamespace(
                kind=str(args["kind"]).upper(),
                start=float(args["start"]),
                end=float(args["end"]),
            )
            reviews = load_reviews(p.path)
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
            save_reviews(p.path, reviews)
            return self._text({"key": key, "reviewed": bool(args["reviewed"]),
                               "note": entry["note"]})
        raise RuntimeError(f"unknown tool: {name}")

    # -- JSON-RPC -----------------------------------------------------------

    def handle(self, msg: dict) -> dict | None:
        method = msg.get("method")
        msg_id = msg.get("id")
        params = msg.get("params") or {}

        if msg_id is None and method and method.startswith("notifications/"):
            return None

        def ok(result):
            return {"jsonrpc": "2.0", "id": msg_id, "result": result}

        def err(code, message):
            return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": message}}

        try:
            if method == "initialize":
                return ok({
                    "protocolVersion": PROTOCOL_VERSION,
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": SERVER_INFO,
                })
            if method == "ping":
                return ok({})
            if method == "tools/list":
                return ok({"tools": TOOLS})
            if method == "tools/call":
                return ok(self.call_tool(params.get("name", ""), params.get("arguments") or {}))
            if method in ("resources/list",):
                return ok({"resources": []})
            if method in ("prompts/list",):
                return ok({"prompts": []})
            return err(-32601, f"method not found: {method}")
        except Exception as exc:  # noqa: BLE001 - surfaced to the client
            traceback.print_exc(file=sys.stderr)
            return err(-32000, f"{type(exc).__name__}: {exc}")

    # -- stdio loop ---------------------------------------------------------

    def serve(self, stdin=None, stdout=None) -> None:
        stdin = stdin or sys.stdin
        stdout = stdout or sys.stdout
        for line in stdin:
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except json.JSONDecodeError as exc:
                reply = {"jsonrpc": "2.0", "id": None,
                         "error": {"code": -32700, "message": f"parse error: {exc}"}}
            else:
                if isinstance(msg, list):
                    reply = [r for r in (self.handle(m) for m in msg) if r is not None] or None
                else:
                    reply = self.handle(msg)
            if reply is not None:
                stdout.write(json.dumps(reply) + "\n")
                stdout.flush()


def main() -> int:
    PackServer().serve()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
