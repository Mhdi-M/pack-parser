"""The documented API of the running desktop app.

Every request from an outside agent (IPC JSON lines, the MCP ``app_*`` tools)
lands here.  Each method is registered with its parameters and a description,
so ``help`` returns a complete, self-describing catalogue and nothing the
window can do is hidden from agents.

Rules for methods:

* They run in the GUI thread (the IPC server dispatches there) and must never
  open a modal dialog.  Paths are always passed as parameters.
* Loading files and saving data are asynchronous; they return immediately with
  ``{"started": ...}``.  Poll ``state`` (``busy``) or ``export.status``.
* Errors are raised as ``ValueError`` with a plain-English message; the IPC
  layer returns them as ``{"ok": false, "error": ...}``.
"""

from __future__ import annotations

import base64
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable


@dataclass
class Method:
    name: str
    handler: Callable
    description: str
    params: dict[str, str] = field(default_factory=dict)
    kind: str = "read"  # read | action


VIEW_KEYS = ("camera", "objects", "bev", "3d", "can", "message", "pack", "odometry")
PANEL_KEYS = {
    "browser": "left", "left": "left", "sections": "left",
    "mf4": "mf4", "sync": "mf4",
    "agent": "agent", "code": "agent",
    "workbench": "bottom", "bottom": "bottom", "save": "bottom",
    "analysis": "analysis", "kpi": "analysis", "batch": "analysis",
    "viewer": "viewer",
}
MF4_PAGES = ("join", "signals", "plots", "compare", "events", "explain")


class AppApi:
    def __init__(self, window):
        self.w = window
        self.methods: dict[str, Method] = {}
        self._register()

    # ------------------------------------------------------------------ core

    def add(self, name, handler, description, params=None, kind="read") -> None:
        self.methods[name] = Method(name, handler, description, dict(params or {}), kind)

    def call(self, method: str, params: dict | None = None):
        name = str(method or "").strip()
        lowered = name.lower()
        entry = self.methods.get(name) or self.methods.get(lowered)
        if entry is None:
            raise ValueError(
                f"unknown method '{name}'; call 'help' for the full list"
            )
        return entry.handler(dict(params or {}))

    def catalogue(self) -> list[dict]:
        return [
            {
                "method": m.name,
                "kind": m.kind,
                "description": m.description,
                "params": m.params,
            }
            for m in sorted(self.methods.values(), key=lambda m: (m.kind, m.name))
        ]

    # --------------------------------------------------------------- helpers

    def _pack(self):
        if self.w.pack is None:
            raise ValueError("no pack is open; call app.open with a .pack path first")
        return self.w.pack

    def _mf4(self):
        if self.w.mf4 is None:
            raise ValueError("no MF4 is loaded; call mf4.open with a .mf4 path first")
        return self.w.mf4

    def _frame(self, params: dict) -> int:
        pack = self._pack()
        try:
            index = int(params.get("frame", self.w.viewer.frame_index))
        except (TypeError, ValueError):
            index = self.w.viewer.frame_index
        return max(0, min(len(pack.frames) - 1, index))

    @staticmethod
    def _path(params: dict, key: str = "path") -> Path:
        value = params.get(key)
        if not value:
            raise ValueError(f"'{key}' is required")
        return Path(str(value)).expanduser()

    def _busy(self) -> dict:
        w = self.w
        return {
            "pack_loading": w.worker is not None,
            "mf4_loading": w.mf4_worker is not None,
            "export_running": w.export_panel.worker is not None,
        }

    # ------------------------------------------------------------- register

    def _register(self) -> None:  # noqa: PLR0915 - one flat, readable table
        a = self.add
        # -- discovery ---------------------------------------------------
        a("ping", self.ping, "Check the app is alive; returns open files.")
        a("help", lambda p: self.catalogue(),
          "Every method with its parameters and description.")
        a("methods", lambda p: sorted(self.methods),
          "Method names only (see 'help' for details).")
        a("state", self.state,
          "Complete live state: files, frame, time, view, panels, sync, playback, "
          "busy flags, selection, theme and the last export.")

        # -- files ---------------------------------------------------------
        a("app.open", self.open_path,
          "Open a .pack, an .mf4 or a folder (first pack in it). Asynchronous: "
          "poll state.busy.", {"path": "file or folder path"}, "action")
        a("pack.open", self.open_pack, "Open a .pack recording (asynchronous).",
          {"path": ".pack path"}, "action")
        a("mf4.open", self.open_mf4,
          "Attach an MF4 to the open pack; it is synchronised automatically "
          "(asynchronous).", {"path": ".mf4/.mdf path"}, "action")
        a("session.save", self.session_save, "Save the session (files, offset, frame, view).",
          {"path": "target .json"}, "action")
        a("session.load", self.session_load, "Restore a saved session.",
          {"path": "session .json"}, "action")
        a("compare.open", self.compare_open, "Load a second pack for the Compare page.",
          {"path": ".pack path"}, "action")
        a("app.home", lambda p: (self.w.stack.setCurrentIndex(0), "start screen")[1],
          "Show the start screen.", kind="action")

        # -- pack data -------------------------------------------------------
        a("pack.summary", lambda p: self._pack().summary(), "Pack size, frames, channels.")
        a("pack.channels", lambda p: [c.to_dict() for c in self._pack().channels()],
          "Channels advertised by the recording header with frame counts.")
        a("pack.frames", self.pack_frames, "Frame table page.",
          {"start": "first frame (0)", "limit": "rows, max 1000 (200)"})
        a("pack.validate", lambda p: self._pack().validation(deep=bool(p.get("deep", True))),
          "Container, timestamp, pairing, schema and direction checks.",
          {"deep": "bool (true)"})
        a("pack.series", self.pack_series,
          "Per-frame time series of ego/odometry values.",
          {"fields": "list, e.g. ['speed_kph','yaw_rate'] (all)",
           "start": "first frame", "stop": "last frame", "step": "frame step (1)"})
        a("pack.flags", self.pack_flags, "Pack (camera) AEB/FCW flag windows.")
        a("pack.stop_distance", lambda p: self._pack().stop_distance(),
          "Distance to the nearest target when the ego stops.")

        # -- frame data -------------------------------------------------------
        a("frame.get", self.frame_get, "Frame record, time and active pack flags.",
          {"frame": "index (current)"})
        a("frame.objects", lambda p: [b.to_dict() for b in self._pack().objects_at(self._frame(p))],
          "Pack objects (2D/3D boxes) at a frame.", {"frame": "index (current)"})
        a("frame.lanes", lambda p: self._pack().lanes_at(self._frame(p)),
          "Pack lane boundaries at a frame.", {"frame": "index (current)"})
        a("frame.ego", lambda p: self._pack().ego_at(self._frame(p)),
          "Ego/odometry at a frame.", {"frame": "index (current)"})
        a("frame.events", self.frame_events, "Pack flags at a frame and totals.",
          {"frame": "index (current)"})
        a("frame.message", lambda p: self._pack().message_dict(self._frame(p)),
          "Decoded protobuf message of a frame.", {"frame": "index (current)"})
        a("frame.channels", self.frame_channels, "Every decoded channel of a frame.",
          {"frame": "index (current)"})
        a("frame.image", self.frame_image, "Camera JPEG (base64) of a frame.",
          {"frame": "index (current)"})
        a("frame.synced", self.frame_synced,
          "Pack and MF4 values of one frame side by side (same row as the synced "
          "timeline export).", {"frame": "index (current)"})

        # -- MF4 ----------------------------------------------------------------
        a("mf4.info", self.mf4_info, "MF4 path, duration, signal count, start time.")
        a("mf4.signals", self.mf4_signals, "Search signal names.",
          {"query": "substring", "limit": "max names (500)"})
        a("mf4.values", self.mf4_values, "Signal values at one instant.",
          {"signals": "list of names", "time_s": "MF4 time",
           "frame": "or a pack frame (uses the offset)"})
        a("mf4.series", self.mf4_series, "Samples of one signal in a time window.",
          {"signal": "name", "start": "MF4 time", "end": "MF4 time",
           "max_points": "decimate to at most N (2000)"})
        a("mf4.objects", self.mf4_objects, "MF4 fusion objects at an instant.",
          {"time_s": "MF4 time", "frame": "or a pack frame"})
        a("mf4.events", lambda p: {k: [e.to_dict() for e in v] for k, v in self._mf4().event_windows().items()},
          "MF4 AEB/FCW/LDW decision windows.")
        a("events.list", self.events_list,
          "Detected MF4 events with their pack frame and whether the pack has the flag.")
        a("events.detect", self.events_detect, "Run event detection.",
          {"kinds": "list of AEB/FCW/LDW (all)"}, "action")

        # -- synchronisation ------------------------------------------------------
        a("sync.status", self.sync_status,
          "Applied offset, measured offset, quality, evidence and warnings.")
        a("sync.auto", self.sync_auto,
          "Measure the offset (file clocks + ego speed) and apply it when valid.",
          kind="action")
        a("sync.set_offset", self.sync_set_offset,
          "Apply an offset by hand (mf4_time = pack_time + offset).",
          {"offset": "seconds"}, "action")
        a("sync.align_frame", self.sync_align_frame,
          "Make a pack frame coincide with an MF4 time.",
          {"frame": "pack frame (current)", "mf4_time": "MF4 seconds"}, "action")

        # -- navigation & playback -----------------------------------------------
        a("frame.set", self.frame_set, "Show a frame.", {"frame": "index"}, "action")
        a("time.set", self.time_set, "Show the frame nearest to a time.",
          {"time_s": "seconds", "clock": "pack | mf4 (pack)"}, "action")
        a("event.goto", self.event_goto, "Jump to the n-th MF4 event of a kind.",
          {"kind": "AEB/FCW/LDW", "index": "0-based (0)"}, "action")
        a("playback.play", self.play, "Start replay.", {"rate": "0.25-4 (current)"}, "action")
        a("playback.pause", self.pause, "Pause replay.", kind="action")

        # -- view ------------------------------------------------------------------
        a("view.show", self.view_show, "Show a viewer page beside the camera.",
          {"view": " | ".join(VIEW_KEYS)}, "action")
        a("panel.show", self.panel_show, "Show or hide a panel.",
          {"panel": "browser | mf4 | agent | workbench", "visible": "bool (true)"}, "action")
        a("mf4.page", self.mf4_page, "Open a page of the MF4 & Sync panel.",
          {"page": " | ".join(MF4_PAGES)}, "action")
        a("plots.show", self.plots_show, "Plot pack metrics or MF4 signals.",
          {"signals": "list of names"}, "action")
        a("objects.select", self.objects_select, "Select an object (uid from frame.objects).",
          {"uid": "int or null to clear"}, "action")
        a("objects.visibility", self.objects_visibility, "Hide or show one object or all boxes.",
          {"uid": "int (omit for all boxes)", "visible": "bool"}, "action")
        a("labels.mode", self.labels_mode, "Object label density.",
          {"mode": "all | nearest | selected"}, "action")
        a("ego.source", self.ego_source, "Ego values from the pack or the MF4.",
          {"source": "pack | mf4"}, "action")
        a("theme.set", lambda p: self.w.set_theme(str(p.get("mode") or "dark")),
          "Colour theme.", {"mode": "dark | light"}, "action")

        # -- saving -----------------------------------------------------------------
        a("export.presets", self.export_presets, "Save-data presets and every data group.")
        a("export.estimate", self.export_estimate, "Estimated output size.",
          {"preset": "preset id", "groups": "or explicit group list",
           "frames": "all | current | [first, last] | list"})
        a("export.run", self.export_run,
          "Save data into a new timestamped folder (asynchronous; poll export.status).",
          {"preset": "preset id (review)", "groups": "explicit group list",
           "frames": "all | current | [first, last] | list (all)",
           "root": "parent folder (the Save data location)",
           "label": "optional name added to the folder and README"}, "action")
        a("export.status", lambda p: self.w.export_panel.export_status(),
          "Running/finished state, progress, folder and manifest of the last save.")
        a("export.cancel", lambda p: self.w.export_panel.cancel(), "Stop a running save.",
          kind="action")
        a("report.html", self.report_html, "Write the HTML event report.",
          {"path": "target .html"}, "action")

        # -- analysis ----------------------------------------------------------------------
        a("analysis.events", self.analysis_events,
          "AEB/FCW KPIs and delays: FCW lead, CAN delay, brake onset delay, decel, "
          "speed reduction, TTC, min gap, camera flag lag, verdict.",
          {"criteria": "optional {min_fcw_lead_s, max_brake_delay_s, min_gap_m}"})
        a("analysis.lanes", self.analysis_lanes,
          "Lane & LDW review: distance to line, LDW events (lead, TLC), crossings "
          "without LDW, lane confidence, pack vs MF4 lane agreement.",
          {"ego_half_width_m": "default 0.95", "series": "include per-frame series (false)"})
        a("analysis.signs", self.analysis_signs,
          "Traffic signs / lights seen by the camera (raw detector), grouped into "
          "sightings with side (left / right / top), frames, image position and size.",
          {"frame": "optional: only the detections on this frame"})
        a("analysis.summary", lambda p: self._clean_summary(self._summary_current(p)),
          "One-row KPI summary of the open run (as in the batch dashboard).")
        a("analysis.compare", self.analysis_compare,
          "Compare the open run with another pack (asynchronous; poll analysis.compare_status).",
          {"path": "run B .pack", "mf4": "optional run B .mf4"}, "action")
        a("analysis.compare_status", self.analysis_compare_status,
          "Result of the last compare: metric rows A / B / delta.")
        a("analysis.files", self.analysis_files,
          "List every pack and MF4 under a folder (for selecting files).",
          {"folder": "folder with recordings"})
        a("analysis.batch", self.analysis_batch,
          "Batch dashboard for a folder or for chosen files (asynchronous; poll "
          "analysis.batch_status).",
          {"folder": "folder with recordings", "paths": "or a list of .pack/.mf4 files"}, "action")
        a("analysis.extract", self.analysis_extract,
          "Extract every AEB/FCW/LDW event of the chosen recordings: frame PNG per "
          "event, events.csv, events.json and index.html (asynchronous; poll "
          "analysis.batch_status).",
          {"folder": "folder with recordings", "paths": "or a list of .pack/.mf4 files",
           "kinds": "['AEB','FCW','LDW']", "camera_flags": "bool (true)",
           "ground_truth": "bool (false)", "context_s": "e.g. [-1, 1]", "out": "output folder"},
          "action")
        a("analysis.batch_status", self.analysis_batch_status,
          "Batch progress and the rows of the last batch run.")
        a("view.ground_truth", lambda p: {"visible": self.w.viewer.set_ground_truth_visible(bool(p.get("visible", True)))},
          "Show/hide the MF4 ground-truth overlay on the camera (needs an MF4).",
          {"visible": "bool"}, "action")
        a("app.open_run", lambda p: {"result": self.w.open_run(
              str(p.get("pack") or ""), str(p.get("mf4") or ""), p.get("frame"))},
          "Open a pack, then its MF4, then a frame (asynchronous).",
          {"pack": ".pack path", "mf4": "optional .mf4 path", "frame": "optional frame"}, "action")

        # -- access ----------------------------------------------------------------------
        a("access.info", lambda p: self.w.access_info(),
          "Port, network mode, addresses and connected clients (no token).")
        a("access.network", lambda p: self.w.set_network_access(bool(p.get("enabled", True)), defer=True),
          "Switch network access on/off (remote callers need the token).",
          {"enabled": "bool"}, "action")

        # -- legacy -------------------------------------------------------------------
        a("action", self.legacy_action,
          "Agent-panel actions by name (camera, bev, play, goto_frame, …).",
          {"action": "name", "value": "argument"}, "action")

    # ------------------------------------------------------------ discovery

    def ping(self, p):
        from .. import __version__

        return {
            "app": "pack-parser",
            "version": __version__,
            "protocol": 2,
            "pack": str(self.w.pack.path) if self.w.pack else None,
            "mf4": str(self.w.mf4.path) if self.w.mf4 else None,
        }

    def state(self, p):
        w = self.w
        pack = w.pack
        times = pack.frame_times() if pack is not None else []
        index = w.viewer.frame_index if pack is not None else 0
        t = times[index] if 0 <= index < len(times) else None
        docks = {
            "browser": w.left_dock.isVisible(),
            "mf4": w.mf4_dock.isVisible(),
            "agent": w.agent_dock.isVisible(),
            "workbench": w.bottom_dock.isVisible(),
        }
        return {
            **self.ping(p),
            "screen": "viewer" if w.stack.currentIndex() == 1 else "start",
            "busy": self._busy(),
            "pack_frames": len(pack.frames) if pack is not None else 0,
            "pack_duration_s": pack.duration() if pack is not None else None,
            "mf4_duration_s": w.mf4.duration() if w.mf4 else None,
            "offset_s": w.offset,
            "sync": w.sync_summary(),
            "frame": index,
            "frame_count": len(pack.frames) if pack is not None else 0,
            "frame_time_s": t,
            "mf4_time_s": (t + w.offset) if (t is not None and w.mf4 is not None) else None,
            "view": w.viewer.current_key(),
            "panels": docks,
            "playing": bool(w.viewer.btn_play.isChecked()),
            "playback_rate": w.viewer.playback_rate(),
            "selected_object": w.viewer.selected_id,
            "boxes_visible": bool(w.viewer.box_switch.isChecked()),
            "labels": w.viewer.combo_labels.currentData(),
            "ego_source": w.viewer.ego_source,
            "events_detected": len(w.events),
            "theme": w.theme_mode,
            "export": w.export_panel.export_status(),
        }

    # ----------------------------------------------------------------- files

    def open_path(self, p):
        target = self._path(p)
        if not target.exists():
            raise ValueError(f"not found: {target}")
        if target.is_dir():
            packs = sorted(target.glob("*.pack"))
            if not packs:
                raise ValueError(f"no .pack files in {target}")
            result = self.open_pack({"path": str(packs[0])})
            result["packs_in_folder"] = [str(path) for path in packs]
            mf4s = sorted(
                path for path in target.iterdir()
                if path.suffix.lower() in (".mf4", ".mdf")
            )
            result["mf4_in_folder"] = [str(path) for path in mf4s]
            return result
        suffix = target.suffix.lower()
        if suffix == ".pack":
            return self.open_pack({"path": str(target)})
        if suffix in (".mf4", ".mdf", ".dat"):
            return self.open_mf4({"path": str(target)})
        raise ValueError(f"unsupported file type: {suffix or 'none'}")

    def open_pack(self, p):
        target = self._path(p)
        if not target.is_file():
            raise ValueError(f"not a file: {target}")
        if self.w.worker is not None:
            raise ValueError("a pack is already loading; poll state.busy")
        self.w.load_pack(str(target))
        return {"started": "pack", "path": str(target)}

    def open_mf4(self, p):
        target = self._path(p)
        if not target.is_file():
            raise ValueError(f"not a file: {target}")
        if self.w.mf4_worker is not None:
            raise ValueError("an MF4 is already loading; poll state.busy")
        self.w.load_mf4(str(target))
        return {"started": "mf4", "path": str(target)}

    def session_save(self, p):
        self._pack()
        return {"saved": self.w.save_view(str(self._path(p)))}

    def session_load(self, p):
        return {"result": self.w.load_view(str(self._path(p)))}

    def compare_open(self, p):
        self._pack()
        self.w.load_compare_pack(str(self._path(p)))
        return {"started": "compare", "path": str(self._path(p))}

    # ------------------------------------------------------------- pack data

    def pack_frames(self, p):
        pack = self._pack()
        try:
            start = max(0, int(p.get("start", 0)))
            limit = max(1, min(1000, int(p.get("limit", 200))))
        except (TypeError, ValueError):
            start, limit = 0, 200
        stop = min(len(pack.frames), start + limit)
        times = pack.frame_times()
        return {
            "start": start, "count": stop - start, "total": len(pack.frames),
            "frames": [
                {**pack.frames[i].to_dict(), "time_s": times[i]}
                for i in range(start, stop)
            ],
        }

    def pack_series(self, p):
        pack = self._pack()
        times = pack.frame_times()
        n = len(pack.frames)
        start = max(0, int(p.get("start", 0) or 0))
        stop = min(n - 1, int(p.get("stop", n - 1) if p.get("stop") is not None else n - 1))
        step = max(1, int(p.get("step", 1) or 1))
        fields = p.get("fields")
        rows = []
        for index in range(start, stop + 1, step):
            ego = pack.ego_at(index) or {}
            if fields:
                ego = {k: ego.get(k) for k in fields}
            rows.append({"frame": index, "time_s": times[index], **ego})
        return {"count": len(rows), "rows": rows}

    def pack_flags(self, p):
        from ..align import pack_event_windows

        pack = self._pack()
        return {
            kind: [{"start_s": a, "end_s": b, "frames": c} for a, b, c in pack_event_windows(pack, kind)]
            for kind in ("AEB", "FCW")
        }

    def frame_get(self, p):
        pack = self._pack()
        index = self._frame(p)
        times = pack.frame_times()
        t = times[index] if 0 <= index < len(times) else None
        return {
            **pack.frame(index).to_dict(),
            "time_s": t,
            "mf4_time_s": (t + self.w.offset) if (t is not None and self.w.mf4) else None,
            "active_events": pack.events_at(index),
        }

    def frame_events(self, p):
        pack = self._pack()
        index = self._frame(p)
        return {"frame": index, "active": pack.events_at(index), "counts": pack.event_counts()}

    def frame_channels(self, p):
        pack = self._pack()
        index = self._frame(p)
        out = {}
        for name in pack.channels_at(index):
            try:
                out[name] = pack.decode_channel(index, name)
            except Exception:  # noqa: BLE001
                out[name] = {"error": "could not decode"}
        return out

    def frame_image(self, p):
        pack = self._pack()
        index = self._frame(p)
        frame = pack.frame(index)
        if frame.image is None:
            raise ValueError(f"frame {index} has no camera image")
        return {
            "frame": index,
            "bytes": frame.image.length,
            "encoding": "jpeg-base64",
            "data": base64.b64encode(frame.image.payload).decode("ascii"),
        }

    def frame_synced(self, p):
        from ..export_extras import collect_frame_table

        pack = self._pack()
        rows = collect_frame_table(pack, [self._frame(p)], self.w.offset, self.w.mf4)
        return rows[0] if rows else {}

    # -------------------------------------------------------------------- MF4

    def mf4_info(self, p):
        mf4 = self._mf4()
        start = mf4.start_time
        if callable(start):
            start = start()
        return {
            "path": str(mf4.path),
            "duration_s": mf4.duration(),
            "signals": len(mf4.signal_names()),
            "start_time": start.isoformat() if start else None,
            "offset_s": self.w.offset,
            "summary": mf4.summary(),
        }

    def mf4_signals(self, p):
        mf4 = self._mf4()
        names = mf4.signal_names(str(p.get("query") or ""))
        limit = max(1, min(10000, int(p.get("limit", 500) or 500)))
        return {"total": len(names), "signals": names[:limit]}

    def _mf4_time(self, p) -> float:
        if p.get("time_s") is not None:
            return float(p["time_s"])
        pack = self._pack()
        times = pack.frame_times()
        index = self._frame(p)
        t = times[index]
        if t is None:
            raise ValueError(f"frame {index} has no timestamp")
        return float(t) + float(self.w.offset)

    def mf4_values(self, p):
        mf4 = self._mf4()
        names = p.get("signals") or []
        if isinstance(names, str):
            names = [names]
        at = self._mf4_time(p)
        return {"time_s": at, "values": {n: mf4.value_at(n, at) for n in names}}

    def mf4_series(self, p):
        import numpy as np

        mf4 = self._mf4()
        name = str(p.get("signal") or "")
        if not name:
            raise ValueError("'signal' is required")
        ts, values = mf4.signal(name)
        if ts is None:
            raise ValueError(f"unknown signal: {name}")
        ts = np.asarray(ts, dtype=float)
        values = np.asarray(values)
        lo = float(p.get("start", ts[0] if len(ts) else 0.0))
        hi = float(p.get("end", ts[-1] if len(ts) else 0.0))
        mask = (ts >= lo) & (ts <= hi)
        ts, values = ts[mask], values[mask]
        limit = max(10, int(p.get("max_points", 2000) or 2000))
        if len(ts) > limit:
            idx = np.linspace(0, len(ts) - 1, limit).astype(int)
            ts, values = ts[idx], values[idx]
        out_values = [v.item() if hasattr(v, "item") else str(v) for v in values]
        return {"signal": name, "unit": mf4.unit(name), "count": int(len(ts)),
                "time_s": ts.tolist(), "values": out_values}

    def mf4_objects(self, p):
        return [box.to_dict() for box in self._mf4().objects_at(self._mf4_time(p))]

    def events_list(self, p):
        from ..align import match_events

        w = self.w
        if w.mf4 is None:
            return []
        try:
            return match_events(w.pack, w.mf4, w.offset, events=w.events or None)
        except Exception:  # noqa: BLE001
            return [e.to_dict() for e in w.events]

    def events_detect(self, p):
        self._mf4()
        kinds = p.get("kinds") or ["AEB", "FCW", "LDW"]
        self.w.detect_events([str(k).upper() for k in kinds])
        return self.events_list(p)

    # ---------------------------------------------------------------- sync

    def sync_status(self, p):
        result = dict(self.w.sync_result or {})
        result.pop("curve", None)
        return {"summary": self.w.sync_summary(), "result": result}

    def sync_auto(self, p):
        self._pack()
        self._mf4()
        self.w._auto_align_result(quiet=True)
        return self.sync_status(p)

    def sync_set_offset(self, p):
        self._mf4()
        try:
            offset = float(p.get("offset"))
        except (TypeError, ValueError) as exc:
            raise ValueError("'offset' must be a number of seconds") from exc
        spin = self.w.events_panel.spin_offset
        if not (spin.minimum() <= offset <= spin.maximum()):
            spin.setRange(min(spin.minimum(), offset), max(spin.maximum(), offset))
        spin.blockSignals(True)
        spin.setValue(offset)
        spin.blockSignals(False)
        self.w.set_offset(offset)
        return self.w.sync_summary()

    def sync_align_frame(self, p):
        self._mf4()
        if "frame" in p:
            self.w._jump_to_frame(self._frame(p))
        self.w.align_to_frame(float(p.get("mf4_time")))
        return self.w.sync_summary()

    # ----------------------------------------------------------- navigation

    def frame_set(self, p):
        self._pack()
        self.w._jump_to_frame(self._frame(p))
        return {"frame": self.w.viewer.frame_index}

    def time_set(self, p):
        self._pack()
        t = float(p.get("time_s"))
        if str(p.get("clock") or "pack").lower() == "mf4":
            t -= float(self.w.offset)
        self.w.viewer._seek_time(t)
        self.w.left.select_frame(self.w.viewer.frame_index)
        return {"frame": self.w.viewer.frame_index}

    def event_goto(self, p):
        events = [e for e in self.events_list(p) if e.get("kind") == str(p.get("kind", "")).upper()]
        if not events:
            raise ValueError(f"no {p.get('kind')} event detected")
        index = max(0, min(len(events) - 1, int(p.get("index", 0) or 0)))
        frame = events[index].get("frame")
        if frame is None:
            raise ValueError("the event lies outside the pack")
        self.w._jump_to_frame(int(frame))
        return {"frame": self.w.viewer.frame_index, "event": events[index]}

    def play(self, p):
        self._pack()
        if p.get("rate") is not None:
            self.w.viewer.set_playback_rate(p["rate"])
        self.w.viewer.btn_play.setChecked(True)
        return {"playing": True, "rate": self.w.viewer.playback_rate()}

    def pause(self, p):
        self.w.viewer.btn_play.setChecked(False)
        return {"playing": False, "frame": self.w.viewer.frame_index}

    # ----------------------------------------------------------------- view

    def view_show(self, p):
        key = str(p.get("view") or "camera").lower()
        if key not in VIEW_KEYS:
            raise ValueError(f"unknown view '{key}'; use one of {', '.join(VIEW_KEYS)}")
        self.w.viewer.show_key(key)
        if key in ("can", "message"):
            return {"view": key, "where": "Browser panel"}
        return {"view": self.w.viewer.current_key()}

    def panel_show(self, p):
        key = PANEL_KEYS.get(str(p.get("panel") or "").lower())
        if key is None:
            raise ValueError("panel must be browser, mf4, agent or workbench")
        self.w._set_panel_visible(key, bool(p.get("visible", True)))
        return self.state(p)["panels"]

    def mf4_page(self, p):
        page = str(p.get("page") or "events").lower()
        if page not in MF4_PAGES:
            raise ValueError(f"page must be one of {', '.join(MF4_PAGES)}")
        self.w._show_mf4_page(page)
        return {"page": page}

    def plots_show(self, p):
        names = p.get("signals") or []
        if isinstance(names, str):
            names = [names]
        self.w._show_plot_page(list(names))
        return {"plotted": list(names)}

    def objects_select(self, p):
        uid = p.get("uid")
        self.w.viewer._select_object(None if uid is None else int(uid))
        return {"selected": self.w.viewer.selected_id}

    def objects_visibility(self, p):
        visible = bool(p.get("visible", True))
        if p.get("uid") is None:
            self.w.viewer.set_boxes_visible(visible)
            return {"boxes_visible": visible}
        uid = int(p["uid"])
        return {"result": self.w._agent_action("show_object" if visible else "hide_object", uid)}

    def labels_mode(self, p):
        combo = self.w.viewer.combo_labels
        index = combo.findData(str(p.get("mode") or "all"))
        if index < 0:
            raise ValueError("mode must be all, nearest or selected")
        combo.setCurrentIndex(index)
        return {"labels": combo.currentData()}

    def ego_source(self, p):
        combo = self.w.viewer.combo_ego
        source = str(p.get("source") or "pack").lower()
        if source == "mf4" and self.w.mf4 is None:
            raise ValueError("the MF4 ego source needs a loaded MF4")
        index = combo.findData(source)
        if index < 0:
            raise ValueError("source must be pack or mf4")
        combo.setCurrentIndex(index)
        return {"ego_source": self.w.viewer.ego_source}

    # --------------------------------------------------------------- saving

    def export_presets(self, p):
        from .. import export as exporter

        return {
            "presets": exporter.preset_info(),
            "groups": exporter.available_channels(),
            "root": str(self.w.export_panel.dest_root),
        }

    def _groups(self, p) -> list[str]:
        from .. import export as exporter

        groups = p.get("groups")
        if groups:
            groups = [str(g) for g in groups]
        else:
            groups = exporter.preset_channels(str(p.get("preset") or "review"))
        if not groups:
            raise ValueError("choose a preset or a list of groups (see export.presets)")
        unknown = [g for g in groups if g not in exporter.CHANNELS]
        if unknown:
            raise ValueError(f"unknown groups: {unknown}")
        if self.w.mf4 is None:
            groups = [g for g in groups if not g.startswith("mf4_")]
        return groups

    def _frames(self, p) -> list[int]:
        pack = self._pack()
        n = len(pack.frames)
        spec = p.get("frames", "all")
        if spec in (None, "all"):
            return list(range(n))
        if spec == "current":
            return [self.w.viewer.frame_index]
        if isinstance(spec, (list, tuple)) and len(spec) == 2 and all(
            isinstance(x, int) for x in spec
        ) and not p.get("frames_is_list"):
            a, b = sorted(int(x) for x in spec)
            return list(range(max(0, a), min(n - 1, b) + 1))
        if isinstance(spec, (list, tuple)):
            return sorted({int(x) for x in spec if 0 <= int(x) < n})
        raise ValueError("frames must be 'all', 'current', [first, last] or a list")

    def export_estimate(self, p):
        from .. import export as exporter

        return exporter.estimate_export_size(
            self._pack(), self._groups(p), self._frames(p),
            mf4=self.w.mf4, offset=self.w.offset,
        )

    def export_run(self, p):
        self._pack()
        folder = self.w.export_panel.start_export(
            self._groups(p), self._frames(p),
            root=p.get("root"), label=str(p.get("label") or ""),
        )
        return {"started": True, "folder": str(folder)}

    def report_html(self, p):
        from ..report import export_html_report

        pack = self._pack()
        path = self._path(p)
        if not self.w.events and self.w.mf4 is not None:
            self.w.detect_events(["AEB", "FCW", "LDW"])
        return export_html_report(
            pack, self.w.mf4, self.w.events, path,
            offset=self.w.offset, reviews=self.w.reviews,
        )

    # ------------------------------------------------------------- analysis

    @staticmethod
    def _clean_summary(summary: dict) -> dict:
        out = dict(summary)
        out.pop("events", None)
        return out

    def _summary_current(self, p):
        from .. import kpi

        return kpi.run_summary(self._pack(), self.w.mf4, sync=self.w.sync_result)

    def analysis_events(self, p):
        from .. import kpi

        return kpi.event_kpis(self._pack(), self._mf4(), self.w.offset, p.get("criteria"))

    def analysis_lanes(self, p):
        from .. import kpi

        criteria = {}
        if p.get("ego_half_width_m") is not None:
            criteria["ego_half_width_m"] = float(p["ego_half_width_m"])
        cached = self.w.analysis_panel.lanes_result
        if cached is not None and not criteria and self.w.analysis_panel.pack is self.w.pack:
            result = dict(cached)
        else:
            # every second frame keeps the call short on the GUI thread; the
            # Analysis panel computes every frame in the background
            result = kpi.lane_review(self._pack(), self.w.mf4, self.w.offset, criteria,
                                     step=int(p.get("step", 2) or 2))
        if not p.get("series"):
            result.pop("series", None)
        return result

    def analysis_signs(self, p):
        from ..signs import traffic_sign_review

        pack = self._pack()
        if p.get("frame") is not None:
            signs = pack.signs_at(int(p["frame"]))
            return {"frame": int(p["frame"]), "signs": [
                {k: v for k, v in s.items() if k != "norm_rect"} for s in signs]}
        cached = self.w.analysis_panel.signs_result
        if cached is not None and self.w.analysis_panel.pack is pack:
            return dict(cached)
        return traffic_sign_review(pack)

    def analysis_compare(self, p):
        self._pack()
        self.w._set_panel_visible("analysis", True)
        self.w.analysis_panel.compare_with(str(self._path(p)), p.get("mf4"))
        return {"started": True}

    def analysis_compare_status(self, p):
        result = self.w.analysis_panel.compare_result
        if not result:
            return {"ready": False}
        from .. import kpi

        return {"ready": True, "a": result["a"].get("run"), "b": result["b"].get("run"),
                "rows": kpi.compare_summaries(result["a"], result["b"])}

    def _pairs(self, p):
        from ..event_extract import pair_selection

        panel = self.w.analysis_panel
        self.w._set_panel_visible("analysis", True)
        panel.tabs.setCurrentWidget(panel.batch_tab)
        if p.get("paths"):
            paths = [str(Path(x)) for x in p["paths"]]
            missing = [x for x in paths if not Path(x).is_file()]
            if missing:
                raise ValueError(f"not found: {missing[:3]}")
            if p.get("folder"):
                panel.batch_tab.load_folder(str(self._path(p, "folder")))
                panel.batch_tab.set_selection(paths)
            return pair_selection(paths)
        folder = str(self._path(p, "folder"))
        panel.batch_tab.load_folder(folder)
        return panel.batch_tab.selected_pairs()

    def analysis_files(self, p):
        from ..event_extract import scan_folder

        return {"files": scan_folder(str(self._path(p, "folder")))}

    def analysis_batch(self, p):
        pairs = self._pairs(p)
        self.w.analysis_panel.run_batch(pairs)
        return {"started": True, "runs": len(pairs)}

    def analysis_extract(self, p):
        pairs = self._pairs(p)
        options = {
            "kinds": [str(k).upper() for k in (p.get("kinds") or ["AEB", "FCW", "LDW"])],
            "camera_flags": bool(p.get("camera_flags", True)),
            "ground_truth": bool(p.get("ground_truth", False)),
            "context_s": [float(x) for x in (p.get("context_s") or [])],
        }
        folder = self.w.analysis_panel.extract_events(pairs, options, p.get("out"))
        return {"started": True, "runs": len(pairs), "folder": folder}

    def analysis_batch_status(self, p):
        panel = self.w.analysis_panel
        extract = panel.extract_result or {}
        return {
            "running": panel.batch_running(),
            "progress": getattr(panel, "batch_progress", None),
            "rows": [self._clean_summary(r) for r in panel.batch_rows],
            "extract": {
                "folder": extract.get("folder"),
                "events": extract.get("events"),
                "runs": extract.get("runs"),
                "rows": (extract.get("rows") or [])[: int(p.get("limit", 200) or 200)],
            } if extract else None,
        }

    # --------------------------------------------------------------- legacy

    def legacy_action(self, p):
        action = str(p.get("action") or "")
        if not action:
            raise ValueError("action needs an 'action' field")
        return self.w._agent_action(action, p.get("value"))
