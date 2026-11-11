"""Validate every pack + MF4 pair in a folder and write a plain-text report.

Run:  py -3.12 tools/validate_recordings.py ["D:\\Pack MF4s files"] [--out REPORT.txt]

For each recording folder (one .pack, one .MF4) the tool checks:

1. Parser    — container/frame/timestamp/schema validation, direction flips.
2. Sync      — file-clock prior, speed-magnitude offset, residual, sharpness,
               uniqueness, agreement with a global search, mismatch handling,
               event timing (MF4 decisions vs pack camera flags).
3. Boxes     — preview geometry (valid width, ¼ scale), box size vs camera
               calibration (f·size/distance), box edges vs image edges.
4. Saving    — runs the save presets into a temporary folder and verifies the
               written files: columns, row counts, frame order, camera bytes,
               MDF time base, manifest sync record and summary.

The report replaces PACK_MF4_SYNC_REPORT.txt in the repository root.
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import math
import platform
import shutil
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

DEFAULT_FOLDER = Path(r"D:\Pack MF4s files")


def _median(values):
    values = sorted(v for v in values if v is not None and math.isfinite(v))
    if not values:
        return None
    mid = len(values) // 2
    return values[mid] if len(values) % 2 else 0.5 * (values[mid - 1] + values[mid])


def _pct(values, q):
    values = sorted(v for v in values if v is not None and math.isfinite(v))
    if not values:
        return None
    return values[min(len(values) - 1, int(round(q * (len(values) - 1))))]


# ---------------------------------------------------------------------------
# checks
# ---------------------------------------------------------------------------


def check_parser(pack) -> dict:
    report = pack.validation(deep=True)
    return {
        "ok": report.get("ok"),
        "frames": report.get("frames"),
        "fps": round(report.get("fps") or 0, 3),
        "duration_s": round(report.get("duration_s") or 0, 3),
        "problems": report.get("problems") or [],
        "warnings": report.get("warnings") or [],
        "direction_flips": len(report.get("direction_flips") or []),
        "channels": len(pack.channels()),
    }


def check_sync(pack, mf4) -> dict:
    import numpy as np

    from packparser.align import auto_align, frame_at_time, match_events, pack_event_windows

    started = time.perf_counter()
    result = auto_align(pack, mf4)
    elapsed = time.perf_counter() - started
    out = {
        "ok": result.get("ok"),
        "mismatch": bool(result.get("mismatch")),
        "quality": result.get("quality"),
        "offset": result.get("offset"),
        "prior": (result.get("prior") or {}).get("offset"),
        "prior_delta": result.get("prior_delta_s"),
        "rmse": result.get("speed_rmse_kph"),
        "sharpness": result.get("sharpness"),
        "unique": result.get("unique_ratio"),
        "global": result.get("global_offset"),
        "coverage": result.get("coverage"),
        "method": result.get("method"),
        "reason": result.get("reason"),
        "warnings": result.get("warnings") or [],
        "seconds": round(elapsed, 2),
        "events": [],
        "raw": result,
    }
    if result.get("ok"):
        offset = float(result["offset"])
        for event in match_events(pack, mf4, offset):
            runs = pack_event_windows(pack, event["kind"])
            lag = None
            if runs:
                lag = min((run[0] - event["pack_start"] for run in runs), key=abs)
            out["events"].append({
                "kind": event["kind"],
                "mf4_start": event["start"],
                "pack_time": event["pack_start"],
                "frame": event["frame"],
                "naive_25fps_frame": int(round(event["pack_start"] * 25.0)),
                "pack_flag_lag_s": None if lag is None else round(lag, 3),
            })
        # independent check: acceleration agreement and its lag at this offset
        from packparser.align import _mf4_motion_series, pack_motion_series

        pp = pack_motion_series(pack)
        mp, _ = _mf4_motion_series(mf4)
        if pp.get("accel_x") and mp.get("accel_x"):
            pt = np.array([t for t, _ in pp["accel_x"]])
            pv = np.array([v for _, v in pp["accel_x"]])
            mt = np.array([t for t, _ in mp["accel_x"]])
            mv = np.array([v for _, v in mp["accel_x"]])
            best = None
            for lag in np.arange(-0.6, 0.61, 0.02):
                x = pt + offset + lag
                ok = (x >= mt[0]) & (x <= mt[-1])
                if ok.sum() < 20:
                    continue
                c = float(np.corrcoef(pv[ok], np.interp(x[ok], mt, mv))[0, 1])
                if best is None or c > best[1]:
                    best = (float(lag), c)
            if best:
                out["accel_lag_s"] = round(best[0], 2)
                out["accel_corr"] = round(best[1], 3)
        _ = frame_at_time
    return out


def check_boxes(pack, step: int = 10) -> dict:
    import numpy as np
    from PIL import Image

    valid = pack.preview_valid_size()
    source = pack.source_image_size()
    camera = pack.decode_channel(0, "camera_default") or {}
    f = float(camera.get("focal_u") or 0.0)
    fv = float(camera.get("focal_v") or 0.0)
    width_ratio, height_ratio, shifts = [], [], []
    boxes = 0
    outside = 0
    for index in range(0, len(pack.frames), step):
        frame_boxes = pack.objects_at(index)
        boxes += len(frame_boxes)
        image = None
        for box in frame_boxes:
            if box.norm_rect is None:
                continue
            l, t, r, b = box.norm_rect
            if r < 0 or l > 1 or b < 0 or t > 1:
                outside += 1
            if box.rect and f and box.dist_x > 3 and box.width > 0.5 and "Vehicle" in (box.type_name or ""):
                left, top, right, bottom = box.rect
                width_ratio.append((right - left) / (f * box.width / box.dist_x))
                if box.height > 0.3:
                    height_ratio.append((bottom - top) / (fv * box.height / box.dist_x))
            if valid and (r - l) * valid[0] >= 40 and 0 <= l and r <= 1 and 0 <= t and b <= 1:
                if image is None:
                    data = pack.frame(index).image
                    if data is None:
                        break
                    gray = np.asarray(
                        Image.open(io.BytesIO(data.payload)).convert("L"), dtype=float
                    )[: valid[1], : valid[0]]
                    image = np.abs(np.diff(gray, axis=1))
                x0, x1 = l * valid[0], r * valid[0]
                ys = slice(int(t * valid[1]), int(b * valid[1]))
                scores = []
                for k in range(-6, 7):
                    a, c = int(round(x0)) + k, int(round(x1)) + k
                    if a < 2 or c > image.shape[1] - 2:
                        scores.append(-1)
                        continue
                    scores.append(image[ys, a - 1:a + 1].mean() + image[ys, c - 1:c + 1].mean())
                shifts.append(int(np.argmax(scores)) - 6)
    return {
        "shifts": list(shifts),
        "valid_preview": valid,
        "source_size": source,
        "boxes": boxes,
        "outside_image": outside,
        "width_ratio_median": _median(width_ratio),
        "width_ratio_p10_p90": (_pct(width_ratio, 0.1), _pct(width_ratio, 0.9)),
        "height_ratio_median": _median(height_ratio),
        "edge_boxes": len(shifts),
        "edge_shift_median_px": _median(shifts),
        "edge_shift_mean_px": (sum(shifts) / len(shifts)) if shifts else None,
        "edge_within_1px": (sum(1 for s in shifts if abs(s) <= 1) / len(shifts)) if shifts else None,
    }


def _rows(path: Path):
    with open(path, newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        return reader.fieldnames or [], list(reader)


def check_saving(pack, mf4, sync: dict, presets: list[str]) -> list[dict]:
    from packparser import export as exporter

    results = []
    frames = list(range(len(pack.frames)))
    offset = float(sync.get("offset") or 0.0) if (mf4 is not None and sync.get("ok")) else 0.0
    use_mf4 = mf4 if (mf4 is not None and sync.get("ok")) else None
    for preset in presets:
        groups = exporter.preset_channels(preset)
        if use_mf4 is None:
            groups = [g for g in groups if not g.startswith("mf4_")]
        temp = Path(tempfile.mkdtemp(prefix=f"pp_{preset}_"))
        problems: list[str] = []
        started = time.perf_counter()
        try:
            manifest = exporter.export(
                pack, temp, groups, frames, mf4=use_mf4, offset=offset,
                sync=sync if use_mf4 is not None else None, label=f"validation {preset}",
                context={"tool": "validate_recordings"},
            )
        except Exception as exc:  # noqa: BLE001
            results.append({"preset": preset, "ok": False, "problems": [f"export failed: {exc}"]})
            shutil.rmtree(temp, ignore_errors=True)
            continue
        elapsed = time.perf_counter() - started
        written = manifest.get("written") or {}
        if written.get("cancelled"):
            problems.append("export reports cancelled")
        for name in ("README.md", "manifest.json", "index.csv"):
            if not (temp / name).exists():
                problems.append(f"missing {name}")
        if use_mf4 is not None and (manifest.get("sync") or {}).get("applied_offset_s") != offset:
            problems.append("manifest sync record does not hold the applied offset")
        frame_count = len(frames)
        if "ego" in groups:
            fields, rows = _rows(temp / "ego" / "ego.csv")
            if fields != exporter.EGO_FIELDS:
                problems.append("ego.csv columns differ from the documented list")
            if len(rows) != frame_count:
                problems.append(f"ego.csv has {len(rows)} rows for {frame_count} frames")
        if "objects" in groups:
            fields, rows = _rows(temp / "objects" / "objects.csv")
            expected = sum(len(pack.objects_at(i)) for i in frames)
            if len(rows) != expected:
                problems.append(f"objects.csv rows {len(rows)} != decoded objects {expected}")
            order = [int(r["frame"]) for r in rows]
            if order != sorted(order):
                problems.append("objects.csv is not sorted by frame")
        if "synced" in groups:
            from packparser.export_extras import SYNCED_FIELDS

            fields, rows = _rows(temp / "synced" / "synced_timeline.csv")
            if fields != SYNCED_FIELDS:
                problems.append("synced_timeline.csv columns differ")
            if len(rows) != frame_count:
                problems.append(f"synced_timeline.csv rows {len(rows)} != {frame_count}")
            if use_mf4 is not None:
                diffs = [abs(float(r["speed_diff_kph"])) for r in rows if r["speed_diff_kph"]]
                if diffs and _median(diffs) > 1.5:
                    problems.append(f"median |pack-MF4 speed| {_median(diffs):.2f} km/h after sync")
        if "camera" in groups:
            images = sorted((temp / "camera").glob("*.jpg"))
            expected = sum(1 for i in frames if pack.frame(i).image is not None)
            if len(images) != expected:
                problems.append(f"camera jpg {len(images)} != frames with images {expected}")
            if images:
                index = int(images[len(images) // 2].stem.split("_")[1])
                if images[len(images) // 2].read_bytes() != pack.frame(index).image.payload:
                    problems.append("camera jpg bytes differ from the pack")
        if "mdf" in groups:
            files = list((temp / "mdf").glob("*.mf4"))
            if not files:
                problems.append("no MDF file written: " + json.dumps((manifest.get("extras") or {}).get("mdf")))
            else:
                from asammdf import MDF

                mdf = MDF(str(files[0]))
                signal = mdf.get("pack.time")
                expected0 = float(pack.frame_times()[0] or 0.0) + (offset if use_mf4 is not None else 0.0)
                if abs(float(signal.timestamps[0]) - expected0) > 1e-3:
                    problems.append("MDF time base is not pack time + offset")
                if len(mdf.channels_db) < 16:
                    problems.append("MDF has fewer channels than documented")
                mdf.close()
        if "summary" in groups:
            summary = json.loads((temp / "summary" / "recording_summary.json").read_text(encoding="utf-8"))
            if (summary.get("validation") or {}).get("frames") != len(pack.frames):
                problems.append("summary validation frame count differs")
        if "mf4_signals" in groups and use_mf4 is not None:
            fields, _rows_unused = ["?"], None
            path = temp / "mf4_signals" / "mf4_signals.csv"
            if not path.exists() or path.stat().st_size < 1000:
                problems.append("mf4_signals.csv missing or empty")
        results.append({
            "preset": preset,
            "ok": not problems,
            "problems": problems,
            "files": written.get("files"),
            "mb": round((written.get("bytes") or 0) / 1048576, 1),
            "seconds": round(elapsed, 1),
            "groups": groups,
        })
        shutil.rmtree(temp, ignore_errors=True)
    return results


# ---------------------------------------------------------------------------
# report
# ---------------------------------------------------------------------------


def _fmt(value, digits=3):
    if value is None:
        return "—"
    if isinstance(value, float):
        return f"{value:.{digits}f}"
    return str(value)


def run(folder: Path, out: Path, heavy_presets_for: str | None = None) -> int:
    from packparser import __version__
    from packparser.mf4 import MdfRecording
    from packparser.pack import open_pack

    pairs = []
    for sub in sorted(p for p in folder.iterdir() if p.is_dir()):
        packs = sorted(sub.glob("*.pack"))
        mf4s = sorted(q for q in sub.iterdir() if q.suffix.lower() in (".mf4", ".mdf"))
        if packs:
            pairs.append((sub, packs[0], mf4s[0] if mf4s else None))

    lines: list[str] = []
    w = lines.append
    w("PACK PARSER — RECORDING VALIDATION REPORT")
    w("=" * 78)
    w(f"Generated: {datetime.now().astimezone().isoformat(timespec='seconds')}")
    w(f"App version: {__version__} · Python {platform.python_version()} · {platform.platform()}")
    w(f"Folder: {folder}  ({len(pairs)} recordings)")
    w("")
    w("Method summary")
    w("-" * 78)
    w("Sync    mf4_time = offset + pack_time. Prior = pack file-name wall clock minus")
    w("        MF4 header start (±1 s, header stored in whole seconds). Offset = minimum")
    w("        RMSE of ego speed magnitude around the prior (±3 s, 10 ms steps,")
    w("        parabolic refinement). Quality from residual, sharpness (RMSE at ±0.2 s /")
    w("        minimum), coverage and uniqueness (second-best / best over a global scan).")
    w("        No overlap by the file clocks and no strong unique speed match = mismatch.")
    w("        Camera clock: pack frames and MF4 (fusion_req_j3_sync image_timestamp)")
    w("        share the camera clock; it gives the prior (± 1 s window) when present,")
    w("        must agree with the speed offset within ±0.15 s after the 0.20 s")
    w("        pipeline latency, and non-overlapping clock ranges prove a mismatch.")
    w("        Standstill: stops / move-offs (0.5 km/h crossing) must agree within 0.5 s.")
    w("Boxes   Rects are perception-crop pixels (runtime_env.crop_area, 1824 wide).")
    w("        The image channel reports width 456 / stride 464: the preview is the crop")
    w("        scaled by 1/4 and the last 8 JPEG columns are padding. Checked: valid")
    w("        width, box size vs f·size/distance from camera_default, and box edges vs")
    w("        image gradients (best horizontal shift, 0 = boxes on the image edges).")
    w("Saving  Each preset is written to a temporary folder and its files verified.")
    w("")

    totals = {"pairs": 0, "parser_ok": 0, "sync_good": 0, "mismatch": 0, "save_ok": 0, "save_runs": 0}
    started_all = time.perf_counter()
    all_shifts: list[int] = []
    for sub, pack_path, mf4_path in pairs:
        totals["pairs"] += 1
        w("#" * 78)
        w(f"{sub.name}")
        w(f"  pack: {pack_path.name} ({pack_path.stat().st_size / 1048576:.1f} MB)")
        w(f"  mf4 : {mf4_path.name if mf4_path else '—'}"
          + (f" ({mf4_path.stat().st_size / 1048576:.1f} MB)" if mf4_path else ""))
        t0 = time.perf_counter()
        pack = open_pack(pack_path)
        open_s = time.perf_counter() - t0
        mf4 = MdfRecording(mf4_path) if mf4_path else None

        parser = check_parser(pack)
        totals["parser_ok"] += int(bool(parser["ok"]))
        w("")
        w(f"  PARSER  {'OK' if parser['ok'] else 'PROBLEMS'} · {parser['frames']} frames · "
          f"{parser['fps']} fps · {parser['duration_s']} s · {parser['channels']} channels · "
          f"opened in {open_s:.2f} s")
        for item in parser["problems"]:
            w(f"          problem: {item}")
        for item in parser["warnings"]:
            w(f"          warning: {item}")

        sync = {"ok": False}
        if mf4 is not None:
            sync = check_sync(pack, mf4)
            if sync["mismatch"]:
                totals["mismatch"] += 1
            if sync["quality"] == "good":
                totals["sync_good"] += 1
            w("")
            w(f"  SYNC    {str(sync['quality']).upper()} · offset {_fmt(sync['offset'])} s · "
              f"prior {_fmt(sync['prior'])} s (Δ {_fmt(sync['prior_delta'])}) · "
              f"{sync['seconds']} s")
            if not sync["mismatch"]:
                w(f"          speed residual {_fmt(sync['rmse'])} km/h · sharpness "
                  f"{_fmt(sync['sharpness'], 2)} · uniqueness {_fmt(sync['unique'], 1)}× · "
                  f"global search {_fmt(sync['global'], 2)} s · coverage {_fmt(sync['coverage'], 2)}")
                standstill = (sync.get("raw") or {}).get("standstill") or {}
                if standstill:
                    w(f"          standstill: {standstill.get('status')} · {standstill.get('summary')}")
                    from packparser.align import frame_at_time

                    for item in standstill.get("matched") or []:
                        w(f"            {item['kind']:5s} pack {item['pack_s']:7.3f} s (frame "
                          f"{frame_at_time(pack, item['pack_s'])}) -> MF4 {item['mf4_s']:7.3f} s · "
                          f"offset {item['mf4_s'] - item['pack_s']:.3f} s · residual "
                          f"{item['residual_s']:+.3f} s")
                camera = (sync.get("raw") or {}).get("camera_clock") or {}
                if camera.get("status") == "overlap":
                    w(f"          camera clock: {camera.get('check')} · image offset "
                      f"{camera['image_offset_s']:.3f} s + pipeline {camera['pipeline_s']:.2f} s = "
                      f"{camera['expected_offset_s']:.3f} s (residual {camera.get('residual_s', 0):+.3f} s, "
                      f"{camera['frames_matched']}/{camera['frames']} frames, spread "
                      f"{camera['spread_s']:.3f} s)")
                elif camera:
                    w(f"          camera clock: no overlap · pack {camera.get('pack_clock_s')} s, "
                      f"MF4 {camera.get('mf4_clock_s')} s since camera start")
                if sync.get("accel_lag_s") is not None:
                    w(f"          check: pack accel_x best matches MF4 {sync['accel_lag_s']:+.2f} s "
                      f"later (corr {sync['accel_corr']})")
                for event in sync["events"]:
                    lag = event["pack_flag_lag_s"]
                    w(f"          {event['kind']}: MF4 {event['mf4_start']:.3f} s -> pack "
                      f"{event['pack_time']:.3f} s = frame {event['frame']} "
                      f"(25-fps count would say {event['naive_25fps_frame']})"
                      + (f" · pack flag {lag:+.2f} s" if lag is not None else " · no pack flag"))
            else:
                w(f"          {sync['reason']}")
            for warning in sync["warnings"]:
                w(f"          note: {warning}")

        if mf4 is not None and sync.get("ok"):
            import numpy as np

            from packparser.align import mf4_speed_series
            from packparser.kpi import run_summary

            series, _ = mf4_speed_series(mf4)
            mt = np.array([a for a, _ in series])
            mv = np.abs(np.array([b for _, b in series]))
            errors = []
            corrected = 0
            for index, stamp in enumerate(pack.frame_times()):
                if stamp is None:
                    continue
                ego = pack.ego_at(index) or {}
                corrected += int(bool(ego.get("sign_corrected")))
                x = stamp + float(sync["offset"])
                if mt.size and mt[0] <= x <= mt[-1]:
                    errors.append(abs(float(ego.get("speed_abs_kph") or 0) - float(np.interp(x, mt, mv))))
            if errors:
                errors.sort()
                w("")
                w(f"  SPEED   badge vs MF4 over {len(errors)} frames: median {errors[len(errors) // 2]:.3f} · "
                  f"p95 {errors[int(0.95 * (len(errors) - 1))]:.3f} · max {errors[-1]:.2f} km/h · "
                  f"gear from Odometry.gear, {corrected} frame(s) with a wrong speed sign corrected")
            summary = run_summary(pack, mf4, sync=sync.get("raw"))
            w(f"  KPI     verdict {summary.get('verdict')} · AEB at {summary.get('aeb_speed_kph')} km/h, "
              f"TTC {summary.get('aeb_ttc_s')} s · FCW lead {summary.get('fcw_lead_s')} s · "
              f"brake delay {summary.get('brake_onset_delay_s')} s · peak decel "
              f"{summary.get('peak_decel_mps2')} m/s² · min gap {summary.get('min_gap_m')} m · "
              f"camera flag lag {summary.get('pack_flag_lag_s')} s · LDW {summary.get('ldw')} · "
              f"crossings w/o LDW {summary.get('crossings_without_ldw')}")
        boxes = check_boxes(pack)
        all_shifts.extend(boxes.pop("shifts", []))
        w("")
        w(f"  BOXES   preview {boxes['valid_preview']} · source {boxes['source_size']} · "
          f"{boxes['boxes']} boxes sampled · {boxes['outside_image']} fully outside")
        w(f"          width/(f·W/X) median {_fmt(boxes['width_ratio_median'])} "
          f"(p10 {_fmt(boxes['width_ratio_p10_p90'][0])}, p90 {_fmt(boxes['width_ratio_p10_p90'][1])}) · "
          f"height median {_fmt(boxes['height_ratio_median'])}")
        if boxes["edge_boxes"]:
            w(f"          edge alignment on {boxes['edge_boxes']} large boxes: best shift median "
              f"{_fmt(boxes['edge_shift_median_px'], 1)} px, mean {_fmt(boxes['edge_shift_mean_px'], 2)} px, "
              f"within ±1 px {boxes['edge_within_1px'] * 100:.0f}%")

        presets = ["review", "analysis", "asammdf", "objects"]
        if heavy_presets_for and heavy_presets_for in sub.name:
            presets += ["mf4", "complete"]
        saves = check_saving(pack, mf4, sync.get("raw") or sync, presets)
        w("")
        for save in saves:
            totals["save_runs"] += 1
            totals["save_ok"] += int(save["ok"])
            w(f"  SAVE    {save['preset']:<9} {'OK' if save['ok'] else 'FAIL'} · "
              f"{save.get('files')} files · {save.get('mb')} MB · {save.get('seconds')} s")
            for problem in save["problems"]:
                w(f"          problem: {problem}")
        if mf4 is not None:
            mf4.close()
        w("")

    w("=" * 78)
    w("TOTALS")
    w(f"  recordings            {totals['pairs']}")
    w(f"  parser checks passed  {totals['parser_ok']}/{totals['pairs']}")
    w(f"  sync good             {totals['sync_good']} · mismatch detected {totals['mismatch']}")
    w(f"  save presets passed   {totals['save_ok']}/{totals['save_runs']}")
    if all_shifts:
        within = sum(1 for v in all_shifts if abs(v) <= 1) / len(all_shifts)
        w(f"  box edge alignment    {len(all_shifts)} large boxes, best shift median "
          f"{_median(all_shifts):+.1f} px, mean {sum(all_shifts) / len(all_shifts):+.2f} px, "
          f"within ±1 px {within * 100:.0f}% (0 = boxes on the image edges)")
    w(f"  total time            {time.perf_counter() - started_all:.0f} s")
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    failed = (totals["parser_ok"] < totals["pairs"]) or (totals["save_ok"] < totals["save_runs"])
    return 1 if failed else 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("folder", nargs="?", default=str(DEFAULT_FOLDER))
    parser.add_argument("--out", default=str(ROOT / "PACK_MF4_SYNC_REPORT.txt"))
    parser.add_argument("--heavy", default="40kph",
                        help="run the MF4 bundle and complete presets on folders containing this text")
    args = parser.parse_args()
    return run(Path(args.folder), Path(args.out), args.heavy)


if __name__ == "__main__":
    raise SystemExit(main())
