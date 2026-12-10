"""Screenshot the dashboard. A green Textual suite does not prove layout."""
import asyncio, sys
from whyslowpc.ui.dashboard import Dashboard
from whyslowpc.analyzer import analyze_results
from whyslowpc.collector.capabilities import detect_capabilities

PROCS = [
    {"name": "bird", "cpu_pct": 88.6, "ram_gb": 0.3, "pid": 1},
    {"name": "Google Chrome Helper", "cpu_pct": 23.0, "ram_gb": 0.2, "pid": 2},
    {"name": "Google Chrome", "cpu_pct": 19.2, "ram_gb": 0.4, "pid": 3},
    {"name": "Python", "cpu_pct": 13.0, "ram_gb": 0.1, "pid": 4},
    {"name": "Terminal", "cpu_pct": 12.1, "ram_gb": 0.1, "pid": 5},
]
CURVE = [31, 33, 34, 36, 35, 37, 38, 40, 42, 41, 39, 38]
SNAP = {
    "samples": [
        {"t": f"2026-12-10T07:{m:02d}:00+00:00", "cpu_pct": float(c), "ram_pct": 78.0,
         "swap_used_gb": 6.2, "disk_busy_pct": None, "procs": PROCS}
        for m, c in enumerate(CURVE)
    ],
    "errors": [],
}


class Stub:
    def snapshot(self): return SNAP


def analyze(snapshot):
    return analyze_results(snapshot, detect_capabilities())


async def main(tab: str, width: int, height: int, out: str) -> None:
    app = Dashboard(Stub(), version="0.1.0", analyze=analyze)
    async with app.run_test(size=(width, height)) as pilot:
        await pilot.pause()
        app.action_show(tab)
        if tab == "processes":
            app.select_rank(1)
        await pilot.pause()
        await pilot.pause()
        app.save_screenshot(out)


if __name__ == "__main__":
    tab, w, h, out = sys.argv[1], int(sys.argv[2]), int(sys.argv[3]), sys.argv[4]
    asyncio.run(main(tab, w, h, out))
