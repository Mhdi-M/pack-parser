"""Extract every AEB / FCW / LDW event of many recordings into one folder.

For each selected pack (and its MF4, when ticked) the extractor:

1. synchronises the pair (:mod:`packparser.sync`, speed + standstill clues);
2. collects the MF4 decision events (AEB / FCW / LDW) and the pack camera
   flags (AEB / FCW) that have no MF4 counterpart — or every pack flag when no
   MF4 is selected;
3. maps each event to the pack frame with the nearest real timestamp;
4. saves that frame as a PNG (camera with detector boxes, lanes, optionally
   the projected MF4 objects, and a header with run, event, frame, speed);
5. writes ``events.csv`` (one row per event, every value the app can read at
   that moment), ``events.json`` and ``index.html`` (a results page with the
   pictures).

The PNGs are drawn with QtGui (``QImage`` / ``QPainter``), which works in a
worker thread; a ``QGuiApplication`` must exist (the desktop app has one;
:func:`ensure_gui` creates one for scripts).
"""

from __future__ import annotations

import csv
import html
import json
import math
from datetime import datetime
from pathlib import Path

#: Columns of events.csv with meaning (also used for the HTML page and docs).
COLUMNS: list[tuple[str, str]] = [
    ("event_id", "Running number of the event in this extraction"),
    ("run", "Recording folder name"),
    ("pack_file", "Pack file name"),
    ("mf4_file", "MF4 file name (empty when none was selected)"),
    ("kind", "AEB, FCW or LDW"),
    ("source", "Signal or flag the event comes from"),
    ("origin", "mf4 decision or pack camera flag"),
    ("frame", "Pack frame shown in the picture (first frame at or after the start)"),
    ("note", "Remarks, e.g. event outside the pack recording"),
    ("image", "PNG of that frame (relative path)"),
    ("pack_time_s", "Seconds since the first pack frame"),
    ("mf4_start_s", "Event start on the MF4 clock"),
    ("mf4_end_s", "Event end on the MF4 clock"),
    ("duration_s", "Event duration"),
    ("wall_clock", "Local wall-clock time of the event start"),
    ("sync_quality", "good / fair / clock-only / poor / mismatch / no MF4"),
    ("offset_s", "MF4 time = pack time + offset"),
    ("standstill_check", "Stop/start transitions: confirmed / disagree / unavailable"),
    ("aeb_active", "MF4 AEB decision active at the event frame (0/1)"),
    ("fcw_active", "MF4 FCW decision active at the event frame (0/1)"),
    ("ldw_active", "MF4 LDW decision active at the event frame (0/1)"),
    ("pack_aeb_flag", "Pack camera AEB flag at the frame (0/1)"),
    ("pack_fcw_flag", "Pack camera FCW flag at the frame (0/1)"),
    ("speed_kph", "Ego speed (pack odometry, the speed badge)"),
    ("mf4_speed_kph", "Ego speed from the MF4"),
    ("gear", "Gear lever position (Odometry.gear)"),
    ("accel_mps2", "MF4 longitudinal acceleration"),
    ("yaw_rate", "Pack yaw rate (rad/s)"),
    ("ttc_s", "Time to collision with the in-path target"),
    ("target_distance_m", "MF4 emergency-target distance"),
    ("nearest_object", "Nearest in-path pack object (label)"),
    ("nearest_object_m", "Its longitudinal distance"),
    ("objects", "Number of pack objects in the frame"),
    ("lanes", "Number of pack lane lines in the frame"),
    ("dlc_left_m", "Distance from the ego side to the left line"),
    ("dlc_right_m", "Distance from the ego side to the right line"),
    ("ldw_side", "Side of an LDW event"),
    ("fcw_lead_s", "AEB only: FCW decision before the AEB decision"),
    ("brake_onset_delay_s", "AEB only: decision -> decel below -1 m/s²"),
    ("peak_decel_mps2", "AEB only: minimum acceleration after the decision"),
    ("speed_reduction_kph", "AEB only: speed lost after the decision"),
    ("min_gap_m", "AEB only: smallest distance to the target"),
    ("camera_flag_lag_s", "Pack camera flag start minus the MF4 decision"),
]
FIELDS = [name for name, _ in COLUMNS]
KIND_COLOURS = {"AEB": "#ef5b5b", "FCW": "#e0a93b", "LDW": "#4c8dff"}


def ensure_gui():
    """A QGuiApplication for QPainter text when run outside the app."""
    from PySide6.QtGui import QGuiApplication

    return QGuiApplication.instance() or QGuiApplication([])


def scan_folder(folder) -> list[dict]:
    """Every pack and MF4 under ``folder`` (one level of sub-folders)."""
    folder = Path(folder)
    found = []
    places = [folder] + sorted(p for p in folder.iterdir() if p.is_dir())
    for place in places:
        for path in sorted(place.iterdir()):
            if not path.is_file():
                continue
            suffix = path.suffix.lower()
            if suffix not in (".pack", ".mf4", ".mdf"):
                continue
            found.append({
                "path": str(path),
                "name": path.name,
                "folder": place.name if place != folder else ".",
                "kind": "pack" if suffix == ".pack" else "mf4",
                "size_mb": round(path.stat().st_size / 1048576, 1),
            })
    return found


def pair_selection(paths: list[str]) -> list[tuple[str, str | None]]:
    """Pair ticked packs with a ticked MF4 from the same folder."""
    packs = [Path(p) for p in paths if p.lower().endswith(".pack")]
    mf4s = [Path(p) for p in paths if p.lower().endswith((".mf4", ".mdf"))]
    pairs = []
    for pack in packs:
        same = [m for m in mf4s if m.parent == pack.parent]
        pairs.append((str(pack), str(same[0]) if len(same) == 1 else
                      (str(min(same, key=lambda m: abs(m.stat().st_mtime - pack.stat().st_mtime)))
                       if same else None)))
    return pairs


def _num(value, digits=3):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return ""
    return "" if not math.isfinite(number) else round(number, digits)


def _safe(text: str) -> str:
    return "".join(ch if ch.isalnum() or ch in "-_." else "_" for ch in str(text)).strip("_")


def render_frame(pack, index: int, title: str, subtitle: str, colour: str,
                 mf4=None, offset: float = 0.0, ground_truth: bool = False,
                 scale: int = 2):
    """The camera frame with overlays as a QImage (valid preview area)."""
    from PySide6.QtCore import QPointF, QRectF, Qt
    from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPen

    from .channels import ground_truth_boxes, project_lane_points

    frame = pack.frame(index)
    if frame.image is None:
        return None
    image = QImage.fromData(frame.image.payload, "JPG")
    if image.isNull():
        return None
    valid = pack.preview_valid_size()
    if valid:
        image = image.copy(0, 0, min(image.width(), valid[0]), min(image.height(), valid[1]))
    image = image.scaled(image.width() * scale, image.height() * scale,
                         Qt.AspectRatioMode.IgnoreAspectRatio,
                         Qt.TransformationMode.SmoothTransformation)
    header = 46
    canvas = QImage(image.width(), image.height() + header, QImage.Format.Format_RGB32)
    canvas.fill(QColor("#14161a"))
    p = QPainter(canvas)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.drawImage(0, header, image)
    w, h = image.width(), image.height()
    sw, sh = pack.source_image_size()
    # lanes: detector image contours, else ground points through the
    # per-frame ground->image homography (same rule as the camera view)
    lanes = pack.lanes_at(index) or []
    projection = {}
    if any(not lane.get("image_points") for lane in lanes):
        projection = pack.camera_projection_at(index)
    homography = projection.get("homography")
    for lane in lanes:
        if lane.get("side") == "center":
            continue
        points = list(lane.get("image_points") or [])
        if len(points) < 2 and homography:
            points = project_lane_points(homography, lane.get("points") or [], projection, (sw, sh))
        if len(points) < 2:
            continue
        p.setPen(QPen(QColor("#b3f542" if lane.get("side") == "left" else "#c77dff"), 2.2))
        for (u0, v0), (u1, v1) in zip(points, points[1:]):
            p.drawLine(QPointF(u0 / sw * w, header + v0 / sh * h),
                       QPointF(u1 / sw * w, header + v1 / sh * h))
    p.setClipRect(QRectF(0, header, w, h))
    font = QFont("Segoe UI")
    font.setPixelSize(12)
    p.setFont(font)
    labels: list[tuple[QRectF, str, QColor]] = []
    for box in sorted(pack.objects_at(index) or [], key=lambda b: b.dist_x):
        if not box.norm_rect:
            continue
        l, t, r, b = box.norm_rect
        rect = QRectF(l * w, header + t * h, (r - l) * w, (b - t) * h)
        tone = QColor("#38bdf8" if "Vehicle" in (box.type_name or "") else "#f472b6")
        p.setPen(QPen(tone, 2))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRect(rect)
        labels.append((rect, f"{box.label}  {box.dist_x:.1f} m", tone))
    if ground_truth and mf4 is not None:
        t = pack.frame_times()[index]
        homography = pack.camera_projection_at(index).get("homography")
        if t is not None and homography:
            for gt in ground_truth_boxes(mf4.objects_at(float(t) + offset), homography):
                u0, v0, u1, v1 = gt["rect"]
                rect = QRectF(QPointF(u0 / sw * w, header + v0 / sh * h),
                              QPointF(u1 / sw * w, header + v1 / sh * h))
                p.setPen(QPen(QColor("#ff9f1c"), 1.6, Qt.PenStyle.DashLine))
                p.drawRect(rect)
                labels.append((QRectF(rect.left(), rect.bottom() + 2, 1, 1),
                               f"MF4 #{gt['id']}  {gt['distance_m']:.1f} m", QColor("#ff9f1c")))
    # label tags that never overlap: move up until free
    metrics = p.fontMetrics()
    placed: list[QRectF] = []
    for anchor, text, tone in labels:
        tag = QRectF(anchor.left(), anchor.top() - metrics.height() - 4,
                     metrics.horizontalAdvance(text) + 8, metrics.height() + 2)
        if anchor.height() <= 1:  # ground-truth tags sit below their box
            tag.moveTop(anchor.top())
        tag.moveLeft(max(0.0, min(w - tag.width(), tag.left())))
        tries = 0
        while any(tag.intersects(other) for other in placed) and tries < 12:
            tag.moveTop(tag.top() - tag.height() - 2)
            tries += 1
        tag.moveTop(max(float(header), tag.top()))
        placed.append(tag)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(15, 18, 22, 200))
        p.drawRoundedRect(tag, 3, 3)
        p.setPen(tone)
        p.drawText(tag, Qt.AlignmentFlag.AlignCenter, text)
    p.setClipping(False)
    # header
    p.fillRect(QRectF(0, 0, canvas.width(), header), QColor("#1b1e23"))
    p.fillRect(QRectF(0, 0, 8, header), QColor(colour))
    big = QFont("Segoe UI")
    big.setPixelSize(17)
    big.setBold(True)
    p.setFont(big)
    p.setPen(QColor("#ffffff"))
    p.drawText(QPointF(16, 20), title)
    p.setFont(font)
    p.setPen(QColor("#b8c2cf"))
    p.drawText(QPointF(16, 38), subtitle)
    p.end()
    return canvas


def extract_events(pairs, out_dir, *, kinds=("AEB", "FCW", "LDW"), camera_flags=True,
                   ground_truth=False, context_s=(), progress=None, cancelled=None) -> dict:
    """Extract events of every ``(pack, mf4)`` pair; returns a manifest."""
    from .align import auto_align, frame_at_time, pack_event_windows
    from .kpi import DEFAULT_CRITERIA, LANE_C0, Signals, event_kpis
    from .mf4 import MdfRecording
    from .pack import open_pack

    ensure_gui()
    out = Path(out_dir)
    images = out / "images"
    images.mkdir(parents=True, exist_ok=True)
    kinds = [str(k).upper() for k in kinds]
    rows: list[dict] = []
    runs: list[dict] = []
    total = len(pairs)
    for number, (pack_path, mf4_path) in enumerate(pairs, 1):
        if cancelled is not None and cancelled():
            break
        pack_path = Path(pack_path)
        run_name = pack_path.parent.name
        if progress is not None:
            progress(number - 1, total, run_name)
        mf4 = None
        run = {"run": run_name, "pack": str(pack_path), "mf4": str(mf4_path or ""), "events": 0}
        try:
            pack = open_pack(pack_path)
            mf4 = MdfRecording(mf4_path) if mf4_path else None
            sync = auto_align(pack, mf4) if mf4 is not None else {}
            synced = bool(mf4 is not None and sync.get("ok"))
            offset = float(sync.get("offset") or 0.0) if synced else 0.0
            quality = sync.get("quality") if mf4 is not None else "no MF4"
            if mf4 is not None and sync.get("mismatch"):
                quality = "mismatch"
            standstill = (sync.get("standstill") or {}).get("status", "") if synced else ""
            run.update({"sync_quality": quality, "offset_s": offset if synced else None})
            sig = Signals(mf4) if synced else None
            kpi_events = event_kpis(pack, mf4, offset)["events"] if synced else []
            events = []
            if synced:
                for event in mf4.detect_events(tuple(kinds)):
                    events.append({
                        "kind": event.kind, "source": getattr(event, "source", ""),
                        "origin": "mf4 decision",
                        "mf4_start": float(event.start), "mf4_end": float(event.end),
                        "pack_time": float(event.start) - offset,
                    })
            if camera_flags or not synced:
                for kind in ("AEB", "FCW"):
                    if kind not in kinds:
                        continue
                    for start, end, _n in pack_event_windows(pack, kind):
                        covered = any(
                            e["kind"] == kind and e["pack_time"] - 3.0 <= start <= (e["mf4_end"] - offset) + 1.0
                            for e in events
                        )
                        if synced and covered:
                            continue
                        events.append({
                            "kind": kind, "source": "pack aeb_flag", "origin": "pack camera flag",
                            "mf4_start": (start + offset) if synced else None,
                            "mf4_end": (end + offset) if synced else None,
                            "pack_time": float(start), "pack_end": float(end),
                        })
            events.sort(key=lambda e: e["pack_time"])
            times = pack.frame_times()
            start_wall = None
            if synced:
                start_wall = getattr(mf4, "start_time", None)
                start_wall = start_wall() if callable(start_wall) else start_wall
            for event in events:
                frame = _first_frame_from(pack, times, event["pack_time"])
                if frame is None:
                    row = {
                        "event_id": len(rows) + 1, "run": run_name,
                        "pack_file": pack_path.name,
                        "mf4_file": Path(mf4_path).name if mf4_path else "",
                        "kind": event["kind"], "source": event["source"],
                        "origin": event["origin"], "frame": "", "image": "",
                        "pack_time_s": _num(event["pack_time"]),
                        "mf4_start_s": _num(event.get("mf4_start")),
                        "mf4_end_s": _num(event.get("mf4_end")),
                        "sync_quality": quality, "offset_s": _num(offset) if synced else "",
                        "standstill_check": standstill,
                        "note": "outside the pack recording (no camera frame)",
                    }
                    rows.append(row)
                    run["events"] += 1
                    continue
                for shift in [0.0] + [float(c) for c in context_s if float(c) != 0.0]:
                    index = frame if shift == 0.0 else _first_frame_from(pack, times, event["pack_time"] + shift)
                    if index is None:
                        continue
                    row = _row(pack, mf4 if synced else None, sig, index, event, offset,
                               run_name, pack_path, mf4_path, quality, standstill,
                               start_wall, kpi_events, DEFAULT_CRITERIA, LANE_C0, times)
                    row["event_id"] = len(rows) + 1
                    label = event["kind"] + ("" if shift == 0.0 else f" {shift:+.1f}s")
                    name = f"{len(rows) + 1:04d}_{_safe(run_name)}_{event['kind']}_f{index:05d}"
                    if shift:
                        name += f"_{'m' if shift < 0 else 'p'}{abs(shift):.1f}s"
                    picture = render_frame(
                        pack, index,
                        f"{label} · {run_name}",
                        f"frame {index} · pack {row['pack_time_s']} s"
                        + (f" · MF4 {row['mf4_start_s']} s" if row["mf4_start_s"] != "" else "")
                        + f" · {row['speed_kph']} km/h · {event['origin']}",
                        KIND_COLOURS.get(event["kind"], "#4c8dff"),
                        mf4 if synced else None, offset, ground_truth,
                    )
                    if picture is not None:
                        target = images / f"{name}.png"
                        picture.save(str(target))
                        row["image"] = f"images/{target.name}"
                    if shift:
                        row["kind"] = label
                    rows.append(row)
                    run["events"] += 1
        except Exception as exc:  # noqa: BLE001 - one bad file must not stop the batch
            run["error"] = f"{type(exc).__name__}: {exc}"
        finally:
            if mf4 is not None:
                try:
                    mf4.close()
                except Exception:  # noqa: BLE001
                    pass
        runs.append(run)
    if progress is not None:
        progress(total, total, "writing results")
    manifest = {
        "created": datetime.now().astimezone().isoformat(timespec="seconds"),
        "kinds": kinds, "camera_flags": camera_flags, "ground_truth": ground_truth,
        "context_s": list(context_s), "runs": runs, "events": len(rows),
        "columns": [{"name": n, "meaning": m} for n, m in COLUMNS],
    }
    with open(out / "events.csv", "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow(row)
    (out / "events.json").write_text(
        json.dumps({"manifest": manifest, "events": rows}, indent=2, default=str),
        encoding="utf-8",
    )
    (out / "index.html").write_text(results_html(rows, manifest), encoding="utf-8")
    manifest["folder"] = str(out)
    manifest["rows"] = rows
    return manifest


def _first_frame_from(pack, times, pack_time: float):
    """First frame at or after ``pack_time`` (so the picture shows the event
    active); ``None`` when the time lies outside the recorded frames."""
    from .align import frame_at_time

    index = frame_at_time(pack, pack_time)
    if index is None:
        return None
    t = times[index]
    if t is not None and float(t) < pack_time - 1e-6:
        for nxt in range(index + 1, min(len(times), index + 5)):
            if times[nxt] is not None:
                return nxt
    return index


def _row(pack, mf4, sig, index, event, offset, run_name, pack_path, mf4_path,
         quality, standstill, start_wall, kpi_events, criteria, lane_c0, times) -> dict:
    from datetime import timedelta

    t = times[index] if 0 <= index < len(times) else None
    mf4_t = (float(t) + offset) if (t is not None and mf4 is not None) else None
    ego = pack.ego_at(index) or {}
    flags = pack.events_at(index) or {}
    objects = pack.objects_at(index) or []
    in_path = [b for b in objects if b.dist_x > 0 and abs(b.dist_y) < 1.8]
    nearest = min(in_path, key=lambda b: b.dist_x) if in_path else None
    active = mf4.active_events(mf4_t) if (mf4 is not None and mf4_t is not None) else {}
    row = {
        "run": run_name, "pack_file": Path(pack_path).name,
        "mf4_file": Path(mf4_path).name if mf4_path else "",
        "kind": event["kind"], "source": event["source"], "origin": event["origin"],
        "frame": index, "image": "",
        "pack_time_s": _num(t), "mf4_start_s": _num(event.get("mf4_start")),
        "mf4_end_s": _num(event.get("mf4_end")),
        "duration_s": _num((event["mf4_end"] - event["mf4_start"])
                           if event.get("mf4_end") is not None and event.get("mf4_start") is not None
                           else (event.get("pack_end", event["pack_time"]) - event["pack_time"])),
        "wall_clock": "", "sync_quality": quality,
        "offset_s": _num(offset) if mf4 is not None else "",
        "standstill_check": standstill,
        "aeb_active": int(bool(active.get("AEB"))) if mf4 is not None else "",
        "fcw_active": int(bool(active.get("FCW"))) if mf4 is not None else "",
        "ldw_active": int(bool(active.get("LDW"))) if mf4 is not None else "",
        "pack_aeb_flag": int(bool(flags.get("AEB"))), "pack_fcw_flag": int(bool(flags.get("FCW"))),
        "speed_kph": _num(ego.get("speed_abs_kph"), 2), "gear": ego.get("gear", ""),
        "yaw_rate": _num(ego.get("yaw_rate"), 4),
        "objects": len(objects), "lanes": len(pack.lanes_at(index) or []),
        "nearest_object": nearest.label if nearest else "",
        "nearest_object_m": _num(nearest.dist_x, 2) if nearest else "",
    }
    if start_wall is not None and mf4_t is not None:
        row["wall_clock"] = (start_wall + timedelta(seconds=mf4_t)).isoformat(timespec="milliseconds")
    if sig is not None and mf4_t is not None:
        from .kpi import ACCEL_X, CIPV_TTC, TARGET_DIST, _speed_at

        row["mf4_speed_kph"] = _num(_speed_at(sig.speed(), mf4_t), 2)
        row["accel_mps2"] = _num(sig.at(ACCEL_X, mf4_t), 2)
        ttc = sig.at(CIPV_TTC, mf4_t)
        row["ttc_s"] = _num(ttc, 2) if ttc is not None and 0 < ttc < 50 else ""
        dist = sig.at(TARGET_DIST, mf4_t)
        row["target_distance_m"] = _num(dist, 2) if dist is not None and dist > 0 else ""
        half = float(criteria["ego_half_width_m"])
        for side in ("left", "right"):
            c0 = sig.at(lane_c0[side], mf4_t)
            row[f"dlc_{side}_m"] = _num(abs(c0) - half, 3) if c0 is not None and abs(c0) > 0.05 else ""
        if event["kind"] == "LDW":
            dl, dr = row.get("dlc_left_m"), row.get("dlc_right_m")
            if dl != "" or dr != "":
                row["ldw_side"] = "left" if (dr == "" or (dl != "" and dl <= dr)) else "right"
    match = None
    if event.get("mf4_start") is not None:
        match = next((k for k in kpi_events if k["kind"] == event["kind"]
                      and abs(float(k["mf4_start_s"]) - float(event["mf4_start"])) < 0.05), None)
    if match:
        for key in ("fcw_lead_s", "brake_onset_delay_s", "peak_decel_mps2",
                    "speed_reduction_kph", "min_gap_m"):
            row[key] = "" if match.get(key) is None else match.get(key)
        row["camera_flag_lag_s"] = "" if match.get("pack_flag_lag_s") is None else match["pack_flag_lag_s"]
    return row


def results_html(rows: list[dict], manifest: dict) -> str:
    """Self-contained results page with pictures, filters and every column."""
    counts = {}
    for row in rows:
        base_kind = str(row["kind"]).split()[0]
        counts[base_kind] = counts.get(base_kind, 0) + 1
    cards = "".join(
        f"<div class='card' style='border-color:{KIND_COLOURS.get(k, '#888')}'>"
        f"<b>{n}</b><span>{html.escape(k)}</span></div>" for k, n in sorted(counts.items())
    )
    runs = manifest.get("runs") or []
    run_rows = "".join(
        f"<tr><td>{html.escape(r['run'])}</td><td>{html.escape(str(r.get('sync_quality', '')))}</td>"
        f"<td>{r.get('events', 0)}</td><td>{html.escape(r.get('error', ''))}</td></tr>"
        for r in runs
    )
    head = "".join(f"<th title='{html.escape(m)}'>{html.escape(n)}</th>" for n, m in COLUMNS if n != "image")
    body = []
    for row in rows:
        kind = str(row["kind"]).split()[0]
        image = row.get("image") or ""
        picture = (f"<a href='{html.escape(image)}'><img src='{html.escape(image)}' loading='lazy'></a>"
                   if image else "—")
        cells = "".join(
            f"<td>{html.escape(str(row.get(n, '')))}</td>" for n, _ in COLUMNS if n != "image"
        )
        body.append(f"<tr data-kind='{kind}'><td>{picture}</td>{cells}</tr>")
    buttons = "".join(
        f"<button onclick=\"filt('{k}')\">{k}</button>" for k in sorted(counts)
    )
    return f"""<!doctype html><meta charset='utf-8'><title>Event extraction</title>
<style>
body{{font-family:Segoe UI,Arial,sans-serif;margin:0;background:#14161a;color:#e6e8eb}}
header{{padding:20px 28px;background:#1b1e23;border-bottom:1px solid #30353e}}
h1{{margin:0 0 4px;font-size:22px}} .muted{{color:#98a0ab;font-size:13px}}
.cards{{display:flex;gap:12px;margin:14px 0}} .card{{border-left:4px solid;padding:8px 14px;background:#23272e;border-radius:6px}}
.card b{{font-size:22px;display:block}} .card span{{color:#98a0ab;font-size:12px}}
main{{padding:16px 28px}} table{{border-collapse:collapse;font-size:12px}}
th,td{{border-bottom:1px solid #30353e;padding:6px 8px;text-align:left;vertical-align:top;white-space:nowrap}}
th{{position:sticky;top:0;background:#23272e;cursor:help}} img{{width:300px;border-radius:4px}}
button{{background:#23272e;color:#e6e8eb;border:1px solid #30353e;border-radius:6px;padding:5px 12px;margin-right:6px;cursor:pointer}}
.wrap{{overflow:auto;max-height:78vh}}
</style>
<header><h1>Event extraction</h1>
<div class='muted'>{len(rows)} picture(s) from {len(runs)} recording(s) · created {html.escape(manifest.get('created', ''))} ·
kinds {', '.join(manifest.get('kinds', []))} · events.csv has the same rows</div>
<div class='cards'>{cards}</div>
<button onclick="filt('')">All</button>{buttons}</header>
<main><h3>Recordings</h3><table><tr><th>Run</th><th>Sync</th><th>Events</th><th>Error</th></tr>{run_rows}</table>
<h3>Events</h3><div class='wrap'><table id='ev'><tr><th>Picture</th>{head}</tr>{''.join(body)}</table></div></main>
<script>function filt(k){{document.querySelectorAll('#ev tr[data-kind]').forEach(r=>{{r.style.display=(!k||r.dataset.kind===k)?'':'none'}})}}</script>
"""
