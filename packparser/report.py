"""Self-contained HTML event report.

Everything the report needs is embedded: CSS, the event explanation, signal
evidence, object tables and small base64 camera images.  The result is one file
that can be mailed to a colleague without any other asset.
"""

from __future__ import annotations

import base64
import html
from datetime import datetime
from pathlib import Path

from .explain import explain_event
from .session import review_for

__all__ = ["export_html_report", "render_html_report"]

_CSS = """
:root { color-scheme: dark; }
body { margin: 0; padding: 32px; background: #0b0f14; color: #e6e8ea;
       font: 14px/1.55 "Segoe UI", system-ui, sans-serif; }
h1 { margin: 0 0 6px; font-size: 28px; }
h2 { margin: 34px 0 10px; font-size: 20px; border-bottom: 1px solid #263241;
     padding-bottom: 6px; }
h3 { margin: 18px 0 8px; font-size: 16px; }
.muted { color: #9aa2ad; }
.badge { display: inline-block; padding: 2px 9px; border-radius: 999px;
         font-weight: 700; font-size: 12px; color: #0b0f14; }
.AEB { background: #ff5d52; } .FCW { background: #e3b341; } .LDW { background: #4f9cf9; }
.card { border: 1px solid #263241; border-radius: 10px; padding: 16px 18px;
        margin: 12px 0; background: #111821; }
.grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(190px, 1fr));
        gap: 10px; margin: 10px 0; }
.kv { background: #0d131a; border: 1px solid #1d2836; border-radius: 8px;
      padding: 8px 10px; }
.kv .k { color: #9aa2ad; font-size: 11px; text-transform: uppercase;
         letter-spacing: .05em; }
.kv .v { font-size: 18px; font-weight: 600; margin-top: 2px; }
table { border-collapse: collapse; width: 100%; margin: 10px 0; }
th, td { border-bottom: 1px solid #1d2836; padding: 5px 8px; text-align: left; }
th { color: #9aa2ad; font-weight: 600; }
.frames { display: flex; flex-wrap: wrap; gap: 10px; margin-top: 10px; }
.frames figure { margin: 0; flex: 1 1 280px; }
.frames img { width: 100%; border-radius: 8px; border: 1px solid #263241; }
figcaption { color: #9aa2ad; font-size: 12px; padding-top: 4px; }
.note { border-left: 3px solid #4f9cf9; padding-left: 10px; color: #c9d3de; }
ul { margin: 6px 0 0 18px; padding: 0; }
"""


def _esc(value) -> str:
    return html.escape("" if value is None else str(value))


def _fmt(value, digits: int = 3) -> str:
    if value is None:
        return "—"
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, float):
        return f"{value:.{digits}g}"
    return _esc(value)


def _image_for_frame(pack, index: int) -> str:
    try:
        frame = pack.frame(index)
        if frame.image is None:
            return ""
        data = frame.image.payload
    except Exception:  # noqa: BLE001
        return ""
    if not data:
        return ""
    return (
        "data:image/jpeg;base64,"
        + base64.b64encode(bytes(data)).decode("ascii")
    )


def _event_frames(pack, event, offset: float, maximum: int = 2) -> list[int]:
    try:
        times = pack.frame_times()
    except Exception:  # noqa: BLE001
        return []
    out: list[int] = []
    for index, stamp in enumerate(times):
        if stamp is None:
            continue
        t = float(offset) + float(stamp)
        if float(event.start) - 1e-9 <= t <= float(event.end) + 1e-9:
            out.append(index)
    if not out:
        from .explain import event_frame

        nearest = event_frame(pack, event, offset)
        out = [] if nearest is None else [nearest]
    if len(out) <= maximum:
        return out
    if maximum <= 1:
        return [out[len(out) // 2]]
    stride = max(1, (len(out) - 1) // (maximum - 1))
    return out[::stride][:maximum]


def _objects_table(pack, mf4, frame: int | None, mf4_time: float, limit: int = 8) -> str:
    boxes: list = []
    if pack is not None and frame is not None:
        try:
            boxes = pack.objects_at(frame)
        except Exception:  # noqa: BLE001
            boxes = []
    if not boxes and mf4 is not None:
        try:
            boxes = mf4.objects_at(mf4_time)
        except Exception:  # noqa: BLE001
            boxes = []
    if not boxes:
        return "<p class='muted'>No objects at this moment.</p>"
    rows = []
    for box in boxes[:limit]:
        rows.append(
            "<tr><td>{}</td><td>{}</td><td>{}</td><td>{}</td><td>{}</td><td>{}</td></tr>".format(
                _esc(getattr(box, "object_id", "")),
                _esc(getattr(box, "label", "")),
                _fmt(getattr(box, "length", None), 3),
                _fmt(getattr(box, "width", None), 3),
                _fmt(getattr(box, "distance", None), 3),
                _fmt(getattr(box, "dist_y", None), 3),
            )
        )
    return (
        "<table><thead><tr><th>id</th><th>label</th><th>length m</th>"
        "<th>width m</th><th>distance m</th><th>lateral m</th></tr></thead><tbody>"
        + "".join(rows)
        + "</tbody></table>"
    )


def render_html_report(
    pack,
    mf4,
    events: list,
    offset: float = 0.0,
    reviews: dict | None = None,
    signals: list[str] | None = None,
    max_images: int = 2,
) -> str:
    """Render the complete report as an HTML string."""
    reviews = reviews or {}
    generated = datetime.now().strftime("%Y-%m-%d %H:%M")
    pack_name = getattr(getattr(pack, "path", None), "name", "pack")
    mf4_name = getattr(getattr(mf4, "path", None), "name", "") if mf4 is not None else ""
    duration = None
    fps = None
    try:
        duration = float(pack.duration())
        fps = float(pack.fps())
    except Exception:  # noqa: BLE001
        pass

    parts: list[str] = [
        "<!doctype html><html><head><meta charset='utf-8'>",
        f"<title>Event report — {_esc(pack_name)}</title>",
        f"<style>{_CSS}</style></head><body>",
        "<h1>Event report</h1>",
        f"<p class='muted'>{_esc(pack_name)}"
        + (f" · {_esc(mf4_name)}" if mf4_name else "")
        + f" · generated {_esc(generated)}</p>",
        "<div class='grid'>",
        f"<div class='kv'><div class='k'>events</div><div class='v'>{len(events)}</div></div>",
        f"<div class='kv'><div class='k'>pack duration</div><div class='v'>"
        f"{_fmt(duration, 4)} s</div></div>",
        f"<div class='kv'><div class='k'>frame rate</div><div class='v'>"
        f"{_fmt(fps, 3)} fps</div></div>",
        f"<div class='kv'><div class='k'>sync offset</div><div class='v'>"
        f"{_fmt(offset, 4)} s</div></div>",
        "</div>",
    ]

    for number, event in enumerate(events, 1):
        explanation = explain_event(pack, mf4, event, offset, reviews)
        kind = explanation.get("kind", "EVENT")
        frame = explanation.get("frame")
        mf4_time = float(explanation.get("mf4_time") or 0.0)
        parts.append("<div class='card'>")
        parts.append(
            f"<h2><span class='badge {_esc(kind)}'>{_esc(kind)}</span> "
            f"window {number} · {_fmt(event.start, 4)}–{_fmt(event.end, 4)} s</h2>"
        )
        parts.append("<div class='grid'>")
        for label, value in (
            ("duration", f"{max(0.0, float(event.end) - float(event.start)):.2f} s"),
            ("samples", getattr(event, "samples", 0)),
            ("frame", frame if frame is not None else "—"),
            ("source", explanation.get("source", "")),
        ):
            parts.append(
                f"<div class='kv'><div class='k'>{_esc(label)}</div>"
                f"<div class='v'>{_esc(value)}</div></div>"
            )
        parts.append("</div>")

        parts.append("<h3>Why flagged</h3><ul>")
        for line in explanation.get("why", []):
            parts.append(f"<li>{_esc(line)}</li>")
        parts.append("</ul>")

        review = review_for(reviews, event)
        if review.get("reviewed") or review.get("note"):
            parts.append("<h3>Review</h3>")
            parts.append(
                f"<p class='note'>{'Reviewed' if review.get('reviewed') else 'Not reviewed'}"
                + (f" — {_esc(review.get('note'))}" if review.get("note") else "")
                + "</p>"
            )

        parts.append("<h3>Objects at the trigger</h3>")
        parts.append(_objects_table(pack, mf4, frame, mf4_time))

        evidence = explanation.get("evidence") or {}
        if evidence:
            parts.append("<h3>Decision signal</h3>")
            parts.append(
                "<table><thead><tr><th>signal</th><th>active samples</th>"
                "<th>peak</th><th>rule</th></tr></thead><tbody>"
                f"<tr><td>{_esc(evidence.get('signal'))}</td>"
                f"<td>{_esc(evidence.get('active_samples'))}</td>"
                f"<td>{_fmt(evidence.get('peak_value'))}</td>"
                f"<td>{_esc(evidence.get('rule'))}</td></tr></tbody></table>"
            )

        frames = _event_frames(pack, event, offset, max_images)
        if frames:
            parts.append("<h3>Frame evidence</h3><div class='frames'>")
            for index in frames:
                src = _image_for_frame(pack, index)
                if not src:
                    continue
                parts.append(
                    f"<figure><img src='{src}' alt='frame {index}'>"
                    f"<figcaption>pack frame {index}</figcaption></figure>"
                )
            parts.append("</div>")
        parts.append("</div>")

    if not events:
        parts.append("<p class='muted'>No event windows were supplied.</p>")

    parts.append(
        "<p class='muted'>Generated by pack-parser. This file is self-contained; "
        "images are embedded.</p></body></html>"
    )
    return "\n".join(parts)


def export_html_report(
    pack,
    mf4,
    events: list,
    out_path: str | Path,
    offset: float = 0.0,
    reviews: dict | None = None,
    signals: list[str] | None = None,
    max_images: int = 2,
) -> dict:
    """Write the HTML report and return a small manifest."""
    out_path = Path(out_path)
    text = render_html_report(
        pack, mf4, events, offset=offset, reviews=reviews,
        signals=signals, max_images=max_images,
    )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(text, encoding="utf-8")
    return {
        "path": str(out_path),
        "bytes": out_path.stat().st_size,
        "events": len(events),
        "pack": str(getattr(pack, "path", "") or ""),
        "mf4": str(getattr(mf4, "path", "") or "") if mf4 is not None else "",
        "offset": offset,
    }
