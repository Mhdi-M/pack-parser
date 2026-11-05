# pack-parser

Read, inspect, visualize and export Matrix Client `.pack` recordings.

The Matrix Client (`matrix-client-v3.exe`) stores its recordings as `.pack` files.
This project reads them independently: no Matrix Client, no proprietary SDK, no
protobuf schema required.

## Status

v0.1 reads the container and everything that is currently understood:

| data | status |
| --- | --- |
| camera images (JPEG) | **decoded** — exact bytes, every frame (464×234 in the reference pack) |
| recording header (channels) | **decoded** — 78 channel names in the reference pack |
| frame protobuf messages | **decoded generically** — field numbers, wire types, values, strings |
| per-frame opaque block (~37 KB) | **not decoded** — detected, exportable as `.bin` |
| protobuf schema (field names/types) | **not available** — the descriptor set is not in the pack |
| per-message index table | **not decoded** — see `notes/container.md` |

So the viewer shows real camera frames, real channel names and the real decoded
message tree; it does not yet draw 3D boxes or lanes on the image.

## Install

Python 3.10+.

```powershell
git clone ssh://git@gitlab.sw-motion.cn:24/mehdi.moosaviun/pack-parser.git
cd pack-parser
py -3.12 -m pip install -e ".[ui]"
```

Without installation, run from the repository root with `py -3.12 -m packparser ...`.

## Desktop app

```powershell
py -3.12 -m packparser ui
```

* **Start screen** — pick a `.pack` file, a folder of packs, drag & drop, or a recent file.
* **Left** — channels advertised by the recording, and the frame list.
* **Center** — camera viewer (zoom/pan, fit, frame stepping, timeline), generic
  message tree, pack overview.
* **Right** — DeepSeek agent. Set `DEEPSEEK_API_KEY` (or paste it) and press
  **Connect**. The agent can inspect frames, channels, images and run exports.
* **Bottom** — two-step save: choose the data (camera / messages / opaque blocks),
  choose the frames (all / current / range), then **Save...**.

The pack scan takes a few seconds on first open (31 MB reference pack ≈ 20 s);
the window shows a progress bar.

## CLI

```powershell
py -3.12 -m packparser info      recording.pack
py -3.12 -m packparser channels  recording.pack
py -3.12 -m packparser frames    recording.pack --start 0 --count 20
py -3.12 -m packparser frame     recording.pack 12 --message
py -3.12 -m packparser extract   recording.pack --out images            # all frames
py -3.12 -m packparser extract   recording.pack --out frame0.jpg --index 0
py -3.12 -m packparser export    recording.pack --out dump --channels camera,messages --frames 0:100
py -3.12 -m packparser search    recording.pack camera_runtime
py -3.12 -m packparser mcp
```

## Agent access (MCP)

The MCP server speaks newline-delimited JSON-RPC 2.0 over stdio, so any
MCP-capable agent can use it. Register it, e.g. in `opencode.jsonc`:

```jsonc
{
  "mcp": {
    "pack-parser": {
      "type": "local",
      "command": ["py", "-3.12", "-m", "packparser", "mcp"],
      "enabled": true
    }
  }
}
```

Tools: `pack_open`, `list_packs`, `pack_info`, `list_channels`, `list_frames`,
`get_frame`, `get_message`, `get_image` (returns the JPEG itself), `save_image`,
`search`, `export`.

Typical flow: `pack_open` → `pack_info` → `list_channels` → `get_frame` →
`get_image`, then `export` the frames that matter.

## What a pack looks like

Recovered from `ADAS_20260908-084810_942_0.pack` (31,627,161 bytes, 314 frames):

```
record := [u32 tag][u32 length][payload]

0x000000  [786]        [46174]  protobuf  recording header (channel registry)
0x00B466  [61200]      [21998]  JPEG      frame 0 camera image
0x010A5C  [32088]      [0]      -         empty record
0x010A64  ...                    index-like table, not decoded
...
        [tag]        [len]   protobuf  frame N message
        [tag]        [len]   JPEG      frame N camera image
        [tag]        [len]   opaque    ~37 KB, does not resynchronise
```

* Every image payload starts with `FF D8 FF` and ends with `FF D9`, and the
  length field matches the JPEG exactly for all 314 images.
* All 314 images are **464×234** — the pack stores camera previews, not
  full-resolution stills. There is no full-resolution JPEG anywhere in the file
  (315 `FF D8 FF` markers: 314 record payloads plus one 1-byte-fragment false
  positive in the metadata).
* Messages are plain protobuf wire format — the pack is **not encrypted**.
* The recording header contains the channel names: `camera_runtime`,
  `vehicle_result`, `ped_result`, `boxes_3d_raw`, `cam_freespace`, `ar0220`, …
* The ~11.9 MB of per-frame opaque blocks is the main open question: it contains
  float arrays (coordinates) but does not validate as protobuf.

Details and the experiments behind this are in [`notes/container.md`](notes/container.md).

## Repository layout

```
packparser/
  container.py     record scanner (JPEG / protobuf / opaqueness), progress + cancel
  proto.py         generic protobuf wire-format decoder (validate + parse)
  pack.py          Pack facade: frames, channels, images, search
  export.py        channel + frame selection export with manifest
  cli.py           command line
  mcp_server.py    MCP stdio server
  ui/              PySide6 app (start screen, viewer, agent, export dock)
tests/             unit tests + tests against the reference pack when present
notes/container.md recovered container grammar and open questions
```

## Development

```powershell
py -3.12 -m unittest discover -s tests -v
```

Tests use a synthetic pack; the real-pack tests run automatically when
`D:\ADAS_20260908-084810_942_0.pack` (or `PACK_SAMPLE`) exists.

## Roadmap

1. Decode the per-message index table (offset/size/timestamp per channel).
2. Identify the ~37 KB opaque block (raw float arrays? another framing?).
3. Obtain the protobuf descriptor set (`.proto` / `FileDescriptorSet`) — from the
   Matrix Client installation or by reversing `matrix-client-v3.exe` — to name
   fields and draw objects/lanes over the camera image.
4. Then: BEV view, per-channel plots, channel-aware export.
