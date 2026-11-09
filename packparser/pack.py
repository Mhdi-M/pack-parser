"""Read Matrix `.pack` recordings.

Public surface:

    from packparser import open_pack
    pack = open_pack(r"D:\\ADAS_20260908-084810_942_0.pack")
    pack.summary()          # counts, sizes, what is opaque
    pack.frames             # paired camera image + protobuf message per frame
    pack.channels()         # channel / message-type names found in the metadata
"""

from __future__ import annotations

import json
import os
import struct
from dataclasses import dataclass, field
from pathlib import Path

from . import channels as channel_data
from . import container, proto
from .channels import ChannelSample
from .container import KIND_GAP, KIND_JPEG, KIND_PROTO, PackData, Record
from .objects import PackBox

__version__ = "0.1.0"

MMAP_THRESHOLD = 512 * 1024 * 1024


@dataclass
class Frame:
    index: int
    image: Record | None = None
    message: Record | None = None
    opaque: Record | None = None

    @property
    def offset(self) -> int:
        for r in (self.message, self.image, self.opaque):
            if r is not None:
                return r.offset
        return 0

    @property
    def tag(self) -> int:
        return self.image.tag if self.image is not None else 0

    def to_dict(self) -> dict:
        return {
            "index": self.index,
            "offset": self.offset,
            "tag": self.tag,
            "image_bytes": self.image.length if self.image else 0,
            "message_bytes": self.message.length if self.message else 0,
            "opaque_bytes": self.opaque.length if self.opaque else 0,
        }


@dataclass
class Channel:
    name: str
    count: int = 0
    first_frame: int | None = None

    def to_dict(self) -> dict:
        return {"name": self.name, "count": self.count, "first_frame": self.first_frame}


@dataclass
class Pack:
    path: Path
    data: PackData
    frames: list[Frame] = field(default_factory=list)
    _channels: list[Channel] | None = None
    _meta_fields: list | None = None
    _frame_channels: dict[int, dict[str, ChannelSample]] = field(default_factory=dict)
    _objects: dict[int, list[PackBox]] = field(default_factory=dict)
    _lanes: dict[int, list[dict]] = field(default_factory=dict)
    _ego: dict[int, dict] = field(default_factory=dict)
    _events: dict[int, dict[str, bool]] = field(default_factory=dict)
    _event_counts: dict[str, int] | None = None
    _source_size: tuple[float, float] | None = None
    _stop_distance: dict | None = None
    _homography: dict[int, tuple[float, ...] | None] = field(default_factory=dict)
    _homography_info: dict[int, dict] = field(default_factory=dict)

    # -- construction -------------------------------------------------------

    @classmethod
    def open(cls, path: str | os.PathLike, progress=None, cancelled=None,
             use_cache: bool = True, index_dir: str | os.PathLike | None = None) -> "Pack":
        path = Path(path)
        data = container.read_pack(
            path, progress=progress, cancelled=cancelled,
            use_cache=use_cache, index_dir=index_dir,
        )
        pack = cls(path=path, data=data)
        pack._build_frames()
        return pack

    def _build_frames(self) -> None:
        """Pair records by position: each camera image belongs to the protobuf
        message written just before it, and the opaque block that follows it.

        The first protobuf record doubles as the recording header: it carries the
        first sample of every channel and belongs to the first image.
        """
        records = self.data.records
        current_message: Record | None = None
        for i, r in enumerate(records):
            if r.kind == KIND_PROTO:
                current_message = r
            elif r.kind == KIND_JPEG:
                opaque = None
                for nxt in records[i + 1:]:
                    if nxt.kind == KIND_GAP:
                        opaque = nxt
                        break
                    if nxt.kind in (KIND_PROTO, KIND_JPEG):
                        break
                self.frames.append(
                    Frame(
                        index=len(self.frames),
                        image=r,
                        message=current_message,
                        opaque=opaque,
                    )
                )
                current_message = None

    # -- metadata -----------------------------------------------------------

    @property
    def meta(self) -> Record | None:
        msgs = self.data.messages
        return msgs[0] if msgs else None

    @property
    def meta_fields(self) -> list:
        if self._meta_fields is None:
            self._meta_fields = list(self.meta.fields) if self.meta else []
        return self._meta_fields

    def meta_strings(self) -> list[str]:
        return proto.summarise(self.meta_fields).strings

    def channels(self) -> list[Channel]:
        """Names advertised by the recording header plus per-message strings."""
        if self._channels is not None:
            return self._channels
        names: dict[str, Channel] = {}
        for i, s in enumerate(proto.identifiers(self.meta_strings())):
            names.setdefault(s, Channel(s))
        # Count how many frame messages mention each name.  The channel entries
        # are read with the targeted wire walk, not a full message tree.
        for frame in self.frames:
            if frame.message is None:
                continue
            seen = set(self.channels_at(frame.index))
            for name in seen:
                ch = names.get(name)
                if ch is None:
                    ch = names[name] = Channel(name)
                ch.count += 1
                if ch.first_frame is None:
                    ch.first_frame = frame.index
        self._channels = sorted(names.values(), key=lambda c: (-c.count, c.name))
        return self._channels

    def summary(self) -> dict:
        st = self.data.stats()
        channels = self.channels()
        return {
            "path": str(self.path),
            "size": st["size"],
            "magic": st["magic"],
            "frames": len(self.frames),
            "images": len(self.data.images),
            "messages": len(self.data.messages),
            "opaque_blocks": len(self.data.gaps),
            "opaque_bytes": st["gap_bytes"],
            "image_bytes": st["jpeg_bytes"],
            "channels": len(channels),
            "top_channels": [c.to_dict() for c in channels[:12]],
        }

    # -- frame access -------------------------------------------------------

    def frame(self, index: int) -> Frame:
        if not 0 <= index < len(self.frames):
            raise IndexError(f"frame {index} out of range (0..{len(self.frames) - 1})")
        return self.frames[index]

    def image_bytes(self, index: int) -> bytes:
        frame = self.frame(index)
        if frame.image is None:
            raise ValueError(f"frame {index} has no camera image")
        return frame.image.payload

    def message_fields(self, index: int) -> list:
        frame = self.frame(index)
        if frame.message is None:
            raise ValueError(f"frame {index} has no protobuf message")
        return frame.message.fields or []

    def message_dict(self, index: int) -> dict:
        return {
            "frame": index,
            "offset": self.frame(index).message.offset if self.frame(index).message else None,
            "fields": [f.to_dict() for f in self.message_fields(index)],
        }

    def message_json(self, index: int) -> str:
        return json.dumps(self.message_dict(index), indent=2)

    def message_summary(self, index: int) -> dict:
        fields = self.message_fields(index)
        s = proto.summarise(fields)
        return {
            "frame": index,
            "fields": s.fields,
            "max_depth": s.max_depth,
            "strings": s.strings[:40],
        }

    def opaque_bytes(self, index: int) -> bytes | None:
        g = self.frame(index).opaque
        if g is None:
            return None
        start = g.offset
        return self.raw(start, g.length)

    # -- channels -----------------------------------------------------------

    def channels_at(self, index: int) -> dict[str, ChannelSample]:
        """Raw per-channel payloads carried by frame ``index``'s message."""
        cached = self._frame_channels.get(index)
        if cached is not None:
            return cached
        frame = self.frame(index)
        if frame.message is None:
            found: dict[str, ChannelSample] = {}
        elif frame.message.payload:
            found = channel_data.extract_channels_raw(frame.message.payload)
        else:
            found = channel_data.extract_channels(frame.message.fields or [])
        self._frame_channels[index] = found
        return found

    def channel_names(self) -> list[str]:
        """Channel names in the order the recording header advertises them."""
        for index in range(min(2, len(self.frames))):
            names = list(self.channels_at(index))
            if names:
                return names
        return [c.name for c in self.channels()]

    def channel_sample(self, index: int, name: str) -> ChannelSample | None:
        return self.channels_at(index).get(name)

    def decode_channel(self, index: int, name: str) -> dict | None:
        """Decode one channel payload with the recovered schema."""
        sample = self.channel_sample(index, name)
        if sample is None:
            return None
        return channel_data.decode_payload(name, sample.payload)

    def objects_at(self, index: int) -> list[PackBox]:
        """Bounding boxes carried by the pack itself (no MF4 needed)."""
        cached = self._objects.get(index)
        if cached is not None:
            return cached
        boxes = channel_data.boxes_from_channels(
            self.channels_at(index), self.source_image_size()
        )
        self._objects[index] = boxes
        return boxes

    def source_image_size(self) -> tuple[float, float]:
        """Pixel size of the perception image the box coordinates live in.

        The recorded camera frame is only a small preview; ``runtime_env`` carries
        the crop the perception ran on (for example 1824 x 940), and box pixels are
        expressed in that space.
        """
        if self._source_size is not None:
            return self._source_size
        size = (1824.0, 940.0)
        for index in range(min(4, len(self.frames))):
            environment = self.decode_channel(index, "runtime_env")
            crop = (environment or {}).get("crop_area") or {}
            width = float(crop.get("ed_w") or 0.0)
            height = float(crop.get("ed_h") or 0.0)
            if width > 0 and height > 0:
                size = (width, height)
                break
        self._source_size = size
        return size

    def lanes_at(self, index: int) -> list[dict]:
        cached = self._lanes.get(index)
        if cached is not None:
            return cached
        lanes = channel_data.lanes_from_channels(
            self.channels_at(index), self.source_image_size()
        )
        self._lanes[index] = lanes
        return lanes

    def camera_projection_at(self, index: int) -> dict:
        """Ground-plane -> camera-preview homography plus fit diagnostics.

        Fitted from ``cam_freespace`` paired points.  If a frame has no sample,
        the nearest earlier frame is used so the overlay does not blink; the
        result records how many frames old that fallback is.
        """
        cached = self._homography_info.get(index)
        if cached is not None:
            return cached
        size = self.source_image_size()
        info = dict(
            channel_data.camera_homography_diagnostics_from_channels(
                self.channels_at(index), size
            )
        )
        info["fallback_frames"] = 0
        if info.get("homography") is None:
            for distance in range(1, min(40, len(self.frames))):
                older = index - distance
                if older < 0:
                    break
                older_info = channel_data.camera_homography_diagnostics_from_channels(
                    self.channels_at(older), size
                )
                if older_info.get("homography") is not None:
                    self._homography_info[older] = dict(older_info)
                    self._homography[older] = older_info.get("homography")
                    info = dict(older_info)
                    info["fallback_frames"] = distance
                    break
        self._homography_info[index] = info
        self._homography[index] = info.get("homography")
        return info

    def camera_homography_at(self, index: int) -> tuple[float, ...] | None:
        """Ground-plane -> camera-preview homography for ``index``."""
        return self.camera_projection_at(index).get("homography")

    def ego_at(self, index: int) -> dict:
        cached = self._ego.get(index)
        if cached is not None:
            return cached
        ego = channel_data.ego_from_channels(self.channels_at(index))
        self._ego[index] = ego
        return ego

    def events_at(self, index: int) -> dict[str, bool]:
        cached = self._events.get(index)
        if cached is not None:
            return cached
        active = channel_data.events_from_channels(self.channels_at(index))
        self._events[index] = active
        return active

    def event_counts(self) -> dict[str, int]:
        """How many frames each pack-native event flag is active on."""
        if self._event_counts is not None:
            return self._event_counts
        counts = {"AEB": 0, "FCW": 0, "LDW": 0}
        for index in range(len(self.frames)):
            active = self.events_at(index)
            for kind, on in active.items():
                if on:
                    counts[kind] = counts.get(kind, 0) + 1
        self._event_counts = counts
        return counts

    def stop_distance(self) -> dict:
        """Distance to the nearest detected target when the ego stops.

        The analysis is pack-native (odometry speed and object channels) and is
        cached because it walks every frame once.
        """
        if self._stop_distance is None:
            from .stop_distance import stop_target_distance

            self._stop_distance = stop_target_distance(self)
        return self._stop_distance

    # -- timing -------------------------------------------------------------

    def frame_times(self) -> list[float | None]:
        """Seconds per frame relative to the first timestamped frame.

        The frame protobuf carries a microsecond clock at field path 7.4.3.2.22
        (a millisecond copy at 4.4). Values are relative to an arbitrary boot
        epoch, so only differences are meaningful.
        """
        if getattr(self, "_frame_times", None) is not None:
            return self._frame_times
        raw: list[int | None] = []
        for frame in self.frames:
            raw.append(self._frame_clock_of(frame.message) if frame.message else None)
        first = next((v for v in raw if v is not None), None)
        if first is None:
            # No clock field (e.g. a synthetic pack): assume the reference frame
            # rate so frame indices still map to sensible times.
            self._frame_times = [i / 25.0 for i in range(len(self.frames))]
            return self._frame_times
        self._frame_times = [
            None if v is None else (v - first) / 1_000_000.0 for v in raw
        ]
        return self._frame_times

    def _frame_clock_of(self, message: Record) -> int | None:
        """Read the frame clock from the raw message without building a tree."""
        payload = message.payload
        if payload:
            for path, scale in (([4, 4], 1000), ([7, 4, 3, 2, 22], 1)):
                value = proto.find_varint(payload, path)
                if isinstance(value, int) and value > 0:
                    return value * scale
            return None
        return self._frame_clock(message.fields or [])

    @staticmethod
    def _frame_clock(fields: list) -> int | None:
        # 4.4 in milliseconds, 7.4.3.2.22 in microseconds.
        for path, scale in (([4, 4], 1000), ([7, 4, 3, 2, 22], 1)):
            value = _descend(fields, path)
            if isinstance(value, int) and value > 0:
                return value * scale
        return None

    def fps(self) -> float:
        times = [t for t in self.frame_times() if t is not None]
        if len(times) < 3:
            return 25.0
        deltas = sorted(b - a for a, b in zip(times, times[1:]) if b > a)
        if not deltas:
            return 25.0
        return 1.0 / deltas[len(deltas) // 2]

    def duration(self) -> float:
        times = [t for t in self.frame_times() if t is not None]
        return (max(times) - min(times)) if times else 0.0

    def raw(self, offset: int, length: int) -> bytes:
        """Read raw bytes straight from the pack file."""
        with open(self.path, "rb") as fh:
            fh.seek(offset)
            return fh.read(length)

    # -- search -------------------------------------------------------------

    def search(self, query: str, limit: int = 50) -> list[dict]:
        """Find frames whose decoded message contains `query` (case-insensitive)."""
        q = query.lower()
        hits: list[dict] = []
        for frame in self.frames:
            if frame.message is None:
                continue
            texts = proto.summarise(frame.message.fields).strings
            matched = [t for t in texts if q in t.lower()]
            if matched:
                hits.append({"frame": frame.index, "matches": matched[:5]})
                if len(hits) >= limit:
                    break
        return hits

    # -- image geometry -----------------------------------------------------

    def image_size(self, index: int) -> tuple[int, int] | None:
        """Parse the JPEG SOF header to get (width, height)."""
        return jpeg_size(self.image_bytes(index))


def _descend(fields, path: list[int]):
    """Follow a chain of field numbers, tolerating repeated fields."""
    if not path or not isinstance(fields, list):
        return None
    head, rest = path[0], path[1:]
    for f in fields:
        if f.number != head:
            continue
        if not rest:
            return f.value if not isinstance(f.value, list) else None
        if isinstance(f.value, list):
            found = _descend(f.value, rest)
            if found is not None:
                return found
    return None


def jpeg_size(data: bytes) -> tuple[int, int] | None:
    i = 2
    n = len(data)
    while i + 9 < n:
        if data[i] != 0xFF:
            i += 1
            continue
        marker = data[i + 1]
        if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
            h, w = struct.unpack_from(">HH", data, i + 5)
            return w, h
        if marker in (0xD8, 0xD9):
            i += 2
            continue
        seg = struct.unpack_from(">H", data, i + 2)[0]
        i += 2 + seg
    return None


def open_pack(path: str | os.PathLike, progress=None, cancelled=None,
              use_cache: bool = True, index_dir: str | os.PathLike | None = None) -> Pack:
    return Pack.open(
        path, progress=progress, cancelled=cancelled,
        use_cache=use_cache, index_dir=index_dir,
    )
