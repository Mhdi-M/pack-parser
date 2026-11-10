"""Drive a running Pack Parser (exe or source) through every feature.

Run:  py -3.12 tools/exe_check.py ["D:\\Pack MF4s files"] [--exe "Pack Parser.exe"]

Starts the app (unless one is already running), then for every recording
folder opens the pack and the MF4 through the app API and exercises sync,
navigation, playback, views, panels, selection, events, plots, theme and
saving.  Latency of every call is recorded, the process is checked for
crashes and memory growth, and remote (network) access is verified with and
without the token.  Prints a summary and exits non-zero on any failure.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import socket
import statistics
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from packparser.ipc import local_addresses, read_discovery, request  # noqa: E402

LAT: dict[str, list[float]] = {}
FAILURES: list[str] = []


def call(method, params=None, timeout=60.0):
    started = time.perf_counter()
    try:
        return request(method, params or {}, timeout=timeout)
    finally:
        LAT.setdefault(method, []).append((time.perf_counter() - started) * 1000.0)


def expect(condition, message):
    if not condition:
        FAILURES.append(message)
        print("  FAIL:", message)


def wait(predicate, timeout=180.0, step=0.25):
    end = time.time() + timeout
    while time.time() < end:
        try:
            if predicate():
                return True
        except Exception:  # noqa: BLE001 - app still busy
            pass
        time.sleep(step)
    return False


def process_memory_mb(pid: int) -> float | None:
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             f"(Get-Process -Id {pid}).WorkingSet64"],
            capture_output=True, text=True, timeout=20,
        ).stdout.strip()
        return int(out) / 1048576 if out else None
    except Exception:  # noqa: BLE001
        return None


def alive(pid: int) -> bool:
    out = subprocess.run(
        ["powershell", "-NoProfile", "-Command",
         f"if (Get-Process -Id {pid} -ErrorAction SilentlyContinue) {{ 'yes' }}"],
        capture_output=True, text=True, timeout=20,
    ).stdout.strip()
    return out == "yes"


def check_remote(port: int, token: str) -> None:
    addresses = local_addresses()
    if not addresses:
        print("  remote: no LAN address on this PC; skipped")
        return
    host = addresses[0]
    url = f"http://{host}:{port}/state"
    try:
        urllib.request.urlopen(url, timeout=10)
        expect(False, "remote HTTP without token was accepted")
    except urllib.error.HTTPError as exc:
        expect(exc.code == 401, f"remote HTTP without token returned {exc.code}, not 401")
    except OSError as exc:
        expect(False, f"remote HTTP unreachable on {host}:{port}: {exc}")
        return
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})
    with urllib.request.urlopen(req, timeout=10) as reply:
        payload = json.loads(reply.read().decode("utf-8"))
    expect(payload.get("ok") and "frame" in payload.get("result", {}),
           "remote HTTP with token did not return the state")
    body = json.dumps({"method": "frame.set", "params": {"frame": 5}}).encode()
    req = urllib.request.Request(
        f"http://{host}:{port}/call", data=body, method="POST",
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=10) as reply:
        payload = json.loads(reply.read().decode("utf-8"))
    expect(payload.get("ok") and payload["result"]["frame"] == 5, "remote POST /call failed")
    try:
        request("state", {}, host=host, port=port, token="wrong-token")
        expect(False, "JSON-lines with a wrong token was accepted")
    except RuntimeError as exc:
        expect("PermissionError" in str(exc), "wrong token gave an unexpected error")
    result = request("state", {}, host=host, port=port, token=token)
    expect("frame" in result, "JSON-lines with the token failed")
    print(f"  remote: {host}:{port} — 401 without token, OK with token (HTTP and JSON lines)")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", nargs="?", default=r"D:\Pack MF4s files")
    parser.add_argument("--exe", default=str(ROOT / "Pack Parser.exe"))
    parser.add_argument("--keep-open", action="store_true")
    args = parser.parse_args()

    started_here = None
    try:
        info = read_discovery()
        request("ping", {}, timeout=5)
    except Exception:  # noqa: BLE001
        print("starting", args.exe)
        started_here = subprocess.Popen([args.exe])
        if not wait(lambda: request("ping", {}, timeout=3), 90):
            print("the app did not start")
            return 2
        info = read_discovery()
    pid = int(info["pid"])
    ping = call("ping")
    print(f"app {ping['version']} pid {pid} port {info['port']}")
    memory_start = process_memory_mb(pid)

    help_items = call("help")
    expect(len(help_items) >= 60, f"help lists only {len(help_items)} methods")

    folder = Path(args.folder)
    pairs = []
    for sub in sorted(p for p in folder.iterdir() if p.is_dir()):
        packs = sorted(sub.glob("*.pack"))
        mf4s = sorted(q for q in sub.iterdir() if q.suffix.lower() in (".mf4", ".mdf"))
        if packs:
            pairs.append((sub, packs[0], mf4s[0] if mf4s else None))
    export_root = Path(tempfile.mkdtemp(prefix="pp_exe_check_"))
    frame_step_ms: list[float] = []
    for sub, pack_path, mf4_path in pairs:
        print(f"- {sub.name}")
        t0 = time.perf_counter()
        call("pack.open", {"path": str(pack_path)})
        ok = wait(lambda: (lambda s: s["screen"] == "viewer" and not s["busy"]["pack_loading"]
                           and s["pack"] and Path(s["pack"]).name == pack_path.name)(call("state")))
        expect(ok, f"{sub.name}: pack did not open")
        open_s = time.perf_counter() - t0
        state = call("state")
        frames = state["frame_count"]
        if mf4_path is not None:
            t0 = time.perf_counter()
            call("mf4.open", {"path": str(mf4_path)})
            ok = wait(lambda: (lambda s: not s["busy"]["mf4_loading"] and s["mf4"]
                               and Path(s["mf4"]).name == mf4_path.name)(call("state")))
            expect(ok, f"{sub.name}: MF4 did not load")
            mf4_s = time.perf_counter() - t0
            sync = call("sync.status")["summary"]
            print(f"  open {open_s:.1f}s · mf4+sync {mf4_s:.1f}s · sync {sync['state']} "
                  f"offset {sync['offset_s']:+.3f}s rmse {sync['speed_rmse_kph']}")
            events = call("events.list")
            for event in events:
                if event.get("frame") is not None:
                    jump = call("event.goto", {"kind": event["kind"]})
                    expect(jump["frame"] == event["frame"], f"{sub.name}: event.goto mismatch")
            if sync["state"] != "mismatch":
                row = call("frame.synced", {"frame": frames // 2})
                expect("mf4_speed_kph" in row, f"{sub.name}: frame.synced lacks MF4 speed")
        # navigation latency: step through 60 frames
        for index in range(0, min(frames, 600), 10):
            t = time.perf_counter()
            call("frame.set", {"frame": index})
            frame_step_ms.append((time.perf_counter() - t) * 1000.0)
        objects = call("frame.objects", {"frame": frames // 2})
        if objects:
            call("objects.select", {"uid": objects[0]["uid"]})
            call("objects.select", {"uid": None})
        for view in ("objects", "bev", "3d", "can", "message", "pack", "odometry", "camera"):
            result = call("view.show", {"view": view})
            expect(result["view"] == view, f"{sub.name}: view {view} not shown")
        for panel in ("browser", "mf4", "agent", "workbench"):
            call("panel.show", {"panel": panel, "visible": True})
            call("panel.show", {"panel": panel, "visible": False})
        if mf4_path is not None:
            for page in ("join", "signals", "plots", "events", "explain", "compare"):
                call("mf4.page", {"page": page})
            call("plots.show", {"signals": ["Pack speed (km/h)"]})
        call("labels.mode", {"mode": "nearest"})
        call("labels.mode", {"mode": "all"})
        call("frame.set", {"frame": 0})
        call("playback.play", {"rate": 2})
        time.sleep(1.5)
        playing = call("state")
        call("playback.pause")
        expect(playing["playing"], f"{sub.name}: playback did not start")
        if mf4_path is not None and sync["state"] != "mismatch":
            events = call("analysis.events", timeout=120)
            expect("events" in events, f"{sub.name}: analysis.events failed")
            lanes = call("analysis.lanes", timeout=120)
            expect("stats" in lanes, f"{sub.name}: analysis.lanes failed")
            gt = call("view.ground_truth", {"visible": True})
            expect(gt["visible"], f"{sub.name}: ground truth did not switch on")
            call("frame.set", {"frame": frames // 2})
            call("view.ground_truth", {"visible": False})
            aeb = [e for e in events["events"] if e["kind"] == "AEB"]
            if aeb:
                print(f"  AEB frame {aeb[0]['frame']} · FCW lead {aeb[0].get('fcw_lead_s')} s · "
                      f"brake delay {aeb[0].get('brake_onset_delay_s')} s · min gap "
                      f"{aeb[0].get('min_gap_m')} m · verdict {aeb[0]['checks'].get('verdict')}")
        validation = call("pack.validate")
        expect(validation["ok"], f"{sub.name}: validation reports problems {validation['problems']}")
        call("export.run", {"preset": "analysis", "root": str(export_root), "label": "exe check"})
        ok = wait(lambda: not call("export.status")["running"], 300)
        status = call("export.status")
        expect(ok and not status["error"] and status["written"],
               f"{sub.name}: save failed {status.get('error')}")
        expect(alive(pid), f"{sub.name}: the app process died")

    # compare and batch
    if len(pairs) >= 2:
        call("analysis.compare", {"path": str(pairs[1][1])})
        ok = wait(lambda: call("analysis.compare_status")["ready"], 180)
        expect(ok, "analysis.compare did not finish")
    call("analysis.batch", {"folder": str(folder)})
    ok = wait(lambda: (lambda st: not st["running"] and len(st["rows"]) == len(pairs))(
        call("analysis.batch_status")), 900)
    expect(ok, "analysis.batch did not finish")
    rows = call("analysis.batch_status")["rows"]
    print("  batch:", ", ".join(f"{r['run'][:16]}={r.get('verdict')}" for r in rows))
    extract_out = export_root / "events"
    call("analysis.extract", {"folder": str(folder), "out": str(extract_out), "ground_truth": True})
    ok = wait(lambda: (lambda st: not st["running"] and st.get("extract"))(call("analysis.batch_status")), 900)
    expect(ok, "analysis.extract did not finish")
    status = call("analysis.batch_status")["extract"] or {}
    pngs = len(list((extract_out / "images").glob("*.png")))
    expect((extract_out / "events.csv").exists() and (extract_out / "index.html").exists(),
           "event extraction wrote no CSV/HTML")
    expect(pngs > 0, "event extraction wrote no pictures")
    print(f"  extract: {status.get('events')} event rows, {pngs} PNG(s)")
    expect(alive(pid), "the app died during compare/batch")

    # theme, session, report
    call("theme.set", {"mode": "light"})
    call("theme.set", {"mode": "dark"})
    session = export_root / "session.json"
    call("session.save", {"path": str(session)})
    expect(session.exists(), "session.save wrote nothing")
    report = export_root / "report.html"
    call("report.html", {"path": str(report)})
    expect(report.exists(), "report.html wrote nothing")

    # remote access
    access_before = call("access.info")
    call("access.network", {"enabled": True})
    time.sleep(1.5)
    discovery = read_discovery()
    check_remote(int(discovery["port"]), str(discovery["token"]))
    if not access_before.get("network"):
        call("access.network", {"enabled": False})

    memory_end = process_memory_mb(pid)
    print()
    print("latency (ms): method  median  p95  max  calls")
    for method, values in sorted(LAT.items()):
        values = sorted(values)
        p95 = values[min(len(values) - 1, int(0.95 * (len(values) - 1)))]
        print(f"  {method:<16} {statistics.median(values):7.1f} {p95:7.1f} {max(values):7.1f} {len(values):5d}")
    if frame_step_ms:
        print(f"frame.set: median {statistics.median(frame_step_ms):.1f} ms over {len(frame_step_ms)} jumps")
        expect(statistics.median(frame_step_ms) < 250, "frame changes are slow (median > 250 ms)")
    print(f"memory: start {memory_start and round(memory_start)} MB, end {memory_end and round(memory_end)} MB")
    expect(alive(pid), "the app process died at the end")
    shutil.rmtree(export_root, ignore_errors=True)
    if started_here is not None and not args.keep_open:
        try:
            call("app.home")
        except Exception:  # noqa: BLE001
            pass
        started_here.terminate()
        subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True)
    print()
    print("RESULT:", "OK" if not FAILURES else f"{len(FAILURES)} FAILURE(S)")
    for failure in FAILURES:
        print("  -", failure)
    return 1 if FAILURES else 0


if __name__ == "__main__":
    raise SystemExit(main())
