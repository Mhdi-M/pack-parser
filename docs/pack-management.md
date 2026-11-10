# Managing `.pack` recordings

This document is about the *file lifecycle*: where recordings come from, how they
are named and stored, what Pack Parser writes next to them, how the scan cache
behaves, and how to decide whether a recording is trustworthy, archivable or
should be thrown away.

For hands-on usage (app, CLI, Python, MCP, recipes) see
[`working-with-packs.md`](working-with-packs.md). For the recovered binary layout
see [`../notes/container.md`](../notes/container.md).

## Contents

1. [What a pack is](#1-what-a-pack-is)
2. [Collecting recordings](#2-collecting-recordings)
3. [Folder layout and naming](#3-folder-layout-and-naming)
4. [Pairing packs with MF4 measurements](#4-pairing-packs-with-mf4-measurements)
5. [Storage, backup and version control](#5-storage-backup-and-version-control)
6. [Opening a pack: scan and index cache](#6-opening-a-pack-scan-and-index-cache)
7. [Derived data and saved exports](#7-derived-data-and-saved-exports)
8. [Sidecar files](#8-sidecar-files)
9. [Integrity management](#9-integrity-management)
10. [Batch operations over a folder](#10-batch-operations-over-a-folder)
11. [Retention, archiving and pruning](#11-retention-archiving-and-pruning)
12. [Sharing and privacy](#12-sharing-and-privacy)
13. [Troubleshooting](#13-troubleshooting)

---

## 1. What a pack is

A `.pack` is a recording produced by the Matrix Client (`matrix-client-v3.exe`).
Pack Parser reads it directly; no vendor SDK is involved.

A recording is a flat sequence of length-prefixed records:

```
record := [u32 tag][u32 length][payload]
```

The payload is either a JPEG camera preview or a protobuf message. Every frame
carries one message bundle (one entry per channel), one camera image and one
undecoded opaque block.

Size profile of the reference recording
(`ADAS_20260908-084810_942_0.pack`, 31,627,161 bytes):

| Content | Count | Bytes |
| --- | ---: | ---: |
| Frames | 314 | — |
| Camera JPEG (464×234 each) | 314 | 6.9 MB |
| Protobuf messages | 320 | 12.8 MB |
| Opaque per-frame blocks | 320 | 11.9 MB |
| Channels advertised in the header | 32 | — |

Frame clock: 40 ms steps, i.e. **25 fps**. The clock is the board's epoch, so
only differences are meaningful — never treat it as wall time.

Practical consequence: assume **~100 KB per frame**, and at 25 fps that is
**~2.5 MB per second → ~150 MB per minute → ~9 GB per hour** when budgeting
storage. Check the file size before copying and plan capacity accordingly.

## 2. Collecting recordings

Recordings are written by the client on the target machine, typically into a
per-drive or per-session folder. When collecting them:

* copy the whole file, never a partial one — the scanner validates the length
  field of every record, and a truncated file will report problems;
* keep the original file name; it encodes the app, timestamp and counter that
  later identify the drive;
* if the client also produced an MF4 for the same drive, keep the two together
  (see [section 4](#4-pairing-packs-with-mf4-measurements));
* do not rename a pack between opening it and exporting from it if you want the
  export folder name to match, though nothing breaks functionally.

## 3. Folder layout and naming

The observed convention is:

```
<APP>_<YYYYMMDD>-<HHMMSS>_<millis>_<counter>.pack
```

e.g. `ADAS_20260908-084810_942_0.pack`, and a drive folder such as
`20260910-110008-CCRS-veh2-2ton-40kph/`.

A layout that keeps triage cheap:

```
recordings/
  20260908-084810-highway-rain/
    ADAS_20260908-084810_942_0.pack
    Recorder_2026-09-08_08-40-37.MF4      # optional, same drive
    ADAS_20260908-084810_942_0.pack.review.json   # written by the app
  20260910-110008-CCRS-veh2-2ton-40kph/
    ADAS_20260910-110103_209_0.pack
```

Rules that pay off:

* **one drive = one folder**, so an MF4 is obviously paired with a pack;
* keep the **folder name human-readable** (`-highway-rain`, `-40kph`) — the file
  names themselves are machine timestamps and hard to scan;
* never put two packs from different drives in one flat folder if you plan to
  use `find_mf4_for_pack` or `batch_detect`, because both work per folder;
* `list_packs` (MCP) searches only two levels deep (`dir/*.pack` and
  `dir/*/*.pack`), so deeper nesting is invisible to it.

## 4. Pairing packs with MF4 measurements

The MF4 is optional. It adds the signal browser, the authoritative AEB/FCW/LDW
decision windows and event export; everything pack-native works without it.

Pairing is by **name similarity**: `batch.find_mf4_for_pack(pack, folder)` picks
the `*.MF4`/`*.mf4` in the same folder whose stem shares the longest prefix with
the pack stem. It does not use timestamps, so a folder with two unrelated MF4s
can pair the wrong one.

Guidance:

* keep exactly one MF4 per folder when possible;
* if you must keep several, rename them so the prefix matches the pack;
* the pack and MF4 clocks are unrelated — never compare absolute timestamps. Use
  `align.auto_align(pack, mf4)` to compute the offset, and store that offset in
  the session file if the pair is reviewed later.

## 5. Storage, backup and version control

Recordings are data, not source. The repository ignores them explicitly:

```
*.pack
*.MF4
*.mf4
*.mdf
*.bin
*.csv
exports/
out/
shots/
*.jpg
```

So a clone never contains a recording, and committing one requires overriding
`.gitignore` deliberately. That is intentional: packs are large and often
private.

Backup guidance:

* a pack is **plain protobuf + JPEG**, not encrypted — treat it like raw camera
  footage, not like a password store;
* the opaque ~37 KB per frame block is not decoded by Pack Parser, but it is
  still part of the evidence, so back up the whole file rather than a
  re-exported subset;
* if you archive, archive the pack and the MF4 together plus the
  `<pack>.review.json` sidecar; exports can always be regenerated, reviews
  cannot.

## 6. Opening a pack: scan and index cache

Scanning walks every byte and validates candidate records; that dominates open
time. The result is deterministic for a given file content, so it is cached as a
small JSON file of record headers. Payloads are still read from the pack on
demand, which is a handful of sequential reads instead of a full validation
pass.

### Cache location

| Platform | Default |
| --- | --- |
| Windows | `%LOCALAPPDATA%\pack-parser\index\` |
| Linux / macOS | `$XDG_CACHE_HOME/pack-parser/index/` or `~/.cache/pack-parser/index/` |

Override the whole per-user cache directory with `PACK_PARSER_CACHE_DIR`
(pack indexes and the app's `ipc.json` live there).

### Cache key and invalidation

The file name is a SHA-1 over:

* the **absolute, resolved path**,
* the **file size**,
* the **modification time in nanoseconds**,
* `INDEX_VERSION` (currently `1`).

Anything that changes one of those invalidates the entry:

| Action | Cache effect |
| --- | --- |
| Open the same file again | Hit — reopen in well under a second |
| Copy the pack to another path | Miss (path differs) |
| Copy the pack over itself on Windows | Miss (mtime changes) |
| Re-save/rewrite the pack with new bytes | Miss (size and/or mtime) |
| Move the whole folder, open again | Miss the first time, then hit |
| Tool upgrade that bumps `INDEX_VERSION` | Full miss, rebuilt once |

Stale entries are harmless but accumulate. Clear them with:

```python
from packparser import pack_index
print(pack_index.clear(), "index files removed")
```

or delete `%LOCALAPPDATA%\pack-parser\index\*.json`.

### Per-open control

```python
from packparser import open_pack

pack = open_pack(path)                      # cache on (default)
pack = open_pack(path, use_cache=False)     # force a full scan, never write
pack = open_pack(path, index_dir=r"D:\cache")  # private cache for a batch run
```

Use `use_cache=False` when you suspect a corrupted cache or when a file changed
without its size or mtime changing (rare, but possible with copy tools that
preserve timestamps). Setting the environment variable `PACK_PARSER_NO_INDEX=1`
disables the cache globally — useful for reproducible CI runs and for benchmark
measurements, where a warm index would hide scan cost.

## 7. Derived data and saved exports

### Default destination

The app writes exports into `saved_data/` beside the source tree (or beside
`Pack Parser.exe` in a frozen build). Override with `PACK_PARSER_EXPORT_DIR`.

Each save creates its own folder, so nothing is overwritten:

```
saved_data/
  ADAS_20260908-084810_942_0_2026-11-10_09-14-02/
    manifest.json
    index.csv
    README.md
    camera/frame_00000.jpg ...
    objects/objects.csv
    lanes/lanes.csv
    ego/ego.csv
    events/events.csv
    plots/plots.csv
    messages/frame_00000.json ...
```

Collisions get a `_2`, `_3` suffix rather than replacing data.

### Export groups

`export.CHANNELS` is the single registry used by the CLI, the Save-data panel
and the agent tools:

| Group | Output | Notes |
| --- | --- | --- |
| `camera` | `camera/frame_NNNNN.jpg` | byte-exact JPEG previews |
| `messages` | `messages/frame_NNNNN.json` | fully decoded protobuf tree |
| `channels` | `channels/frame_NNNNN.json` | every channel payload, decoded |
| `objects` | `objects/objects.csv` | deduplicated; a full 3D box beats a rear-only box |
| `lanes` | `lanes/lanes.csv` | one row per lane point |
| `ego` | `ego/ego.csv` | odometry per frame |
| `events` | `events/events.csv` | pack event state per frame |
| `plots` | `plots/plots.csv` | compact timeline used by the viewer |
| `raw` | `raw/frame_NNNNN.bin` | the opaque blocks, undecoded |
| `mf4_signals` | `mf4_signals/mf4_signals.csv` | long format, one row per sample |
| `mf4_geometry` | `mf4_geometry/mf4_geometry.csv` | MF4 objects/lanes at pack frame times |
| `mf4_events` | `mf4_events/mf4_events.csv` | MF4 event windows in MF4 time |

MF4 groups require a loaded MF4; selecting one without an MF4 raises
`ValueError` rather than writing an empty folder.

Every export writes `manifest.json` (selection, offset, every written file,
`cancelled` flag) and a generated `README.md` explaining the columns. A
cancelled export still leaves a valid manifest — check `manifest["cancelled"]`
before using the data.

## 8. Sidecar files

Two files may appear next to a pack. Neither changes the pack.

### `<pack>.review.json`

Event-review state written by the Events tab: whether a window was reviewed and
the reviewer's note, keyed by `KIND:start:end`. It survives re-detection and
remains valid when the pack is opened on another machine — the key is the event
window, not a frame number.

* It is deleted automatically when every entry becomes empty.
* It travels with the pack if you copy both.
* Merge conflicts are possible if two people review the same pack: last write
  wins, atomic replace, no locking.

### Session files (`*.json`)

Saved views contain open paths, clock offset, current frame, visible tabs,
favourites, derived-signal definitions, note text and event kinds. They contain
**no credentials**, so they are safe to share. Paths inside are absolute
references; a session moved to another machine will open its file pickers with
missing paths unless the recording is at the same location.

## 9. Integrity management

`Pack.validation(deep=True)` returns a report built from the container scan and
a sample of decoded payloads.

### Reading the report

| Field | Meaning |
| --- | --- |
| `ok` | `True` only when `problems` is empty |
| `frames` | paired image + message frames |
| `unpaired_frames` | frames with no protobuf message |
| `frames_without_time` | frames with no `4.4` clock |
| `backwards_timestamps` | clock decreases between frames |
| `long_frame_gaps` | gaps > 2 s |
| `fps`, `duration_s` | derived from the frame clock |
| `jpeg_records`, `proto_records`, `gap_records` | record counts |
| `gap_bytes` | bytes in regions the scanner could not classify (recorded as gaps) |
| `problems` | fatal: the file is not a consistent recording |
| `warnings` | suspicious but usable |

`problems` (treat the recording as damaged):

* record overlaps the previous record;
* record ends past the end of the file, or records extend past the file end;
* JPEG length disagrees with the header, or SOI/EOI markers are missing;
* a sampled protobuf payload fails structural validation;
* no camera JPEG records, or no protobuf message records;
* no frames could be paired;
* timestamps go backwards.

`warnings` (usable, but check before trusting it):

* trailing bytes not covered by a record;
* frame(s) with no protobuf message;
* one protobuf message shared by more than one frame;
* frame(s) without a timestamp;
* frame gaps longer than 2 s;
* sampled channel payloads that do not decode with the recovered schema.

### Triage playbook

| Symptom | Likely cause | Action |
| --- | --- | --- |
| `ok: false`, records past EOF | truncated copy | re-copy from source |
| `ok: false`, overlapping records | concatenated or partially overwritten file | discard or recover with the vendor tools |
| `ok: false`, "no camera JPEG records" | wrong file, or a non-camera recording | confirm it is a camera pack |
| `ok: true` + many `gap_records` | normal: the index table and some payloads never resynchronise | no action; gaps are recorded as known unknowns |
| `warnings` about shared messages | recording quirk | verify the affected frames visually |
| `warnings` about undecodable payloads | channel type not in the recovered schema | still usable; report the channel name |
| `backwards_timestamps` | clock reset mid-recording | split the analysis at the reset |

Deep validation samples at most 400 protobuf records and all frames'
boundaries; it is not a cryptographic checksum. For long-term integrity use a
filesystem-level hash (`Get-FileHash` / `sha256sum`) alongside the validation
report.

## 10. Batch operations over a folder

`batch.batch_detect` is the folder-level primitive:

```python
from packparser.batch import batch_detect
from packparser.mf4 import MdfRecording

mf4 = MdfRecording(r"D:\recordings\drive\Recorder_2026-09-08_08-40-37.MF4")

result = batch_detect(
    r"D:\recordings\drive",
    mf4=mf4,                 # omit to use pack-native AEB/FCW only
    kinds=("AEB", "FCW", "LDW"),
    out_csv=r"D:\recordings\drive-events.csv",
    limit=100,
    auto_align_mf4=True,     # one offset per pack instead of one shared offset
)
print(result["packs"], "packs,", result["events"], "events")
```

Management characteristics:

* it globs **one folder, non-recursive** (`*.pack`), sorted by name;
* `limit` caps how many packs are processed;
* a pack that fails to open becomes a CSV row with `source="open failed: ..."`
  instead of aborting the run;
* the returned `rows` list is truncated at 500 entries; the CSV is complete;
* with `auto_align_mf4=False` every pack shares the same offset, which is only
  correct when they were recorded in one continuous session.

`batch_detect` opens each pack with the default cache and has no `index_dir`
parameter. To keep a sweep away from the interactive cache, point
`PACK_PARSER_CACHE_DIR` at a temporary directory for the process, or drive the
loop yourself with `open_pack(path, index_dir=...)`. Run with a small `limit`
first to confirm MF4 pairing before committing to a long sweep.

## 11. Retention, archiving and pruning

A reasonable retention policy for ADAS test data:

| Tier | Content | Keep |
| --- | --- | --- |
| Evidence | packs / MF4s behind a filed bug or a release decision | as long as the ticket |
| Regression | packs covering the scenarios in the test plan | last N per scenario |
| Bulk | everything else | until disk pressure |

Pruning safely:

1. keep the pack and the MF4 — exports are regenerable, the recording is not;
2. keep `<pack>.review.json` together with its pack: the review is keyed by
   event window, so it is meaningless without the recording. Archive both or
   neither;
3. delete `saved_data/` freely — it is derived, and every export folder carries
   its own `manifest.json` plus a `README.md`;
4. clear the index cache after bulk moves or deletions:

```python
from packparser import pack_index
pack_index.clear()
```

Budget rule of thumb: `bytes ≈ frames × 100 KB`, i.e. `≈ 150 MB per minute` at
25 fps. The 12.5 s reference recording is 31.6 MB; a 10-minute drive is about
1.5 GB and an hour is about 9 GB. Exports add roughly the size of the JPEGs
again when `camera` is selected, and a few tens of MB per 100 frames for JSON
messages — always export frame ranges instead of whole long recordings when you
only need a window.

## 12. Sharing and privacy

* Messages are **plain protobuf** — the pack is not encrypted. Anyone with the
  file can read channel values and frames.
* Camera images are previews (464×234), but they still show the road, plates and
  people. Treat packs as personal data if they were recorded in public.
* Exports inherit the same content: `messages/` and `channels/` are complete
  decoded recordings, not anonymised summaries.
* Session files are safe to share (no credentials, only paths and view state).
  Review sidecars contain free-text notes — check them before sending.
* The HTML event report embeds base64 camera images for the trigger frames; it
  is a single self-contained file, so it cannot be partially redacted after the
  fact. Generate it from a filtered event list if only some events are shareable.

## 13. Troubleshooting

| Symptom | Cause | Fix |
| --- | --- | --- |
| Reopen is still slow | cache miss every time | check path/mtime stability; a sync client touching mtimes defeats the cache |
| Cache directory grows | one JSON per pack/path/mtime | `pack_index.clear()` |
| `Could not create the save folder` | destination not writable | set `PACK_PARSER_EXPORT_DIR` to a writable path |
| Export raises "MF4 groups were selected" | MF4 groups chosen with no MF4 | load the MF4 or deselect `mf4_*` |
| Wrong MF4 paired in a batch | several MF4s in the folder | rename so the prefix matches, or pass the MF4 explicitly |
| Pack opens but no objects | channel absent in that recording | check `channels` output; some recordings omit `vehicle_result` |
| Frame count differs from the client | the client may count messages, Pack Parser counts paired image + message frames | compare `frames` output with the client's own frame counter in field `2` |

---

See also: [`working-with-packs.md`](working-with-packs.md) for usage,
[`../notes/container.md`](../notes/container.md) for the recovered format, and
[`../notes/performance.md`](../notes/performance.md) for GUI timings.
