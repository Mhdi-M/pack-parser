"""Right-hand agent panel: a DeepSeek chat that can actually read the open pack.

The model gets a small tool surface (the same data the MCP server exposes), so
answers are grounded in the file instead of the prompt.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request

from PySide6.QtCore import QSettings, Qt, QThread, Signal
from PySide6.QtWidgets import (
    QComboBox,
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
MODELS = ["deepseek-chat", "deepseek-reasoner"]

SYSTEM_PROMPT = """You are the assistant inside pack-parser, a tool that reads Matrix
Client `.pack` recordings. You can call tools to inspect the file the user opened.

What is known about the format:
- A pack is [u32 tag][u32 length][payload] records. Payloads are either JPEG camera
  images or protobuf messages.
- The first protobuf record is the recording header; it lists channel names such as
  camera_runtime, vehicle_result, boxes_3d_raw, cam_freespace.
- Each frame is: protobuf message, camera JPEG, then an opaque ~37 KB block that is
  not decoded yet. The protobuf schema (descriptor set) is NOT available, so
  messages are decoded generically as field numbers.

Rules:
- Use tools whenever the answer depends on the pack contents. Never invent frame
  counts, channel names, or image contents.
- Be concrete: quote frame indices, byte sizes, field numbers, strings.
- If something cannot be decoded yet, say so plainly and explain what is available.
- Keep replies short unless the user asks for detail.
"""

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "pack_info",
            "description": "Summary of the open pack (frames, sizes, channels).",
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
            "description": "Details of one frame: sizes, image resolution, message strings.",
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
            "description": "Generic decoded protobuf for a frame. Can be very large; use only when needed.",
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
            "description": "Search decoded strings across all frame messages.",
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
            "description": "Export channels/frames to a directory on disk.",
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
]

MAX_TOOL_CHARS = 6000


def execute_tool(pack: Pack, name: str, args: dict) -> str:
    try:
        if name == "pack_info":
            return json.dumps(pack.summary(), indent=2)
        if name == "list_channels":
            limit = int(args.get("limit", 60))
            return json.dumps([c.to_dict() for c in pack.channels()[:limit]], indent=2)
        if name == "list_frames":
            start = int(args.get("start", 0))
            count = int(args.get("count", 20))
            return json.dumps([f.to_dict() for f in pack.frames[start:start + count]], indent=2)
        if name == "get_frame":
            idx = int(args["index"])
            frame = pack.frame(idx)
            out = frame.to_dict()
            out["image_size"] = pack.image_size(idx) if frame.image else None
            out["message"] = pack.message_summary(idx) if frame.message else None
            return json.dumps(out, indent=2)
        if name == "get_message":
            return pack.message_json(int(args["index"]))
        if name == "search":
            return json.dumps(pack.search(str(args["query"]), int(args.get("limit", 30))), indent=2)
        if name == "export":
            manifest = exporter.export(
                pack, args["out_dir"], args.get("channels"), args.get("frames")
            )
            return json.dumps(manifest, indent=2)
        return f"error: unknown tool {name}"
    except Exception as exc:  # noqa: BLE001
        return f"error: {type(exc).__name__}: {exc}"


class ChatWorker(QThread):
    """Runs the tool-calling loop off the UI thread."""

    toolUsed = Signal(str, str)      # name, compact result
    assistantText = Signal(str)      # text produced by the model
    failed = Signal(str)
    finishedWith = Signal(list)      # full message history

    def __init__(self, api_key: str, model: str, messages: list, pack: Pack, parent=None):
        super().__init__(parent)
        self.api_key = api_key
        self.model = model
        self.messages = messages
        self.pack = pack

    def _post(self, payload: dict) -> dict:
        req = urllib.request.Request(
            f"{DEFAULT_BASE}/chat/completions",
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.api_key}",
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=180) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def run(self) -> None:  # noqa: D401
        try:
            for _ in range(6):
                reply = self._post({
                    "model": self.model,
                    "messages": self.messages,
                    "tools": TOOLS,
                    "tool_choice": "auto",
                })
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
                    fn = call["function"]
                    name = fn.get("name", "")
                    try:
                        args = json.loads(fn.get("arguments") or "{}")
                    except json.JSONDecodeError:
                        args = {}
                    result = execute_tool(self.pack, name, args)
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
            body = exc.read().decode("utf-8", "replace")[:400]
            self.failed.emit(f"HTTP {exc.code}: {body}")
        except urllib.error.URLError as exc:
            self.failed.emit(f"network error: {exc.reason}")
        except Exception as exc:  # noqa: BLE001
            self.failed.emit(f"{type(exc).__name__}: {exc}")
        finally:
            self.finishedWith.emit(self.messages)


class AgentPanel(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("panel")
        self.pack: Pack | None = None
        self.messages: list = []
        self.worker: ChatWorker | None = None
        self.settings = QSettings("pack-parser", "pack-parser")

        title = QLabel("Agent")
        title.setObjectName("sectionTitle")
        self.status = QLabel("no pack open")
        self.status.setObjectName("muted")
        self.model_box = QComboBox()
        self.model_box.addItems(MODELS)
        self.model_box.setCurrentText(self.settings.value("model", MODELS[0], type=str))

        head = QHBoxLayout()
        head.addWidget(title)
        head.addStretch(1)
        head.addWidget(self.model_box)

        self.key_edit = QLineEdit()
        self.key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.key_edit.setPlaceholderText("DEEPSEEK_API_KEY")
        self.key_edit.setText(self.settings.value("api_key", "", type=str) or os.environ.get("DEEPSEEK_API_KEY", ""))

        self.btn_connect = QPushButton("Connect")
        self.btn_connect.clicked.connect(self.connect_agent)

        key_row = QHBoxLayout()
        key_row.addWidget(self.key_edit, 1)
        key_row.addWidget(self.btn_connect)

        self.chat = QTextBrowser()
        self.chat.setOpenExternalLinks(True)
        self.chat.setStyleSheet(
            "QTextBrowser { padding: 8px; }"
        )
        self.chat.setHtml(
            "<p style='color:#9aa2ad'>Connect DeepSeek, then ask about the pack. "
            "The agent can inspect frames, channels, images and run exports.</p>"
        )

        self.input = QPlainTextEdit()
        self.input.setPlaceholderText("Ask about this pack...  (Ctrl+Enter to send)")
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
        lay.addLayout(key_row)
        lay.addWidget(self.chat, 1)
        lay.addWidget(self.input)
        lay.addLayout(send_row)

        self._update_ready()

    # -- lifecycle ---------------------------------------------------------

    def eventFilter(self, obj, event):  # noqa: N802
        if obj is self.input and event.type() == event.Type.KeyPress:
            if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and event.modifiers() & Qt.KeyboardModifier.ControlModifier:
                self.send()
                return True
        return super().eventFilter(obj, event)

    def set_pack(self, pack: Pack) -> None:
        self.pack = pack
        self.messages = []
        self.chat.setHtml(
            f"<p style='color:#9aa2ad'>Pack loaded: <b>{pack.path.name}</b><br>"
            f"{len(pack.frames)} frames, {len(pack.channels())} channels.<br>"
            "Ask a question, or try “summarise this pack” or “what channels are present?”</p>"
        )
        self._update_ready()

    def _update_ready(self) -> None:
        key = self.key_edit.text().strip()
        if self.pack is None:
            self.status.setText("no pack open")
        elif not key:
            self.status.setText("set a DeepSeek API key to chat (get one at platform.deepseek.com)")
        else:
            self.status.setText("ready - DeepSeek " + self.model_box.currentText())
        self.btn_send.setEnabled(self.pack is not None and bool(key) and self.worker is None)

    # -- actions -----------------------------------------------------------

    def connect_agent(self) -> None:
        key = self.key_edit.text().strip()
        self.settings.setValue("api_key", key)
        self.settings.setValue("model", self.model_box.currentText())
        if not key:
            self.status.setText("enter an API key first")
            self._update_ready()
            return
        self.status.setText("checking key...")
        try:
            req = urllib.request.Request(
                f"{DEFAULT_BASE}/models",
                headers={"Authorization": f"Bearer {key}"},
            )
            with urllib.request.urlopen(req, timeout=15) as resp:
                json.loads(resp.read().decode("utf-8"))
            self.status.setText("connected - DeepSeek " + self.model_box.currentText())
        except Exception as exc:  # noqa: BLE001
            self.status.setText(f"connection failed: {exc}")
        self._update_ready()

    def reset(self) -> None:
        self.messages = []
        if self.pack is not None:
            self.set_pack(self.pack)

    def _append(self, role: str, text: str, color: str) -> None:
        safe = (
            text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("\n", "<br>")
        )
        self.chat.append(
            f"<div style='margin:8px 0'><span style='color:{color};font-weight:600'>{role}</span>"
            f"<div style='color:#e6e8ea'>{safe}</div></div>"
        )
        self.chat.verticalScrollBar().setValue(self.chat.verticalScrollBar().maximum())

    def send(self) -> None:
        if self.pack is None or self.worker is not None:
            return
        text = self.input.toPlainText().strip()
        if not text:
            return
        key = self.key_edit.text().strip()
        if not key:
            self.status.setText("enter a DeepSeek API key first")
            return
        self.input.clear()
        self._append("you", text, "#4f9cf9")

        if not self.messages:
            self.messages.append({"role": "system", "content": SYSTEM_PROMPT})
        self.messages.append({"role": "user", "content": text})

        self.worker = ChatWorker(key, self.model_box.currentText(), self.messages, self.pack, self)
        self.worker.assistantText.connect(lambda t: self._append("agent", t, "#7bd88f"))
        self.worker.toolUsed.connect(self._tool_used)
        self.worker.failed.connect(lambda m: self._append("error", m, "#ff7b72"))
        self.worker.finishedWith.connect(self._done)
        self.btn_send.setEnabled(False)
        self.status.setText("thinking...")
        self.worker.start()

    def _tool_used(self, name: str, result: str) -> None:
        first = result.splitlines()[0] if result else ""
        self.chat.append(
            f"<div style='margin:2px 0;color:#9aa2ad;font-size:11px'>"
            f"tool {name} &rarr; {first[:120]}</div>"
        )

    def _done(self, messages: list) -> None:
        self.messages = messages
        self.worker = None
        self._update_ready()
        self.status.setText("ready - DeepSeek " + self.model_box.currentText())
