"""Linux-specific probes."""

import subprocess
from pathlib import Path


def startup_items() -> list[dict[str, str | float | None]]:
    items: list[dict[str, str | float | None]] = []
    for directory in (Path.home() / ".config/autostart", Path("/etc/xdg/autostart")):
        if directory.exists():
            items.extend({"name": p.stem, "source": str(directory), "last_used_days": None}
                         for p in directory.glob("*.desktop"))
    return items


def power_mode() -> str:
    result = subprocess.run(["powerprofilesctl", "get"], capture_output=True, text=True,
                            check=True, timeout=2)
    if result.stdout.strip() == "power-saver":
        return "battery_saver"
    return "unknown"


def temperature_c() -> float | None:
    readings = []
    for path in Path("/sys/class/thermal").glob("thermal_zone*/temp"):
        try:
            readings.append(int(path.read_text().strip()) / 1000)
        except (OSError, ValueError):
            continue
    return max(readings) if readings else None


def net_link_mbps() -> float | None:
    speeds = []
    for interface in Path("/sys/class/net").iterdir():
        try:
            if interface.name == "lo" or (interface / "operstate").read_text().strip() != "up":
                continue
            speed = int((interface / "speed").read_text().strip())
            if speed > 0:
                speeds.append(float(speed))
        except (OSError, ValueError):
            continue
    return speeds[0] if len(speeds) == 1 else None
