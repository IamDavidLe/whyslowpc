"""macOS-specific probes, using only public user-visible locations."""

import subprocess
from pathlib import Path


def startup_items() -> list[dict[str, str | float | None]]:
    items: list[dict[str, str | float | None]] = []
    # "source" carries a stable label, never str(directory): the user directory
    # lives under Path.home() and would publish the account name through
    # report.payload(), which embeds the raw snapshot in --json. windows.py
    # already stores a label ("HKCU Run") for the same reason.
    locations = (
        (Path.home() / "Library/LaunchAgents", "User LaunchAgents"),
        (Path("/Library/LaunchAgents"), "System LaunchAgents"),
    )
    for directory, label in locations:
        if directory.exists():
            items.extend({"name": p.stem, "source": label, "last_used_days": None}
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


def _sysctl(key: str) -> str | None:
    result = subprocess.run(
        ["sysctl", "-n", key],
        capture_output=True,
        text=True,
        check=True,
        timeout=2,
    )
    return " ".join(result.stdout.split()) or None


def cpu_model() -> str | None:
    """Return the macOS CPU brand string, falling back to hardware model."""
    try:
        model = _sysctl("machdep.cpu.brand_string")
    except subprocess.CalledProcessError:
        model = None
    return model or _sysctl("hw.model")
