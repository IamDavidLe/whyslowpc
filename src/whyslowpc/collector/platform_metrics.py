"""Optional platform measurements with explicit capability gates.

Every key is returned on every platform.  A metric that cannot be measured is
an explicit ``Measurement.unavailable`` rather than an omitted dictionary key.
"""

from __future__ import annotations

import platform
import subprocess
from collections.abc import Mapping
from datetime import datetime, timezone
from math import isfinite
from pathlib import Path
from typing import Any

import psutil

from whyslowpc.core import Capability, Measurement


def _at(collected_at: str | None) -> str:
    return collected_at or datetime.now(timezone.utc).isoformat()


def _unavailable(name: str, unit: str, reason: str, collected_at: str) -> Measurement:
    return Measurement.unavailable(name, reason=reason, unit=unit, source="native platform probe",
                                   scope="host", collected_at=collected_at)


def _gate(name: str, unit: str, capability: str, capabilities: Mapping[str, Capability],
          collected_at: str) -> Measurement | None:
    evidence = capabilities.get(capability)
    if evidence is None:
        return _unavailable(name, unit, f"capability {capability!r} was not supplied", collected_at)
    if not evidence.usable:
        return _unavailable(name, unit, f"capability {capability!r} is unavailable: {evidence.detail}",
                            collected_at)
    return None


def _number(name: str, unit: str, value: Any, *, source: str, collected_at: str,
            provenance: str = "measured") -> Measurement:
    if not isinstance(value, (int, float)) or not isfinite(value) or value < 0:
        return Measurement.invalid(name, reason="probe returned an invalid negative or non-finite value",
                                   unit=unit, source=source, scope="host", collected_at=collected_at)
    return Measurement.ok(name, float(value), unit=unit, source=source, scope="host",
                          collected_at=collected_at, provenance=provenance)  # type: ignore[arg-type]


def net_bytes_per_process(capabilities: Mapping[str, Capability], *, collected_at: str | None = None
                          ) -> Measurement:
    """Advertise optional macOS process attribution; sampler obtains its per-PID values lazily."""
    timestamp = _at(collected_at)
    blocked = _gate("net_bytes_per_process", "bytes/s", "per_process_network", capabilities, timestamp)
    if blocked is not None:
        return blocked
    return _unavailable("net_bytes_per_process", "bytes/s",
                        "per-process nettop sampling must be explicitly requested", timestamp)


def per_process_network_rates(capabilities: Mapping[str, Capability], *, elapsed_s: float | None,
                              previous: Mapping[int, int] | None = None,
                              collected_at: str | None = None) -> tuple[dict[int, Measurement], dict[int, int]]:
    """Return macOS nettop per-PID rates after an explicitly requested probe.

    ``nettop`` reports byte counters.  Rates are derived only from consecutive
    counters and therefore remain absent for the first optional sample.
    """
    timestamp = _at(collected_at)
    blocked = _gate("net_bytes_per_process", "bytes/s", "per_process_network", capabilities, timestamp)
    if blocked is not None:
        return {}, {}
    try:
        result = subprocess.run(
            ["nettop", "-P", "-L", "1", "-x", "-J", "bytes_in,bytes_out"], capture_output=True,
            text=True, check=True, timeout=7,
        )
    except (OSError, subprocess.SubprocessError):
        return {}, {}
    counters: dict[int, int] = {}
    for line in result.stdout.splitlines():
        try:
            process, received, sent = line.rsplit(",", 2)
            pid = int(process.rsplit(".", 1)[1])
            counters[pid] = int(received) + int(sent)
        except (IndexError, ValueError):
            continue
    if elapsed_s is None or previous is None:
        return {}, counters
    rates: dict[int, Measurement] = {}
    for pid, total in counters.items():
        old = previous.get(pid)
        if old is None:
            continue
        if total < old:
            rates[pid] = Measurement.invalid(
                "net_bytes_per_process", reason="nettop byte counter reset", unit="bytes/s",
                source="nettop", scope=f"process:{pid}", collected_at=timestamp,
            )
        else:
            rates[pid] = Measurement.ok(
                "net_bytes_per_process", (total - old) / elapsed_s, unit="bytes/s", source="nettop",
                scope=f"process:{pid}", collected_at=timestamp, provenance="derived",
            )
    return rates, counters


def thermal_throttle_events(capabilities: Mapping[str, Capability], *, previous: int | None = None,
                            collected_at: str | None = None) -> Measurement:
    timestamp = _at(collected_at)
    blocked = _gate("thermal_throttle_events", "count", "thermal_throttle_counter", capabilities, timestamp)
    if blocked is not None:
        return blocked
    if platform.system() != "Linux":
        return _unavailable("thermal_throttle_events", "count", "Linux-only counter", timestamp)
    values = []
    for path in Path("/sys/devices/system/cpu").glob("cpu*/thermal_throttle/core_throttle_count"):
        try:
            values.append(int(path.read_text().strip()))
        except (OSError, ValueError):
            continue
    if not values:
        return _unavailable("thermal_throttle_events", "count", "no readable core_throttle_count", timestamp)
    total = sum(values)
    if previous is None:
        return _unavailable("thermal_throttle_events", "count", "no prior counter sample", timestamp)
    if total < previous:
        return Measurement.invalid("thermal_throttle_events", reason="counter reset", unit="count",
                                   source="Linux core_throttle_count", scope="host", collected_at=timestamp)
    return _number("thermal_throttle_events", "count", total - previous,
                   source="Linux core_throttle_count", collected_at=timestamp)


def thermal_speed_limit_pct(capabilities: Mapping[str, Capability], *, collected_at: str | None = None
                            ) -> Measurement:
    timestamp = _at(collected_at)
    blocked = _gate("thermal_speed_limit_pct", "percent", "thermal_speed_limit", capabilities, timestamp)
    if blocked is not None:
        return blocked
    result = subprocess.run(["pmset", "-g", "therm"], capture_output=True, text=True, check=True, timeout=2)
    for line in result.stdout.splitlines():
        if "CPU_Speed_Limit" in line:
            value = line.rsplit("=", 1)[-1].strip().rstrip("%")
            metric = _number("thermal_speed_limit_pct", "percent", float(value),
                             source="pmset -g therm", collected_at=timestamp)
            if metric.is_available and metric.require() <= 100:
                return metric
            return Measurement.invalid("thermal_speed_limit_pct", reason="CPU_Speed_Limit was outside 0-100",
                                       unit="percent", source="pmset -g therm", scope="host", collected_at=timestamp)
    return _unavailable("thermal_speed_limit_pct", "percent",
                        "pmset -g therm returned no CPU_Speed_Limit under this load", timestamp)


def cpu_clock_achieved_pct(capabilities: Mapping[str, Capability], *, collected_at: str | None = None
                           ) -> Measurement:
    timestamp = _at(collected_at)
    blocked = _gate("cpu_clock_achieved_pct", "percent", "cpu_frequency_is_dynamic", capabilities, timestamp)
    if blocked is not None:
        return blocked
    return _unavailable("cpu_clock_achieved_pct", "percent",
                        "Windows native current-clock probe is not yet validated", timestamp)


def disk_utilization_pct(capabilities: Mapping[str, Capability], *, elapsed_s: float | None = None,
                         previous_busy_ms: float | None = None, collected_at: str | None = None) -> Measurement:
    timestamp = _at(collected_at)
    blocked = _gate("disk_utilization_pct", "percent", "disk_busy_time", capabilities, timestamp)
    if blocked is not None:
        return blocked
    counters = psutil.disk_io_counters()
    busy = getattr(counters, "busy_time", None)
    if elapsed_s is None or previous_busy_ms is None:
        return _unavailable("disk_utilization_pct", "percent", "no prior busy_time sample", timestamp)
    if not isinstance(busy, (int, float)) or busy < previous_busy_ms:
        return Measurement.invalid("disk_utilization_pct", reason="busy_time counter reset or invalid", unit="percent",
                                   source="psutil.disk_io_counters.busy_time", scope="host", collected_at=timestamp)
    return _number("disk_utilization_pct", "percent", (busy - previous_busy_ms) / (elapsed_s * 10),
                   source="psutil.disk_io_counters.busy_time", collected_at=timestamp)


def disk_queue_depth(capabilities: Mapping[str, Capability], *, elapsed_s: float | None = None,
                     previous: Any = None, collected_at: str | None = None) -> Measurement:
    timestamp = _at(collected_at)
    blocked = _gate("disk_queue_depth", "ratio", "disk_io_time", capabilities, timestamp)
    if blocked is not None:
        return blocked
    counters = psutil.disk_io_counters()
    if elapsed_s is None or previous is None:
        return _unavailable("disk_queue_depth", "ratio", "no prior disk I/O sample", timestamp)
    current_read = getattr(counters, "read_time", None)
    current_write = getattr(counters, "write_time", None)
    previous_read = getattr(previous, "read_time", None)
    previous_write = getattr(previous, "write_time", None)
    if (not isinstance(current_read, (int, float)) or not isinstance(current_write, (int, float))
            or not isinstance(previous_read, (int, float))
            or not isinstance(previous_write, (int, float))):
        return _unavailable("disk_queue_depth", "ratio", "read/write service times unavailable", timestamp)
    delta = (current_read - previous_read) + (current_write - previous_write)
    if delta < 0:
        return Measurement.invalid("disk_queue_depth", reason="service-time counter reset", unit="ratio",
                                   source="psutil.disk_io_counters", scope="host", collected_at=timestamp)
    return _number("disk_queue_depth", "ratio", delta / (elapsed_s * 1000),
                   source="psutil read_time + write_time", collected_at=timestamp, provenance="derived")


def disk_throughput_bps(capabilities: Mapping[str, Capability], *, elapsed_s: float | None = None,
                        previous: Any = None, collected_at: str | None = None) -> Measurement:
    timestamp = _at(collected_at)
    blocked = _gate("disk_throughput_bps", "bytes/s", "disk_io_time", capabilities, timestamp)
    if blocked is not None:
        return blocked
    counters = psutil.disk_io_counters()
    if elapsed_s is None or previous is None:
        return _unavailable("disk_throughput_bps", "bytes/s", "no prior disk I/O sample", timestamp)
    fields = ("read_bytes", "write_bytes")
    if not all(isinstance(getattr(item, field, None), (int, float)) for item in (counters, previous) for field in fields):
        return _unavailable("disk_throughput_bps", "bytes/s", "byte counters unavailable", timestamp)
    delta = sum(getattr(counters, field) - getattr(previous, field) for field in fields)
    if delta < 0:
        return Measurement.invalid("disk_throughput_bps", reason="byte counter reset", unit="bytes/s",
                                   source="psutil.disk_io_counters", scope="host", collected_at=timestamp)
    return _number("disk_throughput_bps", "bytes/s", delta / elapsed_s,
                   source="psutil disk byte counters", collected_at=timestamp, provenance="derived")


def disk_latency_ms(capabilities: Mapping[str, Capability], *, elapsed_s: float | None = None,
                    previous: Any = None, collected_at: str | None = None) -> Measurement:
    timestamp = _at(collected_at)
    blocked = _gate("disk_latency_ms", "ms", "disk_io_time", capabilities, timestamp)
    if blocked is not None:
        return blocked
    counters = psutil.disk_io_counters()
    if previous is None:
        return _unavailable("disk_latency_ms", "ms", "no prior disk I/O sample", timestamp)
    times = sum(getattr(counters, field, -1) - getattr(previous, field, -1) for field in ("read_time", "write_time"))
    operations = sum(getattr(counters, field, -1) - getattr(previous, field, -1)
                     for field in ("read_count", "write_count"))
    if times < 0 or operations < 0:
        return Measurement.invalid("disk_latency_ms", reason="disk counter reset or missing fields", unit="ms",
                                   source="psutil.disk_io_counters", scope="host", collected_at=timestamp)
    if operations == 0:
        return _unavailable("disk_latency_ms", "ms", "no completed disk operations in interval", timestamp)
    return _number("disk_latency_ms", "ms", times / operations,
                   source="psutil disk service-time counters", collected_at=timestamp, provenance="derived")


def collect_platform_metrics(capabilities: Mapping[str, Capability], *, elapsed_s: float | None = None,
                             previous_disk: Any = None, previous_busy_ms: float | None = None,
                             previous_throttle_events: int | None = None,
                             collected_at: str | None = None) -> dict[str, Measurement]:
    """Return all #22 metrics, including explicit unsupported measurements."""
    timestamp = _at(collected_at)
    return {
        "net_bytes_per_process": net_bytes_per_process(capabilities, collected_at=timestamp),
        "thermal_throttle_events": thermal_throttle_events(capabilities, previous=previous_throttle_events, collected_at=timestamp),
        "thermal_speed_limit_pct": thermal_speed_limit_pct(capabilities, collected_at=timestamp),
        "cpu_clock_achieved_pct": cpu_clock_achieved_pct(capabilities, collected_at=timestamp),
        "disk_utilization_pct": disk_utilization_pct(capabilities, elapsed_s=elapsed_s, previous_busy_ms=previous_busy_ms, collected_at=timestamp),
        "disk_queue_depth": disk_queue_depth(capabilities, elapsed_s=elapsed_s, previous=previous_disk, collected_at=timestamp),
        "disk_throughput_bps": disk_throughput_bps(capabilities, elapsed_s=elapsed_s, previous=previous_disk, collected_at=timestamp),
        "disk_latency_ms": disk_latency_ms(capabilities, elapsed_s=elapsed_s, previous=previous_disk, collected_at=timestamp),
    }
