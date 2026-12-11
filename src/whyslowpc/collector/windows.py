"""Windows-specific probes."""

import importlib
import subprocess
from typing import Any


def startup_items() -> list[dict[str, str | float | None]]:
    winreg: Any = importlib.import_module("winreg")

    items: list[dict[str, str | float | None]] = []
    key_path = r"Software\Microsoft\Windows\CurrentVersion\Run"
    for hive, source in ((winreg.HKEY_CURRENT_USER, "HKCU Run"),
                         (winreg.HKEY_LOCAL_MACHINE, "HKLM Run")):
        try:
            with winreg.OpenKey(hive, key_path) as key:
                count = winreg.QueryInfoKey(key)[1]
                for index in range(count):
                    name, _, _ = winreg.EnumValue(key, index)
                    items.append({"name": name, "source": source, "last_used_days": None})
        except OSError:
            continue
    return items


def power_mode() -> str:
    result = subprocess.run(["powercfg", "/getactivescheme"], capture_output=True, text=True,
                            check=True, timeout=2)
    if "a1841308-3541-4fab-bc81-f71556f20b4a" in result.stdout.lower():
        return "battery_saver"
    return "unknown"


def temperature_c() -> None:
    return None


def net_link_mbps() -> None:
    return None


def cpu_model() -> str | None:
    """Return ProcessorNameString from the Windows CentralProcessor registry key."""
    winreg: Any = importlib.import_module("winreg")
    key_path = r"HARDWARE\DESCRIPTION\System\CentralProcessor\0"
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key_path) as key:
        value, _ = winreg.QueryValueEx(key, "ProcessorNameString")
    if not isinstance(value, str):
        return None
    return " ".join(value.replace("\x00", " ").split()) or None
