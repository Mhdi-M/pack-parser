"""Matrix `.pack` container reader.

Layout as recovered from `ADAS_20260908-084810_942_0.pack` (see notes/container.md):

    record := [u32 tag][u32 length][payload]

`payload` is either a JPEG image (SOI `FF D8 FF` .. EOI `FF D9`, length exact) or a
protobuf message. Every one of the 315 images in the sample validates against this
rule with `length == actual JPEG byte length`.

Not everything in the file is a record yet: the region carrying the per-message
index and some channel payloads does not resynchronise, so the reader records those
as `gap` records instead of guessing. That is deliberate - a gap is a known unknown.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field
from pathlib import Path

from . import proto

JPEG_SOI = b"\xff\xd8\xff"
JPEG_EOI = b"\xff\xd9"

KIND_JPEG = "jpeg"
KIND_PROTO = "proto"
KIND_EMPTY = "empty"
KIND_GAP = "gap"

MAX_PROTO_BYTES = 8 * 1024 * 1024


@dataclass
class Record:
    offset: int
    tag: int
    length: int
    kind: str
    payload: bytes = b""
    fields: list | None = None

    @property
    def end(self) -> int:
        if self.kind == KIND_GAP:
            return self.offset + self.length
        return self.offset + 8 + self.length

    def to_dict(self, include_payload: bool = False) -> dict:
        d = {
            "offset": self.offset,
            "tag": self.tag,
            "length": self.length,
            "kind": self.kind,
        }
        if include_payload and self.kind == KIND_PROTO:
            d["fields"] = [f.to_dict() for f in (self.fields or [])]
        return d


@dataclass
class PackData:
    path: Path
    size: int
    magic: int
    records: list[Record] = field(default_factory=list)

    @property
    def images(self) -> list[Record]:
        return [r for r in self.records if r.kind == KIND_JPEG]

    @property
    def messages(self) -> list[Record]:
        return [r for r in self.records if r.kind == KIND_PROTO]

    @property
    def gaps(self) -> list[Record]:
        return [r for r in self.records if r.kind == KIND_GAP]

    def stats(self) -> dict:
        kinds: dict[str, int] = {}
        for r in self.records:
            kinds[r.kind] = kinds.get(r.kind, 0) + 1
        return {
            "path": str(self.path),
            "size": self.size,
            "magic": self.magic,
            "records": len(self.records),
            "kinds": kinds,
            "gap_bytes": sum(r.length for r in self.gaps),
            "jpeg_bytes": sum(r.length for r in self.images),
        }


def _payload_is_jpeg(data: bytes, start: int, length: int) -> bool:
    if length < 4:
        return False
    if data[start:start + 3] != JPEG_SOI:
        return False
    return data[start + length - 2:start + length] == JPEG_EOI


def _try_proto(data: bytes, start: int, length: int):
    if length < 2 or length > MAX_PROTO_BYTES:
        return None
    # Cheap prefilter: the first key byte must describe a real field. Keys below
    # 8 encode field number 0, and wire types 3/4/6/7 do not exist. This rejects
    # ~5/8 of all byte offsets before touching the validator.
    first = data[start]
    if first < 8 or (first & 0x7) in (3, 4, 6, 7):
        return None
    end = start + length
    if not proto.validate(data, start, end):
        return None
    try:
        fields = proto.parse(data, start, end)
    except proto.ProtoError:
        return None
    if not fields:
        return None
    # Guard against random bytes that happen to parse: require either several
    # fields or at least one printable identifier-ish string.
    if len(fields) < 3:
        if not any(f.as_text() for f in fields):
            return None
    return fields


def _match(data: bytes, p: int, allow_empty: bool = True) -> tuple[str, int, int, object] | None:
    """Try to match a record at offset p. Returns (kind, tag, length, fields)."""
    n = len(data)
    if p + 8 > n:
        return None
    tag, length = struct.unpack_from("<II", data, p)
    start = p + 8
    if length == 0:
        # A zero-length record is only believable when another record follows it
        # immediately; otherwise "the next u32 happens to be zero" would let the
        # scanner skip eight bytes of real data anywhere in the file.
        if not allow_empty:
            return None
        if p + 8 < n and _match(data, p + 8, allow_empty=False) is None:
            return None
        return KIND_EMPTY, tag, 0, None
    if start + length > n:
        return None
    if _payload_is_jpeg(data, start, length):
        return KIND_JPEG, tag, length, None
    fields = _try_proto(data, start, length)
    if fields is not None:
        return KIND_PROTO, tag, length, fields
    return None


class ScanCancelled(RuntimeError):
    pass


def read_pack(path: str | Path, progress=None, cancelled=None) -> PackData:
    path = Path(path)
    size = path.stat().st_size
    # Large recordings are scanned through a memory map; payload bytes are still
    # copied out record by record, so the map can be released afterwards.
    fh = None
    mm = None
    if size > 256 * 1024 * 1024:
        import mmap
        fh = open(path, "rb")
        mm = mmap.mmap(fh.fileno(), 0, access=mmap.ACCESS_READ)
        data = mm
    else:
        data = path.read_bytes()
    try:
        return _scan(path, data, progress, cancelled)
    finally:
        if mm is not None:
            mm.close()
        if fh is not None:
            fh.close()


def _scan(path: Path, data, progress=None, cancelled=None) -> PackData:
    size = len(data)
    magic = struct.unpack_from("<I", data, 0)[0] if size >= 4 else 0

    records: list[Record] = []
    n = size
    p = 0
    gap_start = 0
    gap_len = 0
    next_tick = 0

    def flush_gap():
        nonlocal gap_start, gap_len
        if gap_len:
            records.append(Record(gap_start, 0, gap_len, KIND_GAP))
        gap_len = 0

    while p < n:
        if progress is not None and p >= next_tick:
            progress(p, n)
            next_tick = p + 1_048_576
            if cancelled is not None and cancelled():
                raise ScanCancelled("scan cancelled")
        m = _match(data, p)
        if m is None:
            if gap_len == 0:
                gap_start = p
            gap_len += 1
            p += 1
            continue
        flush_gap()
        kind, tag, length, fields = m
        payload = bytes(data[p + 8:p + 8 + length]) if kind in (KIND_JPEG, KIND_PROTO) else b""
        records.append(Record(p, tag, length, kind, payload, fields))
        p += 8 + length

    flush_gap()
    return PackData(path=path, size=n, magic=magic, records=records)
