#!/usr/bin/env python
"""Render dashboard screenshots as PNGs you can actually look at.

A green Textual suite does not prove layout. ``run_test`` swallows layout
failures, so every UI defect found in this project so far -- a flat
sparkline, truncated detail text, a collapsed 72-column grid, a History tab
rendering the wrong panel entirely -- passed the suite and was caught only by
converting the output and looking at it.

The missing half used to be conversion. ``App.save_screenshot`` writes SVG,
and an agent cannot read an SVG: it has to be rasterised first. Without that
step the loop depends on a human converting files by hand, which is both a
bottleneck and the reason a worker can be honestly unable to self-verify.

    python tools/shoot.py --out shots
    python tools/shoot.py --tab history --width 70 --state empty

Every run prints the PNG paths. Open them. If a PNG is missing, this exits
non-zero rather than letting a caller believe it verified something.

Conversion uses qlmanage, which is macOS-only and present by default. On
other platforms pass --no-convert and rasterise the SVGs however you like;
the SVGs themselves are always written.
"""
from __future__ import annotations

import argparse
import asyncio
import shutil
import subprocess
import sys
from pathlib import Path

TABS = ("overview", "processes", "diagnostics", "history", "ask")

#: The four conditions that have actually produced defects here, so the
#: default run reproduces the states worth looking at rather than one happy
#: path. Width 70 is below the NARROW_COLUMNS reflow threshold.
DEFAULT_MATRIX = (
    ("overview", 100, 34, "populated"),
    ("diagnostics", 100, 34, "populated"),
    ("diagnostics", 70, 34, "populated"),
    ("history", 100, 34, "populated"),
    ("history", 100, 34, "empty"),
    ("history", 100, 34, "unavailable"),
    ("history", 70, 34, "populated"),
    ("processes", 70, 34, "populated"),
)

PROCS = [
    {"name": "bird", "cpu_pct": 88.6, "ram_gb": 0.3, "pid": 1},
    {"name": "Google Chrome Helper", "cpu_pct": 23.0, "ram_gb": 0.2, "pid": 2},
    {"name": "Google Chrome Helper", "cpu_pct": 19.2, "ram_gb": 0.4, "pid": 3},
    {"name": "Python", "cpu_pct": 13.0, "ram_gb": 0.1, "pid": 4},
    {"name": "Terminal", "cpu_pct": 12.1, "ram_gb": 0.1, "pid": 5},
]
CURVE = [31, 33, 34, 36, 35, 37, 38, 40, 42, 41, 39, 38]


def snapshot() -> dict:
    return {
        "samples": [
            {"t": f"2026-12-11T07:{m:02d}:00+00:00", "cpu_pct": float(c),
             "ram_pct": 78.0, "swap_used_gb": 6.2, "disk_busy_pct": None,
             "procs": PROCS}
            for m, c in enumerate(CURVE)
        ],
        "ram_gb": 16.0,
        "errors": [],
    }


class Stub:
    def snapshot(self) -> dict:
        return snapshot()


class _Record:
    """One persisted minute, shaped like the real store's record."""

    def __init__(self, cpu_pct: float, ram_pct: float, swap_used_gb: float) -> None:
        self.cpu_pct = cpu_pct
        self.ram_pct = ram_pct
        self.swap_used_gb = swap_used_gb


class HistoryStub:
    """A history store in one of the three states the UI must distinguish.

    The dashboard builds a real HistoryStore when it is handed None, which
    reads whatever happens to be on the machine running the shot. That made
    every state render the same picture and the state name in the filename a
    lie. Each state is now constructed explicitly.
    """

    def __init__(self, state: str) -> None:
        self.state = state
        self.available = state != "unavailable"
        self.unavailable_reason = (
            "the history database could not be opened" if state == "unavailable" else None
        )

    def minutes(self, days: int = 7) -> list[_Record]:
        if self.state != "populated":
            return []
        return [_Record(cpu, 67.8 + cpu / 8, 1.4 + cpu / 24) for cpu in CURVE]


def analyze(snap: dict):
    from whyslowpc.analyzer import analyze_results
    from whyslowpc.collector.capabilities import detect_capabilities
    return analyze_results(snap, detect_capabilities())


async def _shoot(tab: str, width: int, height: int, state: str, out: Path) -> Path:
    from whyslowpc.ui.dashboard import Dashboard

    app = Dashboard(Stub(), version="0.1.0", analyze=analyze,
                    history_store=HistoryStub(state))
    async with app.run_test(size=(width, height)) as pilot:
        await pilot.pause()
        if hasattr(app, "action_show"):
            app.action_show(tab)
        if tab == "processes" and hasattr(app, "select_rank"):
            app.select_rank(1)
        await pilot.pause()
        target = out / f"{tab}-{width}x{height}-{state}.svg"
        app.save_screenshot(str(target))
    return target


def convert(svg: Path) -> Path | None:
    """Rasterise one SVG with qlmanage, returning the PNG or None."""
    if shutil.which("qlmanage") is None:
        return None
    subprocess.run(["qlmanage", "-t", "-s", "1600", "-o", str(svg.parent), str(svg)],
                   check=False, capture_output=True)
    png = svg.parent / f"{svg.name}.png"
    return png if png.exists() else None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--tab", choices=TABS)
    parser.add_argument("--width", type=int, default=100)
    parser.add_argument("--height", type=int, default=34)
    parser.add_argument("--state", default="populated",
                        help="Label only; seed the store yourself for empty/unavailable.")
    parser.add_argument("--out", default="shots", type=Path)
    parser.add_argument("--no-convert", action="store_true",
                        help="Write SVGs only. Use off macOS, where qlmanage is absent.")
    args = parser.parse_args()

    args.out.mkdir(parents=True, exist_ok=True)
    jobs = ([(args.tab, args.width, args.height, args.state)] if args.tab
            else list(DEFAULT_MATRIX))

    failures = 0
    for tab, width, height, state in jobs:
        svg = asyncio.run(_shoot(tab, width, height, state, args.out))
        if args.no_convert:
            print(f"  svg {svg}")
            continue
        png = convert(svg)
        if png is None:
            print(f"  FAILED to rasterise {svg}", file=sys.stderr)
            failures += 1
        else:
            print(f"  png {png}")

    if failures:
        print(f"\n{failures} screenshot(s) produced no PNG. A missing image is not a pass.",
              file=sys.stderr)
        return 1
    if not args.no_convert:
        print("\nNow OPEN them. A green test suite has passed through every UI defect "
              "found in this project; looking at the pixels is what caught them.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
