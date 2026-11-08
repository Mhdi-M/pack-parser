# pack-parser

Read, inspect, visualize and export Matrix Client `.pack` recordings — together
with ASAM MDF4 (`.mf4`) measurements from the same vehicle.

The Matrix Client (`matrix-client-v3.exe`) stores its recordings as `.pack` files.
This project reads them independently: no Matrix Client, no proprietary SDK, no
protobuf schema required. When the matching MDF measurement is available it adds
what the pack cannot give: named signals, bounding boxes and AEB/FCW/LDW events.

## Status

v0.3 reads the container, the MF4, and adds the replay/analysis views:

| data | status |
| --- | --- |
| camera images (JPEG) | **decoded** — exact bytes, every frame (464×234 in the reference pack) |
| recording header (channels) | **decoded** — 78 channel names in the reference pack |
| frame protobuf messages | **decoded generically** — field numbers, wire types, values, strings |
| frame timing | **decoded** — µs clock at field path `7.4.3.2.22`, 25 fps |
| per-frame opaque block (~37 KB) | **not decoded** — detected, exportable as `.bin` |
| protobuf schema (field names/types) | **not available** — the descriptor set is not in the pack |
| MF4 signals | **decoded** via `asammdf` — 5240 channels in the reference recording |
| MF4 bounding boxes | **decoded** — `fusion_pro_object_list.objects._N_.*` (class, length, width, position, corners) |
| MF4 ego motion and lanes | **decoded** — `sm_req_ego_motion.velocity.x.value` (m/s), `sm_req_ldw_lane_model.left_boundary` / `right_boundary` (`poly_line.c0..c3`) |
| MF4 events | **decoded** — AEB `aeb_aeb_act`, FCW `warning_decision`, LDW `ldw_trigger_side` |
| box labels | **inferred** from geometry — the file has no value-to-text table (see below) |

## Install

Python 3.10+.

```powershell
git clone ssh://git@gitlab.sw-motion.cn:24/mehdi.moosaviun/pack-parser.git
cd pack-parser
py -3.12 -m pip install -e ".[ui,mf4]"
```

Without installation, run from the repository root with `py -3.12 -m packparser ...`.
`asammdf` is only needed for MF4 files; `PySide6` only for the desktop app.

## Desktop app

Installed as a normal Windows program (double-click):

* **Desktop / Start Menu** — shortcut **Pack Parser** (per-user install in
  `%LOCALAPPDATA%\Programs\Pack Parser\`), camera-with-a-car icon;
* or from a checkout:

```powershell
py -3.12 -m packparser ui
```

### Build the double-click app

```powershell
py -3.12 -m pip install pyinstaller
py -3.12 tools\make_icon.py            # regenerates the camera icon
py -3.12 -m PyInstaller --noconfirm pack-parser.spec
# -> dist\Pack Parser.exe  (one file, no console, ~110 MB)
```

The spec bundles the icon and asammdf, so MF4 files work in the frozen build.
Verify a build without a console:

```powershell
& "dist\Pack Parser.exe" --selftest "D:\Recorder_2026-09-08_08-40-37.MF4"
Get-Content "$env:TEMP\pack-parser-selftest.txt"     # RESULT: PASS
```

`tools\make_icon.py` draws the icon with QPainter (multi-resolution `.ico`,
16–256 px) and Pillow writes the Windows icon container.

* **Start screen** — pick a `.pack` file, a folder of packs, drag & drop, or a recent file.
* **Left** — three tabs: channels advertised by the recording, the frame list, and
  **MF4** (load a measurement, filter 5240 signals, tick the ones to export).
* **Center** — seven tabs:
  * **Camera** — zoom/pan, fit, frame stepping, timeline;
  * **Objects** — bounding boxes at the current frame's MF4 time (id, class,
    inferred label, size in cm, distance, heading). Click a row or a box to
    select it; untick **show** to hide it; **Show/Hide all boxes** above;
  * **BEV** — top view: lane boundaries, ego speed, LD margins, boxes with
    sizes and distance, click-to-select;
  * **3D** — perspective view: ego, lane ribbon, boxes with size in cm and
    distance, speed;
  * **Signals** — every MF4 channel (CAN-parser style) with its value at the
    current time, a filter, "only non-zero" and save to CSV;
  * **Message** — generic protobuf tree;
  * **Pack** — overview of the recording.

Above the tabs: **Play/Pause** (Space) for the video replay, and the
**AEB / FCW / LDW** buttons. They light up when the MF4 reports that event active
at the current time; clicking one jumps to its first frame. They are indicators
only — the app cannot actuate a car.
* **Right** — an OpenAI-compatible assistant (DeepSeek by default). Fill **address**
  (`https://api.deepseek.com`, or any gateway) and **key**, then ask anything:
  general questions work with no pack open, and with a pack/MF4 loaded the agent
  inspects frames, channels, boxes and lanes, reads ego speed, searches signal
  values, detects events, runs exports, and can move the viewer, jump to an event
  and change the sync offset. A saved key connects automatically at startup.
* **Bottom** — two tabs:
  * **Save data** — choose data (camera / messages / opaque blocks), choose frames
    (all / current / range), then **Save...**;
  * **Events** — detect AEB/FCW/LDW, jump to the mapped frame, sync the clocks and
    **Export events...**.

The pack scan takes a few seconds on first open (31 MB reference pack ≈ 20 s);
the window shows a progress bar.

### Agent connection

The panel accepts any OpenAI-compatible endpoint:

| field | meaning |
| --- | --- |
| address | API base, e.g. `https://api.deepseek.com` (a `/v1` suffix is fine) |
| key | the API key (`sk-...`); `Bearer ` prefixes and quotes are stripped |
| model | `deepseek-chat` (tools), `deepseek-reasoner`, or a gateway name such as `deepseek/deepseek-flash` |

If you paste the **address** into the key field by mistake, the panel moves it to
the address and tells you to paste the key itself. Errors are reported with a
hint: 401 (key rejected), 402 (balance), 403 (permission), 404 (wrong base, try
`/v1`), 429 (rate limit), DNS/TLS/timeout. `PROXY_URL` / `HTTPS_PROXY` are used
automatically. If a model rejects function calling, the panel retries as plain chat.
The key is stored in `QSettings` for the next session.

### Events and the two clocks

Pack and MF4 do not share a clock: the pack carries a board-relative µs counter,
the MF4 carries its own timestamps. The app therefore uses one number, **“MF4 time
at frame 0”**:

```
mf4_time = offset + pack_time        (pack_time from field 7.4.3.2.22)
```

* On load the offset is chosen so that the first detected event sits in the middle
  of the pack (a starting guess only).
* Nudge it with the spin box, press **Center events**, or use **Align to frame**:
  show the frame whose scene you recognise, type its MF4 time, press Align.
* The event table shows which pack frame each event maps to. Double-click jumps there.

Event export creates one folder per event:

```
<out>/ADAS_20260908-084810_942_0_FCW_20260908-084121/
  frames/frame_00156.jpg ...        camera frames around the event
  signals.csv                       every signal value at the event moment (or the ticked ones)
  objects.csv                       box id, class, label, length, width, position, corners
  frames.csv                        frame index ↔ MF4 time ↔ pack time ↔ file
  event.json                        kind, source signal, start/end, counts
events_manifest.json                summary of the whole run
```

Reading all 5240 signals takes ≈ 25 s the first time; the progress bar reports the
event loop.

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

Pack tools: `pack_open`, `list_packs`, `pack_info`, `list_channels`, `list_frames`,
`get_frame`, `get_message`, `get_image` (returns the JPEG itself), `save_image`,
`search`, `export`.

MF4 tools: `mf4_open`, `mf4_info`, `mf4_signals`, `mf4_objects`, `mf4_events`,
`mf4_export_events`.

Typical flow: `pack_open` → `pack_info` → `mf4_open` → `mf4_events` →
`mf4_objects` (at an event time) → `get_image` at the mapped frame →
`mf4_export_events`.

## MF4 details

The reference recording (`Recorder_2026-09-08_08-40-37.MF4`) is MDF 4.10,
88.05 s, 828 samples at ≈ 9.4 Hz, 5240 channels, produced by the same ADAS stack
as the pack.

Bounding boxes come from `fusion_pro_object_list.objects._N_.*`:

| field | meaning |
| --- | --- |
| `attribute.classification` | numeric class (0/1/3/4/5 observed) |
| `geometry.length`, `geometry.width` | box size in metres |
| `kinematic.dist_x.value`, `kinematic.dist_y.value` | position in ego coordinates (m) |
| `kinematic.heading.value` | yaw (rad) |
| `geometry.shape_points._K_.pos_x/pos_y` | corners relative to the box centre |
| `general.id` | track id |

There is **no value-to-text table** in the file, so class names are inferred from
the observed geometry and marked as such in the UI:

| class | median size | label |
| --- | --- | --- |
| 1 | 4.2–5.25 m × 1.8–2.1 m | `car` |
| 4 | 3.8 m × 1.8 m | `large-veh` |
| 5 | 1.4–1.55 m × 0.46 m | `ped/bike` |
| 3 | no geometry | `unknown` |

Ego motion and lanes:

| quantity | signal | notes |
| --- | --- | --- |
| ego speed | `sm_req_ego_motion.velocity.x.value` | m/s (4.97 → 17.9 km/h) |
| ego accel | `sm_req_ego_motion.acceleration.x.value`, fallback `sm_req_can_in_chassis.lng_accel_val` | m/s² |
| lane boundaries | `sm_req_ldw_lane_model.left_boundary.*` / `right_boundary.*` | `poly_line.c0..c3`, confidence, long_start/end |
| fallback lanes | `fusion_req_j3_lane.lka_left_lane_b.*` / `lka_right_lane_b.*` | `lane_model_c0..c3` |

Lane polynomial: `y(x) = c0 + c1·x + c2·x² + c3·x³`, `x` = metres ahead,
`y` = metres left. Boundaries with confidence < 20, an all-zero polynomial or a
range shorter than 5 m are skipped. LD margin = `|c0| - 0.9 m` (ego half width).

Event sources (first match wins):

| event | signals |
| --- | --- |
| AEB | `sm_pro_state_machine_can_out.aeb_aeb_act`, `aeb_pre_fill`, `sm_req_safety_decision.intervention_decision` |
| FCW | `sm_req_safety_decision.warning_decision`, `cam2_st_fcwstatus` |
| LDW | `sm_req_lateral_decision.ldw_trigger_side`, `cam2_st_ldwstatus`, `camera_ldw_lamp` |

In the reference recording: FCW 27.25–29.25 s, AEB 28.10–30.70 s, no LDW.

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
* `7.4.3.2.22` is a µs clock (40 ms steps → 25 fps); `4.4` is the same clock in ms.
  Only differences are meaningful: the epoch is the board's, not wall time.
* The ~11.9 MB of per-frame opaque blocks is the main open question: it contains
  float arrays (coordinates) but does not validate as protobuf.

Details and the experiments behind this are in [`notes/container.md`](notes/container.md).

## Repository layout

```
packparser/
  container.py     record scanner (JPEG / protobuf / opaqueness), progress + cancel
  proto.py         generic protobuf wire-format decoder (validate + parse)
  pack.py          Pack facade: frames, channels, images, timing, search
  mf4.py           MDF recording: signals, object boxes, event detection
  event_export.py  per-event folders (frames + signals.csv + objects.csv)
  export.py        channel + frame selection export with manifest
  paths.py         resource lookup for source and frozen builds
  cli.py           command line
  mcp_server.py    MCP stdio server (pack + MF4 tools)
  resources/       application icon (camera with a car in the lens)
  ui/              PySide6 app (start screen, viewer, BEV, MF4 panel, events, agent)
launcher.py        entry point of the packaged app (+ --selftest)
pack-parser.spec   PyInstaller recipe for "Pack Parser.exe"
tools/make_icon.py draws packparser/resources/pack-parser.ico
tests/             unit tests + tests against the reference pack when present
notes/container.md recovered container grammar and open questions
```

## Development

```powershell
py -3.12 -m unittest discover -s tests -v
```

Tests use a synthetic pack and a synthetic MF4; the real-file tests run
automatically when `D:\ADAS_20260908-084810_942_0.pack` /
`D:\Recorder_2026-09-08_08-40-37.MF4` (or `PACK_SAMPLE` / `MF4_SAMPLE`) exist.

## Roadmap

1. Decode the per-message index table (offset/size/timestamp per channel).
2. Identify the ~37 KB opaque block (raw float arrays? another framing?).
3. Obtain the protobuf descriptor set (`.proto` / `FileDescriptorSet`) — from the
   Matrix Client installation or by reversing `matrix-client-v3.exe` — to name
   fields and draw the pack's own `boxes_3d_raw` over the camera image.
4. Draw the MF4 boxes on the camera image once the camera calibration is known.
5. Per-channel signal plots next to the frame.
