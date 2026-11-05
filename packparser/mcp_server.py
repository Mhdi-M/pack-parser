"""Minimal MCP (Model Context Protocol) server over stdio.

Only the standard library is used: the transport is newline-delimited JSON-RPC
2.0, so no SDK is required. Agents (OpenCode, Claude, anything MCP-capable) see
the pack through these tools.
"""

from __future__ import annotations

import base64
import json
import sys
import traceback
from pathlib import Path

from . import export as exporter
from .pack import Pack, open_pack

PROTOCOL_VERSION = "2024-11-05"
SERVER_INFO = {"name": "pack-parser", "version": "0.1.0"}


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
]


class PackServer:
    def __init__(self) -> None:
        self.pack: Pack | None = None

    # -- helpers ------------------------------------------------------------

    def _require_pack(self) -> Pack:
        if self.pack is None:
            raise RuntimeError("no pack open; call pack_open first")
        return self.pack

    def _text(self, value) -> dict:
        if not isinstance(value, str):
            value = json.dumps(value, indent=2)
        return {"content": [{"type": "text", "text": value}]}

    # -- tools --------------------------------------------------------------

    def call_tool(self, name: str, args: dict) -> dict:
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
            return self._text(self._require_pack().summary())
        if name == "list_channels":
            limit = int(args.get("limit", 200))
            chans = self._require_pack().channels()
            return self._text({"channels": [c.to_dict() for c in chans[:limit]], "count": len(chans)})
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
