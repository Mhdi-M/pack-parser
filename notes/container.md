# Container notes for Matrix Client `.pack`

All numbers below come from `ADAS_20260908-084810_942_0.pack`
(31,627,161 bytes) unless stated otherwise.

## Confirmed

```
record := [u32 tag][u32 length][payload]
```

* `payload` is either a JPEG (`FF D8 FF` … `FF D9`) or a protobuf message.
* For all 314 image records `length` equals the exact JPEG byte length, and the
  payload begins immediately after the 8-byte header.
* The file does not start with a magic string; bytes 0..3 are the u32 `786`
  (interpreted as `tag`), followed by the first record length `46174`.

## File map

| offset | tag | length | content |
| --- | --- | --- | --- |
| `0x000000` | 786 | 46174 | frame 0 bundle: channel registry + first samples |
| `0x00B466` | 61200 | 21998 | frame 0 camera JPEG |
| `0x010A5C` | 32088 | 0 | empty record |
| `0x010A64` | — | — | 16-byte-row table, ~32 KB, not decoded |
| `0x0187CC` | 28 | 28 | small protobuf |
| `0x0187F0` | — | 2316 | opaque |
| `0x0190FC` | 28 | 28 | small protobuf |
| `0x019120` | — | 4694 | opaque |
| `0x01A376` | 1141041404 | 43478 | frame 1 message protobuf |
| `0x024D54` | 59435 | 21957 | frame 1 camera JPEG |
| `0x02A321` | — | 37470 | frame 1 opaque block |
| … | | | the same 3-record pattern repeats |

Per frame the pattern is consistent:

```
[protobuf message ≈ 43–46 KB] [camera JPEG ≈ 22 KB] [opaque block ≈ 37–40 KB]
```

Totals: 320 protobuf records (12.8 MB), 314 JPEGs (6.9 MB), 320 opaque blocks
(11.9 MB); 314 frames.

All camera JPEGs are **464×234** (previews, not full resolution). The pack
contains no larger image payload: scanning the whole file for `FF D8 FF` yields
315 hits — the 314 record payloads and one false positive in the metadata that
has no SOF segment.

## Recording header strings

The bundle advertises 32 channels: `camera_runtime`, `camera_default`, `image`,
`vehicle_result`, `ped_result`, `cam_freespace`, `contour_endpts`, `online_calib`,
`runtime`, `isp_param`, `can`, `odometry`, `object_sign`, `object_light`,
`object_parsing_bbox`, `lane_result`, `laneline_v2`, `lane_contour_msg`,
`parsing`, `obstacles_raw`, `boxes_3d_raw`, `skeleton_raw`, `resize_roi`,
`real3d`, `crop_roi`, `lane_parsing`, `adas_function_info`, `aeb_flag`, `ihbc`,
`runtime_env`, `multi_cam_state`, `contours_msg`. The header also carries app and
vehicle strings (`AIDI277076-mono-...`, `Horizon Matrix 2.0-Mono_V1.1.7_...`,
`ov10652`, `CS55`, `110120`) and enums (`Day`, `Sunny`, `Rural`, `Pedestrian`,
`Cyclist`, …).

## The 16-byte-row table

Starting at `0x010A64`, rows look like `(a, b, ts, flag)`:

```
10373 10373 7979 0
13471 13471 10408 0
15402 15402 11944 0
16888 16888 13168 0
18211 18211 14211 0
24171 24171 21313 0
```

* `a == b` for 1321 of 2005 rows.
* `ts` looks like milliseconds, but is **not** monotonic over the whole table
  (increases, then decreases), so it is not a single global frame clock.
* The column-3 value reaches 431 distinct values — consistent with a
  channel/message-type id.
* No base offset `B` maps `B + a` onto image offsets (searched exhaustively
  against all 315 JPEG starts); no base maps it onto valid protobuf starts.
* Summing column `a` gives 25,660,935 — close to the non-image payload size but
  not equal, so it is not a dense size index either.

The opaque block starts with the same row shape, e.g. at `0x00FB0BBC`:

```
58 7D 00 00  00 00 00 00  4F 29 00 00  4F 29 00 00
00 1F 00 00  00 00 00 00  91 35 00 00  91 35 00 00
```

followed after ~500 bytes by float32 arrays (`0x44811951 ≈ 1034.7`, …).

## The opaque block

* ~37 KB per frame, 11.9 MB total, the largest undecoded region.
* It does not validate as protobuf from any of the first 256 offsets.
* It contains float32 coordinate-like values.
* Byte pattern suggests a header of `(u32, u32, u32, u32)` rows followed by
  packed `float`/`int32` arrays — i.e. probably a second, non-protobuf payload
  encoding (or a protobuf message with a different outer framing).

## Frame bundle (confirmed)

The first protobuf record is not just a registry: it has the same shape as every
later frame message and carries the first sample of every channel, so it doubles
as frame 0's message.

```
frame := { 1: 33554433, 2: frame counter, 4: { 4: timestamp_ms },
           7: repeated entry }
entry := { 1: channel name (ASCII bytes), 3: { 1: timestamp, 2: payload, ... } }
```

* 32 channels per frame; payload sizes range from 2 bytes (`multi_cam_state`) to
  several KB.
* Channel names must be read as printable ASCII from the raw bytes; some names
  (for example `isp_param`) also happen to parse as nested protobuf, which is a
  false positive.
* `4.4` is the frame clock in milliseconds: 511799, 511839, 511879, … (40 ms →
  25 fps). The channel sample timestamp (`7.x.3.1`) matches it.
* Payload types were matched by decoding every candidate descriptor:
  `vehicle_result`/`ped_result` → `ObstacleProto.Obstacles`, `obstacles_raw` →
  `ObstacleRawProto.ObstacleRaws`, `boxes_3d_raw` → `Box3DRawProto.Box3DRaws`,
  `lane_result` → `LaneProto.Lines`, `laneline_v2` → `line_v2.Lines`,
  `odometry` → `OdometryProto.OdometryFrame`, `can` → `CANProto.CANFrames`,
  `aeb_flag` → `AebFlagProtocol.AEBFlagResult`, and so on
  (`packparser/channels.py` holds the table).

## Recovered protobuf schema

`internalprotoviewer/ProtoViewer.exe` embeds the generated C++ descriptors of the
whole Matrix proto tree. Extracting the 222 `FileDescriptorProto` blobs yields
1660 messages; they are stored as `packparser/schemas/schema.json` and decoded by
`packparser/schema.py` (standard library only, no `protobuf` dependency).

Box geometry (`ObstacleProto`):

* `img_info.rect` — 2D pixel rectangle `left/top/right/bottom` on the camera image;
  `right-left × bottom-top` is the pixel box size (e.g. `74x63 px`).
* `img_info.box` — eight 3D box corners in image space
  (`lower_lt/lb/rb/rt`, `upper_lt/lb/rb/rt`).
* `world_info` — `position` (x forward, y left), `length`, `width`, `height`,
  `yaw`, `vel`, `poly`.
* Box pixel coordinates are in the **perception crop** space reported by
  `runtime_env.crop_area` (`1824×940` here), not in the 464×234 preview. The UI
  normalizes to 0..1 before drawing on the preview. Verified against frames 0,
  150 and 300 by overlaying both candidate spaces.

Events: `aeb_flag` (`AEBFlagResult`) carries partial/full brake, EBA, pre-warn and
latent-warn flags with object ids; the reference pack has AEB active on 72 frames
and FCW on 26. No channel exposes the lane-departure decision — `adas_function_info`
is still unidentified (its payload is a wrapper whose field 2 nests lane and
trajectory blocks) — so LDW remains MF4-only.

## What is missing

1. The per-message index semantics (column meaning, base offset).
2. The opaque block framing (not needed for boxes/lanes/ego/events).
3. The message type of `adas_function_info` (needed for pack-native LDW).
