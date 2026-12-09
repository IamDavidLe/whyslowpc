"""Capability detection from observed probe behaviour.

The detector is deliberately separate from sampling.  Essential probes are
cheap enough to re-check on demand: permissions, power state, and attached
hardware can change while the background watcher is running.  Expensive
optional probes are explicitly requested rather than included here.
"""

from __future__ import annotations

import platform
import subprocess
from collections.abc import Callable, Mapping
from math import isfinite
from pathlib import Path
from types import MappingProxyType

import psutil

from whyslowpc.core import Capability

_TIMEOUT_S = 2
_OPTIONAL_NETWORK_TIMEOUT_S = 7


def _missing(identifier: str, detail: str) -> Capability:
    return Capability.missing(identifier, detail=detail)


def _unverified(identifier: str, exc: Exception) -> Capability:
    return Capability.unverified(identifier, detail=f"probe failed: {type(exc).__name__}: {exc}")


def _probe(identifier: str, fn: Callable[[], Capability]) -> Capability:
    """Keep one failed detector from affecting every other capability."""
    try:
        return fn()
    except Exception as exc:  # noqa: BLE001 - capability probing must not block collection
        return _unverified(identifier, exc)


def _cpu_frequency_is_dynamic() -> Capability:
    # A missing attribute is a definitive answer, not an unknown: psutil does
    # not expose cpu_freq on every macOS build, and an AttributeError escaping
    # to _probe would report "unverified" when we in fact probed and found out.
    probe = getattr(psutil, "cpu_freq", None)
    if not callable(probe):
        return _missing("cpu_frequency_is_dynamic", "psutil exposes no cpu_freq probe")
    frequency = probe()
    if frequency is None:
        return _missing("cpu_frequency_is_dynamic", "psutil.cpu_freq() returned no reading")
    current = getattr(frequency, "current", None)
    maximum = getattr(frequency, "max", None)
    if not all(isinstance(value, (int, float)) and isfinite(value) and value > 0
               for value in (current, maximum)):
        return _missing("cpu_frequency_is_dynamic", "psutil.cpu_freq() returned invalid MHz values")
    if platform.system() == "Darwin" and current == maximum:
        return _missing(
            "cpu_frequency_is_dynamic",
            "Apple Silicon psutil.cpu_freq() current equals max; response is static and not meaningful",
        )
    if current == maximum:
        return Capability.unverified(
            "cpu_frequency_is_dynamic",
            detail="one probe returned current MHz equal to max MHz; dynamic scaling was not verified",
        )
    return Capability.available(
        "cpu_frequency_is_dynamic",
        detail=f"psutil.cpu_freq() returned current={current} MHz, max={maximum} MHz",
    )


def _disk_busy_time() -> Capability:
    probe = getattr(psutil, "disk_io_counters", None)
    if not callable(probe):
        return _missing("disk_busy_time", "psutil exposes no disk_io_counters probe")
    counters = probe()
    if counters is None:
        return _missing("disk_busy_time", "psutil.disk_io_counters() returned no counters")
    busy_time = getattr(counters, "busy_time", None)
    if not isinstance(busy_time, (int, float)) or not isfinite(busy_time) or busy_time < 0:
        return _missing("disk_busy_time", "disk I/O counters expose no valid busy_time field")
    return Capability.available("disk_busy_time", detail="disk I/O counters expose busy_time in milliseconds")


def _disk_io_time() -> Capability:
    probe = getattr(psutil, "disk_io_counters", None)
    if not callable(probe):
        return _missing("disk_io_time", "psutil exposes no disk_io_counters probe")
    counters = probe()
    if counters is None:
        return _missing("disk_io_time", "psutil.disk_io_counters() returned no counters")
    fields = ("read_time", "write_time")
    if not all(isinstance(getattr(counters, field, None), (int, float))
               and getattr(counters, field) >= 0 for field in fields):
        return _missing("disk_io_time", "disk I/O counters expose no valid read_time/write_time fields")
    return Capability.available("disk_io_time", detail="disk I/O counters expose read_time and write_time")


def _per_process_disk_io() -> Capability:
    process_type = getattr(psutil, "Process", None)
    probe = getattr(process_type, "io_counters", None)
    if not callable(probe):
        return _missing("per_process_disk_io", "psutil.Process.io_counters is unavailable")
    assert process_type is not None
    counters = process_type().io_counters()
    if counters is None or not hasattr(counters, "write_bytes"):
        return _missing("per_process_disk_io", "process I/O probe returned no write_bytes counter")
    return Capability.available("per_process_disk_io", detail="psutil Process.io_counters returned write_bytes")


def probe_per_process_network() -> Capability:
    """Run the expensive optional macOS network-attribution probe.

    ``nettop`` waits for a complete sampling interval and takes about five
    seconds on Apple Silicon macOS 25.6, so it must never run during default
    capability detection.
    """
    if platform.system() != "Darwin":
        return _missing("per_process_network", "no unprivileged per-process network probe is implemented")
    result = subprocess.run(
        ["nettop", "-P", "-L", "1", "-x", "-J", "bytes_in,bytes_out"],
        capture_output=True,
        text=True,
        check=True,
        timeout=_OPTIONAL_NETWORK_TIMEOUT_S,
    )
    if not any("," in line and "." in line.split(",", 1)[0] for line in result.stdout.splitlines()):
        return _missing("per_process_network", "nettop returned no name.pid,bytes_in,bytes_out rows")
    return Capability.available(
        "per_process_network",
        detail="unprivileged nettop returned per-process byte-counter rows",
    )


def _per_process_network_not_probed() -> Capability:
    return Capability.unverified(
        "per_process_network",
        detail="not probed by default because macOS nettop takes about 5 seconds; request the optional probe",
    )


def _cpu_temperature() -> Capability:
    probe = getattr(psutil, "sensors_temperatures", None)
    if not callable(probe):
        return _missing("cpu_temperature", "psutil exposes no sensors_temperatures probe")
    temperatures = probe()
    readings = [entry.current for entries in temperatures.values() for entry in entries
                if isinstance(entry.current, (int, float)) and isfinite(entry.current)]
    if not readings:
        return _missing("cpu_temperature", "no valid CPU temperature sensor readings were returned")
    return Capability.available("cpu_temperature", detail="psutil returned at least one finite temperature")


def _thermal_throttle_counter() -> Capability:
    if platform.system() != "Linux":
        return _missing("thermal_throttle_counter", "no validated monotonic thermal throttle counter is implemented")
    counter_paths = Path("/sys/devices/system/cpu").glob(
        "cpu*/thermal_throttle/core_throttle_count"
    )
    counters = []
    for path in counter_paths:
        try:
            value = int(path.read_text().strip())
        except (OSError, ValueError):
            continue
        if value >= 0:
            counters.append(value)
    if not counters:
        return _missing(
            "thermal_throttle_counter",
            "Linux exposed no readable non-negative core_throttle_count counters",
        )
    return Capability.available(
        "thermal_throttle_counter",
        detail="Linux exposed monotonic core_throttle_count counter(s)",
    )


def _thermal_speed_limit() -> Capability:
    if platform.system() != "Darwin":
        return _missing("thermal_speed_limit", "no validated thermal speed-limit percentage is implemented")
    result = subprocess.run(["pmset", "-g", "therm"], capture_output=True, text=True,
                            check=True, timeout=_TIMEOUT_S)
    if "CPU_Speed_Limit" not in result.stdout:
        return _missing("thermal_speed_limit", "pmset -g therm returned no CPU_Speed_Limit")
    return Capability.available(
        "thermal_speed_limit",
        detail="pmset -g therm returned CPU_Speed_Limit percentage; not a throttle counter",
    )


def _platform_adapter(identifier: str, function_name: str) -> Capability:
    module_name = {"Darwin": "macos", "Linux": "linux", "Windows": "windows"}.get(platform.system())
    if module_name is None:
        return _missing(identifier, "no adapter exists for this operating system")
    module = __import__(f"whyslowpc.collector.{module_name}", fromlist=[function_name])
    value = getattr(module, function_name)()
    if function_name == "startup_items":
        if not isinstance(value, list):
            return _missing(identifier, "startup adapter did not return a list")
        return Capability.available(identifier, detail="startup adapter returned a list")
    raise AssertionError(f"unsupported platform adapter capability: {identifier}")


def _power_mode() -> Capability:
    probe = getattr(psutil, "sensors_battery", None)
    if not callable(probe):
        return _missing("power_mode", "psutil exposes no sensors_battery probe")
    battery = probe()
    if battery is None:
        return _missing("power_mode", "psutil.sensors_battery() returned no battery state")
    plugged = getattr(battery, "power_plugged", None)
    if not isinstance(plugged, bool):
        return _missing("power_mode", "psutil battery state exposed no boolean power_plugged value")
    return Capability.available(
        "power_mode",
        detail="psutil.sensors_battery() returned a current AC/battery state",
    )


def detect_capabilities() -> Mapping[str, Capability]:
    """Return fresh immutable capability evidence for essential metrics.

    Availability can change as a laptop is plugged in or hardware permissions
    change, so callers must not receive process-lifetime cached results.
    """
    probes: tuple[tuple[str, Callable[[], Capability]], ...] = (
        ("cpu_frequency_is_dynamic", _cpu_frequency_is_dynamic),
        ("disk_busy_time", _disk_busy_time),
        ("disk_io_time", _disk_io_time),
        ("per_process_disk_io", _per_process_disk_io),
        ("per_process_network", _per_process_network_not_probed),
        ("cpu_temperature", _cpu_temperature),
        ("thermal_throttle_counter", _thermal_throttle_counter),
        ("thermal_speed_limit", _thermal_speed_limit),
        ("startup_items", lambda: _platform_adapter("startup_items", "startup_items")),
        ("power_mode", _power_mode),
    )
    return MappingProxyType({identifier: _probe(identifier, probe) for identifier, probe in probes})
