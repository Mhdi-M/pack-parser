# pack-parser

Read, inspect, visualize and export Matrix Client `.pack` recordings — together
with ASAM MDF4 (`.mf4`) measurements from the same vehicle.

The Matrix Client (`matrix-client-v3.exe`) stores its recordings as `.pack` files.
This project reads them independently: no Matrix Client, no proprietary SDK. The
protobuf definitions were recovered from the client binaries, so the per-frame
channel payloads decode to named fields: bounding boxes (2D pixel rectangles and
3D boxes), lanes, ego motion and AEB/FCW flags all come from the pack itself. An
MF4 measurement is optional and adds the 5000-signal browser, the authoritative
AEB/FCW/LDW decision windows and event export.

## Status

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
from-start and heading cards. A top-level **Guide** entry after **Tools** opens
the bundled `guide.txt`. Save data adds **Review bundle**,
**MF4 bundle** and **Objects only** presets plus an estimated output size before
writing. Full MF4 signal export now reads all channels in one `asammdf.select`
pass and completes in seconds instead of minutes. A cross-check harness
(`tools/matrix_client_crosscheck.py`) compares Pack Parser output with a Matrix
Client export when a scriptable decoder is available; the current GUI-only
client is reported as blocked instead of assuming a comparison. This revision
also makes the bottom workbench a movable/floatable dock, routes every warning
into a scrollable **News** tab, adds 0.25×–4× timestamp-based playback and a
draggable speed badge, and cuts split-view frame work to the visible pane only
(see [`notes/performance.md`](notes/performance.md)).

v0.10.1 focuses on a marketing-quality viewer and verifiable data. Every bar and
tab can be hidden, reopened, minimized or maximized from the **Bars** menu, the
corner **Bars** button or a right-click on any tab. The left column, the agent and
the bottom Save data / Events / Explain / Code / Note workbench are real docks:
drag a title bar to float it, move it to any edge, tabify it with another dock or
drop it beside the viewer, and drag any edge to resize it. Tabs can be reordered
by dragging. There is a new **Odometry** page (path, signed speed with R/D/N
gear, acceleration) and a **Split** page that places any two panels side by side
or stacked, with either pane first. Camera, BEV
and 3D show coloured lane overlays, collision-free object labels and explicit
zoom controls; the live speed badge can be dragged anywhere on the camera and
double-clicked to reset. Playback has 0.25×–4× speed choices and follows the
pack frame timestamps at 1×. Information, warnings and errors stay in the
scrollable **News** tab, so they never paint over the camera, tables or other
sections. Sections that become too narrow elide their text with `…` and move
controls that no longer fit into a `…` overflow menu instead of overlapping.
The Save data page exports camera, messages, objects, lanes, odometry,
decoded channels, pack events, plot timelines and optional MF4
signals/geometry/events, each with a readable option and a manifest. **Compare**
now compares all available data in five tabs — **Packs**, **MF4**, **3D / BEV**,
**Code** and **Data** — including a second MF4 recording, a side-by-side A/B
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
Save data, Events and Code open and close from their own **▲ Hide / ▼ Show**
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
above the frame slider, automatic pack↔MF4 clock alignment, event review notes,
self-contained HTML reports, safe derived signals, two-pack compare, a joined
pack/CAN/MF4 table, stable track ages and motion trails, a "why flagged?" panel,
shareable session files and a cached pack index that makes reopening the
reference pack drop from ~3.8 s to ~0.1 s. The CAN tab, selected-row CSV export,
MF4-authoritative event windows, corrected 3D view and private agent key from
0.6.2 are unchanged — see [Agent connection](#agent-connection).

| data | status |
| --- | --- |
| camera images (JPEG) | **decoded** — exact bytes, every frame (464×234 preview) |
| recording header (channels) | **decoded** — 32 channel names in the reference pack |
| protobuf schema | **recovered** — 222 descriptors / 1660 messages extracted from `internalprotoviewer/ProtoViewer.exe`, bundled as `packparser/schemas/schema.json` |
| frame protobuf messages | **decoded with names** — schema-driven, no `protobuf` runtime dependency |
| bounding boxes (`vehicle_result`, `ped_result`) | **decoded** — pixel rectangle, pixel width×height, eight image-space corners, ego-frame position/size/yaw |
| lanes (`lane_result`) | **decoded** — cubic `c0..c3` coefficients sampled for the BEV and 3D views |
| ego motion (`odometry`) | **decoded** — speed (m/s), yaw, x/y, acceleration |
| AEB / FCW events (`aeb_flag`) | **decoded** — per-frame vision flags; in the reference pack AEB on 72 frames, FCW on 26 |
| frame timing | **decoded** — `4.4` ms clock, 25 fps |
| decoded channel values | **CAN tab** — every channel payload flattened to `channel / field / value` per frame, filterable, CSV for selected rows |
| LDW events | **MF4 only** — `sm_req_lateral_decision.ldw_trigger_side` (zero in both reference recordings); no pack LDW decision channel |
| per-frame opaque block (~37 KB) | **not decoded** — reported, exportable as `.bin`, not needed |
| MF4 signals | **decoded** via `asammdf` — 5240 channels in the reference recording |
| MF4 bounding boxes / ego / lanes | **decoded** — used only when a pack frame has no boxes |
| MF4 events | **decoded from safety-decision signals only** — AEB `aeb_aeb_act`, FCW `warning_decision`, LDW `ldw_trigger_side`; 200 ms minimum, 500 ms gap, ≥2 samples |

## Install

### Use a clone without Python

Every clone contains the current one-file Windows build at the repository root:
double-click **`Pack Parser.exe`**. It needs no Python, no `pip` and no network
connection; the recovered schema and the MF4 reader are bundled. Recordings are
not committed (they are large and often private), so open your own `.pack` and
optional `.MF4` from the start screen. The committed binary is rebuilt for each
release; see [Build the double-click app](#build-the-double-click-app).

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

* **Desktop / Start Menu** — shortcut **Pack Parser** (per-user install in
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

The spec bundles the icon, the recovered schema (`packparser/schemas/schema.json`),
`guide.txt` and asammdf, so pack decoding, the **Guide** action and MF4 files work
in the frozen build. A build of the current version is committed at the
repository root as `Pack Parser.exe`, so the app can be used without Python.
Only that current root build is tracked; `build/`, `dist/`, older executables and
other generated artifacts are ignored (see `.gitignore`).

Verify a build without a console:

```powershell
& "dist\Pack Parser.exe" --selftest "D:\ADAS_20260908-084810_942_0.pack" "D:\Recorder_2026-09-08_08-40-37.MF4"
Get-Content "$env:TEMP\pack-parser-selftest.txt"     # RESULT: PASS
```

Measure the packaged viewer loop (camera, BEV and both split combinations) and
write a log with JSON rows:

```powershell
& "dist\Pack Parser.exe" --bench "D:\data\drive.pack" --log "$env:TEMP\pack-parser-bench.txt"
Get-Content "$env:TEMP\pack-parser-bench.txt"        # RESULT: PASS
```

The current comparison is in [`notes/performance.md`](notes/performance.md), with
the raw baseline, source and packaged logs beside it.

`tools\make_icon.py` draws the 3D analysis-camera icon with QPainter
(multi-resolution `.ico`, 16–256 px) and Pillow writes the Windows icon
container. The lens contains a tracked vehicle, coordinate axes and scan
brackets in the app's navy/teal/orange product palette.

### Linux packaging (deferred)

Linux work is parked in [`linux/`](linux/README.md) and is not part of the
shipped Windows app, its guide or its About text. The folder keeps the
PyInstaller spec, build/install scripts, desktop entry and optional CI file so
Linux packaging can resume without cluttering the main project.

* **Start screen** — pick a `.pack` file, a folder of packs, drag & drop, or a recent file.
* **Left** — three tabs: channels advertised by the recording, the frame list, and
  **MF4** (optional: load a measurement, filter 5240 signals, tick the ones to export).
* **Center** — thirteen tabs:
  * **Camera** — zoom/pan and fit; the pack's boxes are drawn over the preview
    with their pixel size (`74x63 px`); the source rectangle is used when present
    and a 3D wireframe is only the fallback, so one object never gets two offset
    boxes. Click a box to select it. Lane boundaries use the detector's
    image-space contours when the frame carries them (`cam_freespace` homography
    is the fallback), with per-side colours and a quality chip showing lane
    confidence plus homography residual; an amber chip marks a weak frame. A
    live speed badge shows the magnitude plus R/D/N on a movable dashed guide;
    drag the badge horizontally/vertically, or double-click it to reset. Labels
    avoid overlapping each other. The **Labels** switch chooses all labels, the
    nearest eight, or only the selected object across Camera, BEV, 3D and Split;
    **Ego** chooses pack odometry or MF4 motion (pack gear/direction remains
    authoritative). The **Boxes ON/OFF** switch above the tabs shows or hides
    every box. Below
    the tabs, **Timeline** shows the ego-speed curve, AEB/FCW/LDW lanes (white
    outline = reviewed), translucent vertical event bands and playhead; click or
    drag it to seek, or use its independent **Speed ON/OFF** and **Events ON/OFF**
    switches. If the clock offset puts an event outside the pack window, a
    coloured edge marker and a warning keep it visible instead of silently
    hiding it. **Frame** is a separate box with a frame number spin box (up/down
    arrows), previous/next, play, a 0.25×–4× playback-speed selector and the
    scrubber, so frame seeking never competes with the timeline;
  * **CAN** — every decoded pack channel for this frame (speed, yaw, yaw rate,
    odometry, objects, lanes, flags) as `channel / field / value`; filter, select
    rows and **Save CSV…** (with nothing selected, every shown row is written);
  * **Objects** — boxes decoded from the pack at the current frame (id, class,
    confidence, label, source channel, size in cm, pixel width×height, distance,
    heading, speed, **track age**). Click a row or a box to select it; untick
    **show** to hide it; the **Boxes ON/OFF** switch above shows or hides all;
  * **BEV** — top view: lane boundaries from `lane_result`, ego speed from
    `odometry`, boxes with sizes and distance, click-to-select, and short
    motion trails for tracked objects;
  * **3D** — perspective view: ego, lane ribbon, the real rotated box footprints,
    every lane side, track trails, size in cm and distance;
  * **Signals** — MF4 only (disabled without an MF4): every channel, CAN-parser
    style, with its value at the current time, a filter, "only non-zero",
    **favourites** (starred in settings), **Stats…** and **Crossings…** (double-click
    a crossing to jump there), **Plot** for the selected rows, plus CSV save of
    the selected rows;
  * **Message** — generic protobuf tree;
  * **Pack** - overview of the recording, including **stop distance (cm)** from
    the ego origin to the nearest edge of the nearest forward target at the
    relevant ego stop after motion, the target centre distance, stop frame/time
    and a likely-contact flag. It uses only pack odometry and object channels;
  * **Compare** — five inner tabs. **Packs** opens a second pack and shows a
    metric table (frames, duration, fps, speed, yaw, object counts, pack events),
    A−B deltas, an overlaid speed plot with event bands and CSV. **MF4** compares
    a second recording: duration, channel coverage, common/only channels and
    AEB/FCW/LDW event counts, plus an A/B plot of any shared channel. **3D / BEV**
    shows the two packs side by side at the same relative time, with distinct A/B
    colour palettes, class legends and a shared slider. **Code** compares the
    connected project against another branch, tag or commit using the same token
    and shows the trigger/inhibit evidence side by side. **Data** lists exactly
    which pack, MF4 and code versions are present and marks missing data with —
    instead of treating it as zero;
  * **Join** — one row per frame: pack speed/yaw, an optional decoded pack channel
    and any ticked MF4 signals, sampled at `offset + pack time`; CSV export and
    current-frame highlight. The MF4 list is filterable and remembers nothing
    except the chosen state;
  * **Plots** — tick up to six sources: pack speed, yaw, yaw rate, object count,
    or any MF4 channel from the loaded measurement. The **source filter** limits
    the list to **All sources**, **Pack metrics** or **MF4 channels**. Each signal
    gets its own autoscaled stacked panel on a shared time axis, with grid lines,
    a colour chip and the full signal name; **AEB / FCW / LDW** windows are shaded
    on that same axis so a trigger can be checked against the shared signals. The
    playhead follows the **Frame** scrubber, **wheel** zooms around the cursor,
    **double-click** resets, **click/drag** seeks, and **Save PNG…** exports the
    current view. **Hide signal list** collapses the picker; **Maximize plot**
    hides the timeline and frame panels and gives the plots the whole viewer;
    leaving the tab restores them. Pack metrics work without an MF4; the MF4 list
    is filterable and loads channels lazily. The **Plot** button in the Signals
    tab sends its selected rows here.
  * **Odometry** — the recording pose plotted as a map with **X right** and
    **Y up**, full and recent traces split at gaps/resets, start/current markers,
    metric grid, scale bar and compact cards for speed with **R/D/N**, total path
    length, from-start displacement and heading. The caption shows frame, time,
    current X/Y, longitudinal acceleration and motion source. **Ego source** can
    stay on pack odometry or use MF4 motion for speed/acceleration/yaw; pack
    gear, direction and position remain authoritative.
  * **Split** — any two panels in any arrangement (camera + plots, camera + CAN,
    BEV + 3D, and the rest). Choose **Side by side** or **Stacked**, then use
    **Swap panes** to put either pane on the left, right, top or bottom. Each pane
    keeps its own zoom.

Above the tabs: **AEB / FCW / LDW** indicator buttons. With an MF4 loaded they
follow its safety-decision signals (`aeb_aeb_act`, `warning_decision`,
`ldw_trigger_side`); without one they fall back to the pack's `aeb_flag` channel.
Clicking one jumps to its first active frame. They are indicators only — the app
cannot actuate a car. **Play/Pause** (Space) and frame stepping are in the
separate **Frame** panel below the tabs.
* **Right** — the agent panel. Enter **your own** OpenAI-compatible API address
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
* **Workbench** — a dockable bottom panel with six tabs. Drag its title bar to
  float it or move it to the left, right, top or bottom; drag an edge to resize
  it. Dock it on the left or right to drag its splitter handle and change its
  width; **Bars → Maximize workbench** keeps that side position and fills the
  window width, and **Bars → Minimize workbench** collapses it to a side strip.
  **Bars → Move workbench** give the same controls without dragging. Sections are
  open/close boxes with a clear **▲ Collapse / ▼ Expand** switch, a title whose
  tooltip repeats the full name, and a separate subtitle:
  * **Save data** — **1 · What to save** and **2 · Which frames** are two
    independent open/close boxes, then **Save data…**, **Open folder** and
    **Cancel** in one centered row, with a live summary under the title.
    **Preset** picks **Review bundle**, **MF4 bundle** or **Objects only** in one
    click; the panel estimates the output size and warns before a large export.
    Full MF4 signal export reads channels in bulk and is much faster than the
    old per-channel path;
  * **Events** — the title carries the window count, **Load MF4…** shows the
    attached file on one line, **Show: AEB / FCW / LDW** with **Detect events**
    lists the windows (centered columns, double-click to jump, **◀ Previous
    event / Next event ▶** step through them), a **Pack evidence** column, a
    **Reviewed** tick and **Note** column. The **Sync:** row holds the clock
    offset (negative values allowed), **Auto-align clocks**, **Center on events**
    and align controls, plus a colour-coded confidence and **Sync details…**
    dialog listing the method, shared-signal correlations, offset range and
    warnings. **Pack evidence** says **pack flag ×N** when the pack itself has the
    same-kind flag inside the window, and **MF4 only** when it does not — LDW has
    no pack flag, so its position always depends on the synchronised clock. The
    **Export options** open/close box holds before/after padding, the signal
    choice and progress. Reviews are stored in `<pack>.review.json` next to the
    recording;
  * **Explain** — **Why flagged?**: choose a window to see the decision signal,
    active samples, ego speed, nearest object and lane margins in plain language,
    plus the stop distance when the pack reaches zero speed. With a code link it
    also shows the conclusion card, the trigger/inhibit source references and the
    MF4 values of the signals those references were matched to. Tick **reviewed**,
    write a note and **Save review**, jump to its frame, or export the **HTML
    report**;
  * **Code** — connect code read-only from the **Local folder** tab (paste a path
    and press Enter, or **Browse…**) or from the **GitLab** tab (your server,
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
    conclusion — triggered, inhibited, mixed, or **not enough data to
    conclude** — followed by the reasons and the missing data. The same evidence
    feeds Explain and the agent. The GitLab token stays in memory and is never
    saved by Pack Parser;
  * **Note** — a free-form editor. Write any text, enter a path or use
    **Browse…**, then **Save**; **Load** reads an existing note back.
    **Insert data paths** appends the current pack, MF4 and code versions. The
    default path is `<pack>.notes.md` beside the recording;
  * **News** — a scrollable log for every information, success, warning and
    error message. Large-export and clock-sync warnings also land here instead
    of painting over the camera, tables or section titles. The tab shows an
    unread count; opening it marks the messages read, and **Clear all** removes
    them.

* **Panels** — the left column, viewer, agent and workbench can be rearranged
  freely. Drag any dock title bar to move it to another edge, float it, tabify it
  with another dock or drop it beside the viewer; the viewer stays central. Tabs
  in every bar can be dragged into a new order. Dock positions, sizes and the
  workbench height are remembered between sessions, and minimum widths keep
  every section usable down to 1180x740. When a section is narrower than its
  content, labels show `…` and controls that no longer fit move into a `…` menu,
  so text and buttons never overlap. **Guide** in the menu bar (after **Tools**)
  opens the bundled `guide.txt`. The **Bars** menu (also available as a corner
  button on each tab bar) hides and reopens any panel or tab, minimizes or
  maximizes the bottom bar, moves the left, agent or workbench panel, and
  restores the previous layout; right-clicking any tab offers the same actions.

The pack scan is cached in the per-user cache directory, keyed by absolute path,
size and modification time. The first open of the 82 MB reference pack takes
about 4 s (progress bar); later opens load the cached record headers and read
only payloads, taking about 0.1 s. During every pack/MF4 read, GitLab download and
code comparison, a rotating blue/white **SWM** card stays on screen until the
work finishes. Set `PACK_PARSER_NO_INDEX=1` to bypass the cache or
`PACK_PARSER_CACHE_DIR` to relocate it.

* **Sessions** — **File → Save view/session…** (Ctrl+Shift+S) writes a plain JSON
  file with the pack, MF4, offset, frame, visible tabs, compare pack, favourites
  and event kinds; **File → Open view/session…** (Ctrl+Shift+O) restores it on
  another machine. No credentials are ever written. The app always starts on the
  start screen: the last pack is offered in the recent list, but it is not opened
  automatically. Use **Open view/session…** to restore a saved view explicitly.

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
the key and address in that Windows user's `QSettings` only — never in the repo —
for the next session, and unticking it deletes them. The name and model are kept
as preferences. After a successful probe the dot is green and the header reads
`Hello <name>@SWMotion`, with the model and endpoint on the line below. Responses
that are HTML (a web page instead of API JSON) are rejected, so a web page cannot
be mistaken for a working API.

The agent drives the app through tools — ask for the action instead of doing the
clicks yourself:

| ask | tool |
| --- | --- |
| “go to the frame where AEB activates” | `goto_frame(event="AEB")` |
| “go to the frame where the speed is 20 km/h” | `goto_frame(where={"speed_kph": 20})` |
| “go to the frame where the distance is 3 m” | `goto_frame(where={"distance_m": 3})`; when the pack never reaches 3 m it jumps to the closest frame and reports the real distance |
| “switch to 3D”, “play”, “hide that car” | `app_action(...)` |
| “open D:\recordings\x.pack” | `open_path(...)` / `list_packs(...)` |
| “what was the maximum speed, and when?” | `pack_stats(metric="speed_kph")` / `signal_stats(...)` |
| “save a report” | `save_text(...)`, `export`, `export_events`, `export_can`, `save_frame`, `export_html_report(...)` |
| “show me every speed and yaw value in this frame” | `can_values(...)` |
| “align the clocks” | `auto_align(apply=true)` |
| “compute speed in mph from this channel” | `derived_signal(expression=..., variables=...)` |
| “where does the signal cross 50?” | `signal_crossings(...)` |
| “why was this AEB flagged?” | `explain_event(...)` |
| “compare these two packs” | `compare_packs(path_a, path_b)` |
| “join these MF4 signals onto pack frames” | `join_signals(signals=[...])` |
| “mark this event reviewed” | `review_event(...)` |
| “how long has object 12 been visible?” | `track_history(uid=12)` |
| “run this folder through event detection” | `batch_detect(folder=..., out_csv=...)` |
| “save/restore this view” | `save_view(path)`, `load_view(path)` |
| “why did Fcw not trigger — what inhibits it?” | `code_explain(kind="FCW", start=..., end=...)` |
| “distance when the car stopped” | `stop_distance()` |

`where` keys: `speed_kph` / `speed_mps` (± tolerance),
`speed_kph_min` / `speed_kph_max`, `distance_m` (± tolerance),
`distance_m_min` / `distance_m_max`, `object_id`, `class`, `object_count_min`,
`aeb` / `fcw` / `ldw`, or any `channel` + `field` + `op` + `value`.

Event searches (`event="AEB"` etc.) use the **MF4-detected windows** when an MF4
is loaded — the same windows the Events tab and the toolbar indicators show, so
all three always agree. Without an MF4 they use the pack's own flags. Every event
result reports `"source": "mf4"` or `"source": "pack"`; the two can differ by
design (e.g. the vision `aeb_flag` starts later than the CAN AEB signal). Only
the safety-decision signals count as triggers — camera status words such as
`cam2_st_fcwstatus` sit at a level for the whole recording and would otherwise
paint almost every frame as an event. A run must last at least 200 ms, contain at
least two samples and be separated from the next by at least 500 ms.
`find_frames` also returns `total` (all matches), `count` (the requested page)
and `truncated`, so “how many frames match?” stays answerable even when the list
is paged.

### Project code link

The **Code** tab connects code to the app in one of two read-only ways. The two
connection forms are separate tabs inside a scrollable column; the evidence is on
its own resizable pane, so the form and the results never overlap.

**Local folder** uses the git checkout already on this PC:

* paste the repository root and press **Enter**, or use **Browse…**;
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

Pack and MF4 do not share a clock: the pack carries a board-relative ms counter,
the MF4 carries its own timestamps. The app therefore uses one number, **“MF4 time
at frame 0”**:

```
mf4_time = offset + pack_time        (pack_time from frame field 4.4, milliseconds)
```

* On load the app runs the same multi-signal alignment automatically; if it
  cannot confirm a result it falls back to a starting guess that puts the first
  detected event in the middle of the pack.
* **Auto-align clocks** (Ctrl+Shift+A) cross-correlates several shared profiles
  — ego speed, yaw rate, longitudinal and lateral acceleration — and refines the
  result at 50 ms resolution. When pack-native and MF4 events of the same kind
  exist they reinforce (or contradict) the motion result. If the motion profiles
  are too flat the offset comes from event timing, with a warning.
* The offset may be negative: `mf4_time = offset + pack_time`. The spin box, the
  timeline and the aligned frame column all accept the full overlapping range,
  so an MF4 file that starts before the pack is still usable.
* A weak result is labelled **weak** or **unconfirmed**. **Sync details…** lists
  the method, shared-signal correlations, allowed range, event checks and every
  warning. A pack event that turns on later than the MF4 event is reported as a
  timing difference; the shared-signal offset is not silently replaced by the
  event timestamp.
* Nudge the spin box, press **Center on events**, or use **Align to frame**: show
  the frame whose scene you recognise, type its MF4 time, press Align.
* The event table shows which pack frame each event maps to, whether the pack has
  the same-kind flag (**pack evidence**), and whether a reviewer ticked it. An
  event that exists only in the MF4 is marked **MF4 only** — the position comes
  from the synchronised clock, not from pack evidence. Double-click jumps there.
* **Events → Export HTML report…** (`Ctrl+Shift+E`) writes one self-contained file:
  the "why flagged" explanation, decision-signal evidence, object table, review
  note and up to two embedded camera frames per event.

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

Typical flow: `pack_open` → `pack_info` → `pack_objects` / `pack_channel` at a
frame → `get_image` for the camera preview. With an MF4: `mf4_open` →
`mf4_events` → `mf4_objects` (at an event time) → `get_image` at the mapped
frame → `mf4_export_events`.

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

Event sources (SM decision outputs only; first match wins):

| event | signals |
| --- | --- |
| AEB | `sm_pro_state_machine_can_out.aeb_aeb_act`, `sm_req_safety_decision.intervention_decision` |
| FCW | `sm_req_safety_decision.warning_decision` |
| LDW | `sm_req_lateral_decision.ldw_trigger_side` |

Camera status words (`cam2_st_fcwstatus`, `cam2_st_ldwstatus`) and
`camera_ldw_lamp` are level/state fields, not per-event triggers; they sit at a
level for the whole recording and are deliberately not used for detection.

In the reference recording: FCW 27.25–29.25 s, AEB 28.10–30.70 s, no LDW.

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
* All 314 images are **464×234** — the pack stores camera previews, not
  full-resolution stills.
* Box pixel coordinates live in the *perception* image space, which
  `runtime_env.crop_area` reports as **1824×940**; the overlay normalizes by that
  size before drawing on the preview. Pixel sizes are reported in that space.
* Messages are plain protobuf wire format — the pack is **not encrypted**.
* The recording header advertises 32 channels: `camera_runtime`, `camera_default`,
  `image`, `vehicle_result`, `ped_result`, `cam_freespace`, `contour_endpts`,
  `online_calib`, `runtime`, `isp_param`, `can`, `odometry`, `object_sign`,
  `object_light`, `object_parsing_bbox`, `lane_result`, `laneline_v2`,
  `lane_contour_msg`, `parsing`, `obstacles_raw`, `boxes_3d_raw`,
  `skeleton_raw`, `resize_roi`, `real3d`, `crop_roi`, `lane_parsing`,
  `adas_function_info`, `aeb_flag`, `ihbc`, `runtime_env`, `multi_cam_state`,
  `contours_msg`.
* `4.4` is the frame clock in **milliseconds** (40 ms steps → 25 fps). Only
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

## Repository layout

```
packparser/
  container.py     record scanner (JPEG / protobuf / opaqueness), progress + cancel
  proto.py         generic protobuf wire-format decoder (validate + parse)
  schema.py        schema-driven decoder: names, types, repeated/packed fields
  schemas/         schema.json — 222 recovered descriptors / 1660 messages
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
guide.txt          user guide: install, use, plots, code link, API setup
launcher.py        entry point of the packaged app (+ --selftest, --bench)
Pack Parser.exe    committed one-file Windows build of the current version
pack-parser.spec   PyInstaller recipe for "Pack Parser.exe"
tools/make_icon.py draws packparser/resources/pack-parser.ico
tools/matrix_client_crosscheck.py  compare a pack with a Matrix JSON export
tools/smoke.py     portable pack/MF4/core/UI/code/agent/MCP smoke checks
tests/             unit tests + tests against the reference pack when present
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
