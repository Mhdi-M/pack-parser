"""Entry point for the packaged desktop app (double-click target).

`Pack Parser --selftest [file.mf4]` writes a report next to the temp folder,
which is how a frozen build is verified without a console.
`Pack Parser --bench file.pack [--log report.txt]` measures the real viewer
loop from the packaged executable and writes a timestamped log.
"""

from __future__ import annotations

import os
import sys
import tempfile
import traceback
from pathlib import Path


def _fatal(exc_type, exc, tb) -> None:
    text = "".join(traceback.format_exception(exc_type, exc, tb))
    print(text, file=sys.stderr)
    try:
        from PySide6.QtWidgets import QApplication, QMessageBox

        app = QApplication.instance() or QApplication([])
        QMessageBox.critical(None, "Pack Parser could not start", text[-3000:])
    except Exception:  # noqa: BLE001
        pass


def _selftest(argv: list[str]) -> int:
    lines: list[str] = []
    ok = True
    try:
        import PySide6

        lines.append(f"PySide6 {PySide6.__version__}")
    except Exception as exc:  # noqa: BLE001
        ok = False
        lines.append(f"PySide6 import failed: {exc}")
    try:
        import asammdf

        lines.append(f"asammdf {asammdf.__version__}")
    except Exception as exc:  # noqa: BLE001
        ok = False
        lines.append(f"asammdf import failed: {exc}")
    try:
        from packparser import schema

        lines.append(f"schema ok: {schema.get_schema().message_count()} messages")
    except Exception as exc:  # noqa: BLE001
        ok = False
        lines.append(f"schema failed: {type(exc).__name__}: {exc}")
    try:
        from packparser.plot_data import PACK_METRICS
        from packparser.ui.plots_panel import PlotsPanel

        assert PlotsPanel is not None
        lines.append(f"plots ok: {len(PACK_METRICS)} pack metrics + MF4 channels")
    except Exception as exc:  # noqa: BLE001
        ok = False
        lines.append(f"plots failed: {type(exc).__name__}: {exc}")
    try:
        from packparser.code_link import CodeProject, connect_code  # noqa: F401
        from packparser.stop_distance import stop_target_distance  # noqa: F401

        assert CodeProject is not None and stop_target_distance is not None
        lines.append("code link + stop distance ok")
    except Exception as exc:  # noqa: BLE001
        ok = False
        lines.append(f"code link + stop distance failed: {type(exc).__name__}: {exc}")
    try:
        from packparser.paths import guide_path

        guide = guide_path()
        if guide.exists():
            lines.append(f"guide ok: {guide.name} ({guide.stat().st_size} bytes)")
        else:
            ok = False
            lines.append(f"guide failed: missing {guide}")
    except Exception as exc:  # noqa: BLE001
        ok = False
        lines.append(f"guide failed: {type(exc).__name__}: {exc}")
    pack_target = next((a for a in argv[1:] if a.lower().endswith(".pack")), None)
    if pack_target and Path(pack_target).exists():
        try:
            from packparser.pack import open_pack

            pack = open_pack(pack_target)
            boxes = pack.objects_at(0)
            sized = [box for box in boxes if box.pixel_size]
            lines.append(
                f"pack ok: {len(pack.frames)} frames, {len(boxes)} boxes "
                f"({len(sized)} with pixel size), {len(pack.lanes_at(0))} lanes, "
                f"{pack.ego_at(0).get('speed_kph', 0.0):.1f} kph"
            )
            counts = pack.event_counts()
            lines.append(
                f"events ok: AEB {counts.get('AEB', 0)} frames, "
                f"FCW {counts.get('FCW', 0)} frames"
            )
            stop = pack.stop_distance()
            if stop.get("found"):
                lines.append(
                    f"stop ok: frame {stop.get('stop_frame')}, "
                    f"{stop.get('stop_distance_cm')} cm edge / "
                    f"{stop.get('distance_cm')} cm centre, "
                    f"contact={bool(stop.get('likely_impact'))}"
                )
            else:
                lines.append(f"stop: {stop.get('reason', 'unavailable')}")
            if not boxes:
                ok = False
                lines.append("pack failed: no boxes decoded")
            channels = pack.channels_at(0)
            decoded = 0
            for name in channels:
                try:
                    if pack.decode_channel(0, name):
                        decoded += 1
                except Exception:  # noqa: BLE001
                    pass
            lines.append(
                f"can ok: {len(channels)} channels, {decoded} decoded, "
                f"speed {pack.ego_at(0).get('speed_kph', 0.0):.1f} kph, "
                f"yaw {pack.ego_at(0).get('yaw', 0.0):.3f} rad"
            )
            if decoded < 10:
                ok = False
                lines.append("can failed: too few channels decoded")
        except Exception as exc:  # noqa: BLE001
            ok = False
            lines.append(f"pack failed: {type(exc).__name__}: {exc}")
    target = next((a for a in argv[1:] if a.lower().endswith(".mf4")), None)
    if target and Path(target).exists():
        try:
            from packparser.mf4 import MdfRecording

            m = MdfRecording(Path(target))
            lines.append(f"mf4 ok: {len(m.signal_names())} channels, {m.duration():.1f} s")
            boxes = m.objects_at(min(1.0, m.duration()))
            lines.append(f"objects_at ok: {len(boxes)} boxes")
            events = m.detect_events(["AEB", "FCW", "LDW"])
            summary = ", ".join(
                f"{event.kind} {event.start:.2f}-{event.end:.2f}s "
                f"({event.samples} samples)"
                for event in events
            ) or "none"
            lines.append(f"mf4 events: {summary}")
            if len([e for e in events if e.kind == "AEB"]) > 3:
                ok = False
                lines.append("mf4 events failed: too many AEB windows")
            m.close()
        except Exception as exc:  # noqa: BLE001
            ok = False
            lines.append(f"mf4 failed: {type(exc).__name__}: {exc}")
    report = Path(os.environ.get("TEMP", tempfile.gettempdir())) / "pack-parser-selftest.txt"
    lines.append("RESULT: " + ("PASS" if ok else "FAIL"))
    report.write_text("\n".join(lines), encoding="utf-8")
    return 0 if ok else 1


def _bench(argv: list[str]) -> int:
    """Measure the viewer loop from the packaged GUI without opening a window."""
    import json
    import time

    pack_target = next((a for a in argv[1:] if a.lower().endswith(".pack")), None)
    log_path = None
    for index, arg in enumerate(argv):
        if arg == "--log" and index + 1 < len(argv):
            log_path = argv[index + 1]
            break
    report = Path(
        log_path or (Path(os.environ.get("TEMP", tempfile.gettempdir()))
                     / "pack-parser-bench.txt")
    )
    if not pack_target or not Path(pack_target).exists():
        report.write_text("RESULT: FAIL\nno .pack file given\n", encoding="utf-8")
        return 2
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    try:
        from PySide6.QtWidgets import QApplication

        from packparser.pack import open_pack
        from packparser.ui.viewer import Viewer

        app = QApplication.instance() or QApplication([])
        pack = open_pack(pack_target)
        viewer = Viewer()
        viewer.resize(1100, 700)
        viewer.set_pack(pack)
        viewer.set_context(None, 0.0)
        last = max(1, len(pack.frames) - 1)
        rows = []

        def measure(label: str, tab: int, left: str | None = None,
                    right: str | None = None, frames: int = 40) -> None:
            viewer.tabs.setCurrentIndex(tab)
            if left is not None and right is not None:
                viewer.split_view.set_pages(left, right)
            viewer.set_frame(0)
            started = time.perf_counter()
            for step in range(1, frames + 1):
                viewer.set_frame(step % last)
            elapsed = time.perf_counter() - started
            rows.append({
                "scenario": label,
                "frames": frames,
                "ms_per_frame": round(elapsed * 1000.0 / frames, 3),
            })

        measure("camera", 0)
        measure("bev", 3)
        measure("split camera + plots", 12, "camera", "plots")
        measure("split camera + camera", 12, "camera", "camera")
        lines = [
            "Pack Parser GUI benchmark",
            f"pack: {pack_target}",
            f"frames: {len(pack.frames)}",
            f"python: {sys.version.split()[0]}",
            json.dumps(rows, indent=2),
            "RESULT: PASS",
        ]
        report.parent.mkdir(parents=True, exist_ok=True)
        report.write_text("\n".join(lines), encoding="utf-8")
        print("\n".join(lines))
        return 0
    except Exception as exc:  # noqa: BLE001
        report.write_text(
            f"RESULT: FAIL\n{type(exc).__name__}: {exc}\n",
            encoding="utf-8",
        )
        return 1


def main() -> int:
    sys.excepthook = _fatal
    import multiprocessing

    # The pack scan runs in worker processes; a frozen Windows app must call
    # this before any ProcessPoolExecutor is created.
    multiprocessing.freeze_support()
    if "--selftest" in sys.argv:
        return _selftest(sys.argv)
    if "--bench" in sys.argv:
        return _bench(sys.argv)
    from packparser.ui.app import main as run

    args = [a for a in sys.argv[1:] if not a.startswith("-")]
    return run(args[0] if args else None)


if __name__ == "__main__":
    raise SystemExit(main())
