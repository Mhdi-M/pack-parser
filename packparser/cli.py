"""Command line interface: inspect a pack, extract images, export, run servers."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import export as exporter
from .pack import Pack, open_pack


def _parse_frames(spec: str | None) -> list[int] | None:
    if not spec:
        return None
    if ":" in spec:
        a, b = spec.split(":", 1)
        return list(range(int(a or 0), int(b or 0)))
    return [int(x) for x in spec.split(",") if x.strip()]


def _pack(args) -> Pack:
    return open_pack(args.pack)


def cmd_info(args) -> int:
    print(json.dumps(_pack(args).summary(), indent=2))
    return 0


def cmd_channels(args) -> int:
    pack = _pack(args)
    rows = [c.to_dict() for c in pack.channels()]
    if args.json:
        print(json.dumps(rows, indent=2))
    else:
        print(f"{'count':>6}  {'first':>5}  name")
        for c in rows:
            print(f"{c['count']:>6}  {str(c['first_frame']):>5}  {c['name']}")
        print(f"\n{len(rows)} channels")
    return 0


def cmd_frames(args) -> int:
    pack = _pack(args)
    frames = pack.frames[args.start:args.start + args.count]
    print(f"{'idx':>4}  {'offset':>10}  {'tag':>6}  {'image':>7}  {'msg':>7}  {'opaque':>7}")
    for f in frames:
        d = f.to_dict()
        print(f"{d['index']:>4}  {d['offset']:>10}  {d['tag']:>6}  "
              f"{d['image_bytes']:>7}  {d['message_bytes']:>7}  {d['opaque_bytes']:>7}")
    print(f"\nframes {args.start}..{args.start + len(frames) - 1} of {len(pack.frames)}")
    return 0


def cmd_frame(args) -> int:
    pack = _pack(args)
    idx = args.index
    f = pack.frame(idx)
    out = f.to_dict()
    out["image_size"] = pack.image_size(idx) if f.image else None
    out["message"] = pack.message_summary(idx) if f.message else None
    print(json.dumps(out, indent=2))
    if args.message and f.message:
        print("\nfull message:")
        print(pack.message_json(idx))
    return 0


def cmd_extract(args) -> int:
    pack = _pack(args)
    out = Path(args.out)
    if out.suffix:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(pack.image_bytes(args.index))
        print(f"wrote {out} ({out.stat().st_size} bytes)")
        return 0
    out.mkdir(parents=True, exist_ok=True)
    n = 0
    for idx in _parse_frames(args.frames) or range(len(pack.frames)):
        if pack.frame(idx).image is None:
            continue
        (out / f"frame_{idx:05d}.jpg").write_bytes(pack.image_bytes(idx))
        n += 1
    print(f"wrote {n} images to {out}")
    return 0


def cmd_export(args) -> int:
    pack = _pack(args)
    channels = [c.strip() for c in args.channels.split(",")] if args.channels else None
    manifest = exporter.export(pack, args.out, channels, _parse_frames(args.frames))
    print(json.dumps(manifest, indent=2))
    return 0


def cmd_search(args) -> int:
    pack = _pack(args)
    print(json.dumps(pack.search(args.query, args.limit), indent=2))
    return 0


def cmd_mcp(args) -> int:
    from .mcp_server import main as serve
    return serve()


def cmd_ui(args) -> int:
    from .ui.app import main as run_ui
    return run_ui(args.pack)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="pack-parser", description="Read Matrix .pack recordings")
    sub = p.add_subparsers(dest="command", required=True)

    for name, fn, extra in (
        ("info", cmd_info, "print pack summary"),
        ("channels", cmd_channels, "list channels found in the recording header"),
        ("frames", cmd_frames, "list frames"),
        ("frame", cmd_frame, "inspect one frame"),
        ("extract", cmd_extract, "extract camera images"),
        ("export", cmd_export, "export selected channels/frames"),
        ("search", cmd_search, "search decoded strings"),
        ("mcp", cmd_mcp, "run the MCP stdio server"),
        ("ui", cmd_ui, "open the desktop app"),
    ):
        sp = sub.add_parser(name, help=extra)
        sp.set_defaults(func=fn)
        if name != "mcp":
            sp.add_argument("pack", nargs="?" if name == "ui" else None, help="path to .pack")
        if name == "channels":
            sp.add_argument("--json", action="store_true", help="machine readable output")
        if name == "frames":
            sp.add_argument("--start", type=int, default=0)
            sp.add_argument("--count", type=int, default=20)
        if name == "frame":
            sp.add_argument("index", type=int)
            sp.add_argument("--message", action="store_true", help="also dump the decoded message")
        if name == "extract":
            sp.add_argument("--out", required=True, help="output directory, or a .jpg path for one frame")
            sp.add_argument("--index", type=int, default=0, help="single frame index when --out is a file")
            sp.add_argument("--frames", help="frame selection, e.g. 0:100 or 1,4,9")
        if name == "export":
            sp.add_argument("--out", required=True)
            sp.add_argument("--channels", help=f"comma separated: {', '.join(exporter.CHANNELS)}")
            sp.add_argument("--frames", help="frame selection, e.g. 0:100 or 1,4,9")
        if name == "search":
            sp.add_argument("query")
            sp.add_argument("--limit", type=int, default=50)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except BrokenPipeError:
        return 0
    except Exception as exc:  # noqa: BLE001
        print(f"error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
