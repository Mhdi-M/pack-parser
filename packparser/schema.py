"""Schema-driven protobuf decoder for Matrix Client channel payloads.

The recording header names every channel, and each frame message carries the
channel's protobuf payload as raw bytes.  The message definitions themselves
are not in the pack; they were recovered from the Matrix Client binaries
(``internalprotoviewer/ProtoViewer.exe`` embeds the generated C++ descriptors)
and are stored as ``schemas/schema.json``.

This module turns those definitions plus a payload into plain Python values.
It deliberately depends only on the standard library so the frozen GUI stays
light: the generic wire parser in :mod:`packparser.proto` already walks tags and
lengths, we only add names, types and repeated/packed handling.
"""

from __future__ import annotations

import json
import struct
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from . import proto

SCHEMA_PATH = Path(__file__).with_name("schemas") / "schema.json"

SCALAR_TYPES = {
    "double", "float", "int64", "uint64", "int32", "fixed64", "fixed32",
    "bool", "string", "bytes", "uint32", "sfixed32", "sfixed64", "sint32",
    "sint64", "enum", "message",
}

PACKED_NUMERIC = {
    "double", "float", "int64", "uint64", "int32", "fixed64", "fixed32",
    "bool", "uint32", "sfixed32", "sfixed64", "sint32", "sint64", "enum",
}


@dataclass(frozen=True)
class FieldDef:
    name: str
    number: int
    label: str
    type: str
    type_name: str = ""

    @property
    def repeated(self) -> bool:
        return self.label == "repeated"

    @property
    def is_message(self) -> bool:
        return self.type == "message"


class SchemaError(ValueError):
    pass


class Schema:
    """Message and enum definitions keyed by fully qualified name."""

    def __init__(self, raw: dict | None = None):
        self._raw = raw if raw is not None else load_schema_json()
        self._messages: dict[str, dict[int, FieldDef]] = {}
        self._enums: dict[str, dict[int, str]] = {}
        self._build()

    # -- construction -------------------------------------------------------

    def _build(self) -> None:
        for entry in self._raw.values():
            package = entry.get("package") or ""
            for enum in entry.get("enums") or []:
                full = f"{package}.{enum['name']}" if package else enum["name"]
                self._enums[full] = {
                    int(value): name for name, value in (enum.get("values") or {}).items()
                }
            for message in entry.get("messages") or []:
                self._add_message(message, package)

    def _add_message(self, message: dict, prefix: str) -> None:
        full = f"{prefix}.{message['name']}" if prefix else message["name"]
        fields: dict[int, FieldDef] = {}
        for item in message.get("fields") or []:
            definition = FieldDef(
                name=item["name"],
                number=int(item["number"]),
                label=item.get("label") or "optional",
                type=item.get("type") or "bytes",
                type_name=item.get("type_name") or "",
            )
            fields[definition.number] = definition
        self._messages[full] = fields
        for nested in message.get("nested") or []:
            self._add_message(nested, full)

    # -- public api ---------------------------------------------------------

    def has_message(self, type_name: str) -> bool:
        return type_name in self._messages

    def message_count(self) -> int:
        return len(self._messages)

    def fields(self, type_name: str) -> dict[int, FieldDef]:
        fields = self._messages.get(type_name)
        if fields is None:
            raise SchemaError(f"unknown message type {type_name!r}")
        return fields

    def decode(self, type_name: str, data: bytes) -> dict:
        """Decode ``data`` as message ``type_name`` into a plain dict."""
        if not data:
            return {}
        try:
            raw_fields = proto.parse(data)
        except proto.ProtoError as exc:
            raise SchemaError(f"{type_name}: {exc}") from exc
        return self._decode_fields(type_name, raw_fields)

    def try_decode(self, type_name: str, data: bytes) -> dict | None:
        try:
            return self.decode(type_name, data)
        except SchemaError:
            return None

    def decode_if_known(self, data: bytes, candidates: list[str]) -> tuple[str, dict] | None:
        """Try candidate message types and return the first that decodes."""
        for name in candidates:
            if not self.has_message(name):
                continue
            decoded = self.try_decode(name, data)
            if decoded is not None:
                return name, decoded
        return None

    # -- internals ----------------------------------------------------------

    def _decode_fields(self, type_name: str, raw_fields: list) -> dict:
        fields = self._messages.get(type_name)
        out: dict = {}
        for item in raw_fields:
            definition = fields.get(item.number) if fields else None
            if definition is None:
                unknown = out.setdefault("_unknown", [])
                unknown.append(
                    {"field": item.number, "wire": item.wire, "value": _generic(item)}
                )
                continue
            value = self._decode_value(definition, item)
            if definition.repeated:
                out.setdefault(definition.name, []).extend(value)
            elif value:
                out[definition.name] = value[0]
        return out

    def _decode_value(self, definition: FieldDef, item) -> list:
        """Return a list of values (one item, or many when packed)."""
        kind = definition.type
        if kind == "message":
            if item.wire == proto.WIRE_LEN:
                return [self.decode(definition.type_name, item.raw)]
            return []
        if kind == "string":
            if item.wire != proto.WIRE_LEN:
                return []
            return [item.raw.decode("utf-8", "replace")]
        if kind == "bytes":
            if item.wire != proto.WIRE_LEN:
                return []
            return [item.raw]
        if kind == "enum":
            if item.wire == proto.WIRE_LEN and definition.repeated:
                return [self._enum(definition, v) for v in _unpack(definition.type, item.raw)]
            return [self._enum(definition, _scalar(definition.type, item))]
        if kind in SCALAR_TYPES:
            if item.wire == proto.WIRE_LEN and definition.repeated:
                return [
                    _from_raw(kind, item.raw, offset, size)
                    for offset, size in _packed_offsets(kind, item.raw)
                ]
            return [_scalar(kind, item)]
        return [_generic(item)]

    def _enum(self, definition: FieldDef, value) -> object:
        if not isinstance(value, int):
            return value
        return self._enums.get(definition.type_name, {}).get(value, value)


def _generic(item) -> object:
    if item.wire == proto.WIRE_FIXED32:
        return struct.unpack("<f", item.raw)[0]
    if item.wire == proto.WIRE_FIXED64:
        return struct.unpack("<d", item.raw)[0]
    if item.wire == proto.WIRE_LEN:
        text = item.as_text()
        if text is not None:
            return text
        return item.raw
    return item.value


def _unpack(kind: str, raw: bytes) -> list[int]:
    return [_from_raw(kind, raw, offset, size) for offset, size in _packed_offsets(kind, raw)]


def _packed_offsets(kind: str, raw: bytes):
    if kind in ("fixed32", "sfixed32", "float"):
        size = 4
    elif kind in ("fixed64", "sfixed64", "double"):
        size = 8
    else:
        # varint-packed: walk the buffer
        i = 0
        while i < len(raw):
            start = i
            while i < len(raw) and raw[i] & 0x80:
                i += 1
            i += 1
            yield start, i - start
        return
    for offset in range(0, len(raw) - size + 1, size):
        yield offset, size


def _from_raw(kind: str, raw: bytes, offset: int, size: int):
    chunk = raw[offset:offset + size]
    if kind == "float":
        return struct.unpack("<f", chunk)[0]
    if kind == "double":
        return struct.unpack("<d", chunk)[0]
    if kind == "fixed32":
        return struct.unpack("<I", chunk)[0]
    if kind == "sfixed32":
        return struct.unpack("<i", chunk)[0]
    if kind == "fixed64":
        return struct.unpack("<Q", chunk)[0]
    if kind == "sfixed64":
        return struct.unpack("<q", chunk)[0]
    value = 0
    shift = 0
    for byte in chunk:
        value |= (byte & 0x7F) << shift
        shift += 7
    if kind == "sint32" or kind == "sint64":
        return (value >> 1) ^ -(value & 1)
    if kind == "bool":
        return bool(value)
    if kind == "int32":
        value &= 0xFFFFFFFF
        return value - 0x100000000 if value & 0x80000000 else value
    if kind == "int64":
        value &= 0xFFFFFFFFFFFFFFFF
        return value - 0x10000000000000000 if value & 0x8000000000000000 else value
    if kind == "uint32":
        return value & 0xFFFFFFFF
    if kind == "uint64":
        return value & 0xFFFFFFFFFFFFFFFF
    return value


def _scalar(kind: str, item):
    if item.wire == proto.WIRE_VARINT:
        raw = b""
        value = item.value
        if kind == "sint32" or kind == "sint64":
            return (value >> 1) ^ -(value & 1)
        if kind == "bool":
            return bool(value)
        if kind == "int32":
            value &= 0xFFFFFFFF
            return value - 0x100000000 if value & 0x80000000 else value
        if kind == "int64":
            value &= 0xFFFFFFFFFFFFFFFF
            return value - 0x10000000000000000 if value & 0x8000000000000000 else value
        if kind == "uint32":
            return value & 0xFFFFFFFF
        return value
    if item.wire == proto.WIRE_FIXED32:
        if kind == "float":
            return struct.unpack("<f", item.raw)[0]
        return struct.unpack("<I", item.raw)[0]
    if item.wire == proto.WIRE_FIXED64:
        if kind == "double":
            return struct.unpack("<d", item.raw)[0]
        return struct.unpack("<Q", item.raw)[0]
    return _generic(item)


@lru_cache(maxsize=1)
def load_schema_json() -> dict:
    with open(SCHEMA_PATH, "r", encoding="utf-8") as handle:
        return json.load(handle)


@lru_cache(maxsize=1)
def get_schema() -> Schema:
    return Schema()


def decode(type_name: str, data: bytes) -> dict:
    return get_schema().decode(type_name, data)
