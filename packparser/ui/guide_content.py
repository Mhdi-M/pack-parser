"""Content of the visual user guide (Help -> Guide).

Each section is a page: a one-line purpose, numbered steps, tips, notes,
warnings, tables and optionally an annotated screenshot from
``packparser/resources/guide``.  ``render_section`` turns a section into HTML
that QTextBrowser displays with the current theme colours.
"""

from __future__ import annotations

import html

#: (kind, payload).  kinds: p, steps, bullets, tip, note, warn, table, image, keys
SECTIONS: list[dict] = [
    {
        "id": "start",
        "title": "Getting started",
        "lead": "Open a recording, attach its measurement, review, save.",
        "blocks": [
            ("steps", [
                "<b>Open pack</b> (Ctrl+O) — choose a Matrix Client <code>.pack</code>, a "
                "folder of packs, or drop a file on the start screen.",
                "<b>Load MF4</b> (Ctrl+M) — attach the ASAM MDF4 of the same run. The "
                "clocks are synchronised automatically.",
                "Check the <b>sync chip</b> in the toolbar: green means the offset was "
                "measured and verified.",
                "Play, scrub the timeline or jump to an event (Alt+← / Alt+→).",
                "<b>Save data…</b> (Ctrl+E) — choose a preset and write a documented folder.",
            ]),
            ("tip", "The previous recording is never opened automatically; the recent "
                    "list on the start screen opens it with a double-click."),
            ("note", "An MF4 is optional. Without it you still get camera, objects, "
                     "lanes, ego motion, pack flags, plots and exports."),
        ],
    },
    {
        "id": "window",
        "title": "The window",
        "lead": "Simple by default; every tool is one click away.",
        "blocks": [
            ("image", "window.png"),
            ("table", [
                ("1  Toolbar — files", "Open pack, Load MF4"),
                ("2  Sync chip", "Pack ↔ MF4 clock state; click for the controls"),
                ("3  Panels", "Browser, MF4 & Sync, Agent, Workbench (toggle)"),
                ("4  Save data…", "Opens the Workbench save page"),
                ("5  Scene views", "Objects, BEV, 3D, Pack info, Odometry beside the camera"),
                ("6  Camera", "Preview with boxes, lanes and the speed badge"),
                ("7  Frame bar", "Step, play, frame number, replay rate, layer switches"),
                ("8  Timeline", "Speed curve, AEB/FCW/LDW lanes, playhead; click to seek"),
                ("9  Status bar", "Frame, pack time, MF4 time and both files"),
            ]),
            ("tip", "Every panel can float, dock on any edge or be tabbed with another. "
                    "Use the <b>Layout</b> button on a tab strip or the <b>View</b> menu; "
                    "<b>View → Restore layout</b> brings everything back."),
            ("keys", [
                ("Ctrl+O / Ctrl+M", "Open pack / load MF4"),
                ("Space", "Play / pause"),
                ("↑ / ↓", "Previous / next frame"),
                ("Alt+← / Alt+→", "Previous / next event"),
                ("Ctrl+E", "Save data"),
                ("Ctrl+Shift+A", "Synchronise pack and MF4"),
                ("F1 / F11", "Guide / full screen"),
            ]),
        ],
    },
    {
        "id": "camera",
        "title": "Camera, boxes and lanes",
        "lead": "What you see is exactly what the detector reported.",
        "blocks": [
            ("p", "Boxes are the detector's own image rectangles from the pack "
                  "(<code>vehicle_result</code>, <code>ped_result</code>, …). They are "
                  "expressed in the 1824-pixel perception crop; the recorded preview is "
                  "that crop scaled by exactly ¼ (456 × 234 pixels)."),
            ("bullets", [
                "Click a box to select the object; it is highlighted in Camera, BEV and 3D.",
                "<b>Labels</b>: all, nearest 8 or selected only. <b>Boxes ON/OFF</b> hides "
                "every box.",
                "The chip in the top-left corner shows lane count, lane confidence and "
                "the projection source.",
                "Drag the speed badge to move it; double-click to reset.",
                "Mouse wheel zooms, drag pans, <b>Fit</b> resets.",
            ]),
            ("note", "The preview JPEG is 464 pixels wide but only the first 456 columns "
                     "are camera image (the image channel reports a 464-pixel stride). "
                     "The app hides the 8 padding columns, so boxes sit on the vehicles: "
                     "measured on 10 packs, box edges align with the image edges to "
                     "within ±1 preview pixel."),
            ("tip", "The 3D wireframe is drawn only when an object has no image "
                    "rectangle, so an object never shows two offset boxes."),
            ("p", "<b>MF4 truth</b> (switch next to Boxes, off by default) draws the MF4 "
                  "fusion objects projected into the camera as dashed orange boxes with "
                  "their distance. They are placed with the per-frame ground-to-image "
                  "mapping from <code>cam_freespace</code>; on the reference runs they "
                  "land within a few preview pixels of the detector boxes."),
            ("note", "<b>Speed badge.</b> The value is the odometry speed of the frame "
                     "shown (odometry and image timestamps are identical). Against the MF4 "
                     "over 4,885 synchronised frames it differs by 0.06 km/h median and "
                     "0.4 km/h at the 95th percentile. The gear letter comes from "
                     "<code>Odometry.gear</code> (the lever position): the odometry speed "
                     "sign was wrong on whole segments of two recordings, so it is no "
                     "longer used for R/D."),
        ],
    },
    {
        "id": "sync",
        "title": "Synchronising pack and MF4",
        "lead": "The offset is measured for every file pair, never assumed.",
        "blocks": [
            ("steps", [
                "<b>File clocks.</b> The pack file name holds the wall-clock start "
                "(<code>ADAS_20260910-110103_209_0.pack</code> → 11:01:03.209). The MF4 "
                "header holds its own start. The difference is a first estimate "
                "(±1 s) and shows whether the files overlap at all.",
                "<b>Speed match.</b> The ego speed magnitude of the pack and the MF4 is "
                "compared around that estimate in 10 ms steps; the best match is "
                "refined below one step. A search over every overlapping offset runs "
                "as well: if it finds a clearly better, unique match, the speed "
                "evidence wins and the app tells you how far the PC and logger "
                "clocks were apart (4.6 s on one reference run).",
                "<b>Standstill check.</b> The moments the vehicle comes to rest or "
                "moves off are found in both recordings and must line up (within "
                "0.5 s). This independent clue confirms the offset, or picks it when "
                "the speed alone is ambiguous and the file clocks are missing.",
                "<b>Quality check.</b> The residual speed difference, the sharpness of "
                "the optimum, the overlap and the standstill check decide good / fair / "
                "poor; files from different runs are reported as a mismatch.",
            ]),
            ("table", [
                ("● Synced (green)", "Measured and verified: residual ≤ 1.5 km/h, unique optimum"),
                ("● Synced (check) (amber)", "Usable but weaker evidence — look at the event table"),
                ("● Manual offset (amber)", "You changed the offset by hand"),
                ("● Do not match (red)", "The pack and MF4 are from different runs"),
            ]),
            ("p", "<b>Definition:</b> MF4 time = pack time + offset. On the reference "
                  "runs the residual is 0.19–0.41 km/h."),
            ("tip", "Data → Synchronisation controls lets you nudge the offset, centre "
                    "it on the events or make the current frame coincide with an MF4 time."),
            ("note", "Stop/start timing on the reference runs: the MF4 reaches 0 km/h "
                     "0.1-0.26 s after the pack and leaves 0 km/h about 0.1 s before it "
                     "(the wheel-speed odometry reads 0 below a few km/h). The mean of "
                     "the stop and start residuals is within ±0.04 s on every run."),
            ("warn", "Pack acceleration lags about 0.25 s and pack AEB/FCW flags start "
                     "0.5–1.5 s after the vehicle decision, so neither is used to place "
                     "the offset."),
        ],
    },
    {
        "id": "events",
        "title": "Events and review",
        "lead": "AEB, FCW and LDW windows from the MF4, mapped to pack frames.",
        "blocks": [
            ("bullets", [
                "MF4 & Sync → <b>Events</b> lists each window with its source signal, "
                "duration and the pack frame at its start.",
                "<b>Pack evidence</b> says whether the pack has the same flag; "
                "<b>MF4 only</b> marks events the camera did not flag (always LDW).",
                "Double-click a row to jump there; tick <b>Reviewed</b> and add a note.",
                "<b>Explain</b> shows why an event fired with the decision signals.",
                "File → Export HTML event report writes a self-contained review file.",
            ]),
            ("note", "Frames are found from the real frame timestamps. Packs do not "
                     "record at a perfectly constant rate, so counting at 25 fps would "
                     "place events up to about a second late."),
        ],
    },
    {
        "id": "analysis",
        "title": "Analysis: delays & KPIs",
        "lead": "How fast did the system warn, decide and brake?",
        "blocks": [
            ("p", "Open the <b>Analysis</b> panel from the toolbar. <b>Events &amp; delays</b> "
                  "measures every AEB and FCW decision of the MF4:"),
            ("table", [
                ("FCW lead", "AEB decision time minus the preceding FCW decision"),
                ("CAN delay", "AEB decision to AEB active on the CAN output"),
                ("Brake delay", "AEB decision to ego deceleration below -1 m/s²"),
                ("Decel 50 %", "AEB decision to half of the requested deceleration"),
                ("Peak / requested decel", "Measured minimum acceleration vs the AEB request"),
                ("Speed drop, stopped", "Speed at the decision minus the minimum after it"),
                ("TTC, target, min gap", "cipv_ttc (or distance / closing speed) and the emergency-target distance"),
                ("Camera lag", "Pack camera AEB/FCW flag minus the MF4 decision"),
            ]),
            ("p", "The chart under the table shows speed, acceleration and the AEB "
                  "request around the selected event, with the decision, FCW and brake "
                  "onset marked."),
            ("tip", "Verdict = warning before brake and collision avoided. Tick <b>Min FCW "
                    "lead</b> or <b>Max brake delay</b> to add the timing limits of your project."),
            ("note", "Measured on the reference runs: CAN output 0 ms after the decision, "
                     "brake onset 0.85-1.15 s, camera flags 0.5-1.0 s after the MF4 "
                     "decision, pack acceleration 0.1-0.3 s behind the MF4."),
        ],
    },
    {
        "id": "lanes",
        "title": "Lanes & LDW review",
        "lead": "Distance to the line, warnings and crossings.",
        "blocks": [
            ("bullets", [
                "The chart shows the distance from each side of the ego to the left and "
                "right line (MF4 LDW lane model) with LDW windows shaded and crossings "
                "marked. Click to seek.",
                "<b>LDW events</b>: side, distance and lateral speed at the warning, time "
                "to line crossing, the actual crossing and the warning lead.",
                "<b>Crossings without LDW</b>: the line was crossed (more than 10 cm for at "
                "least 0.3 s) with no warning: a lane change or a missed warning to review.",
                "Lane quality: pack lane confidence and how well the pack and MF4 lines agree.",
            ]),
            ("tip", "Set <b>Ego half width</b> to the half width of the vehicle so the "
                    "distance is measured from its side, not its centre."),
            ("note", "Samples where the MF4 lane confidence is below 50 (lane lost) are "
                     "ignored, so a lost lane is never reported as a crossing."),
        ],
    },
    {
        "id": "compare",
        "title": "Compare two runs",
        "lead": "Same test, different software, load or speed, side by side.",
        "blocks": [
            ("steps", [
                "Open run A (pack + MF4).",
                "Analysis → <b>Compare runs</b> → <b>Choose run B…</b> (its MF4 is found in the same folder).",
                "Read the metric table (A, B, B − A).",
                "<b>Speed around AEB</b> overlays both speed traces aligned at the AEB decision.",
                "<b>Cameras side by side</b> shows both runs at the same time relative to "
                "their AEB decision; move the slider to step through the event.",
            ]),
            ("tip", "MF4 &amp; Sync → Compare still offers the detailed pack, MF4 and code comparisons."),
        ],
    },
    {
        "id": "batch",
        "title": "Batch dashboard & event extraction",
        "lead": "Every run of a test campaign, and every event as a picture.",
        "blocks": [
            ("steps", [
                "Analysis → <b>Batch dashboard</b> → <b>Choose folder…</b>. Every pack "
                "and MF4 is listed; tick the ones you want (<b>Add files…</b> adds files "
                "from anywhere). A pack is paired with the ticked MF4 in its folder.",
                "<b>Run dashboard</b>: one KPI row per run, with pass / fail / no AEB / "
                "files that do not match.",
                "<b>Extract events</b>: choose AEB, FCW, LDW, camera-only flags, MF4 "
                "truth on the pictures and ±1 s frames.",
                "The results window opens: a picture, the frame and every value of each "
                "event. Double-click a row to open that recording at that frame.",
                "<b>Open results page</b> shows the same in your browser; "
                "<b>Open CSV</b> gives the table.",
            ]),
            ("table", [
                ("images/*.png", "The event frame with boxes, lanes, MF4 truth and a header"),
                ("events.csv", "One row per event: event_id, run, kind, frame, image, times, "
                               "aeb/fcw/ldw active, pack flags, speed, TTC, target, lanes, delays…"),
                ("events.json", "The same rows plus the extraction settings"),
                ("index.html", "Results page with pictures and a kind filter"),
            ]),
            ("tip", "Each picture shows the first frame at or after the event start, so "
                    "the event is already active in it. Events outside the pack are "
                    "listed in the CSV without a picture."),
            ("note", "All 10 reference runs take about 20 seconds."),
        ],
    },
    {
        "id": "panels",
        "title": "Panels",
        "lead": "Open only what you need.",
        "blocks": [
            ("table", [
                ("Browser", "Channels in the recording, frame list, MF4 signal list"),
                ("MF4 & Sync", "Pack + MF4 table, Signals, Plots, Compare, Events, Explain"),
                ("Agent", "Chat with your own OpenAI-compatible endpoint and the source-code link"),
                ("Analysis", "Event delays & KPIs, Lanes & LDW, Compare runs, Batch dashboard"),
                ("Workbench", "Save data, Note, Logs"),
            ]),
            ("bullets", [
                "<b>Plots</b>: up to six pack metrics or MF4 signals on one time axis; "
                "event windows are shaded; click to seek.",
                "<b>Compare</b>: a second pack, a second MF4, side-by-side 3D/BEV, two code "
                "versions.",
                "<b>Logs</b>: every warning and notice of the session, never painted over "
                "the camera.",
            ]),
        ],
    },
    {
        "id": "save",
        "title": "Saving data",
        "lead": "Every save is a new, self-documenting folder.",
        "blocks": [
            ("steps", [
                "Click <b>Save data…</b> (Ctrl+E).",
                "Choose a <b>preset</b> or tick groups yourself.",
                "Choose the frames: all, the current one or a range.",
                "Optionally type a <b>label</b> (it goes into the folder name and README).",
                "Click <b>Save</b>; <b>Open folder</b> shows the result.",
            ]),
            ("table", [
                ("Review bundle", "Images, objects, lanes, ego, events, synced timeline, summary"),
                ("Analysis tables", "All per-frame CSV tables, synced timeline, summary — no images"),
                ("asammdf", "Pack signals as an MF4 file on the MF4 time base, plus summary"),
                ("MF4 bundle", "Pack tables plus every MF4 sample in the pack window"),
                ("Complete archive", "Everything readable"),
            ]),
            ("p", "Each folder holds <code>README.md</code> (every file and column "
                  "explained), <code>manifest.json</code> (selection, offset, sync "
                  "evidence, written files) and sorted CSV files with six-decimal times."),
            ("tip", "<code>synced/synced_timeline.csv</code> has pack and MF4 values "
                    "side by side for every frame — the quickest way into Excel or Python."),
            ("tip", "Open <code>mdf/*_pack_signals.mf4</code> in asammdf together with "
                    "the original MF4: both share the same time axis."),
        ],
    },
    {
        "id": "validate",
        "title": "Data validation",
        "lead": "Know what you can trust before you report it.",
        "blocks": [
            ("bullets", [
                "Data → <b>Validate pack</b> checks the container, JPEG markers, protobuf "
                "payloads, frame pairing, timestamps and the speed sign.",
                "The <b>Recording summary</b> in every save repeats these checks and adds "
                "the speed agreement with the MF4 after synchronisation.",
            ]),
            ("warn", "If validation reports that the pack speed changes sign while "
                     "moving, the pack's R/D direction is wrong around that time. The "
                     "speed magnitude is still correct."),
        ],
    },
    {
        "id": "agents",
        "title": "Agent access",
        "lead": "Scripts and AI agents can do everything the window can.",
        "blocks": [
            ("p", "Tools → <b>Agent access</b> shows the port, the access token and "
                  "ready-to-copy commands."),
            ("table", [
                ("This PC", "No token. <code>py -3.12 -m packparser.ipc help</code> or "
                            "<code>curl http://127.0.0.1:5160/help</code>"),
                ("Other computers", "Tick <i>Allow access from other computers</i>; every "
                                    "request needs <code>Authorization: Bearer &lt;token&gt;</code>"),
                ("MCP", "<code>py -3.12 -m packparser mcp</code>; tools <code>app_help</code> "
                        "and <code>app_call</code>"),
            ]),
            ("tip", "<code>help</code> lists every method with its parameters: open "
                    "files, synchronise, navigate, change views and panels, select "
                    "objects, read any value and save data."),
            ("warn", "Anyone with the token can control the app. Use <b>New token</b> "
                     "after sharing it, and switch network access off when not needed."),
        ],
    },
    {
        "id": "trouble",
        "title": "Troubleshooting",
        "lead": "Common situations and what to do.",
        "blocks": [
            ("table", [
                ("Sync chip is red", "The MF4 belongs to another run — load the matching file"),
                ("Sync chip is amber", "Check the event table; adjust in the sync controls if needed"),
                ("No MF4 groups in Save data", "Load an MF4 first; they are disabled without one"),
                ("Agent cannot connect remotely", "Enable network access, use the token, allow the firewall"),
                ("A panel disappeared", "View → Restore layout"),
            ]),
        ],
    },
]


def _escape(text: str) -> str:
    return html.escape(str(text), quote=False)


def render_section(section: dict, colours: dict, image_url=None) -> str:
    """HTML for one guide page using the theme ``colours`` dictionary."""
    text = colours.get("TEXT", "#e6e8eb")
    muted = colours.get("MUTED", "#98a0ab")
    panel = colours.get("PANEL_ALT", "#23272e")
    border = colours.get("BORDER", "#30353e")
    accent = colours.get("ACCENT", "#4c8dff")
    ok = colours.get("OK", "#3fb27f")
    warn = colours.get("WARN", "#e0a93b")
    danger = colours.get("DANGER", "#ef5b5b")
    parts = [
        f"<h1 style='color:{text}; font-size:22px; margin:0 0 4px 0'>{_escape(section['title'])}</h1>",
        f"<p style='color:{muted}; font-size:14px; margin:0 0 14px 0'>{section.get('lead', '')}</p>",
    ]

    def callout(label: str, colour: str, body: str) -> str:
        return (
            f"<table width='100%' cellspacing='0' cellpadding='10' "
            f"style='margin:10px 0; background:{panel}; border-left:4px solid {colour}'>"
            f"<tr><td><b style='color:{colour}'>{label}</b>&nbsp; "
            f"<span style='color:{text}'>{body}</span></td></tr></table>"
        )

    for kind, payload in section.get("blocks", []):
        if kind == "p":
            parts.append(f"<p style='color:{text}; line-height:140%'>{payload}</p>")
        elif kind == "steps":
            rows = "".join(
                f"<tr><td width='34' valign='top'>"
                f"<span style='background:{accent}; color:#ffffff; font-weight:bold'>"
                f"&nbsp;{i}&nbsp;</span></td>"
                f"<td style='color:{text}; padding-bottom:8px'>{step}</td></tr>"
                for i, step in enumerate(payload, 1)
            )
            parts.append(f"<table cellspacing='0' cellpadding='3'>{rows}</table>")
        elif kind == "bullets":
            items = "".join(f"<li style='margin-bottom:5px'>{item}</li>" for item in payload)
            parts.append(f"<ul style='color:{text}'>{items}</ul>")
        elif kind == "tip":
            parts.append(callout("Tip", ok, payload))
        elif kind == "note":
            parts.append(callout("Note", accent, payload))
        elif kind == "warn":
            parts.append(callout("Important", warn if warn else danger, payload))
        elif kind in ("table", "keys"):
            header = ("Keys", "Action") if kind == "keys" else None
            rows = ""
            if header:
                rows += (
                    f"<tr><th align='left' style='color:{muted}'>{header[0]}</th>"
                    f"<th align='left' style='color:{muted}'>{header[1]}</th></tr>"
                )
            for key, value in payload:
                key_html = (
                    f"<code style='background:{panel}'>&nbsp;{_escape(key)}&nbsp;</code>"
                    if kind == "keys" else f"<b>{_escape(key)}</b>"
                )
                rows += (
                    f"<tr><td valign='top' width='34%' style='color:{text}; "
                    f"border-bottom:1px solid {border}'>{key_html}</td>"
                    f"<td style='color:{text}; border-bottom:1px solid {border}'>{value}</td></tr>"
                )
            parts.append(
                f"<table width='100%' cellspacing='0' cellpadding='7' "
                f"style='margin:8px 0'>{rows}</table>"
            )
        elif kind == "image" and image_url is not None:
            url = image_url(payload)
            if url:
                parts.append(f"<p align='center'><img src='{url}' width='760'></p>")
    return "".join(parts)
