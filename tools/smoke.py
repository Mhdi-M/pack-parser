#!/usr/bin/env python3
"""Portable smoke checks for pack-parser.

Run from any directory after installing the project:

    python tools/smoke.py
    python tools/smoke.py --mode core
    python tools/smoke.py --mode ui --pack C:\\data\\drive.pack --mf4 C:\\data\\drive.MF4

The default ``all`` mode exercises the pack and MF4 extractors, the core feature
modules, local code evidence, a fake GitLab server, the plots tab, the agent tool
bridge and the MCP tool server.  It uses small synthetic recordings and a
temporary git repository, so it works on a fresh clone without private
recordings or network access.  Passing ``--pack``/``--mf4`` adds an optional
integration pass over real data.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
# Reuse the deterministic fake recordings from the test suite instead of
# duplicating them in this script.
TESTS = ROOT / "tests"
if str(TESTS) not in sys.path:
    sys.path.insert(0, str(TESTS))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("PACK_PARSER_NO_RESTORE", "1")


def _fake_recording():
    from test_new_features import FakeMF4, FakePack, make_event

    times = [round(i * 0.2, 3) for i in range(20)]
    pack = FakePack(
        times=times,
        speeds=[40.0 + 20.0 * math.sin(t / 3.0) for t in times],
    )
    pack.frames = [None] * len(times)
    event = make_event(start=1.0, end=1.2)
    decision = "sm_req_safety_decision.intervention_decision"
    mf4_times = [round(i * 0.2, 3) for i in range(51)]
    mf4 = FakeMF4(
        {
            decision: (mf4_times, [0.0] + [1.0] * (len(mf4_times) - 1)),
            "sig.a": (mf4_times, list(mf4_times)),
            "sm_req_ego_motion.velocity.x.value": (
                mf4_times,
                [
                    (40.0 + 20.0 * math.sin((t - 1.0) / 3.0)) / 3.6
                    for t in mf4_times
                ],
            ),
        }
    )
    mf4._events = [event]
    mf4._duration = mf4_times[-1]
    return pack, mf4, event


def check_core() -> None:
    from packparser.align import auto_align
    from packparser.compare import compare_packs
    from packparser.derived import derived_series
    from packparser.explain import explain_event
    from packparser.joined import join_table
    from packparser.plot_data import finite_series, pack_metric_series
    from packparser.session import Session, save_session, load_session
    from packparser.signal_tools import crossings, stats

    pack, mf4, event = _fake_recording()
    result = auto_align(pack, mf4)
    assert result["ok"], result
    print(f"core: auto_align offset={result['offset']:.3f}s")

    derived = derived_series(
        mf4, "a * 2", {"a": "sig.a"}, start=0.0, end=2.0, step=1.0
    )
    assert derived["samples"] == 3, derived
    assert crossings([0.0, 1.0, 2.0], [0.0, 2.0, 0.0], 1.0)
    assert stats([0.0, 1.0, 2.0], [1.0, 2.0, 3.0])["count"] == 3
    table = join_table(
        pack, mf4, offset=0.0, signals=["sig.a"], limit=20
    )
    assert table["rows"] and table["headers"][-1] == "sig.a", table
    comparison = compare_packs(pack, pack)
    assert comparison["a"]["frames"] == 20, comparison
    explanation = explain_event(pack, mf4, event, 0.0)
    assert explanation["kind"] == "AEB", explanation

    times, values = finite_series([0.0, 1.0, None], [1.0, math.nan, 2.0])
    assert times == [0.0], (times, values)
    metric = pack_metric_series(pack, "speed_kph", offset=3.0)
    assert metric[0][0] == 3.0 and len(metric[0]) == len(pack.frame_times())

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        session_path = root / "view.json"
        save_session(session_path, Session(pack=str(root / "fake.pack")))
        loaded = load_session(session_path)
        assert loaded.pack.endswith("fake.pack"), loaded
    print("core: derived/join/compare/explain/session/plot data OK")


def check_pack(pack_path: str | None = None) -> None:
    """Exercise the real container/parser on a synthetic and optional real pack."""
    from test_container import build_pack

    from packparser import export as exporter
    from packparser import open_pack

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        sample = root / "sample.pack"
        sample.write_bytes(build_pack())
        pack = open_pack(sample)
        assert len(pack.frames) == 2, len(pack.frames)
        assert pack.frames[0].image is not None, "frame 0 image missing"
        assert pack.frames[1].message is not None, "frame 1 message missing"
        names = {channel.name for channel in pack.channels()}
        assert "name" in names, names
        out = root / "out"
        manifest = exporter.export(pack, out, ["camera", "messages"])
        assert (out / "camera" / "frame_00000.jpg").exists()
        assert manifest["written"]["frames"] == 2, manifest
        print(
            f"pack: synthetic container -> {len(pack.frames)} frames, "
            f"{len(names)} channel(s), export OK"
        )

    if pack_path:
        real = open_pack(pack_path)
        names = {channel.name for channel in real.channels()}
        assert len(real.frames) > 0, "real pack has no frames"
        assert names, "real pack has no decoded channels"
        print(
            f"pack: real {real.path.name} -> {len(real.frames)} frames, "
            f"{len(names)} channel(s)"
        )


def check_mf4(mf4_path: str | None = None) -> None:
    """Exercise the MF4 extractor with the deterministic synthetic recording."""
    import asammdf  # noqa: F401 - fail clearly when the optional stack is absent

    from test_mf4 import build_mf4

    from packparser.mf4 import MdfRecording

    with tempfile.TemporaryDirectory() as tmp:
        sample = Path(tmp) / "sample.mf4"
        build_mf4(sample)
        recording = MdfRecording(sample)
        try:
            summary = recording.summary()
            assert summary["channels"] >= 15, summary
            assert recording.signal_names("aeb"), "AEB signal missing"
            boxes = recording.objects_at(1.5)
            assert boxes and boxes[0].object_id == 11, boxes
            ego = recording.ego_at(1.5)
            assert abs(ego["speed_mps"] - 5.0) < 0.01, ego
            events = recording.detect_events(["AEB"])
            assert len(events) == 1, events
            lanes = recording.lanes_at(1.5)
            assert {lane["side"] for lane in lanes} == {"left", "right"}, lanes
            print(
                f"mf4: synthetic recording -> {summary['channels']} signals, "
                f"{len(boxes)} object(s), {len(events)} event(s), lanes OK"
            )
        finally:
            recording.close()

    if mf4_path:
        recording = MdfRecording(mf4_path)
        try:
            names = recording.signal_names()
            assert names, "real MF4 has no signals"
            print(f"mf4: real {recording.path.name} -> {len(names)} signals")
        finally:
            recording.close()


def check_code() -> None:
    """Local git evidence and a fake GitLab server, no network or clone."""
    import subprocess
    import threading

    from test_gitlab_link import (
        COMMIT as GITLAB_COMMIT,
        FakeGitLab,
        FakeMF4 as GitLabMF4,
        TOKEN,
    )
    from http.server import ThreadingHTTPServer

    from packparser.code_link import connect_code
    from packparser.gitlab_link import connect_gitlab

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "repo"
        root.mkdir()
        subprocess.run(
            ["git", "-C", str(root), "init"], check=True, capture_output=True
        )
        subprocess.run(
            ["git", "-C", str(root), "config", "user.email", "smoke@example.invalid"],
            check=True,
        )
        subprocess.run(
            ["git", "-C", str(root), "config", "user.name", "Smoke"], check=True
        )
        (root / "aeb.c").write_text(
            "bool aeb_trigger(AebInput *in) {\n"
            "  if (in->ttc_s < 1.2 && in->aeb_enable) return true;\n"
            "  return false;\n"
            "}\n"
            "bool aeb_inhibit(AebInput *in) {\n"
            "  if (in->driver_brake > 0.2) return false;\n"
            "  return true;\n"
            "}\n",
            encoding="utf-8",
        )
        subprocess.run(["git", "-C", str(root), "add", "."], check=True)
        subprocess.run(
            ["git", "-C", str(root), "commit", "-m", "aeb"],
            check=True,
            capture_output=True,
        )
        local = connect_code(root)
        assert local.versions(), "local versions are empty"
        hits = local.search("aeb_trigger", kind="AEB")
        assert hits, "local search found no aeb_trigger"
        evidence = local.evidence("AEB", GitLabMF4(), 0.0, 2.0)
        assert evidence["thresholds"], evidence
        assert any(item["role"] == "inhibit" for item in evidence["conditions"]), evidence
        print(f"code: local {local.ref_label} -> {len(hits)} hit(s), "
              f"{len(evidence['conditions'])} condition(s)")

        server = ThreadingHTTPServer(("127.0.0.1", 0), FakeGitLab)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            base = f"http://127.0.0.1:{server.server_address[1]}"
            remote = connect_gitlab(
                base, TOKEN, "group/demo", "main", username="tester", timeout=5
            )
            assert remote.commit == GITLAB_COMMIT["short_id"], remote.commit
            assert remote.search("aeb_trigger", kind="AEB"), "GitLab search failed"
            remote_evidence = remote.evidence("AEB", GitLabMF4(), 0.0, 2.0)
            assert remote_evidence["mode"] == "gitlab", remote_evidence
            assert remote_evidence["conditions"], remote_evidence
            assert TOKEN not in json.dumps(remote_evidence, default=str)
            print(
                f"code: fake GitLab {remote.project_path}@{remote.ref_label} -> "
                f"{len(remote_evidence['conditions'])} condition(s), token not echoed"
            )
        finally:
            server.shutdown()
            server.server_close()


def _wait_plots(panel, timeout_ms: int = 6000) -> None:
    from PySide6.QtTest import QTest

    elapsed = 0
    while elapsed < timeout_ms:
        QTest.qWait(50)
        elapsed += 50
        if panel._timer.isActive() or panel.worker is not None:
            continue
        if panel.canvas.series:
            return
    raise AssertionError("plots tab produced no series")


def check_ui(pack_path: str | None = None, mf4_path: str | None = None) -> None:
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication

    from packparser.ui.app import MainWindow
    from packparser.ui.plots_panel import PlotsPanel

    app = QApplication.instance() or QApplication([])
    window = MainWindow()
    assert window.viewer.tabs.count() == 5, window.viewer.tabs.count()
    assert window.viewer.tabs.tabText(2) == "3D"
    assert window.viewer.tabs.tabText(3) == "Pack info"
    assert window.viewer.tabs.tabText(4) == "Odometry"
    assert [window.left.tabs.tabText(i) for i in range(window.left.tabs.count())] == [
        "Channels", "Frames", "MF4", "CAN", "Message"]
    assert window.viewer.view_pane.isVisible() is False
    assert window.viewer.current_key() == "camera"
    assert not hasattr(window.viewer, "view_toolbar")
    assert not hasattr(window.viewer, "toolbar_bar")
    assert not hasattr(window.viewer, "btn_logs")
    assert window.viewer.camera_views.isAncestorOf(
        window.viewer.view_buttons[window.viewer.bev]
    )
    assert window.viewer.timeline.minimumHeight() >= 120
    for page in (window.viewer.can_panel, window.viewer.tree):
        assert window._tab_actions[("left", page)].isCheckable()
    assert window.act_guide.text() == "Guide"
    assert not hasattr(window, "ipc_light")
    assert not hasattr(window, "ipc_light_top")
    assert "help" in window.api.methods and "export.run" in window.api.methods
    assert window.export_panel.step1_box.parent() is window.export_panel.step2_box.parent()
    assert window.mf4_workspace.tabs.count() == 6
    print("ui: camera view bar, View menu, sync chip, app API, Save data, Guide OK")

    pack, mf4, _event = _fake_recording()
    panel = PlotsPanel()
    panel.resize(1000, 640)
    panel.set_pack(pack)
    _wait_plots(panel)
    assert panel._checked_specs() == [("pack", "speed_kph")]
    assert panel.canvas.series[0]["values"] == pack.speeds
    panel.set_context(mf4, 0.0)
    for item in panel._items():
        spec = item.data(Qt.ItemDataRole.UserRole)
        if spec and spec[0] == "mf4":
            item.setCheckState(Qt.CheckState.Checked)
    _wait_plots(panel)
    labels = [entry["label"] for entry in panel.canvas.series]
    assert "sig.a" in labels, labels
    assert "sm_req_safety_decision.intervention_decision" in labels, labels
    panel.set_time(1.5)
    assert panel.canvas.playhead == 1.5
    panel.stop_plotting()
    panel.deleteLater()
    QTest.qWait(20)
    print("ui: plots tab loads pack metrics and MF4 signals")

    if pack_path:
        from packparser.pack import open_pack

        real = open_pack(pack_path)
        viewer = window.viewer
        viewer.resize(1200, 800)
        viewer.set_pack(real)
        assert viewer.track_index is not None
        assert viewer.objects.columnCount() == len(viewer.objects.COLUMNS) == 14
        viewer.set_frame(min(100, len(real.frames) - 1))
        assert viewer.timeline.times, "timeline has no frames"
        assert viewer.frame_box is not None and viewer.timeline is not None
        assert viewer.events_switch.text().endswith("ON")
        viewer.events_switch.setChecked(False)
        assert viewer.timeline.show_events is False
        viewer.events_switch.setChecked(True)
        target = min(10, len(real.frames) - 1)
        viewer.frame_spin.setValue(target)
        assert viewer.frame_index == target
        viewer.set_boxes_visible(False)
        assert viewer.box_switch.text().endswith("OFF")
        viewer.set_boxes_visible(True)
        assert viewer.box_switch.text().endswith("ON")
        _wait_plots(viewer.plots)
        print(
            f"ui: opened {real.path.name} "
            f"({len(real.frames)} frames, {len(viewer.plots.canvas.series)} plot series)"
        )
        if mf4_path:
            from packparser.mf4 import MdfRecording

            recording = MdfRecording(mf4_path)
            viewer.set_context(recording, 0.0)
            QTest.qWait(250)
            assert viewer.mf4 is recording
            print(f"ui: attached MF4 {recording.path.name}")
            recording.close()

    window.close()
    print("ui: MainWindow/Viewer integration OK")


def check_agent() -> None:
    from PySide6.QtWidgets import QApplication

    from packparser.ui.agent import AgentContext

    _app = QApplication.instance() or QApplication([])
    pack, mf4, event = _fake_recording()
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        pack.path = root / "fake.pack"
        pack.path.write_bytes(b"x")
        ctx = AgentContext()
        ctx.pack = pack
        ctx.mf4 = mf4
        ctx.offset = 0.0
        ctx.current_frame = 1
        applied: list[float] = []
        ctx.on_set_offset = applied.append

        result = json.loads(ctx.execute("auto_align", {"apply": True}))
        assert result["ok"], result
        assert applied, "offset was not applied through the UI callback"

        result = json.loads(
            ctx.execute(
                "derived_signal",
                {
                    "expression": "a * 2",
                    "variables": {"a": "sig.a"},
                    "start": 0,
                    "end": 2,
                    "step": 1,
                },
            )
        )
        assert result["samples"] == 3, result
        result = json.loads(
            ctx.execute("signal_crossings", {"name": "sig.a", "target": 6.1})
        )
        assert len(result["crossings"]) == 1, result
        result = json.loads(
            ctx.execute("join_signals", {"signals": ["sig.a"], "limit": 60})
        )
        assert result["headers"][-1] == "sig.a" and len(result["rows"]) == 20
        result = json.loads(ctx.execute("explain_event", {"kind": "AEB"}))
        assert result["kind"] == "AEB", result
        result = json.loads(
            ctx.execute(
                "review_event",
                {
                    "kind": "AEB",
                    "start": 1.0,
                    "end": 1.2,
                    "reviewed": True,
                    "note": "smoke",
                },
            )
        )
        assert result["reviewed"], result
        result = json.loads(ctx.execute("track_history", {"uid": 1, "frame": 2}))
        assert result["age_s"] is not None, result
        report = root / "report.html"
        result = json.loads(
            ctx.execute(
                "export_html_report", {"path": str(report), "max_images": 0}
            )
        )
        assert result["events"] == 1 and report.exists(), result
        view = root / "view.json"
        ctx.on_action = lambda action, value=None: f"{action}:{value}"
        assert "save_view" in ctx.execute("save_view", {"path": str(view)})
        assert "load_view" in ctx.execute("load_view", {"path": str(view)})
    print("agent: tools auto_align/derived/crossings/join/explain/review/report OK")


def check_mcp() -> None:
    from packparser.mcp_server import PackServer

    pack, mf4, _event = _fake_recording()
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        pack.path = root / "fake.pack"
        pack.path.write_bytes(b"x")
        server = PackServer()
        server.pack = pack
        server.mf4 = mf4
        server.offset = 0.0

        def call(name: str, args: dict) -> dict:
            return json.loads(server.call_tool(name, args)["content"][0]["text"])

        result = call("auto_align", {"apply": True})
        assert result["ok"], result
        result = call(
            "derived_signal",
            {
                "expression": "a * 2",
                "variables": {"a": "sig.a"},
                "start": 0,
                "end": 2,
                "step": 1,
            },
        )
        assert result["samples"] == 3, result
        result = call("signal_crossings", {"name": "sig.a", "target": 1.1})
        assert result["crossings"], result
        result = call("explain_event", {"kind": "AEB"})
        assert result["kind"] == "AEB", result
        result = call(
            "review_event",
            {
                "kind": "AEB",
                "start": 1.0,
                "end": 1.2,
                "reviewed": True,
                "note": "smoke",
            },
        )
        assert result["reviewed"], result
        report = root / "report.html"
        result = call(
            "export_html_report",
            {"out_path": str(report), "kinds": ["AEB"], "max_images": 0},
        )
        assert result["events"] == 1 and report.exists(), result
        view = root / "view.json"
        result = call("save_view", {"path": str(view)})
        assert Path(result["path"]).exists(), result
    print("mcp: tools auto_align/derived/crossings/explain/review/report OK")


def check_geometry() -> None:
    """Camera overlay: uniform 1/4 scale onto the valid 456 x 234 preview."""
    from packparser.objects import boxes_from_obstacles
    from packparser.pack import Pack

    class Fake:
        _source_size = None
        frames = [object()]

        def decode_channel(self, index, name):
            if name == "image":
                return {"width": 456, "height": 234, "step": 464}
            if name == "runtime_env":
                return {"crop_area": {"st_w": 0, "st_h": 0, "ed_w": 1824, "ed_h": 940}}
            return None

        preview_valid_size = Pack.preview_valid_size
        source_image_size = Pack.source_image_size

    fake = Fake()
    assert fake.preview_valid_size() == (456, 234)
    assert fake.source_image_size() == (1824.0, 936.0)
    box = boxes_from_obstacles({"obstacle": [{
        "id": 1, "type": 1,
        "img_info": {"rect": {"left": 800, "top": 400, "right": 1000, "bottom": 560}},
        "world_info": {"position": {"x": 20.0}, "length": 4, "width": 1.8, "height": 1.5},
    }]}, "vehicle_result", source_size=fake.source_image_size())[0]
    assert abs(box.norm_rect[0] * 456 - 200) < 1e-6
    assert abs(box.norm_rect[3] * 234 - 140) < 1e-6
    print("geometry: preview 456x234 of 464, source 1824x936, box = rect / 4 OK")


def check_access() -> None:
    """Agent access: loopback free, remote needs the token, HTTP works."""
    import json as _json

    from PySide6.QtWidgets import QApplication

    from packparser.ipc import IpcServer, _Client

    QApplication.instance() or QApplication([])
    server = IpcServer(lambda method, params: {"m": method}, token="t0k", network=True)
    assert server._call(_Client(remote=False), "state", {})[0]
    remote = _Client(remote=True)
    assert not server._call(remote, "state", {})[0]
    assert server._call(remote, "state", {}, token="t0k")[0]

    class Sock:
        data = b""

        def write(self, d):
            self.data += bytes(d)

        def flush(self):
            pass

        def disconnectFromHost(self):  # noqa: N802
            pass

    sock = Sock()
    client = _Client(remote=True)
    body = b'{"method": "state"}'
    crlf = bytes([13, 10])
    client.buffer = (b"POST /call HTTP/1.1" + crlf + b"Authorization: Bearer t0k" + crlf
                     + b"Content-Length: " + str(len(body)).encode() + crlf + crlf + body)
    server._read_http(sock, client)
    assert sock.data.startswith(b"HTTP/1.1 200"), sock.data[:40]
    payload = _json.loads(sock.data.split(crlf + crlf, 1)[1])
    assert payload["result"] == {"m": "state"}
    print("access: loopback free, remote 401 without token, HTTP POST /call with token OK")


def check_sync_rules() -> None:
    """Mismatch detection and speed evidence over wrong file clocks."""
    import math
    from datetime import datetime, timedelta, timezone

    from packparser.align import auto_align

    pack, mf4, _event = _fake_recording()
    result = auto_align(pack, mf4)
    assert result["ok"], result
    # unrelated files: pack recorded 5 minutes after a short MF4
    class P:
        path = Path("ADAS_20260910-110500_000_0.pack")

        def __init__(self, inner):
            self.inner = inner

        def __getattr__(self, name):
            return getattr(self.inner, name)

    zone = timezone(timedelta(hours=3, minutes=30))
    mf4.start_time = datetime(2026, 9, 10, 11, 0, 0, tzinfo=zone)
    ts = mf4._signals["sm_req_ego_motion.velocity.x.value"][0]
    mf4._signals["sm_req_ego_motion.velocity.x.value"] = (ts, [min(60.0, 3.0 * t) / 3.6 for t in ts])
    result = auto_align(P(pack), mf4)
    assert result.get("mismatch") and not result["ok"], result
    _ = math
    print("sync: unrelated files reported as mismatch OK")


def check_exports_extra() -> None:
    """New save groups: synced timeline, summary and MDF."""
    import tempfile

    from packparser import export as exporter
    from packparser.export_extras import SYNCED_FIELDS

    for preset in ("review", "analysis", "asammdf", "complete"):
        assert exporter.preset_channels(preset), preset
    pack, mf4, _event = _fake_recording()
    print("exports: presets review/analysis/asammdf/complete registered; synced columns",
          len(SYNCED_FIELDS))
    _ = (pack, mf4, tempfile)


def check_analysis() -> None:
    """KPI engine, ground-truth projection and the Analysis panel."""
    import tempfile
    from types import SimpleNamespace

    from PySide6.QtWidgets import QApplication

    from packparser import kpi
    from packparser.channels import ground_truth_boxes
    from packparser.ui.analysis_panel import AnalysisPanel

    QApplication.instance() or QApplication([])
    rows = kpi.compare_summaries({"aeb_speed_kph": 40.0}, {"aeb_speed_kph": 20.0})
    assert {r["key"]: r for r in rows}["aeb_speed_kph"]["delta"] == -20.0
    with tempfile.TemporaryDirectory() as root:
        run = Path(root) / "run"
        run.mkdir()
        (run / "a.pack").write_bytes(b"")
        (run / "r.MF4").write_bytes(b"")
        pairs = kpi.find_pairs(root)
        assert len(pairs) == 1 and pairs[0][1] is not None
        kpi.write_batch_html([{"run": "x", "verdict": "pass"}], Path(root) / "b.html")
    # homography that maps ground (x, y) to pixels u = 900 - 100*y/x*10, v = 500 + 1000/x
    homography = (-0.0, -1000.0, 900.0, 0.0, 0.0, 500.0 + 1000.0, 0.0, 0.0, 1.0)
    obj = SimpleNamespace(dist_x=20.0, dist_y=0.0, width=1.8, object_id=7, label="Car #7")
    boxes = ground_truth_boxes([obj], homography)
    assert boxes and boxes[0]["id"] == 7, boxes
    from packparser.event_extract import FIELDS, pair_selection, results_html

    assert {"event_id", "frame", "aeb_active", "fcw_active", "ldw_active", "image"} <= set(FIELDS)
    assert pair_selection([]) == []
    assert "Event extraction" in results_html([], {"runs": [], "kinds": []})
    from packparser.sync import standstill_check, standstill_edges
    import numpy as np

    t = np.arange(0, 20, 0.04)
    v = np.where(t < 8, 30.0, np.where(t < 12, 0.0, 30.0))
    edges = standstill_edges(t, v)
    assert standstill_check(edges, edges, 0.0)["status"] == "confirmed"
    panel = AnalysisPanel()
    assert panel.tabs.count() == 5 and panel.tabs.tabText(2) == "Traffic signs"
    assert hasattr(panel.batch_tab, "files") and hasattr(panel.batch_tab, "btn_extract")
    panel.close()
    print("analysis: KPIs, standstill clue, event extraction, ground truth, Analysis panel OK")


def check_guide() -> None:
    from PySide6.QtWidgets import QApplication

    from packparser.ui.guide_content import SECTIONS
    from packparser.ui.guide_panel import GuideDialog

    QApplication.instance() or QApplication([])
    dialog = GuideDialog()
    assert dialog.contents.count() == len(SECTIONS) + 1
    for row in range(dialog.contents.count()):
        dialog.contents.setCurrentRow(row)
        assert dialog.browser.toPlainText().strip(), row
    dialog.search.setText("token")
    visible = [dialog.contents.item(i).text() for i in range(dialog.contents.count())
               if not dialog.contents.item(i).isHidden()]
    assert "Agent access" in visible, visible
    dialog.close()
    print(f"guide: {len(SECTIONS)} visual sections + full reference, search OK")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--mode",
        choices=("all", "pack", "mf4", "core", "code", "ui", "agent", "mcp",
                 "geometry", "access", "sync", "guide", "analysis"),
        default="all",
        help="which smoke checks to run (default: all)",
    )
    parser.add_argument("--pack", help="optional real .pack for the UI integration pass")
    parser.add_argument("--mf4", help="optional real MF4 for the UI integration pass")
    args = parser.parse_args(argv)

    try:
        if args.mode in ("all", "pack"):
            check_pack(args.pack)
        if args.mode in ("all", "mf4"):
            try:
                check_mf4(args.mf4)
            except ImportError as exc:
                if args.mode == "mf4":
                    raise
                print(f"mf4: SKIP ({exc})")
        if args.mode in ("all", "core"):
            check_core()
        if args.mode in ("all", "code"):
            check_code()
        if args.mode in ("all", "geometry"):
            check_geometry()
        if args.mode in ("all", "access"):
            check_access()
        if args.mode in ("all", "sync"):
            check_sync_rules()
            check_exports_extra()
        if args.mode in ("all", "guide"):
            check_guide()
        if args.mode in ("all", "analysis"):
            check_analysis()
        if args.mode in ("all", "ui"):
            try:
                check_ui(args.pack, args.mf4)
            except ImportError as exc:
                if args.mode == "ui":
                    raise
                print(f"ui: SKIP ({exc})")
        if args.mode in ("all", "agent"):
            try:
                check_agent()
            except ImportError as exc:
                if args.mode == "agent":
                    raise
                print(f"agent: SKIP ({exc})")
        if args.mode in ("all", "mcp"):
            check_mcp()
    except AssertionError as exc:
        print(f"SMOKE FAILED: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:  # noqa: BLE001
        print(f"SMOKE CRASHED: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    print("SMOKE OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
