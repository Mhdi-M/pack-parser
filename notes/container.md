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
| `0x000000` | 786 | 46174 | recording header protobuf (channel registry) |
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

`camera_runtime`, `camera_default`, `vehicle_result`, `ped_result`,
`cam_freespace`, `contours_msg`, `ar0220`, `boxes_3d_raw`, `adas_function_info`,
`aeb_flag`, plus app/version strings (`AIDI277076-mono-...`,
`Horizon Matrix 2.0-Mono_V1.1.7_...`), enums (`Day`, `Sunny`, `Rural`,
`Pedestrian`, `Cyclist`, …) and per-camera runtime strings
(`camera id : 0, average fps: 25.0, ...`).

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

## What is missing

1. The per-message index semantics (column meaning, base offset).
2. The opaque block framing.
3. The protobuf descriptor set: without it, message fields are numbers only.
   Candidate sources: the Matrix Client installation, `matrix-v3` repos
   (`build`/`core`/`matrix`), or reversing the binary (the client uses
   `DynamicMessage` + `DescriptorPool`, so descriptors are constructed at
   runtime from something — likely an embedded or downloaded descriptor set).
