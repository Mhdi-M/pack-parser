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

import os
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
    _fields: list | None = None

    @property
    def fields(self) -> list | None:
        """The decoded field tree, parsed on first use.

        Scanning no longer builds this tree (that was most of the open time);
        frames the UI or the tools actually touch pay for it individually.
        """
        if self._fields is None and self.kind == KIND_PROTO and self.payload:
            try:
                self._fields = proto.parse(self.payload)
            except proto.ProtoError:
                self._fields = []
        return self._fields

    @fields.setter
    def fields(self, value: list | None) -> None:
        self._fields = value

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

    def validate(self, deep: bool = True, max_proto: int = 400) -> dict:
        """Check every record against the container rules.

        ``deep`` re-validates a sample of protobuf payloads and every JPEG
        marker.  The report is deliberately explicit so the UI and agents can
        say *why* a recording is suspicious instead of silently showing holes.
        """
        problems: list[str] = []
        warnings: list[str] = []
        cursor = 0
        checked_jpeg = 0
        checked_proto = 0
        for record in self.records:
            if record.offset < cursor:
                problems.append(
                    f"record at {record.offset} overlaps the previous record"
                )
            cursor = max(cursor, record.end)
            if record.end > self.size:
                problems.append(
                    f"record at {record.offset} ends past the file "
                    f"({record.end} > {self.size})"
                )
            if record.kind == KIND_JPEG:
                checked_jpeg += 1
                payload = record.payload
                if not payload:
                    warnings.append(f"JPEG at {record.offset} has no payload loaded")
                elif len(payload) != record.length:
                    problems.append(
                        f"JPEG at {record.offset} length {len(payload)} != header "
                        f"{record.length}"
                    )
                elif not payload.startswith(JPEG_SOI) or not payload.endswith(JPEG_EOI):
                    problems.append(
                        f"JPEG at {record.offset} is missing SOI/EOI markers"
                    )
            elif record.kind == KIND_PROTO:
                checked_proto += 1
                if deep and record.payload and checked_proto <= max_proto:
                    try:
                        proto.validate(
                            record.payload, 0, len(record.payload), record=True
                        )
                    except proto.ProtoError as exc:
                        problems.append(
                            f"protobuf at {record.offset} failed validation: {exc}"
                        )
        if cursor > self.size:
            problems.append("records extend past the end of the file")
        if cursor < self.size:
            warnings.append(
                f"{self.size - cursor} trailing bytes are not covered by a record"
            )
        if not self.images:
            problems.append("no camera JPEG records were found")
        if not self.messages:
            problems.append("no protobuf message records were found")
        return {
            "ok": not problems,
            "path": str(self.path),
            "size": self.size,
            "records": len(self.records),
            "jpeg_records": checked_jpeg,
            "proto_records": checked_proto,
            "gap_records": len(self.gaps),
            "gap_bytes": sum(r.length for r in self.gaps),
            "problems": problems,
            "warnings": warnings,
            "deep": bool(deep),
        }


def _payload_is_jpeg(data: bytes, start: int, length: int) -> bool:
    if length < 4:
        return False
    if data[start:start + 3] != JPEG_SOI:
        return False
    return data[start + length - 2:start + length] == JPEG_EOI


def _try_proto(data: bytes, start: int, length: int) -> bool:
    if length < 2 or length > MAX_PROTO_BYTES:
        return False
    # Cheap prefilter: the first key byte must describe a real field. Keys below
    # 8 encode field number 0, and wire types 3/4/6/7 do not exist. This rejects
    # ~5/8 of all byte offsets before touching the validator.
    first = data[start]
    if first < 8 or (first & 0x7) in (3, 4, 6, 7):
        return False
    return proto.validate(data, start, start + length, record=True)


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
    if _try_proto(data, start, length):
        return KIND_PROTO, tag, length, None
    return None


class ScanCancelled(RuntimeError):
    pass


def read_pack(path: str | Path, progress=None, cancelled=None, use_cache: bool = True,
              index_dir: str | Path | None = None) -> PackData:
    path = Path(path)
    size = path.stat().st_size
    if use_cache and not os.environ.get("PACK_PARSER_NO_INDEX"):
        from . import pack_index

        cached = pack_index.load(path, directory=index_dir)
        if cached is not None:
            _fill_payloads(path, cached, size)
            if progress is not None:
                progress(size, size)
            return cached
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
        if size >= PARALLEL_SCAN_BYTES and mm is None:
            result = _scan_parallel(path, size, data, progress, cancelled)
        else:
            result = _scan(path, data, progress, cancelled)
        if use_cache and not os.environ.get("PACK_PARSER_NO_INDEX"):
            from . import pack_index

            pack_index.save(path, result, directory=index_dir)
        return result
    finally:
        if mm is not None:
            mm.close()
        if fh is not None:
            fh.close()


def _fill_payloads(path: Path, data: PackData, size: int) -> None:
    """Read cached record payloads from the file (no re-scan)."""
    fh = None
    mm = None
    if size > 256 * 1024 * 1024:
        import mmap

        fh = open(path, "rb")
        mm = mmap.mmap(fh.fileno(), 0, access=mmap.ACCESS_READ)
        raw = mm
    else:
        raw = path.read_bytes()
    try:
        for record in data.records:
            if record.kind in (KIND_JPEG, KIND_PROTO):
                start = record.offset + 8
                end = start + record.length
                record.payload = bytes(raw[start:end])
                record.fields = None
            else:
                record.payload = b""
    finally:
        if mm is not None:
            mm.close()
        if fh is not None:
            fh.close()


#: Packs at least this large are scanned in parallel chunks.  The scan is pure
#: Python byte-walking, so it dominates open time; splitting it across cores is
#: the difference between tens of seconds and a few.
PARALLEL_SCAN_BYTES = 8 * 1024 * 1024
MAX_SCAN_WORKERS = 8


def _scan_chunk(args) -> list[tuple[int, int, int, str]]:
    """Scan ``[start, end)`` of one file and return matching record headers."""
    path, start, end = args
    data = Path(path).read_bytes()
    found: list[tuple[int, int, int, str]] = []
    p = start
    while p < end:
        m = _match(data, p)
        if m is None:
            p += 1
            continue
        kind, tag, length, _ = m
        found.append((p, tag, length, kind))
        p += 8 + length
    return found


def _pack_from_matches(path: Path, size: int, data, found) -> PackData:
    found.sort(key=lambda item: item[0])
    records: list[Record] = []
    cursor = 0
    for offset, tag, length, kind in found:
        if offset < cursor:
            continue
        end = offset + 8 + length
        if offset > cursor:
            records.append(Record(cursor, 0, offset - cursor, KIND_GAP))
        payload = bytes(data[offset + 8:end]) if kind in (KIND_JPEG, KIND_PROTO) else b""
        records.append(Record(offset, tag, length, kind, payload))
        cursor = end
    if cursor < size:
        records.append(Record(cursor, 0, size - cursor, KIND_GAP))
    magic = struct.unpack_from("<I", data, 0)[0] if size >= 4 else 0
    return PackData(path=path, size=size, magic=magic, records=records)


def _scan_parallel(path: Path, size: int, data, progress=None,
                   cancelled=None) -> PackData:
    import concurrent.futures as cf
    import multiprocessing as mp
    import os

    workers = min(MAX_SCAN_WORKERS, os.cpu_count() or 1)
    if workers < 2:
        return _scan(path, data, progress, cancelled)
    step = max(1, size // workers)
    chunks = [
        (str(path), i * step, size if i == workers - 1 else (i + 1) * step)
        for i in range(workers)
    ]
    found: list[tuple[int, int, int, str]] = []
    try:
        ctx = mp.get_context("spawn")
        with cf.ProcessPoolExecutor(max_workers=workers, mp_context=ctx) as pool:
            futures = [pool.submit(_scan_chunk, chunk) for chunk in chunks]
            for done, future in enumerate(cf.as_completed(futures), 1):
                found.extend(future.result())
                if progress is not None:
                    progress(min(size, done * step), size)
                if cancelled is not None and cancelled():
                    for pending in futures:
                        pending.cancel()
                    raise ScanCancelled("scan cancelled")
    except ScanCancelled:
        raise
    except Exception:  # noqa: BLE001 - fall back to the single-process scan
        return _scan(path, data, progress, cancelled)
    return _pack_from_matches(path, size, data, found)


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
        kind, tag, length, _ = m
        payload = bytes(data[p + 8:p + 8 + length]) if kind in (KIND_JPEG, KIND_PROTO) else b""
        records.append(Record(p, tag, length, kind, payload))
        p += 8 + length

    flush_gap()
    return PackData(path=path, size=n, magic=magic, records=records)
