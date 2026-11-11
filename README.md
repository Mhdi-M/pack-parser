# pack-parser

Read, inspect, visualize and export Matrix Client `.pack` recordings ΓÇö together
with ASAM MDF4 (`.mf4`) measurements from the same vehicle.

The Matrix Client (`matrix-client-v3.exe`) stores its recordings as `.pack` files.
This project reads them independently: no Matrix Client, no proprietary SDK. The
protobuf definitions were recovered from the client binaries, so the per-frame
channel payloads decode to named fields: bounding boxes (2D pixel rectangles and
3D boxes), lanes, ego motion and AEB/FCW flags all come from the pack itself. An
MF4 measurement is optional and adds the 5000-signal browser, the authoritative
AEB/FCW/LDW decision windows and event export.

The shipped application and packaged build target Windows only.

## Status

v0.11.0 (unreleased) is a professional rework of the window, the clock
synchronisation, saving and agent access. No feature was removed.

* **Window.** One flat, consistent style (13 px text, 30 px controls, one accent
  colour, light and dark). The default view is just the camera, its scene
  views and the timeline. The toolbar reads left to right: **Open pack**,
  **Load MF4**, the **sync chip**, the panels (**Browser**, **MF4 & Sync**,
  **Agent**, **Workbench**), **Save data…**, theme and **Guide**. Menus are
  File / View / Data / Tools / Help. The status bar shows the frame, pack time,
  MF4 time and both files. The red "no agents" light is gone.
* **Synchronisation that works for every file pair.** The pack file name
  carries the wall-clock start (`ADAS_YYYYMMDD-HHMMSS_mmm_N.pack`) and the MF4
  header carries its own; their difference is a prior accurate to ±1 s. The
  offset is then measured by matching the ego **speed magnitude** around that
  prior at 10 ms resolution. On the five reference recordings the residual is
  0.19–0.41 km/h and the optimum is unique; a pack and an MF4 from different
  runs are reported as **"Pack and MF4 do not match"** instead of being forced
  together. See [Pack ↔ MF4 synchronisation](#pack--mf4-synchronisation).
* **Data validity.** Validation now flags frames where the pack speed changes
  sign while moving (the pack's R/D direction was observed to be wrong at the
  start of one recording). Event-to-frame mapping uses the real frame
  timestamps; the old `time × fps` mapping was up to ~0.9 s late.
* **Saving.** New groups **Synced timeline** (pack and MF4 per frame on both
  clocks plus wall-clock), **Recording summary** (validity, sync evidence,
  events, stop distance) and **Pack signals as MF4** (opens in asammdf on the
  MF4 time base). New presets *Analysis tables*, *asammdf* and *Complete
  archive*; an optional label names the folder. Every manifest and README
  records the sync method, quality and warnings.
* **Camera boxes on the vehicles.** The preview JPEG is 464 px wide but the
  `image` channel reports a 456 px image with a 464 px stride: the last 8
  columns are padding. The preview is the 1824-px perception crop scaled by
  exactly 1/4. Boxes, lanes and projections now use that uniform scale on the
  valid 456 × 234 region (previously stretched to 464 px, ~3 px too far right).
  Measured on 10 packs: box edges land on the image edges (median shift 0 px),
  and box sizes match the camera calibration (rect width / (f·W/X) median 1.03).
* **Agents from anywhere.** On this PC no token is needed; with network access
  switched on (Tools → Agent access) other computers connect with the access
  token. The same port speaks JSON lines and HTTP (`GET /help`, `GET /state`,
  `POST /call`, `Authorization: Bearer <token>`).
* **Visual guide and new icon.** Help → Guide is a sectioned guide with steps,
  tips, notes and an annotated screenshot; the icon and start-screen cover show
  ADAS perception review instead of a plain camera.
* **Recording validation tool.** `py -3.12 tools/validate_recordings.py` checks
  every pack + MF4 pair (parser, sync evidence, boxes, every save preset) and
  rewrites `PACK_MF4_SYNC_REPORT.txt`.
* **Speed badge validated, gear fixed.** The badge shows the odometry speed of
  the frame on screen (odometry and image timestamps are identical on every
  frame). Against the MF4 over 4,885 synchronised frames: median difference
  0.064 km/h, p95 0.40 km/h, p99 1.0 km/h. The gear letter now comes from
  `Odometry.gear` (`GearPosition`, 4 = DRIVE) instead of the speed sign, which
  was wrong for whole segments of two recordings (a 10 km/h "R" in Drive).
* **Analysis panel.** *Events & delays* (FCW lead, CAN delay, brake onset
  delay, deceleration, speed reduction, TTC, min gap, camera-flag lag, verdict
  with optional criteria), *Lanes & LDW* (distance to line, LDW warning lead
  and TLC, crossings without LDW, lane quality), *Compare runs* (metric table,
  speed traces and cameras aligned at the AEB decision) and *Batch dashboard*
  (one row per run, cards, CSV/HTML export), all computed in `packparser/kpi.py`.
* **Second sync clue: standstill.** The moments the vehicle stops or moves off
  are found in both recordings and must line up within 0.5 s; this confirms
  the speed offset (7 of 9 runs, stop/start mean within ±0.04 s) and anchors
  it when no file-clock prior exists and the speed is ambiguous.
* **Batch event extraction.** In the batch dashboard tick any packs and MF4s;
  *Extract events* saves the frame of every AEB / FCW / LDW as a PNG and writes
  `events.csv`, `events.json` and an `index.html` results page, also shown in
  a results window (double-click opens the recording at that frame).
* **Faster and lighter.** NumPy's OpenBLAS reserved ~490 MB (one buffer per
  CPU thread) as soon as an MF4 was opened; it now uses two threads
  (`OPENBLAS_NUM_THREADS=2`, same speed), so opening an MF4 adds ~100 MB
  instead of ~550 MB. The stylesheet now lives on the main window instead of
  the whole application, so a light/dark switch takes ~0.7-1.0 s instead of
  3.5-5 s (hidden panels are restyled when they are shown).
* **MF4 ground-truth overlay.** "MF4 truth" (off by default) projects the MF4
  fusion objects into the camera as dashed boxes.
* **Agents.** A documented app API (`help` lists 71 methods) reaches
  everything the window can do — open files, sync, navigate, views, panels,
  selection, saving — over IPC and the MCP tools `app_help` / `app_call`.

v0.10.6 (unreleased) focuses the app on the recording itself. The camera is
permanent: **Objects**, **BEV**, **3D**, **Pack info** and **Odometry** sit across
its top, while **CAN** and **Message** are the last tabs of the **Browser** panel
(after Channels, Frames and MF4) and
**Logs** stays in the Workbench. **Channels** and **Frames** live only inside the
**Sections** box, the Split page stays gone, and the compact **Workbench** is
docked on the right by default. **Sections**, **Agent & Code** and **Sync with
MF4** stay closed until their toolbar is ticked. **Save data** stacks its two
decisions vertically (what to save, then which frames), and the expandable
section headers are smaller when open. The frame scrubber is taller, the
frame counter sits directly beside its spin box, and the **Speed** selector is
next to its label. The **Guide** button is back in the top toolbar and the
**Help** menu (F1) and opens a searchable user guide. A **Dark/Light** theme
selector sits beside the top-right agent light and persists the choice between
runs. Every toolbar can still float, dock,
tabify, minimize or maximize. Save data writes a new
`<pack>_<date>_<time>` folder under the repository `saved_data` (override with
`PACK_PARSER_EXPORT_DIR`), and each folder carries a README, a manifest and
sorted CSV files with fixed six-decimal time columns. A local IPC server
(JSON lines, single green/red agent light at the top right) lets outside agents
read the live session and run the same actions as the agent panel; MCP exposes
it as `app_state`, `app_query` and `app_action`. Pack validation now checks
container bounds, JPEG markers, protobuf payloads, frame pairing and timestamp
monotonicity from **Tools → Validate pack…**.

v0.10.3 kept the camera permanent, moved all MF4 tools to **Sync with MF4**,
combined the frame box and timeline scrubber, added live IPC access for outside
agents, and made Save data write timestamped folders with README/manifest and
sorted CSVs.

v0.10.2 makes the camera overlay use the detector's own image-space lane
contours when the recording carries them (the homography is now a fallback), so
the near-field line no longer bends away from the road. A per-frame camera
quality chip reports lane confidence and homography residual, object boxes use
the source rectangle instead of drawing a second offset wireframe, and a
**Labels** switch chooses all labels, the nearest eight, or only the selected
object. The **Odometry** page gains an ego-source selector: pack odometry stays
authoritative for R/D/N, position and travel direction, while MF4 motion can
supply speed magnitude, acceleration and yaw. Its map is drawn in recording
coordinates (X right, Y up) with separate full and recent traces, start/current
markers, a metric grid, a scale bar and compact speed, path-length,
from-start and heading cards. Save data adds **Review bundle**,
**MF4 bundle** and **Objects only** presets plus an estimated output size before
writing. Full MF4 signal export now reads all channels in one `asammdf.select`
pass and completes in seconds instead of minutes. A cross-check harness
(`tools/matrix_client_crosscheck.py`) compares Pack Parser output with a Matrix
Client export when a scriptable decoder is available; the current GUI-only
client is reported as blocked instead of assuming a comparison. This revision
also makes the bottom workbench a movable/floatable dock, routes every warning
into a scrollable **Logs** tab, adds 0.25├ùΓÇô4├ù timestamp-based playback and a
draggable speed badge, and only-visible-tab refresh for smooth secondary views
(see [`notes/performance.md`](notes/performance.md)).

v0.10.1 focuses on a marketing-quality viewer and verifiable data. Every bar and
tab can be hidden, reopened, minimized or maximized from the **Toolbars** menu, the
corner **Toolbars** button or a right-click on any tab. The left column, the agent and
the bottom Save data / Events / Explain / Code / Note workbench are real docks:
drag a title bar to float it, move it to any edge, tabify it with another dock or
drop it beside the viewer, and drag any edge to resize it. Tabs can be reordered
by dragging. There is a new **Odometry** page (path, signed speed with R/D/N
gear, acceleration). Camera, BEV
and 3D show coloured lane overlays, collision-free object labels and explicit
zoom controls; the live speed badge can be dragged anywhere on the camera and
double-clicked to reset. Playback has 0.25├ùΓÇô4├ù speed choices and follows the
pack frame timestamps at 1├ù. Information, warnings and errors stay in the
scrollable **Logs** tab, so they never paint over the camera, tables or other
sections. Sections that become too narrow elide their text with `ΓÇª` and move
controls that no longer fit into a `ΓÇª` overflow menu instead of overlapping.
The Save data page exports camera, messages, objects, lanes, odometry,
decoded channels, pack events, plot timelines and optional MF4
signals/geometry/events, each with a readable option and a manifest. **Compare**
now compares all available data in five tabs ΓÇö **Packs**, **MF4**, **3D / BEV**,
**Code** and **Data** ΓÇö including a second MF4 recording, a side-by-side A/B
scene and two versions of the connected code without asking for the GitLab token
again. **Plots** now plots MF4 channels on the same shared axis as pack metrics,
filters the signal list by source, shades AEB/FCW/LDW windows, and can collapse
the picker or take the whole viewer with **Maximize plot**. Narrow tables show
the full signal name on hover. Clock alignment uses several shared motion
signals and, when available, event timing; it allows negative offsets and states
its confidence, evidence and warnings. If an AEB/FCW/LDW window exists only in
the MF4 (for example LDW, which has no pack flag), the Events table marks it
**MF4 only** instead of treating the timestamp as pack-confirmed.

v0.9.1 introduced the hide/minimize/maximize controls on every bar and tab, the
four original Compare tabs, the free-form **Note** tab, the rotating **SWM** busy
card, thicker timeline event lanes with edge markers, and the Code tab's GitLab
login portals and explicit conclusion card.

v0.9.0 rewrites the **Code** tab. It now has separate **Local folder** and
**GitLab** connection tabs inside a scrollable column, with the evidence on a
resizable splitter so titles, fields, buttons and results cannot overlap. Local
checkouts connect by pasting a path and pressing Enter or **Connect folder**;
GitLab connects with each user's own address and personal access token, can load
the project list, and reads branches, tags or a pasted commit hash through an
in-memory snapshot. Neither path clones credentials or changes the checkout. The
selected code version, commit and commit date are shown, and a recording-date
hint warns when the chosen commit is newer than the `.pack`. Trigger/inhibit
evidence now includes nearby source context, the numeric guards found in code,
and the matched MF4 values at the event.

v0.8.1 separates the timeline from the frame controls. The camera toolbar now
holds only camera tools, while **Timeline** and **Frame** have their own labelled
boxes with independent **Speed ON/OFF** and **Events ON/OFF** switches, a frame
number spin box with up/down arrows, and a dedicated scrubber. Section boxes in
Save data, Events and Code open and close from their own **Γû▓ Hide / Γû╝ Show**
switch, so titles, buttons and drawings no longer overlap or trigger each other.
The all-objects action is one **Boxes ON/OFF** switch.

v0.8.0 adds a **Code** link and stop-distance analysis. Connect the ADAS source
tree read-only, choose the working tree, a branch, a tag or a commit, and let
Explain/agent compare code trigger and inhibit references with the MF4 decision
signals. The pack **Overview** now reports the distance in cm to the nearest
detected target at the relevant ego stop, with a likely-contact flag. No API address
is built in any more: every user enters their own OpenAI-compatible endpoint.

The start screen is always shown first; the previous pack is remembered in the
recent list but is never opened automatically.

v0.7.1 added the **Plots** tab: choose up to six pack metrics or MF4 signals,
stack them on the recording time axis, follow the frame playhead, zoom with the
wheel, click/drag to seek and export the view as PNG. It also ships the portable
`tools/smoke.py` checks so a fresh clone can verify the pack and MF4 extractors,
core modules, UI, code link, agent and MCP paths without any private recording.

v0.7.0 added a reviewer workflow on top of the decoder: a speed/event timeline
above the frame slider, automatic packΓåöMF4 clock alignment, event review notes,
self-contained HTML reports, safe derived signals, two-pack compare, a joined
pack/CAN/MF4 table, stable track ages and motion trails, a "why flagged?" panel,
shareable session files and a cached pack index that makes reopening the
reference pack drop from ~3.8 s to ~0.1 s. The CAN tab, selected-row CSV export,
MF4-authoritative event windows, corrected 3D view and private agent key from
0.6.2 are unchanged ΓÇö see [Agent connection](#agent-connection).

| data | status |
| --- | --- |
| camera images (JPEG) | **decoded** ΓÇö exact bytes, every frame (464├ù234 preview) |
| recording header (channels) | **decoded** ΓÇö 32 channel names in the reference pack |
| protobuf schema | **recovered** ΓÇö 222 descriptors / 1660 messages extracted from `internalprotoviewer/ProtoViewer.exe`, bundled as `packparser/schemas/schema.json` |
| frame protobuf messages | **decoded with names** ΓÇö schema-driven, no `protobuf` runtime dependency |
| bounding boxes (`vehicle_result`, `ped_result`) | **decoded** ΓÇö pixel rectangle, pixel width├ùheight, eight image-space corners, ego-frame position/size/yaw |
| lanes (`lane_result`) | **decoded** ΓÇö cubic `c0..c3` coefficients sampled for the BEV and 3D views |
| ego motion (`odometry`) | **decoded** ΓÇö speed (m/s), yaw, x/y, acceleration |
| AEB / FCW events (`aeb_flag`) | **decoded** ΓÇö per-frame vision flags; in the reference pack AEB on 72 frames, FCW on 26 |
| frame timing | **decoded** ΓÇö `4.4` ms clock, 25 fps |
| decoded channel values | **CAN tab** ΓÇö every channel payload flattened to `channel / field / value` per frame, filterable, CSV for selected rows |
| LDW events | **MF4 only** ΓÇö `sm_req_lateral_decision.ldw_trigger_side` (zero in both reference recordings); no pack LDW decision channel |
| per-frame opaque block (~37 KB) | **not decoded** ΓÇö reported, exportable as `.bin`, not needed |
| MF4 signals | **decoded** via `asammdf` ΓÇö 5240 channels in the reference recording |
| MF4 bounding boxes / ego / lanes | **decoded** ΓÇö used only when a pack frame has no boxes |
| MF4 events | **decoded from safety-decision signals only** ΓÇö AEB `aeb_aeb_act`, FCW `warning_decision`, LDW `ldw_trigger_side`; 200 ms minimum, 500 ms gap, ΓëÑ2 samples |

## Install

### Use a clone without Python

Every clone contains the current one-file Windows build at the repository root:
double-click **`Pack Parser.exe`**. It is stored with **Git LFS** (~113 MB), so a
new build replaces the file without growing the git history; Git for Windows
includes LFS, and `git lfs pull` fetches it if a clone shows a small pointer file
instead. To build it yourself run
`py -3.12 -m PyInstaller --noconfirm pack-parser.spec` (see
[Build the double-click app](#build-the-double-click-app)). It needs no Python,
no `pip` and no network connection; the recovered schema and the MF4 reader are
bundled.
Recordings are not committed (they are large and often private), so open your
own `.pack` and optional `.MF4` from the start screen.

### Run from source

Python 3.10+.

```powershell
git clone ssh://git@gitlab.sw-motion.cn:24/mehdi.moosaviun/pack-parser.git
cd pack-parser
py -3.12 -m pip install -e ".[ui,mf4]"
```

Add the development tools (pytest, PyInstaller and Pillow for the icon) with:

```powershell
py -3.12 -m pip install -e ".[ui,mf4,dev]"
```

Without installation, run from the repository root with `py -3.12 -m packparser ...`.
`asammdf` is only needed for MF4 files; `PySide6` only for the desktop app.
NumPy is installed by default because clock alignment, derived signals and the
joined table use it.

## Desktop app

Installed as a normal Windows program (double-click):

* **Desktop / Start Menu** ΓÇö shortcut **Pack Parser** (per-user install in
  `%LOCALAPPDATA%\Programs\Pack Parser\`), 3D analysis-camera icon;
* or from a checkout:

```powershell
py -3.12 -m packparser ui
```

### Build the double-click app

```powershell
py -3.12 -m pip install -e ".[ui,mf4,dev]"
py -3.12 tools\make_icon.py            # regenerates the camera icon
py -3.12 -m PyInstaller --noconfirm pack-parser.spec
# -> dist\Pack Parser.exe  (one file, no console, ~110 MB)
```

The spec bundles the icon, the recovered schema (`packparser/schemas/schema.json`)
and asammdf, so pack decoding and MF4 files work in the frozen build. A build of
the current version is committed at the repository root as `Pack Parser.exe`, so
the app can be used without Python.
Only that current root build is tracked; `build/`, `dist/`, older executables and
other generated artifacts are ignored (see `.gitignore`).

Verify a build without a console:

```powershell
& "dist\Pack Parser.exe" --selftest "D:\ADAS_20260908-084810_942_0.pack" "D:\Recorder_2026-09-08_08-40-37.MF4"
Get-Content "$env:TEMP\pack-parser-selftest.txt"     # RESULT: PASS
```

Measure the packaged viewer loop (camera, BEV and the secondary views) and
write a log with JSON rows:

```powershell
& "dist\Pack Parser.exe" --bench "D:\data\drive.pack" --log "$env:TEMP\pack-parser-bench.txt"
Get-Content "$env:TEMP\pack-parser-bench.txt"        # RESULT: PASS
```

The current comparison is in [`notes/performance.md`](notes/performance.md), with
the raw baseline, source and packaged logs beside it.

`tools\make_icon.py` draws the 3D analysis-camera icon with QPainter
(multi-resolution `.ico`, 16ΓÇô256 px) and Pillow writes the Windows icon
container. The lens contains a tracked vehicle, coordinate axes and scan
brackets in the app's navy/teal/orange product palette.

* **Start screen** ΓÇö pick a `.pack` file, a folder of packs, drag & drop, or a recent file.
* **Left** ΓÇö three tabs: channels advertised by the recording, the frame list, and
  **MF4** (optional: load a measurement, filter 5240 signals, tick the ones to export).
* **Center** — a permanent **Camera** with scene views across its top and a
  View menu shortcut to CAN and Message (Browser panel), while Logs stays in the Workbench:
  * **Camera** ΓÇö zoom/pan and fit; the pack's boxes are drawn over the preview
    with their pixel size (`74x63 px`); the source rectangle is used when present
    and a 3D wireframe is only the fallback, so one object never gets two offset
    boxes. Click a box to select it. Lane boundaries use the detector's
    image-space contours when the frame carries them (`cam_freespace` homography
    is the fallback), with per-side colours and a quality chip showing lane
    confidence plus homography residual; an amber chip marks a weak frame. A
    live speed badge shows the magnitude plus R/D/N on a movable dashed guide;
    drag the badge horizontally/vertically, or double-click it to reset. Labels
    avoid overlapping each other. The **Labels** switch chooses all labels, the
    nearest eight, or only the selected object across Camera, BEV and 3D;
    **Ego** chooses pack odometry or MF4 motion (pack gear/direction remains
    authoritative). The **Boxes ON/OFF** switch beside the scene views shows or
    hides every box. The compact **Timeline** shows the ego-speed curve filled
    with a gradient, AEB/FCW/LDW lanes (white outline = reviewed), event bands,
    grid, time ruler, hover guide, frame/time badge and a glowing playhead; click
    or drag it to seek, or use its independent **Curve ON/OFF** and
    **Events ON/OFF** switches. If the clock offset puts an event outside the
    pack window, a coloured edge marker and a warning keep it visible instead of
    silently hiding it. **Frame** is a separate box with a frame number spin box
    (up/down arrows), previous/next, play, the frame counter right beside the
    spin box, and a **Speed** selector next to its label (0.25├ùΓÇô4├ù), so frame
    seeking never competes with the timeline;
  * **CAN** ΓÇö every decoded pack channel for this frame (speed, yaw, yaw rate,
    odometry, objects, lanes, flags) as `channel / field / value`; filter, select
    rows and **Save CSVΓÇª** (with nothing selected, every shown row is written);
  * **Objects** ΓÇö boxes decoded from the pack at the current frame (id, class,
    confidence, label, source channel, size in cm, pixel width├ùheight, distance,
    heading, speed, **track age**). Click a row or a box to select it; untick
    **show** to hide it; the **Boxes ON/OFF** switch beside the scene views shows or hides all;
  * **BEV** ΓÇö top view: lane boundaries from `lane_result`, ego speed from
    `odometry`, boxes with sizes and distance, click-to-select, and short
    motion trails for tracked objects;
  * **3D** ΓÇö perspective view: ego, lane ribbon, the real rotated box footprints,
    every lane side, track trails, size in cm and distance;
  * **Signals** ΓÇö MF4 only (disabled without an MF4): every channel, CAN-parser
    style, with its value at the current time, a filter, "only non-zero",
    **favourites** (starred in settings), **StatsΓÇª** and **CrossingsΓÇª** (double-click
    a crossing to jump there), **Plot** for the selected rows, plus CSV save of
    the selected rows;
  * **Message** ΓÇö generic protobuf tree;
  * **Pack** - overview of the recording, including **stop distance (cm)** from
    the ego origin to the nearest edge of the nearest forward target at the
    relevant ego stop after motion, the target centre distance, stop frame/time
    and a likely-contact flag. It uses only pack odometry and object channels;
  * **Compare** ΓÇö five inner tabs. **Packs** opens a second pack and shows a
    metric table (frames, duration, fps, speed, yaw, object counts, pack events),
    AΓêÆB deltas, an overlaid speed plot with event bands and CSV. **MF4** compares
    a second recording: duration, channel coverage, common/only channels and
    AEB/FCW/LDW event counts, plus an A/B plot of any shared channel. **3D / BEV**
    shows the two packs side by side at the same relative time, with distinct A/B
    colour palettes, class legends and a shared slider. **Code** compares the
    connected project against another branch, tag or commit using the same token
    and shows the trigger/inhibit evidence side by side. **Data** lists exactly
    which pack, MF4 and code versions are present and marks missing data with ΓÇö
    instead of treating it as zero;
  * **Join** ΓÇö one row per frame: pack speed/yaw, an optional decoded pack channel
    and any ticked MF4 signals, sampled at `offset + pack time`; CSV export and
    current-frame highlight. The MF4 list is filterable and remembers nothing
    except the chosen state;
  * **Plots** ΓÇö tick up to six sources: pack speed, yaw, yaw rate, object count,
    or any MF4 channel from the loaded measurement. The **source filter** limits
    the list to **All sources**, **Pack metrics** or **MF4 channels**. Each signal
    gets its own autoscaled stacked panel on a shared time axis, with grid lines,
    a colour chip and the full signal name; **AEB / FCW / LDW** windows are shaded
    on that same axis so a trigger can be checked against the shared signals. The
    playhead follows the **Frame** scrubber, **wheel** zooms around the cursor,
    **double-click** resets, **click/drag** seeks, and **Save PNGΓÇª** exports the
    current view. **Hide signal list** collapses the picker; **Maximize plot**
    hides the timeline and frame panels and gives the plots the whole viewer;
    leaving the tab restores them. Pack metrics work without an MF4; the MF4 list
    is filterable and loads channels lazily. The **Plot** button in the Signals
    tab sends its selected rows here.
  * **Odometry** ΓÇö the recording pose plotted as a map with **X right** and
    **Y up**, full and recent traces split at gaps/resets, start/current markers,
    metric grid, scale bar and compact cards for speed with **R/D/N**, total path
    length, from-start displacement and heading. The caption shows frame, time,
    current X/Y, longitudinal acceleration and motion source. **Ego source** can
    stay on pack odometry or use MF4 motion for speed/acceleration/yaw; pack
    gear, direction and position remain authoritative.

Above the views: **AEB / FCW / LDW** indicator buttons. With an MF4 loaded they
follow its safety-decision signals (`aeb_aeb_act`, `warning_decision`,
`ldw_trigger_side`); without one they fall back to the pack's `aeb_flag` channel.
Clicking one jumps to its first active frame. They are indicators only ΓÇö the app
cannot actuate a car. **Play/Pause** (Space) and frame stepping are in the
separate **Frame** panel below the tabs.
* **Right** ΓÇö the agent panel. Enter **your own** OpenAI-compatible API address
  and key, add your **name**, and press **Connect**. No address or key is built
  into the app, so every person connects their own endpoint and nothing is shared
  through the repository. The optional **DeepSeek example** fills the public
  DeepSeek address; **Provider key page** opens the signup page when the address
  is a known public provider; **Forget key** removes the key from this Windows
  account. The dot turns green and the header reads **Hello <name>@SWMotion**.
  The agent then answers general questions, reads every pack value and MF4
  signal, inspects a connected source tree, and operates the app itself: jump to
  a frame by index, time, AEB/FCW/LDW, speed, distance or any channel value;
  switch tabs; play/pause; select or hide objects; open packs and MF4 files;
  calculate statistics; write reports, CSV, JPEG and event folders. A remembered
  key (only when **Remember key on this PC** is ticked) connects automatically at
  startup.
* **Workbench** ΓÇö a dockable panel with six tabs, on the right by default. Drag its title bar to
  float it or move it to the left, right, top or bottom; drag an edge to resize
  it. Dock it on the left or right to drag its splitter handle and change its
  width; **Toolbars ΓåÆ Maximize workbench** keeps that side position and fills the
  window width, and **Toolbars ΓåÆ Minimize workbench** collapses it to a side strip.
  **Toolbars ΓåÆ Move workbench** give the same controls without dragging. Sections are
  open/close boxes with a clear **Γû▓ Collapse / Γû╝ Expand** switch, a title whose
  tooltip repeats the full name, and a separate subtitle:
  * **Save data** ΓÇö **1 ┬╖ What to save** and **2 ┬╖ Which frames** are two
    independent open/close boxes, then **Save dataΓÇª**, **Open folder** and
    **Cancel** in one centered row, with a live summary under the title.
    **Preset** picks **Review bundle**, **MF4 bundle** or **Objects only** in one
    click; the panel estimates the output size and warns before a large export.
    Full MF4 signal export reads channels in bulk and is much faster than the
    old per-channel path;
  * **Events** ΓÇö the title carries the window count, **Load MF4ΓÇª** shows the
    attached file on one line, **Show: AEB / FCW / LDW** with **Detect events**
    lists the windows (centered columns, double-click to jump, **ΓùÇ Previous
    event / Next event Γû╢** step through them), a **Pack evidence** column, a
    **Reviewed** tick and **Note** column. The **Sync:** row holds the clock
    offset (negative values allowed), **Auto-align clocks**, **Center on events**
    and align controls, plus a colour-coded confidence and **Sync detailsΓÇª**
    dialog listing the method, shared-signal correlations, offset range and
    warnings. **Pack evidence** says **pack flag ├ùN** when the pack itself has the
    same-kind flag inside the window, and **MF4 only** when it does not ΓÇö LDW has
    no pack flag, so its position always depends on the synchronised clock. The
    **Export options** open/close box holds before/after padding, the signal
    choice and progress. Reviews are stored in `<pack>.review.json` next to the
    recording;
  * **Explain** ΓÇö **Why flagged?**: choose a window to see the decision signal,
    active samples, ego speed, nearest object and lane margins in plain language,
    plus the stop distance when the pack reaches zero speed. With a code link it
    also shows the conclusion card, the trigger/inhibit source references and the
    MF4 values of the signals those references were matched to. Tick **reviewed**,
    write a note and **Save review**, jump to its frame, or export the **HTML
    report**;
  * **Code** ΓÇö connect code read-only from the **Local folder** tab (paste a path
    and press Enter, or **BrowseΓÇª**) or from the **GitLab** tab (your server,
    personal access token, optional project search, then **Load**). The GitLab
    tab's **Open GitLab login** button opens `https://gitlab.sw-motion.cn` in the
    browser and **Create token** opens its personal-access-token page; browser
    cookies cannot be read by the app, so the token is pasted once into the token
    field and kept in memory.
    Select the working tree, a branch, a tag or a recent commit, or paste a
    commit hash; **Connect version** loads it without changing a checkout or
    cloning a repository. Search the code, or press **AEB / FCW / LDW** to inspect
    trigger/inhibit references, nearby source lines, the numeric conditions in
    code and the MF4 signals they map to. The result starts with a plain
    conclusion ΓÇö triggered, inhibited, mixed, or **not enough data to
    conclude** ΓÇö followed by the reasons and the missing data. The same evidence
    feeds Explain and the agent. The GitLab token stays in memory and is never
    saved by Pack Parser;
  * **Note** ΓÇö a free-form editor. Write any text, enter a path or use
    **BrowseΓÇª**, then **Save**; **Load** reads an existing note back.
    **Insert data paths** appends the current pack, MF4 and code versions. The
    default path is `<pack>.notes.md` beside the recording;
  * **Logs** ΓÇö a scrollable log for every information, success, warning and
    error message. Large-export and clock-sync warnings also land here instead
    of painting over the camera, tables or section titles. The tab shows an
    unread count; opening it marks the messages read, and **Clear all** removes
    them.

* **Panels** ΓÇö the left column, viewer, agent and workbench can be rearranged
  freely. Drag any dock title bar to move it to another edge, float it, tabify it
  with another dock or drop it beside the viewer; the viewer stays central. Tabs
  in every bar can be dragged into a new order. Dock positions, sizes and the
  workbench width are remembered between sessions, and minimum widths keep
  every section usable down to 1180x740. When a section is narrower than its
  content, labels show `ΓÇª` and controls that no longer fit move into a `ΓÇª` menu,
  so text and buttons never overlap. The **Toolbars** menu (also available as a corner button on each tab bar) hides and reopens any panel or tab, minimizes or maximizes the bottom bar, moves the left, agent or workbench panel, and restores the previous layout; right-clicking any tab offers the same actions. The top toolbar carries the persisted **Dark/Light** theme selector.

The pack scan is cached in the per-user cache directory, keyed by absolute path,
size and modification time. The first open of the 82 MB reference pack takes
about 4 s (progress bar); later opens load the cached record headers and read
only payloads, taking about 0.1 s. During every pack/MF4 read, GitLab download and
code comparison, a rotating blue/white **SWM** card stays on screen until the
work finishes. Set `PACK_PARSER_NO_INDEX=1` to bypass the cache or
`PACK_PARSER_CACHE_DIR` to relocate it.

* **Sessions** ΓÇö **File ΓåÆ Save view/sessionΓÇª** (Ctrl+Shift+S) writes a plain JSON
  file with the pack, MF4, offset, frame, visible tabs, compare pack, favourites
  and event kinds; **File ΓåÆ Open view/sessionΓÇª** (Ctrl+Shift+O) restores it on
  another machine. No credentials are ever written. The app always starts on the
  start screen: the last pack is offered in the recent list, but it is not opened
  automatically. Use **Open view/sessionΓÇª** to restore a saved view explicitly.

### Agent connection

The panel accepts any OpenAI-compatible endpoint. **There is no built-in address**
and no company gateway in the source or the executable: enter the base URL from
your provider (usually ending in `/v1`) and the matching key. The optional
**DeepSeek example** button only fills the public `https://api.deepseek.com`
address; it is not required.

**Each person connects their own key.** By default neither the key nor the
address is written to disk: they live in memory for the session and are erased
when the app closes. Tick **Remember key on this PC** to keep them in that
Windows user's `QSettings` (HKCU registry) for the next session; the key is never
shown in the chat, the status line or the greeting. Use **Forget key** before
handing the machine to someone else, or untick the box (which deletes both stored
values immediately). A public DeepSeek key can be created at
<https://platform.deepseek.com/sign_up>; other providers have their own key pages.

| button | what it does |
| --- | --- |
| **DeepSeek example** | fills `https://api.deepseek.com` and `deepseek-chat` |
| **Provider key page** | opens the signup page when the current address is a known public provider |
| **Forget key** | clears the key from this Windows account and disconnects |
| **Remember key on this PC** | off by default; stores key+address for the next session |
| **Connect** | verifies the address, key and model; with no key it explains how to get one |

| field | meaning |
| --- | --- |
| address | your OpenAI-compatible API base, e.g. `https://api.deepseek.com` (a `/v1` suffix is fine) |
| key | the API key (`sk-...`); `Bearer ` prefixes and quotes are stripped |
| model | provider model name, e.g. `deepseek-chat` (tools) or `deepseek-reasoner` |
| name | shown as `Hello <name>@SWMotion`; defaults to the Windows account name (`PACKPARSER_USER` overrides) |

If you paste the **address** into the key field by mistake, the panel moves it to
the address and tells you to paste the key itself. Errors are reported with a
hint: 401 (key rejected), 402 (balance), 403 (permission), 404 (wrong base, try
`/v1`), 429 (rate limit), DNS/TLS/timeout. `PROXY_URL` / `HTTPS_PROXY` are used
automatically. If a model rejects function calling, the panel retries as plain chat.
Nothing is stored unless **Remember key on this PC** is ticked; the opt-in saves
the key and address in that Windows user's `QSettings` only ΓÇö never in the repo ΓÇö
for the next session, and unticking it deletes them. The name and model are kept
as preferences. After a successful probe the dot is green and the header reads
`Hello <name>@SWMotion`, with the model and endpoint on the line below. Responses
that are HTML (a web page instead of API JSON) are rejected, so a web page cannot
be mistaken for a working API.

The agent drives the app through tools ΓÇö ask for the action instead of doing the
clicks yourself:

| ask | tool |
| --- | --- |
| ΓÇ£go to the frame where AEB activatesΓÇ¥ | `goto_frame(event="AEB")` |
| ΓÇ£go to the frame where the speed is 20 km/hΓÇ¥ | `goto_frame(where={"speed_kph": 20})` |
| ΓÇ£go to the frame where the distance is 3 mΓÇ¥ | `goto_frame(where={"distance_m": 3})`; when the pack never reaches 3 m it jumps to the closest frame and reports the real distance |
| ΓÇ£switch to 3DΓÇ¥, ΓÇ£playΓÇ¥, ΓÇ£hide that carΓÇ¥ | `app_action(...)` |
| ΓÇ£open D:\recordings\x.packΓÇ¥ | `open_path(...)` / `list_packs(...)` |
| ΓÇ£what was the maximum speed, and when?ΓÇ¥ | `pack_stats(metric="speed_kph")` / `signal_stats(...)` |
| ΓÇ£save a reportΓÇ¥ | `save_text(...)`, `export`, `export_events`, `export_can`, `save_frame`, `export_html_report(...)` |
| ΓÇ£show me every speed and yaw value in this frameΓÇ¥ | `can_values(...)` |
| ΓÇ£align the clocksΓÇ¥ | `auto_align(apply=true)` |
| ΓÇ£compute speed in mph from this channelΓÇ¥ | `derived_signal(expression=..., variables=...)` |
| ΓÇ£where does the signal cross 50?ΓÇ¥ | `signal_crossings(...)` |
| ΓÇ£why was this AEB flagged?ΓÇ¥ | `explain_event(...)` |
| ΓÇ£compare these two packsΓÇ¥ | `compare_packs(path_a, path_b)` |
| ΓÇ£join these MF4 signals onto pack framesΓÇ¥ | `join_signals(signals=[...])` |
| ΓÇ£mark this event reviewedΓÇ¥ | `review_event(...)` |
| ΓÇ£how long has object 12 been visible?ΓÇ¥ | `track_history(uid=12)` |
| ΓÇ£run this folder through event detectionΓÇ¥ | `batch_detect(folder=..., out_csv=...)` |
| ΓÇ£save/restore this viewΓÇ¥ | `save_view(path)`, `load_view(path)` |
| ΓÇ£why did Fcw not trigger ΓÇö what inhibits it?ΓÇ¥ | `code_explain(kind="FCW", start=..., end=...)` |
| ΓÇ£distance when the car stoppedΓÇ¥ | `stop_distance()` |

`where` keys: `speed_kph` / `speed_mps` (┬▒ tolerance),
`speed_kph_min` / `speed_kph_max`, `distance_m` (┬▒ tolerance),
`distance_m_min` / `distance_m_max`, `object_id`, `class`, `object_count_min`,
`aeb` / `fcw` / `ldw`, or any `channel` + `field` + `op` + `value`.

Event searches (`event="AEB"` etc.) use the **MF4-detected windows** when an MF4
is loaded ΓÇö the same windows the Events tab and the toolbar indicators show, so
all three always agree. Without an MF4 they use the pack's own flags. Every event
result reports `"source": "mf4"` or `"source": "pack"`; the two can differ by
design (e.g. the vision `aeb_flag` starts later than the CAN AEB signal). Only
the safety-decision signals count as triggers ΓÇö camera status words such as
`cam2_st_fcwstatus` sit at a level for the whole recording and would otherwise
paint almost every frame as an event. A run must last at least 200 ms, contain at
least two samples and be separated from the next by at least 500 ms.
`find_frames` also returns `total` (all matches), `count` (the requested page)
and `truncated`, so ΓÇ£how many frames match?ΓÇ¥ stays answerable even when the list
is paged.

### Project code link

The **Code** tab connects code to the app in one of two read-only ways. The two
connection forms are separate tabs inside a scrollable column; the evidence is on
its own resizable pane, so the form and the results never overlap.

**Local folder** uses the git checkout already on this PC:

* paste the repository root and press **Enter**, or use **BrowseΓÇª**;
* **Code version** lists the working tree (untracked files included), local
  branches, tags, remotes and recent commits; paste a branch, tag or commit hash
  if the one you need is not listed;
* choosing a version or pressing **Connect version** reads that version with
  `git ls-tree` / `git grep` / `git show`. It never runs `git checkout`, a build
  or any command that edits the working tree;
* git uses the user's existing SSH/key/credential helper, so no credential is
  copied into Pack Parser.

**GitLab** uses the GitLab v4 API and each user's own credentials:

* enter the server address (`https://gitlab.example.com`, a `/sub` path and an
  `/api/v4` suffix are accepted);
* enter a personal access token with `read_api` and `read_repository`; a plain
  account password is not accepted by the GitLab API. Use the **Local folder**
  tab when you want to rely on an existing SSH/key checkout instead;
* **Load** lists projects visible to the token; choose one or paste a
  `group/project` path or project id;
* select a branch, tag or commit hash. **Connect** validates the token,
  project and ref, then downloads a `repository/archive.tar.gz` snapshot into
  memory. Nothing is cloned to disk;
* the token is held only in the field and the in-memory client. **Remember
  server and project** stores only the non-secret address,
  username, project and version; no token or password key exists in QSettings.
  **Forget GitLab token** clears the token and the saved non-secret GitLab
  preferences.

Both tabs show the selected version, short commit and commit date. The recording
date is taken from the pack filename; if the selected commit is more than a week
newer, the hint warns that the pack may belong to an older build and asks you to
choose an older commit.

**Search** finds text or a regular expression in the selected version. **AEB /
FCW / LDW** extracts trigger/inhibit references and nearby context lines, reports
the numeric guards written in the code, maps identifiers to MF4 channel names
that actually exist in the loaded recording, and compares their values at the
event window. When no signal can be mapped it says so instead of inventing a
condition.

The Explain tab then shows a **Code check** section: the source mode, version,
commit/date, verdict, `path:line` trigger and inhibition references, the code
conditions, and the matched MF4 signal values with met/not-met state. If an
inhibitor mapped from the code is active, Explain reports that explicitly;
otherwise it reports the active trigger signal or that no matched trigger was
active in the window. Signal names and code identifiers differ between projects,
so the mapping is heuristic and is presented as evidence, not as a hidden rule.

### Events and the two clocks

Pack and MF4 do not share a clock: the pack carries a boot-relative counter,
the MF4 carries its own timestamps. The app uses one number, the **offset**:

```
mf4_time = offset + pack_time
```

#### Pack ↔ MF4 synchronisation

The offset is different for every pair of files, so it is measured, never
assumed (`packparser/sync.py`):

1. **File clocks (prior).** The pack file name holds the wall-clock start
   (`ADAS_20260910-110103_209_0.pack` → 11:01:03.209) and the MF4 header holds
   its start (stored in whole seconds). Their difference is accurate to ±1 s and
   tells whether the two recordings overlap at all.
2. **Speed match.** The ego speed *magnitude* (pack odometry vs MF4
   `velocity.x`) is compared around the prior at 10 ms resolution; the
   RMSE minimum is refined with a parabola. The speed sign is not used because
   the pack's direction can be wrong. Acceleration (lags ~0.25 s in the pack)
   and pack AEB/FCW flags (start 0.5–1.5 s after the MF4 decisions) are not
   used to place the offset.
   A global scan over every overlapping offset runs too. When it finds a match
   that is clearly better (residual < 60 %), unique (≥ 3× better than any other
   offset) and sharp, the speed evidence wins over the file clocks and the
   clock disagreement is reported — on the AEB-FP 40 km/h run the PC and
   logger clocks were 4.6 s apart (prior 2.557 s, measured 7.162 s, residual
   0.14 km/h).
3. **Standstill check.** Moments the vehicle comes to rest or moves off
   (speed crossing 0.5 km/h, with hysteresis) are matched between pack and MF4.
   The MF4 reaches 0 km/h 0.06–0.26 s after the pack and leaves 0 km/h about
   0.1 s before it (wheel odometry reads 0 below a few km/h), so the mean of
   the stop and start residuals is the unbiased check (±0.04 s on the
   reference runs). More than 0.5 s disagreement downgrades the result; with
   no file-clock prior and an ambiguous speed match the transitions pick the
   offset.
4. **Quality gate.** *good* (residual ≤ 1.5 km/h, sharp unique optimum),
   *fair*, *clock-only* (vehicle not moving) or *poor*. Without a file-clock
   prior (renamed files) a global search is accepted only when the optimum is
   unique. When the clocks say the files do not overlap and no strong unique
   speed match exists, the result is **mismatch**.

Reference results:

| Recording | File-clock prior | Measured offset | Residual | Result |
| --- | --- | --- | --- | --- |
| 2026-09-06 18-00-08 (20 km/h) | +227.48 s | — | — | mismatch: the pack starts 4 min after the 24 s MF4 ends |
| 2026-09-06 18-10-53 (20 km/h) | +2.25 s | +2.350 s | 0.41 km/h | good |
| 2026-08-01 CCRM 30/20 km/h | +3.05 s | +3.044 s | 0.19 km/h | good |
| 2026-08-05 CCRS 20 km/h | +5.21 s | +5.493 s | 0.23 km/h | good |
| 2026-09-10 CCRS 40 km/h | +37.21 s | +36.996 s | 0.24 km/h | good |

The **sync chip** in the toolbar shows the state (green *Synced*, amber
*check / manual*, red *do not match*); click it for the controls. **Data →
Synchronise** re-measures; the offset spin box, **Center on events** and
**Align to frame** still allow a manual offset, which the chip and every
export then label as manual.

* The event table maps each MF4 event to the pack frame with the nearest real
  timestamp, says whether the pack has the same-kind flag (**pack evidence**)
  and whether a reviewer ticked it. **MF4 only** marks events the pack has no
  flag for. Double-click jumps there.
* **File → Export HTML event report…** (`Ctrl+Shift+E`) writes one
  self-contained file with the explanation, decision-signal evidence, object
  table, review note and camera frames per event.

Event export creates one folder per event:

```
<out>/ADAS_20260908-084810_942_0_FCW_20260908-084121/
  frames/frame_00156.jpg ...        camera frames around the event
  signals.csv                       every signal value at the event moment (or the ticked ones)
  objects.csv                       box id, class, label, length, width, position, corners
  frames.csv                        frame index Γåö MF4 time Γåö pack time Γåö file
  event.json                        kind, source signal, start/end, counts
events_manifest.json                summary of the whole run
```

Reading all 5240 signals takes Γëê 25 s the first time; the progress bar reports the
event loop.

### Smoke-test a clone

The repository owns a portable smoke script. It builds synthetic pack/MF4
recordings, so it runs on a fresh clone with no private data:

```powershell
py -3.12 tools\smoke.py                    # pack + MF4 + core + code + UI + agent + MCP
py -3.12 tools\smoke.py --mode pack        # synthetic pack extractor + export
py -3.12 tools\smoke.py --mode mf4         # synthetic MF4 extractor
py -3.12 tools\smoke.py --mode core        # no PySide6 needed
py -3.12 tools\smoke.py --mode code        # local git + fake GitLab server
py -3.12 tools\smoke.py --mode ui --pack "C:\data\drive.pack" --mf4 "C:\data\drive.MF4"
```

The optional `--pack`/`--mf4` pass opens real recordings and checks the viewer,
timeline and plots integration. The script sets `QT_QPA_PLATFORM=offscreen`, so
it does not open a visible window.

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

### Matrix Client cross-check

`tools/matrix_client_crosscheck.py` compares Pack Parser's frames, objects,
lanes and ego values with a Matrix-produced JSON export:

```powershell
py -3.12 tools\matrix_client_crosscheck.py --pack recording.pack `
  --matrix-export matrix_frames.json --report crosscheck.json
```

The input is one entry per frame; common aliases such as `id`/`object_id`,
`x_m`/`x`, `speed_mps`/`speed_kph`, `conf`/`confidence` and
`odometry`/`ego` are accepted. Without an export it probes the Matrix Client
with `--help` and exits with status `2` if the build is GUI-only. The current
`matrix-client-v3.exe` build has no scriptable pack-export command, so its
report is intentionally **blocked**; supply a decoder/export path or a
`--matrix-command` template to run the comparison.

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
`search`, `export`, plus the pack-native decoders `pack_channel` (any channel at a
frame), `pack_objects` (pixel rect + pixel size + ego geometry), `pack_lanes`,
`pack_ego` and `pack_events` (AEB/FCW frame counts).

MF4 tools: `mf4_open`, `mf4_info`, `mf4_signals`, `mf4_objects`, `mf4_events`,
`mf4_export_events`.

Workflow tools: `auto_align`, `derived_signal`, `export_html_report`,
`batch_detect`, `save_view`, `load_view`, `signal_crossings`, `explain_event`,
`stop_distance`, `compare_packs`, `review_event`. The read-only source link adds
`code_open`, `code_versions`, `code_search`, `code_read` and `code_explain`.

### Live app API

The running window serves a documented API over a loopback JSON-lines socket
(port in `%LOCALAPPDATA%\pack-parser\ipc.json`). `help` lists every method
with its parameters; nothing the window can do is missing:

```powershell
py -3.12 -m packparser.ipc help
py -3.12 -m packparser.ipc app.open '{"path": "D:/Pack MF4s files/run"}'
py -3.12 -m packparser.ipc mf4.open '{"path": "D:/Pack MF4s files/run/Recorder.MF4"}'
py -3.12 -m packparser.ipc sync.status
py -3.12 -m packparser.ipc frame.synced '{"frame": 680}'
py -3.12 -m packparser.ipc export.run '{"preset": "review", "label": "CCRS 40"}'
py -3.12 -m packparser.ipc export.status
```

| Area | Methods |
| --- | --- |
| Discovery | `ping`, `help`, `methods`, `state` |
| Files | `app.open`, `pack.open`, `mf4.open`, `session.save`, `session.load`, `compare.open`, `app.home` |
| Pack data | `pack.summary`, `pack.channels`, `pack.frames`, `pack.validate`, `pack.series`, `pack.flags`, `pack.stop_distance` |
| Frame data | `frame.get`, `frame.objects`, `frame.lanes`, `frame.ego`, `frame.events`, `frame.message`, `frame.channels`, `frame.image`, `frame.synced` |
| MF4 | `mf4.info`, `mf4.signals`, `mf4.values`, `mf4.series`, `mf4.objects`, `mf4.events`, `events.list`, `events.detect` |
| Sync | `sync.status`, `sync.auto`, `sync.set_offset`, `sync.align_frame` |
| Navigation | `frame.set`, `time.set`, `event.goto`, `playback.play`, `playback.pause` |
| View | `view.show`, `panel.show`, `mf4.page`, `plots.show`, `objects.select`, `objects.visibility`, `labels.mode`, `ego.source`, `theme.set` |
| Saving | `export.presets`, `export.estimate`, `export.run`, `export.status`, `export.cancel`, `report.html` |
| Analysis | `analysis.events`, `analysis.lanes`, `analysis.summary`, `analysis.compare`, `analysis.compare_status`, `analysis.batch`, `analysis.batch_status`, `view.ground_truth`, `app.open_run` |

**Remote access.** Tick *Allow access from other computers* in Tools → Agent
access (or start the app with `PACK_PARSER_IPC_HOST=0.0.0.0`). Remote callers
must send the access token shown there:

```bash
curl -H "Authorization: Bearer <token>" http://<pc-address>:5160/state
curl -X POST -H "Authorization: Bearer <token>" \
     -d '{"method": "frame.set", "params": {"frame": 120}}' http://<pc-address>:5160/call
py -3.12 -m packparser.ipc --host <pc-address> --token <token> help
```

JSON-lines clients add `"token": "<token>"` to each request or call `auth` once.
**New token** invalidates the old one. Loopback callers never need a token.

Loading and saving are asynchronous: poll `state.busy` and `export.status`.
Methods never open a dialog; paths are parameters. Over MCP the same API is
`app_help` and `app_call` (plus `app_state`, `app_query`, `app_action`).

Typical flow: `pack_open` ΓåÆ `pack_info` ΓåÆ `pack_objects` / `pack_channel` at a
frame ΓåÆ `get_image` for the camera preview. With an MF4: `mf4_open` ΓåÆ
`mf4_events` ΓåÆ `mf4_objects` (at an event time) ΓåÆ `get_image` at the mapped
frame ΓåÆ `mf4_export_events`.

## MF4 details

The reference recording (`Recorder_2026-09-08_08-40-37.MF4`) is MDF 4.10,
88.05 s, 828 samples at Γëê 9.4 Hz, 5240 channels, produced by the same ADAS stack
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
| 1 | 4.2ΓÇô5.25 m ├ù 1.8ΓÇô2.1 m | `car` |
| 4 | 3.8 m ├ù 1.8 m | `large-veh` |
| 5 | 1.4ΓÇô1.55 m ├ù 0.46 m | `ped/bike` |
| 3 | no geometry | `unknown` |

Ego motion and lanes:

| quantity | signal | notes |
| --- | --- | --- |
| ego speed | `sm_req_ego_motion.velocity.x.value` | m/s (4.97 ΓåÆ 17.9 km/h) |
| ego accel | `sm_req_ego_motion.acceleration.x.value`, fallback `sm_req_can_in_chassis.lng_accel_val` | m/s┬▓ |
| lane boundaries | `sm_req_ldw_lane_model.left_boundary.*` / `right_boundary.*` | `poly_line.c0..c3`, confidence, long_start/end |
| fallback lanes | `fusion_req_j3_lane.lka_left_lane_b.*` / `lka_right_lane_b.*` | `lane_model_c0..c3` |

Lane polynomial: `y(x) = c0 + c1┬╖x + c2┬╖x┬▓ + c3┬╖x┬│`, `x` = metres ahead,
`y` = metres left. Boundaries with confidence < 20, an all-zero polynomial or a
range shorter than 5 m are skipped. LD margin = `|c0| - 0.9 m` (ego half width).

Event sources (SM decision outputs only; first match wins):

| event | signals |
| --- | --- |
| AEB | `sm_pro_state_machine_can_out.aeb_aeb_act`, `sm_req_safety_decision.intervention_decision` |
| FCW | `sm_req_safety_decision.warning_decision` |
| LDW | `sm_req_lateral_decision.ldw_trigger_side` |

Camera status words (`cam2_st_fcwstatus`, `cam2_st_ldwstatus`) and
`camera_ldw_lamp` are level/state fields, not per-event triggers; they sit at a
level for the whole recording and are deliberately not used for detection.

In the reference recording: FCW 27.25ΓÇô29.25 s, AEB 28.10ΓÇô30.70 s, no LDW.

## What a pack looks like

Recovered from `ADAS_20260908-084810_942_0.pack` (31,627,161 bytes, 314 frames):

```
record := [u32 tag][u32 length][payload]

0x000000  [786]        [46174]  protobuf  recording header + first channel samples (frame 0)
0x00B466  [61200]      [21998]  JPEG      frame 0 camera preview (464x234)
0x010A5C  [32088]      [0]      -         empty record
0x010A64  ...                    index-like table, not decoded
...
        [tag]        [len]   protobuf  frame N message (channel bundle)
        [tag]        [len]   JPEG      frame N camera preview
        [tag]        [len]   opaque    ~37 KB, does not resynchronise
```

Each frame message repeats one entry per channel:

```
frame    := { 1: 33554433, 2: frame counter, 4: { 4: timestamp_ms },
              7: repeated entry }
entry    := { 1: channel name (ASCII), 3: { 1: timestamp, 2: payload bytes, ... } }
```

* Every image payload starts with `FF D8 FF` and ends with `FF D9`, and the
  length field matches the JPEG exactly for all 314 images.
* All 314 images are **464├ù234** ΓÇö the pack stores camera previews, not
  full-resolution stills.
* Box pixel coordinates live in the *perception* image space, which
  `runtime_env.crop_area` reports as **1824├ù940**; the overlay normalizes by that
  size before drawing on the preview. Pixel sizes are reported in that space.
* Messages are plain protobuf wire format ΓÇö the pack is **not encrypted**.
* The recording header advertises 32 channels: `camera_runtime`, `camera_default`,
  `image`, `vehicle_result`, `ped_result`, `cam_freespace`, `contour_endpts`,
  `online_calib`, `runtime`, `isp_param`, `can`, `odometry`, `object_sign`,
  `object_light`, `object_parsing_bbox`, `lane_result`, `laneline_v2`,
  `lane_contour_msg`, `parsing`, `obstacles_raw`, `boxes_3d_raw`,
  `skeleton_raw`, `resize_roi`, `real3d`, `crop_roi`, `lane_parsing`,
  `adas_function_info`, `aeb_flag`, `ihbc`, `runtime_env`, `multi_cam_state`,
  `contours_msg`.
* `4.4` is the frame clock in **milliseconds** (40 ms steps ΓåÆ 25 fps). Only
  differences are meaningful: the epoch is the board's, not wall time.
* `vehicle_result` / `ped_result` are `ObstacleProto.Obstacles`; each obstacle has
  `id`, `type`, `conf`, `img_info.rect` (pixels), `img_info.box` (eight corners),
  and `world_info` (position, length/width/height, yaw, velocity).
* `lane_result` is `LaneProto.Lines` (cubic `coeffs`, `width`), `odometry` is
  `OdometryProto.OdometryFrame` (`speed` in m/s), `aeb_flag` is
  `AebFlagProtocol.AEBFlagResult` (partial/full brake, EBA, pre-warn, latent warn).
* `adas_function_info` is not fully identified yet (its payload is a wrapper whose
  top-level field 2 nests lane/trajectory blocks); it is decoded generically.

The ~11.9 MB of per-frame opaque blocks is not needed for the views above: it
contains float arrays but does not validate as protobuf.

Details and the experiments behind this are in [`notes/container.md`](notes/container.md).

## Documentation

| Document | Contents |
| --- | --- |
| [`docs/pack-management.md`](docs/pack-management.md) | file lifecycle: collection, naming, MF4 pairing, storage, scan cache, exports, sidecars, integrity, batch sweeps, retention, privacy |
| [`docs/working-with-packs.md`](docs/working-with-packs.md) | hands-on use: desktop app, CLI, Python API, MCP, recipes, large-pack behaviour, common mistakes |
| [`notes/container.md`](notes/container.md) | recovered container grammar and open questions |
| [`notes/mf4.md`](notes/mf4.md) | MF4 channels, event sources, clock alignment |
| [`guide.txt`](guide.txt) | in-app user guide (Help → F1) |

## Repository layout

```
packparser/
  container.py     record scanner (JPEG / protobuf / opaqueness), progress + cancel
  proto.py         generic protobuf wire-format decoder (validate + parse)
  schema.py        schema-driven decoder: names, types, repeated/packed fields
  schemas/         schema.json ΓÇö 222 recovered descriptors / 1660 messages
  pack.py          Pack facade: frames, channels, images, timing, search,
                   pack-native objects/lanes/ego/events
  channels.py      channel name -> message type, payload decode, lane/ego/event adapters
  objects.py       PackBox: pixel rect + pixel size + 3D corners + ego geometry
  mf4.py           MDF recording: signals, object boxes, event detection
  code_link.py     read-only local git source link: versions, search,
                   trigger/inhibit evidence and MF4 signal matching
  gitlab_link.py   read-only GitLab v4 API link: projects, refs, in-memory
                   archive reads, search and token-free preferences
  stop_distance.py pack-native stop/target distance (cm) and contact flag
  explain.py       plain-language event explanation (MF4 + optional code link)
  plot_data.py     Qt-free plot-ready series (pack metrics, MF4 samples, decimation)
  event_export.py  per-event folders (frames + signals.csv + objects.csv)
  export.py        channel + frame selection export with manifest
  matrix_crosscheck.py  Matrix export normalisation/comparison + CLI probe
  paths.py         resource lookup for source and frozen builds
  cli.py           command line
  mcp_server.py    MCP stdio server (pack + MF4 tools)
  resources/       application icon (3D analysis camera with a tracked car)
  ui/              PySide6 app (start screen, viewer, BEV, MF4 panel, plots,
                   events, code link, explain, agent)
launcher.py        entry point of the packaged app (+ --selftest, --bench)
Pack Parser.exe    committed one-file Windows build of the current version
pack-parser.spec   PyInstaller recipe for "Pack Parser.exe"
tools/make_icon.py draws packparser/resources/pack-parser.ico
tools/matrix_client_crosscheck.py  compare a pack with a Matrix JSON export
tools/smoke.py     portable pack/MF4/core/UI/code/agent/MCP smoke checks
tests/             unit tests + tests against the reference pack when present
docs/              pack management and working-with-packs guides
notes/container.md recovered container grammar and open questions
```

## Development

```powershell
py -3.12 -m pytest -q
# or: py -3.12 -m unittest discover -s tests -v
py -3.12 tools\smoke.py
```

Tests use a synthetic pack and a synthetic MF4; the real-file tests run
automatically when `D:\ADAS_20260908-084810_942_0.pack` /
`D:\Recorder_2026-09-08_08-40-37.MF4` (or `PACK_SAMPLE` / `MF4_SAMPLE`) exist.
`tools\smoke.py` is the portable, path-free version of those integration checks
and also covers the synthetic pack/MF4 extractors, plots tab, code evidence,
agent tools and MCP server.

## Roadmap

1. Decode the per-message index table (offset/size/timestamp per channel).
2. Identify `adas_function_info` (lane/trajectory wrapper) to expose pack-native LDW.
3. Optional: full-resolution frames if a recording ever stores them.

---

This application is reserved by SWM company.

Made by Mehdi Moosaviun.
