"""macOS-specific probes, using only public user-visible locations."""

import subprocess
from pathlib import Path


def startup_items() -> list[dict[str, str | float | None]]:
    items: list[dict[str, str | float | None]] = []
    for directory in (Path.home() / "Library/LaunchAgents", Path("/Library/LaunchAgents")):
        if directory.exists():
            items.extend({"name": p.stem, "source": str(directory), "last_used_days": None}
                         for p in directory.glob("*.plist"))
    return items


def power_mode() -> str:
    result = subprocess.run(["pmset", "-g"], capture_output=True, text=True, check=True,
                            timeout=2)
    if any(line.strip().startswith("lowpowermode") and line.split()[-1] == "1"
           for line in result.stdout.splitlines()):
        return "battery_saver"
    return "unknown"


def temperature_c() -> None:
    return None


def net_link_mbps() -> None:
    return None
