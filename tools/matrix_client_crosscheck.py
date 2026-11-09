#!/usr/bin/env python3
"""Compare a Pack Parser extraction with a Matrix Client export.

Examples::

    python tools/matrix_client_crosscheck.py --pack drive.pack \
        --matrix-export matrix_frames.json --report crosscheck.json

    python tools/matrix_client_crosscheck.py --pack drive.pack \
        --matrix-client "C:/apps/matrix-client-v3.exe"

The current Matrix Client build is GUI-only.  Without a decoder/export, the
script exits with status 2 and explains what input is needed; it never claims a
comparison it could not perform.
"""

from __future__ import annotations

import argparse
import json
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from packparser import open_pack
from packparser.matrix_crosscheck import (
    compare_snapshots,
    load_matrix_export,
    pack_snapshot,
    probe_matrix_client,
)


def _run_matrix_command(template: str, client: str, pack: str, out_dir: str) -> None:
    command = template.format(client=client, pack=pack, out=out_dir)
    args = shlex.split(command, posix=False)
    # ``posix=False`` keeps Windows path backslashes intact but also leaves the
    # quotes around arguments that contain spaces.  Strip one matching pair so
    # subprocess receives the actual path.
    args = [
        arg[1:-1]
        if len(arg) >= 2 and arg[0] == arg[-1] and arg[0] in "\"'"
        else arg
        for arg in args
    ]
    completed = subprocess.run(args, capture_output=True, text=True, check=False)
    if completed.returncode != 0:
        raise RuntimeError(
            f"Matrix export command failed ({completed.returncode}): "
            f"{completed.stderr or completed.stdout}"
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pack", required=True, help="Matrix .pack recording")
    parser.add_argument(
        "--matrix-export",
        help="JSON document produced by the Matrix Client/decoder",
    )
    parser.add_argument(
        "--matrix-client",
        help="Matrix Client executable; without an export CLI this probes --help",
    )
    parser.add_argument(
        "--matrix-command",
        help="Optional command template using {client}, {pack}, {out}",
    )
    parser.add_argument(
        "--matrix-out",
        help="Directory written by --matrix-command (default: a temp directory)",
    )
    parser.add_argument(
        "--report",
        help="Write the comparison/probe report to this JSON file",
    )
    parser.add_argument(
        "--position-tolerance",
        type=float,
        default=0.35,
        help="Maximum object/lane position difference in metres (default: 0.35)",
    )
    parser.add_argument(
        "--speed-tolerance",
        type=float,
        default=0.5,
        help="Maximum ego speed difference in km/h (default: 0.5)",
    )
    parser.add_argument(
        "--probe-timeout",
        type=float,
        default=8.0,
        help="Seconds to wait for Matrix Client --help (default: 8)",
    )
    args = parser.parse_args(argv)

    pack = open_pack(args.pack)
    matrix_export = args.matrix_export
    client = args.matrix_client or ""
    probe = None
    temp_dir = None

    if not matrix_export and args.matrix_command:
        if not client:
            parser.error("--matrix-command needs --matrix-client")
        temp_dir = tempfile.TemporaryDirectory(prefix="matrix-crosscheck-")
        out_dir = args.matrix_out or temp_dir.name
        Path(out_dir).mkdir(parents=True, exist_ok=True)
        _run_matrix_command(args.matrix_command, client, args.pack, out_dir)
        matrix_export = out_dir

    if not matrix_export:
        if client:
            probe = probe_matrix_client(client, args.probe_timeout)
            report = {
                "status": probe.status,
                "detail": probe.detail,
                "matrix_client": str(client),
                "pack": str(pack.path),
                "frames": len(pack.frames),
                "stdout": probe.stdout[:4000],
                "stderr": probe.stderr[:4000],
            }
        else:
            report = {
                "status": "blocked",
                "detail": "No Matrix export supplied and no Matrix Client probed.",
                "pack": str(pack.path),
                "frames": len(pack.frames),
            }
        text = json.dumps(report, indent=2)
        print(text)
        if args.report:
            Path(args.report).write_text(text, encoding="utf-8")
        return 2

    expected = pack_snapshot(pack)
    actual = load_matrix_export(matrix_export)
    comparison = compare_snapshots(
        expected,
        actual,
        position_tolerance_m=args.position_tolerance,
        speed_tolerance_kph=args.speed_tolerance,
    )
    comparison.update({
        "status": "compared",
        "pack": str(pack.path),
        "matrix_export": str(matrix_export),
    })
    text = json.dumps(comparison, indent=2, default=str)
    print(text)
    if args.report:
        Path(args.report).write_text(text, encoding="utf-8")
    if temp_dir is not None:
        temp_dir.cleanup()
    return 0 if comparison["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
