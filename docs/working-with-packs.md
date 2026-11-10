# Working with `.pack` files

A practical guide to opening, inspecting, decoding and exporting Matrix Client
`.pack` recordings with Pack Parser — from the desktop app, the command line,
Python and an MCP agent.

For the file lifecycle (naming, storage, cache, integrity, retention) see
[`pack-management.md`](pack-management.md). For the recovered binary layout see
[`../notes/container.md`](../notes/container.md).

## Contents

1. [Four ways in](#1-four-ways-in)
2. [Desktop app in two minutes](#2-desktop-app-in-two-minutes)
3. [Command line](#3-command-line)
4. [Python API](#4-python-api)
5. [Agent access (MCP)](#5-agent-access-mcp)
6. [Recipes](#6-recipes)
7. [Working with large packs](#7-working-with-large-packs)
8. [Common mistakes](#8-common-mistakes)

---

## 1. Four ways in

| Entry point | Use when | Needs |
| --- | --- | --- |
| `Pack Parser.exe` | visual review, overlays, BEV, timeline | nothing (self-contained) |
| `py -m packparser …` | scripted inspection, CI, quick answers | Python 3.10+ (numpy only) |
| `import packparser` | custom analysis, notebooks, pipelines | Python 3.10+ |
| `py -m packparser mcp` | an AI agent drives the recording | Python 3.10+ |

The desktop app additionally needs `PySide6`; MF4 support needs `asammdf`. Pack
decoding itself needs only the standard library, plus `numpy` for clock
alignment and joined/plot series.

Install everything for development:

```powershell
py -3.12 -m pip install -e ".[ui,mf4,dev]"
```

## 2. Desktop app in two minutes

```powershell
py -3.12 -m packparser ui            # or: py -3.12 -m packparser.ui.app
py -3.12 -m packparser ui path\to\drive.pack
```

1. Start screen → **Open pack**, **Open folder**, drag-and-drop, or a recent file.
   The app deliberately does not reopen the previous recording.
2. The camera tab shows the frame with pack-native boxes and lanes.
3. **Timeline** shows speed, event bands and the playhead — click or drag to
   seek. **Frame** has its own step/play/scrubber control.
4. **Sections** holds Channels and Frames; **CAN** shows every decoded channel
   value for the current frame; **Objects** is the object table.
5. **BEV** and **3D** give top and perspective views; **Odometry** has the
   motion plots.
6. **Save data** picks what to export (groups from
   [`export.CHANNELS`](../packparser/export.py)) and which frames, then writes a
   new folder under `saved_data/`.
7. **Load MF4** attaches a measurement, computes the clock offset and enables
   the Events, Signals and event-export paths.

Nothing is written next to the pack except `<pack>.review.json` when you mark an
event as reviewed (and a session file, but only where you explicitly save one).

## 3. Command line

All commands accept a path to a `.pack`. Run from the repository root, or use
the installed `pack-parser` script.

| Command | Purpose | Key options |
| --- | --- | --- |
| `info` | summary as JSON | — |
| `channels` | channel names + frame counts | `--json` |
| `frames` | frame table | `--start`, `--count` |
| `frame` | one frame, optionally its decoded message | `--message` |
| `extract` | camera JPEGs | `--out`, `--index`, `--frames` |
| `export` | tabular/data export | `--out`, `--channels`, `--frames` |
| `search` | search decoded strings | `--limit` |
| `mcp` | MCP stdio server | — |
| `ui` | desktop app | optional pack path |

### Examples

```powershell
# triage
py -3.12 -m packparser info recording.pack
py -3.12 -m packparser channels recording.pack --json

# frame table and one frame
py -3.12 -m packparser frames recording.pack --start 100 --count 20
py -3.12 -m packparser frame recording.pack 12 --message

# images: all frames, a range, a list, or one file
py -3.12 -m packparser extract recording.pack --out images
py -3.12 -m packparser extract recording.pack --out images --frames 0:100
py -3.12 -m packparser extract recording.pack --out images --frames 1,4,9
py -3.12 -m packparser extract recording.pack --out frame0.jpg --index 0

# data export
py -3.12 -m packparser export recording.pack --out dump `
  --channels camera,messages,objects --frames 0:100

# search decoded strings (channel names, labels, vehicle strings)
py -3.12 -m packparser search recording.pack camera_runtime
```

Notes:

* `--frames` accepts `start:stop` (stop exclusive) or a comma list;
* `extract --out` treats a path **with a suffix** as a single image and a path
  **without** one as a directory;
* `export` defaults to every non-MF4 group; unknown channel names make it fail
  with the valid list rather than silently exporting nothing;
* every command prints JSON where that is meaningful, so piping to `jq` or
  another tool is safe.

## 4. Python API

### Open and summarise

```python
from packparser import open_pack

pack = open_pack(r"D:\recordings\ADAS_20260908-084810_942_0.pack")

pack.summary()
# {'path': ..., 'size': 31627161, 'frames': 314, 'images': 314,
#  'messages': 320, 'opaque_blocks': 320, 'channels': 32, ...}

pack.validation(deep=True)     # integrity report; see pack-management.md
pack.fps()                     # 25.0
pack.duration()                # seconds
pack.frame_times()             # per-frame seconds, None where no clock
```

### Frames and images

```python
len(pack.frames)               # 314
frame = pack.frame(12)
frame.to_dict()                # index, offset, tag, sizes
frame.image                    # Record or None
frame.message                  # Record or None

jpeg = pack.image_bytes(12)    # byte-exact JPEG
pack.image_size(12)            # (464, 234)
pack.message_json(12)          # fully decoded protobuf tree as JSON text
pack.message_summary(12)       # compact dict
pack.raw(offset, length)       # arbitrary bytes from the file
pack.opaque_bytes(12)          # the undecoded per-frame block, or None
```

### Channels

```python
pack.channels()                # [Channel(name, count, first_frame), ...]
pack.channel_names()
pack.channels_at(12)           # {name: ChannelSample(payload, timestamp)}
pack.decode_channel(12, "odometry")
```

Channel payloads are decoded with the recovered schema; unknown channels still
return a generic wire-format tree rather than failing.

### Pack-native perception data

```python
pack.objects_at(12)            # [PackBox(...)] pixel rect, ego geometry, 8 corners
pack.lanes_at(12)              # [{id, side, confidence, points, ...}]
pack.ego_at(12)                # {speed_mps, yaw, x, y, ...}
pack.events_at(12)             # {'AEB': bool, 'FCW': bool, ...}
pack.event_counts()            # {'AEB': 72, 'FCW': 26} for the reference pack
pack.source_image_size()       # perception space, e.g. (1824, 940)
pack.stop_distance()           # stop/target distance analysis
pack.search("camera", 20)      # decoded-string search
```

Pixel coordinates in `objects_at` are in the **perception** space
(`runtime_env.crop_area`, 1824×940 in the reference pack), not in the 464×234
preview. Normalise before overlaying — the UI does this for you.

### MF4

```python
from packparser.mf4 import MdfRecording

mf4 = MdfRecording(r"D:\recordings\Recorder_2026-09-08_08-40-37.MF4")
mf4.duration()
mf4.signal_names("ego")        # filter by substring
mf4.signal("sm_req_ego_motion.velocity.x.value")
mf4.find_signal(["sm_req_ego_motion.velocity.x.value", "..."])
mf4.objects_at(12.5)           # absolute MF4 time in seconds
mf4.lanes_at(12.5)
mf4.detect_events(("AEB", "FCW", "LDW"))
mf4.close()
```

`asammdf` is imported lazily, so importing `packparser.mf4` costs nothing until
a file is opened.

## 5. Agent access (MCP)

The server speaks newline-delimited JSON-RPC 2.0 over stdio. Register it, e.g.:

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

Tool groups:

| Group | Tools |
| --- | --- |
| Pack | `pack_open`, `list_packs`, `pack_info`, `list_channels`, `list_frames`, `get_frame`, `get_message`, `get_image`, `save_image`, `search`, `export` |
| Pack decoders | `pack_channel`, `pack_objects`, `pack_lanes`, `pack_ego`, `pack_events` |
| MF4 | `mf4_open`, `mf4_info`, `mf4_signals`, `mf4_objects`, `mf4_events`, `mf4_export_events` |
| Workflow | `auto_align`, `derived_signal`, `export_html_report`, `batch_detect`, `save_view`, `load_view`, `signal_crossings`, `explain_event`, `stop_distance`, `compare_packs`, `review_event` |
| Code link | `code_open`, `code_versions`, `code_search`, `code_read`, `code_explain` |

`pack_open` must be called before any other pack tool. `list_packs` scans a
directory two levels deep. `get_image` returns the JPEG itself, which is what an
agent needs to look at a frame.

Typical pack flow:

```
pack_open → pack_info → pack_objects (at a frame) → get_image (same frame)
```

Typical pack + MF4 flow:

```
mf4_open → mf4_events → mf4_objects (at an event time) → get_image (mapped frame)
         → mf4_export_events
```

## 6. Recipes

### 6.1 Triage a new recording

```python
from packparser import open_pack

pack = open_pack(path)
print(pack.summary())
report = pack.validation(deep=True)
print(report["ok"], report["fps"], report["duration_s"])
for problem in report["problems"]:
    print("PROBLEM:", problem)
for warning in report["warnings"]:
    print("warning:", warning)
```

If `ok` is `False`, stop and check the copy before analysing anything — see
[`pack-management.md` §9](pack-management.md#9-integrity-management).

### 6.2 Extract every camera frame

```python
from pathlib import Path
from packparser import open_pack

pack = open_pack(path)
out = Path("images"); out.mkdir(exist_ok=True)
for frame in pack.frames:
    if frame.image is not None:
        (out / f"frame_{frame.index:05d}.jpg").write_bytes(
            pack.image_bytes(frame.index)
        )
```

Prefer the CLI for whole recordings: `packparser extract … --out images`.

### 6.3 Inspect one frame

```python
pack = open_pack(path)
pack.frame(12).to_dict()          # offsets and sizes
print(pack.message_json(12))      # full decoded tree
for box in pack.objects_at(12):
    print(box.label, box.distance, box.rect, box.pixel_size)
```

`message_json` is large; use `message_summary` or `decode_channel` when you only
need one channel.

### 6.4 Export a slice for analysis

```python
from packparser import export, open_pack

pack = open_pack(path)
manifest = export.export(
    pack,
    r"D:\analysis\drive",
    channels=["objects", "lanes", "ego", "events", "plots"],
    frames=range(0, 100),
)
print(manifest["written"], manifest["cancelled"])
```

Every export folder contains `manifest.json`, `index.csv` and a generated
`README.md` that documents the columns. If `manifest["cancelled"]` is true the
folder is still valid but incomplete.

### 6.5 Find events

Pack-native (no MF4, AEB/FCW only):

```python
from packparser.align import pack_event_windows

for kind in ("AEB", "FCW"):
    for start, end, samples in pack_event_windows(pack, kind):
        print(kind, round(start, 3), round(end, 3), samples)
```

MF4 decision signals (authoritative, adds LDW):

```python
events = mf4.detect_events(("AEB", "FCW", "LDW"))
for event in events:
    print(event.kind, event.start, event.end, event.source, event.samples)
```

Map an MF4 event time to a pack frame:

```python
from packparser.align import auto_align, nearest_frame

offset = auto_align(pack, mf4)["offset"]
frame = nearest_frame(pack, event.start - offset)
```

### 6.6 Explain an event and write a report

```python
from packparser.explain import explain_event, summary_text
from packparser.report import export_html_report

explanation = explain_event(pack, mf4, events[0], offset=offset)
print(summary_text(explanation))
# or the raw structure: explanation["why"], explanation["ego"], explanation["lead"]

export_html_report(
    pack, mf4, events,
    r"D:\analysis\events.html",
    offset=offset,
    max_images=2,
)
```

The report is one self-contained HTML file with embedded CSS and base64 camera
images — mail it as-is; there are no side assets.

### 6.7 Stop distance

```python
from packparser.stop_distance import stop_distance_text

result = pack.stop_distance()
print(stop_distance_text(result))
# raw: result["stop_distance_cm"], result["stop_frame"], result["target"]["label"]
```

This is pack-native: ego speed from `odometry`, target from the object channels.
It marks likely contact instead of pretending to be a clean measurement when the
target is very close. Requires a frame where the ego actually stops.

### 6.8 Compare two recordings

```python
from packparser import compare, open_pack

a = open_pack(path_a)
b = open_pack(path_b)
result = compare.compare_packs(a, b)
compare.write_csv(r"D:\analysis\compare.csv", result)
```

Only data present in the packs is compared (speed, yaw, object counts and
pack-native event windows), so the result is meaningful even without an MF4.

### 6.9 Attach an MF4 and align the clocks

```python
from packparser.align import auto_align
from packparser.mf4 import MdfRecording

mf4 = MdfRecording(mf4_path)
alignment = auto_align(pack, mf4)
offset = alignment["offset"]
print(alignment["confidence"], alignment.get("reason", ""))
```

`auto_align` correlates **every** motion signal both files share (speed, yaw
rate, longitudinal and lateral acceleration) rather than a single curve, because
a flat plateau or a stop can correlate by accident. Always check the reported
confidence before trusting an offset; `nearest_frame` and the joined table use
`offset + pack_time = mf4_time`.

Never compare pack and MF4 absolute timestamps — the clocks are unrelated.

### 6.10 Build a joined table

```python
from packparser.joined import join_table, write_csv

table = join_table(
    pack, mf4, offset=offset,
    signals=["sm_req_ego_motion.velocity.x.value"],
    pack_channels=[("odometry", "speed"), ("aeb_flag", "")],
    limit=500,
)
write_csv(r"D:\analysis\joined.csv", table)
```

One row per frame; MF4 values are sampled at `offset + pack_time`, the same
mapping the viewer uses. `limit` and `step` keep the table small.

### 6.11 Derived signals

```python
from packparser.derived import evaluate, describe

print(describe("lead_distance_m / max(speed_mps, 0.1)"))
value = evaluate("speed_mps * 3.6", {"speed_mps": 12.5})
```

Expressions are AST-validated: no attribute access, no subscripts, no arbitrary
calls. They are safe to store in a session file and to accept from an agent.

### 6.12 Plot-ready series without Qt

```python
from packparser import plot_data

times, values = plot_data.pack_metric_series(pack, "speed_kph", offset=offset)
small_t, small_v = plot_data.decimate(times, values, max_points=2000)
```

Available pack metrics: `speed_kph`, `yaw`, `yaw_rate`, `object_count`. MF4
signals keep their own timestamps; pack metrics are shifted by the offset so both
can share one axis.

### 6.13 Batch a folder

```python
from packparser.batch import batch_detect

result = batch_detect(
    r"D:\recordings\20260910-110008-CCRS-veh2-2ton-40kph",
    out_csv=r"D:\analysis\events.csv",
    mf4=mf4, auto_align_mf4=True,
)
print(result["packs"], result["events"], result["offsets"])
```

Omit `mf4` to use the packs' own AEB/FCW flags. A broken pack becomes a row with
`source="open failed: …"` instead of killing the sweep.

### 6.14 Search decoded strings

```python
hits = pack.search("camera_runtime", limit=20)
print(pack.meta_strings())     # app/vehicle strings from the header
```

Search is over decoded/printable strings, not raw bytes, so it finds channel
names, labels and header strings quickly.

### 6.15 Recover the undecoded blocks

```python
for frame in pack.frames[:5]:
    blob = pack.opaque_bytes(frame.index)
    if blob:
        print(frame.index, len(blob), blob[:16].hex())
```

These are stored verbatim (also available as the `raw` export group). Pack Parser
does not interpret them; they contain float arrays with an unknown framing.

## 7. Working with large packs

* **Open cost** is dominated by the first scan. The index cache makes reopens
  sub-second; see [`pack-management.md` §6](pack-management.md#6-opening-a-pack-scan-and-index-cache).
* **Files above 256 MB are memory-mapped** instead of read into a single buffer,
  so opening a long recording does not double its size in RAM.
* **The first scan is parallel** for packs of 8 MB and up (up to 8 workers,
  `container.PARALLEL_SCAN_BYTES`), which matters because the scan is pure
  Python byte-walking.
* **Frame payloads are lazy**: `frame.fields` decodes the protobuf only when you
  touch it, and `Pack` caches lanes, ego and events per frame. Re-reading the
  same frame is cheap.
* **Use `--frames` / `frames=`** for exports. `messages` and `channels` groups
  are by far the largest.
* **GUI cost** is ~25 ms/frame for the camera tab on the reference pack (see
  [`../notes/performance.md`](../notes/performance.md)); hidden tabs no longer
  decode in the background.
* **`validation(deep=True)` samples payloads** across the whole recording on the
  first call and is then cached on the `Pack`; use `deep=False` for repeated
  integrity checks.
* **Batch sweeps**: open packs one at a time and let them go out of scope; the
  `Pack` object keeps the whole scan result and its frame list alive.

## 8. Common mistakes

| Mistake | Why it bites | Do instead |
| --- | --- | --- |
| Comparing pack and MF4 absolute times | unrelated clocks | `auto_align` then use `offset + pack_time` |
| Drawing pack boxes at preview scale | boxes live in perception space (1824×940) | normalise by `source_image_size()` |
| Treating the frame clock as wall time | it is the board epoch | use differences only |
| Assuming LDW exists in a pack | no pack channel exposes the lane decision | use the MF4 `ldw_trigger_side` |
| Reading `aeb_flag` as a single bool | it carries partial/full brake, EBA and warn flags | use `events_at` / `pack_events` |
| Expecting full-resolution images | packs store 464×234 previews | use the preview and perception coordinates |
| Trusting `ok: true` as a checksum | validation is structural sampling | hash the file for long-term integrity |
| Re-exporting instead of archiving | exports are derived and lossy for unknowns | keep the pack (and MF4) |
| Sharing a session file as data | it stores paths, not recordings | share the pack or an export |

---

See also: [`pack-management.md`](pack-management.md),
[`../notes/container.md`](../notes/container.md),
[`../notes/mf4.md`](../notes/mf4.md),
[`../guide.txt`](../guide.txt).
