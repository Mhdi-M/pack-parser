"""Generic protobuf wire-format reader.

The Matrix `.pack` carries protobuf messages whose schema is loaded dynamically by
the client (`DynamicMessage` + `DescriptorPool`). We do not have that descriptor
set, so this module decodes the *wire format* only: field numbers, wire types and
values, with a best-effort attempt at nesting. No schema, no guessing about names.

Two entry points matter for scanning large files:

``validate(buf, start, end)``
    Pure structural check. Walks the wire format without allocating anything, so
    it is cheap enough to run at every candidate offset.

``parse(buf, start, end)``
    Builds the field tree. Only called once a region is known to be valid.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field
from typing import Any

WIRE_VARINT = 0
WIRE_FIXED64 = 1
WIRE_LEN = 2
WIRE_FIXED32 = 5

VALID_WIRES = (WIRE_VARINT, WIRE_FIXED64, WIRE_LEN, WIRE_FIXED32)
MAX_FIELD_NUMBER = 536_870_911


class ProtoError(ValueError):
    pass


@dataclass
class Field:
    number: int
    wire: int
    value: Any  # int | float | bytes | list["Field"]
    raw: bytes = b""

    def as_text(self) -> str | None:
        """Return the value as text when it looks like a printable ASCII string."""
        if self.wire != WIRE_LEN or not isinstance(self.value, bytes):
            return None
        try:
            s = self.value.decode("ascii")
        except UnicodeDecodeError:
            return None
        if len(s) < 3:
            return None
        if all(32 <= ord(c) < 127 for c in s):
            return s
        return None

    def to_dict(self) -> dict:
        if isinstance(self.value, list):
            body: Any = [f.to_dict() for f in self.value]
        elif isinstance(self.value, bytes):
            txt = self.as_text()
            body = txt if txt is not None else f"<{len(self.value)} bytes>"
        else:
            body = self.value
        return {"field": self.number, "wire": self.wire, "value": body}


def _read_varint(buf, i: int, end: int) -> tuple[int, int]:
    value = 0
    shift = 0
    while True:
        if i >= end:
            raise ProtoError("truncated varint")
        byte = buf[i]
        i += 1
        value |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return value, i
        shift += 7
        if shift > 63:
            raise ProtoError("varint too long")


def _skip_varint(buf, i: int, end: int) -> int:
    for _ in range(10):
        if i >= end:
            raise ProtoError("truncated varint")
        byte = buf[i]
        i += 1
        if not byte & 0x80:
            return i
    raise ProtoError("varint too long")


def validate(
    buf,
    start: int = 0,
    end: int | None = None,
    record: bool = False,
) -> bool:
    """True when ``buf[start:end]`` is exactly one non-empty protobuf message.

    With ``record=True`` the extra sanity guard used when hunting for records in
    raw file bytes is applied: a message with fewer than three top-level fields
    must carry at least one printable string.  This rejects random binary that
    happens to line up, while keeping the check allocation-free.
    """
    end = len(buf) if end is None else end
    if start >= end:
        return False
    i = start
    fields = 0
    spans: list[tuple[int, int]] = []
    try:
        while i < end:
            key, i = _read_varint(buf, i, end)
            number = key >> 3
            wire = key & 0x7
            if number == 0 or number > MAX_FIELD_NUMBER:
                return False
            fields += 1
            if wire == WIRE_VARINT:
                i = _skip_varint(buf, i, end)
            elif wire == WIRE_FIXED64:
                i += 8
            elif wire == WIRE_FIXED32:
                i += 4
            elif wire == WIRE_LEN:
                length, i = _read_varint(buf, i, end)
                if record and fields < 3:
                    spans.append((i, i + length))
                i += length
            else:
                return False
            if i > end:
                return False
    except ProtoError:
        return False
    if i != end:
        return False
    if record and fields < 3:
        for s, e in spans:
            if e - s >= 3 and all(32 <= b < 127 for b in buf[s:e]):
                return True
        return False
    return True


def iter_fields(buf, start: int = 0, end: int | None = None):
    """Walk the wire format without building objects.

    Yields ``(number, wire, value, raw_start, raw_end)``.  ``value`` is the
    integer for varints and ``None`` otherwise; length-delimited values are
    described by their byte span so callers only copy what they need.
    """
    end = len(buf) if end is None else end
    i = start
    while i < end:
        key, i = _read_varint(buf, i, end)
        number = key >> 3
        wire = key & 0x7
        if number == 0 or number > MAX_FIELD_NUMBER:
            raise ProtoError(f"implausible field number {number}")
        if wire == WIRE_VARINT:
            value, i = _read_varint(buf, i, end)
            yield number, wire, value, -1, -1
        elif wire == WIRE_FIXED64:
            if i + 8 > end:
                raise ProtoError("truncated fixed64")
            i += 8
            yield number, wire, None, -1, -1
        elif wire == WIRE_FIXED32:
            if i + 4 > end:
                raise ProtoError("truncated fixed32")
            i += 4
            yield number, wire, None, -1, -1
        elif wire == WIRE_LEN:
            length, i = _read_varint(buf, i, end)
            stop = i + length
            if stop > end:
                raise ProtoError("length overruns buffer")
            yield number, wire, None, i, stop
            i = stop
        else:
            raise ProtoError(f"unsupported wire type {wire}")


def find_varint(buf, path: list[int], start: int = 0, end: int | None = None):
    """Follow a field-number chain and return the first matching varint.

    Only the fields on the requested path are inspected, so reading one value
    (for example the frame clock) does not pay for a full message tree.
    """
    if not path:
        return None
    end = len(buf) if end is None else end
    head, rest = path[0], path[1:]
    try:
        for number, wire, value, s, e in iter_fields(buf, start, end):
            if number != head:
                continue
            if not rest:
                if wire == WIRE_VARINT:
                    return int(value)
                return None
            if wire == WIRE_LEN:
                found = find_varint(buf, rest, s, e)
                if found is not None:
                    return found
    except ProtoError:
        return None
    return None


def parse(buf, start: int = 0, end: int | None = None) -> list[Field]:
    """Parse one protobuf message. Raises ProtoError when malformed."""
    end = len(buf) if end is None else end
    fields: list[Field] = []
    i = start
    while i < end:
        key, i = _read_varint(buf, i, end)
        number = key >> 3
        wire = key & 0x7
        if number == 0 or number > MAX_FIELD_NUMBER:
            raise ProtoError(f"implausible field number {number}")
        if wire == WIRE_VARINT:
            value, i = _read_varint(buf, i, end)
            fields.append(Field(number, wire, value))
        elif wire == WIRE_FIXED64:
            if i + 8 > end:
                raise ProtoError("truncated fixed64")
            raw = bytes(buf[i:i + 8])
            fields.append(Field(number, wire, raw, raw))
            i += 8
        elif wire == WIRE_FIXED32:
            if i + 4 > end:
                raise ProtoError("truncated fixed32")
            raw = bytes(buf[i:i + 4])
            fields.append(Field(number, wire, struct.unpack("<f", raw)[0], raw))
            i += 4
        elif wire == WIRE_LEN:
            length, i = _read_varint(buf, i, end)
            if i + length > end:
                raise ProtoError("length overruns buffer")
            raw = bytes(buf[i:i + length])
            fields.append(Field(number, wire, _maybe_nested(raw), raw))
            i += length
        else:
            raise ProtoError(f"unsupported wire type {wire}")
    return fields


def _maybe_nested(raw: bytes) -> Any:
    """Return nested fields when `raw` is convincingly a message, else the bytes."""
    if len(raw) < 2:
        return raw
    if not validate(raw):
        return raw
    try:
        nested = parse(raw)
    except ProtoError:
        return raw
    if not nested or nested[0].number > 4096:
        return raw
    return nested


@dataclass
class Summary:
    fields: int = 0
    max_depth: int = 0
    strings: list[str] = field(default_factory=list)


def summarise(fields: list[Field], depth: int = 0, acc: Summary | None = None) -> Summary:
    acc = acc or Summary()
    acc.fields += len(fields)
    acc.max_depth = max(acc.max_depth, depth)
    for f in fields:
        if isinstance(f.value, list):
            summarise(f.value, depth + 1, acc)
        else:
            txt = f.as_text()
            if txt:
                acc.strings.append(txt)
    return acc


_IDENT_RE = None


def identifiers(texts: list[str]) -> list[str]:
    """Filter strings that look like protobuf message/channel identifiers."""
    global _IDENT_RE
    if _IDENT_RE is None:
        import re
        _IDENT_RE = re.compile(r"^[a-z][a-z0-9_]{3,40}$")
    return [s for s in texts if _IDENT_RE.match(s)]


def walk(fields: list[Field]):
    """Yield every field, depth first."""
    for f in fields:
        yield f
        if isinstance(f.value, list):
            yield from walk(f.value)
