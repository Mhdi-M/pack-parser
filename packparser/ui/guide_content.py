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
                "<b>Traffic signs and lights</b> are drawn as thin pink (sign) or green "
                "(light) boxes with their kind and side, e.g. <i>Traffic sign · right</i>. "
                "They come from the camera's raw detector (<code>obstacles_raw</code>), "
                "so they have no track id or distance. Analysis → <b>Traffic signs</b> "
                "lists every sighting.",
                "<b>Labels</b>: all, nearest 8 or selected only. <b>Boxes ON/OFF</b> hides "
                "every box.",
                "The chip in the top-left corner shows lane count, lane confidence and "
                "the projection source.",
                "Drag the speed badge to move it; double-click to reset.",
                "<b>Click the image</b> to play, click again to pause. Mouse wheel "
                "zooms, drag pans, double-click or <b>Fit</b> resets.",
                "With an MF4 loaded, the camera border shows the vehicle decision: "
                "<b>pulsing yellow</b> while FCW is active, <b>solid red</b> while AEB "
                "is active (AEB wins when both are). The windows come from the MF4 "
                "decision signals on the synchronised clock.",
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
            ("p", "<b>Definition.</b> MF4 time = pack time + offset. Every KPI, frame "
                  "jump and saved table uses this one number, so it is measured from "
                  "the data each time a pair is loaded."),
            ("steps", [
                "<b>File clocks (prior).</b> The pack file name holds the PC wall-clock "
                "start (<code>ADAS_20260910-110103_209_0.pack</code> → 11:01:03.209); "
                "the MF4 header holds the logger start in whole seconds. "
                "Prior = pack start − MF4 start, good to about ±1 s. It also tells "
                "whether the two files overlap in time at all.",
                "<b>Camera clock (prior).</b> Every pack frame carries the camera "
                "clock (µs since the camera started) and the MF4 logs the same clock "
                "(<code>fusion_req_j3_sync.sync_message_output_1.image_timestamp</code>). "
                "The MF4 time at which each frame's image was logged gives an offset "
                "with no signal matching at all; adding the measured 0.20 s pipeline "
                "latency makes it directly comparable with the speed offset. When "
                "present it replaces the file clocks as the starting point (±1 s).",
                "<b>Speed match.</b> Pack odometry speed and the MF4 ego speed "
                "(<code>sm_req_ego_motion.velocity.x.value</code>) are compared as "
                "magnitudes. For each candidate offset in ±3 s around the prior, in "
                "10 ms steps: RMSE = √ mean (|v<sub>pack</sub>(t)| − "
                "|v<sub>MF4</sub>(t + offset)|)². A parabola through the three lowest "
                "points refines the minimum below one step.",
                "<b>Global search.</b> The same RMSE is computed for every offset where "
                "the files overlap. If it finds a match that is clearly better, unique "
                "and sharp (RMSE ≤ 1.5 km/h), the speed evidence wins over the file "
                "clocks and the app reports how far the PC and logger clocks were "
                "apart (4.6 s on one reference run).",
                "<b>Standstill check.</b> Stops and move-offs are found in both speed "
                "traces (hysteresis: rest ≤ 0.3 km/h, moving ≥ 1.5 km/h, time taken "
                "where the speed crosses 0.5 km/h). At the chosen offset they must land "
                "within 0.5 s of each other. This independent clue confirms the offset, "
                "or picks it when the speed alone is ambiguous and the file clocks are "
                "missing. If it disagrees, a <i>good</i> result is lowered to <i>fair</i>.",
                "<b>Camera clock check.</b> The final offset must lie within ±0.15 s of "
                "camera offset + 0.20 s, otherwise <i>good</i> is lowered to "
                "<i>fair</i>. If the clock ranges do not overlap at all, the camera "
                "restarted between the recordings: proof of different runs.",
                "<b>Quality gate.</b> Residual, sharpness and coverage decide the grade "
                "(table below); files that do not overlap and have no strong unique "
                "speed match are reported as <b>do not match</b>.",
            ]),
            ("table", [
                ("Residual (RMSE)", "Speed difference left at the best offset. Reference runs: "
                                    "0.19–0.41 km/h."),
                ("Sharpness", "Mean RMSE 0.2 s either side of the optimum ÷ RMSE at the optimum. "
                              "High = a narrow, well-defined minimum; ≈ 1 = flat, any offset fits."),
                ("Coverage", "Share of the shorter recording that overlaps the other at the offset."),
                ("good", "RMSE ≤ 1.5 km/h, sharpness ≥ 1.5, coverage ≥ 60 %"),
                ("fair", "RMSE ≤ 3.0 km/h, sharpness ≥ 1.15, coverage ≥ 40 %"),
                ("poor", "Anything weaker: verify the offset by hand before trusting KPIs"),
                ("clock-only", "No usable speed (e.g. vehicle never moved): the file clocks are used"),
            ]),
            ("table", [
                ("● Synced (green)", "Measured and verified: good quality"),
                ("● Synced (check) (amber)", "fair, poor or clock-only — look at the event table"),
                ("● Manual offset (amber)", "You changed the offset by hand"),
                ("● Do not match (red)", "The pack and MF4 are from different runs"),
            ]),
            ("table", [
                ("Reference runs", "Speed offset − (camera offset + 0.20 s): −0.03…+0.05 s on all 9 pairs"),
                ("Stops", "MF4 reaches 0.5 km/h 0.09–0.26 s after the pack frame"),
                ("Move-offs", "MF4 passes 0.5 km/h 0.07–0.12 s before the pack frame"),
                ("Stop/start mean", "−0.01…+0.04 s: the wheel-speed dead zone cancels out"),
                ("Camera pipeline", "Image logged 0.17–0.25 s before the MF4 speed shows the "
                                    "same moment; constant per run (spread ±0.03 s)"),
            ]),
            ("tip", "MF4 &amp; Sync → <b>Sync details…</b> lists every stop and move-off with "
                    "its pack time, MF4 time and residual, and the camera clock result. "
                    "The chip tooltip shows both checks."),
            ("tip", "Data → Synchronisation controls lets you nudge the offset, centre "
                    "it on the events or make the current frame coincide with an MF4 time. "
                    "The sync result (offset, prior, residual, sharpness, standstill "
                    "check) is written into every saved manifest."),
            ("note", "Stop/start timing on the reference runs: the MF4 reaches 0 km/h "
                     "0.06–0.26 s after the pack and leaves 0 km/h about 0.1 s before it "
                     "(the wheel-speed odometry reads 0 below a few km/h). The mean of "
                     "the stop and start residuals is within ±0.04 s on every run."),
            ("warn", "Pack acceleration lags about 0.25 s and pack AEB/FCW flags start "
                     "0.5–1.5 s after the vehicle decision, so neither is used to place "
                     "the offset. Aligning on the camera flags would make every delay "
                     "look 0.5–1 s shorter than it is."),
        ],
    },
    {
        "id": "sync-mismatch",
        "title": "When pack and MF4 do not match",
        "lead": "Why the app refuses a pair, and how to check it yourself.",
        "blocks": [
            ("p", "A red <b>Do not match</b> chip means the evidence says the two files "
                  "were recorded during different runs. Test procedures repeat the same "
                  "manoeuvre, so a wrong MF4 can look similar at first glance; the app "
                  "therefore checks four independent things."),
            ("table", [
                ("Camera clock", "The strongest proof: pack frames and MF4 share the camera "
                                 "clock. Ranges that do not overlap mean the camera restarted "
                                 "between the two recordings."),
                ("Time overlap", "From the file clocks. On matching pairs they agree within "
                                 "0.7 s (one run: 4.6 s). Minutes apart = different runs."),
                ("Speed shape", "Best RMSE anywhere the moving parts overlap. Matching pairs: "
                                "0.13–0.41 km/h. Different runs of the same test: several km/h."),
                ("Standstill and events", "Move-off, stop, FCW and AEB must all shift by "
                                          "the same offset (within about 0.5 s)."),
            ]),
            ("p", "<b>Worked example</b> — reference folder "
                  "<code>2026-09-06_18-00-08-CCRS-veh2-noload-20Kph</code>:"),
            ("bullets", [
                "Pack starts 18:04:12.48 and lasts 40.4 s; the MF4 starts 18:00:25 and "
                "lasts 23.7 s, so it ended at 18:00:49 — 3 min 23 s before the pack "
                "began. On the same day, the 18-10-53 pair agrees within 0.1 s, so the "
                "clocks were fine.",
                "Camera clock: the pack frames are 104–145 s after the camera started, "
                "the MF4 logged images 819–843 s after it. The camera was restarted "
                "between the two recordings, so they cannot be the same run.",
                "Forcing the best possible alignment (−18.7 s) still leaves a 6.2 km/h "
                "speed residual, 15–45 times worse than any matching pair.",
                "The events do not shift together: move-off −20.0 s, stop −17.8 s, "
                "FCW −18.5 s, AEB −18.4 s. In the pack the vehicle stops 1.2 s after the "
                "camera AEB flag, in the MF4 2.0 s after the AEB decision.",
                "Conclusion: both files are CCRS 20 km/h runs of the same vehicle, but "
                "not the same run. The MF4 of the 18:04 run is missing (the logger file "
                "of the earlier attempt was copied instead).",
            ]),
            ("tip", "If you know better (for example the logger clock was reset), set "
                    "the offset in Data → Synchronisation controls. The chip turns "
                    "<b>Manual offset</b> and every export records that the offset was "
                    "set by hand."),
            ("warn", "Never report KPIs from a mismatched pair: delays, TTC and camera "
                     "lag would be computed against another run's decisions."),
        ],
    },
    {
        "id": "events",
        "title": "Events and review",
        "lead": "AEB, FCW and LDW windows from the MF4, mapped to pack frames.",
        "blocks": [
            ("table", [
                ("AEB", "<code>sm_pro_state_machine_can_out.aeb_aeb_act</code> ≥ 1 "
                        "(else <code>sm_req_safety_decision.intervention_decision</code>)"),
                ("FCW", "<code>sm_req_safety_decision.warning_decision</code> ≥ 1"),
                ("LDW", "<code>sm_req_lateral_decision.ldw_trigger_side</code> ≠ 0 "
                        "(a side enum: any non-zero value is a trigger)"),
                ("Window rules", "Active samples closer than 0.5 s are merged; a window must "
                                 "last ≥ 0.2 s and have ≥ 2 samples (no single-sample glitches)"),
            ]),
            ("bullets", [
                "MF4 &amp; Sync → <b>Events</b> lists each window with its source signal, "
                "duration and the pack frame at its start.",
                "<b>Pack evidence</b> says whether the pack has the same flag; "
                "<b>MF4 only</b> marks events the camera did not flag (always LDW: the "
                "pack has no LDW flag).",
                "Double-click a row to jump there; tick <b>Reviewed</b> and add a note.",
                "<b>Explain</b> shows why an event fired with the decision signals.",
                "File → Export HTML event report writes a self-contained review file.",
            ]),
            ("note", "Frames are found from the real frame timestamps: frame = the first "
                     "frame at or after (MF4 start − offset). Packs do not record at a "
                     "perfectly constant rate, so counting at 25 fps would place events "
                     "up to 37 frames (about 1.5 s) late."),
        ],
    },
    {
        "id": "analysis",
        "title": "Analysis: delays & KPIs",
        "lead": "How fast did the system warn, decide and brake — and how to read it.",
        "blocks": [
            ("p", "Open the <b>Analysis</b> panel from the toolbar. <b>Events &amp; delays</b> "
                  "measures every AEB and FCW window of the MF4. All times are on the "
                  "MF4 clock; t<sub>0</sub> is the first active sample of the AEB "
                  "window (the decision)."),
            ("table", [
                ("Speed at decision", "Ego speed at t<sub>0</sub> (the sync speed channel), km/h"),
                ("FCW lead", "t<sub>0</sub> − start of the last FCW window in the 6 s before "
                             "the AEB (up to 50 ms after it). Empty = no warning before the brake."),
                ("CAN delay", "First <code>aeb_aeb_act</code> &gt; 0.5 (from t<sub>0</sub> − 0.5 s) "
                              "− t<sub>0</sub>. 0 ms means the CAN output is in the same "
                              "logger cycle (≈ 50 ms resolution)."),
                ("Prefill lead", "t<sub>0</sub> − first <code>prefill_activate</code> in the 3 s "
                                 "before: brake pre-pressure ahead of the decision"),
                ("Brake delay", "First <code>sm_req_ego_motion.acceleration.x</code> ≤ −1 m/s² "
                                "after t<sub>0</sub> (up to 1.5 s after the window) − t<sub>0</sub>. "
                                "Fallback signal: <code>sm_req_can_in_chassis.lng_accel_val</code>."),
                ("Decel 50 %", "Time until the measured acceleration reaches half of the "
                               "requested deceleration — how quickly the brake builds up"),
                ("Requested / peak decel", "Most negative <code>aeb_deceleration</code> request "
                                           "vs the most negative measured acceleration"),
                ("Speed reduction, stopped", "Speed at t<sub>0</sub> − minimum speed in the "
                                             "3 s after the window; stopped = minimum &lt; 0.5 km/h"),
                ("TTC", "<code>fusion_req_j3_obstacle.obstacle_header.cipv_ttc</code> at "
                        "t<sub>0</sub> when valid and 0–50 s; else target distance ÷ closing "
                        "speed (the source column says which)"),
                ("Target distance, min gap", "<code>sm_req_emergency_target.kinematic."
                                             "frenet_dist_front_to_near_x</code> at t<sub>0</sub> "
                                             "and its minimum in the 3 s after the window"),
                ("Camera lag", "Pack camera AEB/FCW flag start − MF4 decision (nearest flag "
                               "within 5 s). Positive = the camera flag came later."),
                ("Pack accel lag", "Run level: shift (−0.8…+0.8 s) that best correlates "
                                   "pack and MF4 acceleration; shown only when r &gt; 0.4"),
            ]),
            ("p", "<b>Verdict.</b> An AEB passes when every known check passes:"),
            ("bullets", [
                "<b>Warning before brake</b>: an FCW preceded the AEB (lead ≥ 0).",
                "<b>Collision avoided</b>: min gap &gt; <i>Min gap</i> (default 0 m). "
                "Without a target distance in the MF4 the pack stop distance is used.",
                "Optional, off until you set a value: <b>Min FCW lead</b> (e.g. 0.6 s) and "
                "<b>Max brake delay</b> (e.g. 1.0 s) — use your project's requirement.",
                "A check with no data is <i>unknown</i>, never a pass; with no known "
                "check the verdict is n/a. Runs without an AEB window show <b>no AEB</b>.",
            ]),
            ("p", "The chart under the table shows speed, acceleration and the AEB "
                  "request around the selected event, with the decision, FCW and brake "
                  "onset marked. Read it left to right: FCW → decision → CAN → "
                  "acceleration crosses −1 m/s² → peak decel → stop."),
            ("note", "Reference runs (CCRS/CCRM, 13–40 km/h): FCW lead 0.35–0.9 s, CAN "
                     "0 ms, brake onset 0.85–1.15 s, peak decel −3.5 to −5.3 m/s², TTC "
                     "1.1–2.0 s, min gap 4.7–8.4 m, camera flags 0.54–0.97 s after the "
                     "MF4 decision. Values far outside these ranges deserve a look at "
                     "the chart before they go into a report."),
            ("warn", "Brake delay is measured on the vehicle's acceleration, so it "
                     "includes the actuator and the vehicle response, not only the "
                     "software. Compare runs of the same vehicle and load only. The "
                     "criteria are review aids, not a certification procedure (Euro NCAP "
                     "or UN R152 have their own test and scoring rules)."),
        ],
    },
    {
        "id": "lanes",
        "title": "Lanes & LDW review",
        "lead": "Distance to the line, warnings, crossings and lane quality.",
        "blocks": [
            ("p", "<b>Distance to line.</b> The MF4 LDW lane model gives each line's "
                  "lateral offset at the vehicle, c0 "
                  "(<code>sm_req_ldw_lane_model.left/right_boundary.poly_line.c0</code>, "
                  "fallback <code>fusion_req_j3_lane.lka_*_lane_b.lane_model_c0</code>). "
                  "Distance = |c0| − ego half width. Positive = inside the lane, "
                  "negative = the side of the vehicle is over the line."),
            ("table", [
                ("Side", "The line closest to the vehicle when the LDW window starts"),
                ("DLC", "Distance to that line at the warning, m"),
                ("Lateral speed", "Change of the distance over the 0.5 s before the warning; "
                                  "positive = drifting towards the line"),
                ("TLC", "Time to line crossing = DLC ÷ lateral speed (when drifting &gt; 0.02 m/s)"),
                ("Crossing, warning lead", "First sample with distance &lt; 0 after the warning; "
                                           "lead = crossing − warning (must be ≥ the min LDW lead, 0 s)"),
                ("Trigger value", "<code>ldw_trigger_side</code> enum at the warning"),
                ("Lane confidence", "MF4 boundary confidence (0–100) at the warning"),
            ]),
            ("p", "<b>Crossings without LDW</b> are moments the line was crossed with no "
                  "warning. To count, the side must be more than the crossing margin "
                  "(10 cm) over the line for at least the crossing time (0.3 s), "
                  "coming from a valid inside sample, and no LDW window may be within 2 s. "
                  "Each one is either a deliberate lane change (indicator on, LDW "
                  "suppressed) or a missed warning — open the frame and decide."),
            ("table", [
                ("Ego half width", "0.95 m, set in the panel: half of the vehicle width (mirrors excluded)"),
                ("Min lane confidence", "50: samples below it are treated as lane lost"),
                ("Crossing margin / time", "0.10 m / 0.30 s: no flicker on the line"),
                ("Min LDW lead", "0 s: the warning must come before the crossing"),
                ("Changing them", "Fixed in the window; scripts and agents pass "
                                  "<code>criteria</code> to the lane review"),
            ]),
            ("p", "<b>Lane quality.</b> Median pack lane confidence per side, and pack vs "
                  "MF4 agreement: the pack line offset at x ≈ 0 compared with |c0| "
                  "(median and 90th percentile, frames within 1.5 m only). A low match "
                  "rate usually means the pack reports a different line (e.g. a road "
                  "edge 7 m away) on that side, not a calibration error."),
            ("note", "A lost lane reports confidence 0 and c0 collapsing to 0 m. The "
                     "nearest confidence sample (not an interpolated one) decides "
                     "validity, so a lost lane is never reported as a crossing."),
            ("tip", "Set <b>Ego half width</b> for your vehicle first: 10 cm too small "
                    "makes every LDW look 10 cm earlier and can hide crossings."),
        ],
    },
    {
        "id": "signs",
        "title": "Traffic signs",
        "lead": "Which signs and lights the camera saw, and where.",
        "blocks": [
            ("p", "Analysis → <b>Traffic signs</b> lists every sign and traffic light the "
                  "camera detected. Detections of the same kind in nearby frames "
                  "(within 12 frames, centre moving less than 12 % of the image) are "
                  "one <b>sighting</b>."),
            ("table", [
                ("Side: top", "Box centre in the upper 30 % of the image: an overhead or "
                              "gantry sign above the road"),
                ("Side: left / right", "Otherwise, by the box centre against the image centre"),
                ("Frame", "The frame where the sign is largest; double-click opens it"),
                ("Image x / y %", "Box centre as a share of the image width / height"),
                ("Largest px", "Biggest box size in perception-image pixels"),
            ]),
            ("note", "Source: <code>obstacles_raw</code> (models Traffic sign, Traffic "
                     "light, Road sign, Speed camera). It is the detector's raw output: "
                     "no tracking, no distance, no sign class (speed limit etc.). On the 10 "
                     "reference packs: 12 sightings from 27 detections."),
            ("tip", "Agents: <code>analysis.signs</code> returns the same list; with "
                    "<code>{\"frame\": n}</code> it returns the detections of one frame."),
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
            ("p", "Each run is synchronised on its own and summarised with the same "
                  "metrics as the batch dashboard: verdict, sync quality, speed and TTC "
                  "at AEB, FCW lead, brake delay, peak decel, min gap, camera lag, LDW "
                  "count and crossings. B − A is shown for numbers; a positive brake "
                  "delay difference means B brakes later."),
            ("bullets", [
                "Compare like with like: same scenario, target speed, load and vehicle. "
                "A 2-ton load alone changes peak decel and stopping distance.",
                "Differences below the measurement resolution are noise: about 50 ms "
                "for MF4 timing, one frame (40 ms) for camera lag, 0.4 km/h for speed.",
                "Check both sync chips first: a fair/poor sync on one run shifts every "
                "pack-based value of that run.",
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
                "files do not match / error.",
                "<b>Extract events</b>: choose AEB, FCW, LDW, camera-only flags, MF4 "
                "truth on the pictures and ±1 s frames.",
                "The results window opens: a picture, the frame and every value of each "
                "event. Double-click a row to open that recording at that frame.",
                "<b>Open results page</b> shows the same in your browser; "
                "<b>Open CSV</b> gives the table.",
            ]),
            ("table", [
                ("Pairing", "One pack + one MF4 in a folder = a pair. Several packs or MF4s "
                            "in one folder: tick the ones that belong together."),
                ("Each row", "Synchronised independently, then the same KPIs as the "
                             "Analysis panel (first AEB of the run) and the lane review"),
                ("files do not match", "The sync found different runs; no KPIs are computed"),
                ("error", "The file could not be read; the message is in the row"),
                ("Export", "CSV (one row per run) and an HTML page with the criteria used"),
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
            ("tip", "Agents and scripts can run the same: <code>analysis.batch</code> and "
                    "<code>analysis.extract</code> (see Agent access), then read "
                    "<code>events.csv</code>."),
            ("note", "All 10 reference runs take about 20 seconds. Results on them: 9 "
                     "pairs synchronised good, 1 folder correctly reported as files that "
                     "do not match (see <i>When pack and MF4 do not match</i>)."),
        ],
    },
    {
        "id": "pitfalls",
        "title": "Analysis pitfalls",
        "lead": "Checks before a number goes into a report.",
        "blocks": [
            ("table", [
                ("Sync not green", "Every pack-based value (frames, camera lag, pictures) "
                                   "depends on it. Fix or confirm the offset first."),
                ("Empty FCW lead", "No FCW in the 6 s before the AEB: a real finding, or "
                                   "the FCW signal is missing from the MF4 (check Signals)."),
                ("Very short brake delay", "Driver braking before the AEB, or acceleration "
                                           "already below −1 m/s² — look at the chart."),
                ("TTC from distance", "When cipv_ttc is invalid, distance ÷ closing speed "
                                      "is used; it assumes constant speeds."),
                ("Min gap from pack", "Without an MF4 target distance the pack stop "
                                      "distance stands in; it is a camera estimate."),
                ("Many crossings", "Usually lane changes or a wrong ego half width, not "
                                   "missed warnings."),
                ("Camera lag ≈ 1 s", "Expected: pack flags follow the MF4 decision by "
                                     "0.5–1.0 s; they are a display state, not the decision."),
            ]),
            ("steps", [
                "Sync chip green; residual well below 1 km/h.",
                "Open the event chart: FCW → decision → brake onset in that order.",
                "Look at the event frame: the target in the boxes is the one that "
                "triggered (MF4 truth helps).",
                "Write the criteria next to the result (the HTML export does it).",
            ]),
        ],
    },
    {
        "id": "panels",
        "title": "Panels",
        "lead": "Open only what you need.",
        "blocks": [
            ("table", [
                ("Browser", "Channels, Frames, MF4 signal list, then CAN (decoded values of the "
                            "current frame) and Message (raw protobuf tree)"),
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
                ("Sync chip is red", "The MF4 belongs to another run — load the matching file "
                                     "(see When pack and MF4 do not match)"),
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
