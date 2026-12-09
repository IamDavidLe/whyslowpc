"""Capability detection from observed probe behaviour.

The detector is deliberately separate from sampling.  Capabilities tend to
change slowly, so probing them once per process avoids extra work in each
five-second collection tick.
"""

from __future__ import annotations

import platform
import subprocess
from collections.abc import Callable
from functools import lru_cache
from math import isfinite

import psutil

from whyslowpc.core import Capability

_TIMEOUT_S = 2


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
    frequency = psutil.cpu_freq()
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
        return _missing(
            "cpu_frequency_is_dynamic",
            "one probe returned current MHz equal to max MHz; dynamic scaling was not verified",
        )
    return Capability.available(
        "cpu_frequency_is_dynamic",
        detail=f"psutil.cpu_freq() returned current={current} MHz, max={maximum} MHz",
    )


def _disk_busy_time() -> Capability:
    counters = psutil.disk_io_counters()
    if counters is None:
        return _missing("disk_busy_time", "psutil.disk_io_counters() returned no counters")
    busy_time = getattr(counters, "busy_time", None)
    if not isinstance(busy_time, (int, float)) or not isfinite(busy_time) or busy_time < 0:
        return _missing("disk_busy_time", "disk I/O counters expose no valid busy_time field")
    return Capability.available("disk_busy_time", detail="disk I/O counters expose busy_time in milliseconds")


def _disk_io_time() -> Capability:
    counters = psutil.disk_io_counters()
    if counters is None:
        return _missing("disk_io_time", "psutil.disk_io_counters() returned no counters")
    fields = ("read_time", "write_time")
    if not all(isinstance(getattr(counters, field, None), (int, float))
               and getattr(counters, field) >= 0 for field in fields):
        return _missing("disk_io_time", "disk I/O counters expose no valid read_time/write_time fields")
    return Capability.available("disk_io_time", detail="disk I/O counters expose read_time and write_time")


def _per_process_disk_io() -> Capability:
    if not hasattr(psutil.Process, "io_counters"):
        return _missing("per_process_disk_io", "psutil.Process.io_counters is unavailable")
    counters = psutil.Process().io_counters()
    if counters is None or not hasattr(counters, "write_bytes"):
        return _missing("per_process_disk_io", "process I/O probe returned no write_bytes counter")
    return Capability.available("per_process_disk_io", detail="psutil Process.io_counters returned write_bytes")


def _per_process_network() -> Capability:
    if platform.system() != "Darwin":
        return _missing("per_process_network", "no unprivileged per-process network probe is implemented")
    result = subprocess.run(
        ["nettop", "-P", "-L", "1", "-x", "-J", "bytes_in,bytes_out"],
        capture_output=True,
        text=True,
        check=True,
        timeout=_TIMEOUT_S,
    )
    if not any("," in line and "." in line.split(",", 1)[0] for line in result.stdout.splitlines()):
        return _missing("per_process_network", "nettop returned no name.pid,bytes_in,bytes_out rows")
    return Capability.available(
        "per_process_network",
        detail="unprivileged nettop returned per-process byte-counter rows",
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
    if platform.system() != "Darwin":
        return _missing("thermal_throttle_counter", "no validated thermal throttle counter is implemented")
    result = subprocess.run(["pmset", "-g", "therm"], capture_output=True, text=True,
                            check=True, timeout=_TIMEOUT_S)
    if "CPU_Speed_Limit" not in result.stdout:
        return _missing("thermal_throttle_counter", "pmset -g therm returned no CPU_Speed_Limit")
    return Capability.available(
        "thermal_throttle_counter",
        detail="pmset -g therm returned CPU_Speed_Limit; validate under sustained load before use",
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
    if value == "unknown":
        return _missing(identifier, "power-mode adapter reported unknown")
    if value not in {"ac", "battery", "battery_saver"}:
        return _missing(identifier, "power-mode adapter returned an invalid state")
    return Capability.available(identifier, detail=f"power-mode adapter returned {value}")


@lru_cache(maxsize=1)
def detect_capabilities() -> dict[str, Capability]:
    """Return process-lifetime cached capability evidence for known metrics."""
    probes: tuple[tuple[str, Callable[[], Capability]], ...] = (
        ("cpu_frequency_is_dynamic", _cpu_frequency_is_dynamic),
        ("disk_busy_time", _disk_busy_time),
        ("disk_io_time", _disk_io_time),
        ("per_process_disk_io", _per_process_disk_io),
        ("per_process_network", _per_process_network),
        ("cpu_temperature", _cpu_temperature),
        ("thermal_throttle_counter", _thermal_throttle_counter),
        ("startup_items", lambda: _platform_adapter("startup_items", "startup_items")),
        ("power_mode", lambda: _platform_adapter("power_mode", "power_mode")),
    )
    return {identifier: _probe(identifier, probe) for identifier, probe in probes}
