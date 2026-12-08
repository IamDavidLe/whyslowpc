"""Repeatable one-hour sampler budget measurement: python tests/budget_measure.py."""

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

import psutil

from whyslowpc.collector import Sampler


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--seconds", type=float, default=3600)
    parser.add_argument("--interval", type=float, default=5)
    args = parser.parse_args()
    if args.seconds <= 0 or args.interval <= 0:
        parser.error("seconds and interval must be positive")

    command = [str(Path(sys.executable).with_name("whyslowpc")), "--version"]
    starts = []
    for _ in range(5):
        start = time.perf_counter()
        subprocess.run(command, check=True, stdout=subprocess.DEVNULL)
        starts.append(time.perf_counter() - start)

    process = psutil.Process()
    sampler = Sampler(interval_s=args.interval)
    cpu_start = process.cpu_times()
    start = time.monotonic()
    peak_rss = process.memory_info().rss
    ticks = 0
    while time.monotonic() - start < args.seconds:
        tick_start = time.monotonic()
        sampler.sample()
        ticks += 1
        peak_rss = max(peak_rss, process.memory_info().rss)
        remaining = args.seconds - (time.monotonic() - start)
        time.sleep(min(max(0.0, args.interval - (time.monotonic() - tick_start)), max(0.0, remaining)))
    elapsed = time.monotonic() - start
    cpu_end = process.cpu_times()
    cpu_pct = 100 * ((cpu_end.user + cpu_end.system) - (cpu_start.user + cpu_start.system)) / elapsed
    print(json.dumps({
        "duration_seconds": round(elapsed, 2), "ticks": ticks,
        "average_cpu_pct_of_one_core": round(cpu_pct, 4),
        "peak_rss_mb": round(peak_rss / 1_000_000, 2),
        "cold_start_seconds_max_of_5": round(max(starts), 4),
    }))


if __name__ == "__main__":
    main()
