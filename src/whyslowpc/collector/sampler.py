"""Five-second sampler and bounded ten-minute history.

``legacy_snapshot`` is a compatibility projection scheduled for deletion in
#24.  Until then, probes are validated into ``Measurement`` objects first and
the historic dict shape is derived from that single source of truth.
"""

import importlib
import os
import platform
import threading
import time
from collections import deque
from collections.abc import Mapping
from datetime import datetime, timezone
from math import isfinite
from types import MappingProxyType
from typing import Any

import psutil

from whyslowpc.core import Measurement

GIB = 1024 ** 3

# cpu_pct is nullable because the first reading in a process is psutil's
# priming value and is deliberately not published. Without it here,
# legacy_snapshot flattens the absence to 0.0 and the dashboard reports an
# idle machine -- which is precisely the failure this project exists to stop.

_METRIC_UNITS = {
    "cpu_pct": "percent",
    "ram_pct": "percent",
    "ram_used_gb": "GiB",
    "swap_used_gb": "GiB",
    "disk_busy_pct": "percent",
    "net_sent_bps": "bytes/s",
    "net_recv_bps": "bytes/s",
    "temp_c": "celsius",
    "cpu_mhz": "MHz",
    "cpu_mhz_base": "MHz",
}
# Every metric is nullable. An absent measurement stays absent all the way to
# the rules, which is what lets the engine answer "not checked" instead of
# guessing. See legacy_snapshot for what the alternative cost.
_NULLABLE_METRICS = frozenset(_METRIC_UNITS)

_PERCENT_METRICS = frozenset({"cpu_pct", "ram_pct", "disk_busy_pct"})


def _validated_measurements(values: dict[str, Any], collected_at: str) -> dict[str, Measurement]:
    """Validate raw scalar probe values without replacing absences with zero."""
    measurements: dict[str, Measurement] = {}
    for name, value in values.items():
        unit = _METRIC_UNITS[name]
        if value is None:
            measurements[name] = Measurement.unavailable(
                name, reason="probe returned no reading", unit=unit, source="sampler probe",
                scope="host", collected_at=collected_at,
            )
        elif not isinstance(value, (int, float)) or not isfinite(value):
            measurements[name] = Measurement.invalid(
                name, reason="probe returned a non-finite or non-numeric value", unit=unit,
                source="sampler probe", scope="host", collected_at=collected_at,
            )
        elif name in _PERCENT_METRICS and not 0.0 <= value <= 100.0:
            measurements[name] = Measurement.invalid(
                name, reason="probe returned a value outside the 0-100 percent range", unit=unit,
                source="sampler probe", scope="host", collected_at=collected_at,
            )
        elif name.endswith("_gb") and value < 0:
            measurements[name] = Measurement.invalid(
                name, reason="probe returned a negative byte-derived value", unit=unit,
                source="sampler probe", scope="host", collected_at=collected_at,
            )
        else:
            measurements[name] = Measurement.ok(
                name, float(value), unit=unit, source="sampler probe", scope="host",
                collected_at=collected_at,
            )
    return measurements


def legacy_snapshot(measurements: dict[str, Measurement]) -> dict[str, float | None]:
    """Project validated metrics to the historic sample dict, losslessly.

    An unavailable measurement projects to None. It used to project to 0.0 for
    every metric outside _NULLABLE_METRICS, with the reason that rules could
    not express ``not_checked`` until #23/#24.

    #23 is what made that reason obsolete: it gave the rule engine the
    detected / not_detected / not_checked outcomes, so a rule can now say it
    lacked evidence. #24, the related work that surfaces those outcomes in
    the report, CLI, payload and MCP, has since shipped too. Nothing here
    depends on #24 either way: the cost being removed is paid at the
    projection and the rule engine, both of which #23 settled.

    The cost was real: 0.0 is a valid reading, so a failed probe was
    indistinguishable from a genuine measurement of nothing.

    memory_pressure showed what that bought. It requires ram_pct and
    swap_used_gb, so a machine whose memory probes all failed arrived with
    0% RAM and no swap, the requirement looked satisfied, the rule ran, found
    nothing alarming in the fabricated numbers, and reported not_detected --
    "no memory pressure", which reads as healthy. A failed probe was being
    answered with reassurance. It now reports not_checked.

    The same shape applied to net_sent_bps and net_recv_bps, where zero
    bytes/s is indistinguishable from a quiet network, and to ram_used_gb,
    which only ever fed a display string.
    """
    return {
        name: measurement.require() if measurement.is_available else None
        for name, measurement in measurements.items()
    }


def _platform_module(errors: deque[dict[str, str]]) -> Any:
    system = platform.system().lower()
    name = {"darwin": "macos", "windows": "windows", "linux": "linux"}.get(system)
    if name is None:
        return None
    return _try(errors, "platform", None,
                lambda: importlib.import_module(f"whyslowpc.collector.{name}"))


def _cpu_busy_pct(previous: Any, current: Any) -> float | None:
    """Percent of CPU time that was not idle, from two cpu_times readings.

    Returns None rather than a number whenever the pair cannot support an
    honest answer: no previous reading, a probe failure, a field set that
    changed shape, or a counter that did not move forward.

    Two platform details decide the arithmetic:

    * ``iowait`` is time the CPU had nothing to run while waiting on I/O. It
      is not the CPU being busy. Charging it as busy reports a disk
      bottleneck as a CPU one, which is the opposite of this tool's job. It
      is counted as idle, and it only exists on Linux.
    * ``guest`` is already included in ``user`` and ``guest_nice`` in
      ``nice`` on Linux, so a plain ``sum()`` over the fields charges that
      time twice and deflates the resulting percentage.

    macOS exposes only (user, nice, system, idle), so both adjustments are
    no-ops there. ``.get`` with a default is what keeps one formula correct
    on every platform.
    """
    if previous is None or current is None:
        return None
    try:
        before = dict(zip(previous._fields, previous, strict=True))
        after = dict(zip(current._fields, current, strict=True))
    except (AttributeError, TypeError, ValueError):
        return None
    if set(before) != set(after):
        return None

    def _total(values: dict[str, float]) -> float:
        return sum(values.values()) - values.get("guest", 0.0) - values.get("guest_nice", 0.0)

    def _idle(values: dict[str, float]) -> float:
        return values.get("idle", 0.0) + values.get("iowait", 0.0)

    total_delta = _total(after) - _total(before)
    idle_delta = _idle(after) - _idle(before)
    # A suspend/resume, a counter reset, or a CPU that went offline can all
    # move these backwards. None of them is a measurement.
    if total_delta <= 0 or idle_delta < 0 or idle_delta > total_delta:
        return None
    return round(min(100.0, max(0.0, 100.0 * (total_delta - idle_delta) / total_delta)), 2)


def _error(errors: deque[dict[str, str]], probe: str, exc: Exception) -> None:
    error = {"probe": probe, "reason": f"{type(exc).__name__}: {exc}"}
    if error not in errors:
        errors.append(error)


def _try(errors: deque[dict[str, str]], probe: str, default: Any, fn: Any) -> Any:
    try:
        return fn()
    except Exception as exc:  # noqa: BLE001 - every probe must degrade to partial data
        _error(errors, probe, exc)
        return default


def _net_link_mbps(errors: deque[dict[str, str]], module: Any) -> float | None:
    stats = _try(errors, "net_if_stats", {}, psutil.net_if_stats)
    speeds = [float(value.speed) for name, value in stats.items()
              if not name.lower().startswith("lo") and value.isup and value.speed > 0]
    if len(speeds) == 1:
        return speeds[0]
    if module is not None:
        return _try(errors, "platform_net_link", None, module.net_link_mbps)
    return None


def _system_mount(mounts: dict[str, float]) -> str | None:
    if platform.system().lower() == "windows":
        drive = os.environ.get("SystemDrive", "").rstrip("\\/").casefold()
        matches = [mount for mount in mounts if mount.rstrip("\\/").casefold() == drive]
        return matches[0] if drive and len(matches) == 1 else None
    return "/" if platform.system().lower() in {"darwin", "linux"} and "/" in mounts else None


class Sampler:
    """Keep at most 120 samples; each tick calls process_iter only once."""

    def __init__(self, interval_s: float = 5.0, window: int = 120) -> None:
        self.interval_s = max(0.001, interval_s)
        self.samples: deque[dict[str, Any]] = deque(maxlen=max(1, window))
        self._measurement_history: deque[Mapping[str, Measurement]] = deque(maxlen=max(1, window))
        self.errors: deque[dict[str, str]] = deque(maxlen=120)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._previous_time: float | None = None
        self._previous_disk: Any = None
        self._previous_cpu_times: Any = None
        self._previous_per_core_times: Any = None
        self._previous_net: Any = None
        self._previous_proc_io: dict[int, int] = {}
        self._system_mount: str | None = None
        self._process_io_available = hasattr(psutil.Process, "io_counters")
        if not self._process_io_available:
            self._record_static_error("process_io", "unavailable on this platform")

    @property
    def latest_measurements(self) -> Mapping[str, Measurement]:
        """Validated values for the latest sample, including explicit absences."""
        return self._measurement_history[-1] if self._measurement_history else MappingProxyType({})

    @property
    def measurement_history(self) -> tuple[Mapping[str, Measurement], ...]:
        """Validated history aligned with :attr:`samples`, oldest sample first."""
        return tuple(self._measurement_history)

    def _append_sample(self, sample: dict[str, Any], measurements: dict[str, Measurement]) -> None:
        self.samples.append(sample)
        self._measurement_history.append(MappingProxyType(dict(measurements)))

    def _record_static_error(self, probe: str, reason: str) -> None:
        error = {"probe": probe, "reason": reason}
        if error not in self.errors:
            self.errors.append(error)

    def sample(self) -> dict[str, Any]:
        try:
            return self._sample()
        except Exception as exc:  # noqa: BLE001 - boundary for unexpected probe failures
            _error(self.errors, "sample", exc)
            collected_at = datetime.now(timezone.utc).isoformat()
            measurements = _validated_measurements(
                {name: None for name in _METRIC_UNITS}, collected_at
            )
            partial: dict[str, Any] = {
                "t": collected_at, "per_core": [], "disk_free_pct": {}, "disk_free_gb": {},
                "procs": [],
            }
            partial.update(legacy_snapshot(measurements))
            self._append_sample(partial, measurements)
            return partial

    def _sample(self) -> dict[str, Any]:
        errors = self.errors
        now = time.monotonic()
        elapsed = max(now - self._previous_time, 0.001) if self._previous_time is not None else None
        collected_at = datetime.now(timezone.utc).isoformat()
        # CPU is computed from cpu_times() deltas rather than from
        # psutil.cpu_percent(interval=None). See #45.
        #
        # cpu_percent keeps hidden module-global state and differences against
        # whenever it was last called by anyone. Its first call in a process is
        # documented garbage, and in this sampler's call pattern the second
        # reading came back 0.0 as well on a machine measured at ~25%:
        #     fresh process -> [50.0, 0.0, 41.4]
        # so `status --seconds 4` printed CPU 0% on a busy machine. Discarding
        # only the first reading was not enough to fix it.
        #
        # cpu_times() is a plain counter, so differencing it against our own
        # previous reading is deterministic and owes nothing to psutil's
        # internal state. It is also exactly how disk_busy_pct and the network
        # rates already work here. The first sample has no previous reading and
        # so reports None -- not measured, which is true -- rather than 0.
        cpu_times = _try(errors, "cpu", None, psutil.cpu_times)
        cpu_pct = _cpu_busy_pct(self._previous_cpu_times, cpu_times)
        self._previous_cpu_times = cpu_times

        # Per-core gets the same treatment, for the same reason: its first
        # psutil.cpu_percent reading was the priming value too, so an idle
        # core and an unmeasured one were indistinguishable. An empty list
        # means "not measured yet", which every caller already handles.
        per_core_times = _try(errors, "per_core", None,
                              lambda: psutil.cpu_times(percpu=True))
        per_core: list[float] = []
        previous_cores = self._previous_per_core_times
        if (per_core_times is not None and previous_cores is not None
                and len(per_core_times) == len(previous_cores)):
            values = [_cpu_busy_pct(was, now) for was, now
                      in zip(previous_cores, per_core_times, strict=True)]
            # All-or-nothing: a partial list would silently renumber the
            # cores, so one unreadable core makes the whole reading absent.
            if all(value is not None for value in values):
                per_core = [value for value in values if value is not None]
        self._previous_per_core_times = per_core_times
        result: dict[str, Any] = {
            "t": collected_at, "per_core": per_core,
            "disk_free_pct": {}, "disk_free_gb": {},
            "procs": [],
        }
        memory = _try(errors, "memory", None, psutil.virtual_memory)
        swap = _try(errors, "swap", None, psutil.swap_memory)

        partitions = _try(errors, "partitions", [], lambda: psutil.disk_partitions(all=False))
        # Probe labels land in snapshot["errors"], which report.payload() publishes
        # in --json and renders in the HTML report. They must stay free of volume
        # names, paths and PIDs; an ordinal keeps separate failures distinguishable.
        for index, partition in enumerate(partitions):
            usage = _try(errors, f"disk_free:#{index}", None,
                         lambda mount=partition.mountpoint: psutil.disk_usage(mount))
            if usage is not None:
                result["disk_free_pct"][partition.mountpoint] = round(100 - usage.percent, 2)
                result["disk_free_gb"][partition.mountpoint] = round(usage.free / GIB, 2)
        self._system_mount = _system_mount(result["disk_free_pct"])
        disk = _try(errors, "disk_busy", None, psutil.disk_io_counters)
        disk_busy_pct = None
        if elapsed and disk is not None and self._previous_disk is not None:
            busy = getattr(disk, "busy_time", None)
            previous = getattr(self._previous_disk, "busy_time", None)
            if busy is not None and previous is not None:
                disk_busy_pct = round(min(100.0, max(0.0, (busy - previous) / (elapsed * 10))), 2)
        self._previous_disk = disk

        network = _try(errors, "network", None, psutil.net_io_counters)
        net_sent_bps = None
        net_recv_bps = None
        if elapsed and network is not None and self._previous_net is not None:
            net_sent_bps = max(0.0, (network.bytes_sent - self._previous_net.bytes_sent) / elapsed)
            net_recv_bps = max(0.0, (network.bytes_recv - self._previous_net.bytes_recv) / elapsed)
        self._previous_net = network

        frequency = _try(errors, "cpu_frequency", None, lambda: psutil.cpu_freq())
        cpu_mhz = getattr(frequency, "current", None)
        cpu_mhz_base = getattr(frequency, "max", None) or None
        temperatures = _try(errors, "temperature", {},
                            lambda: psutil.sensors_temperatures())
        temp_c = None
        if temperatures:
            readings = [entry.current for group in temperatures.values() for entry in group
                        if entry.current is not None]
            temp_c = max(readings) if readings else None
        if temp_c is None:
            module = _platform_module(errors)
            if module is not None:
                temp_c = _try(errors, "platform_temperature", None, module.temperature_c)

        try:
            processes = psutil.process_iter(attrs=["pid", "cpu_percent", "memory_info"],
                                            ad_value=None)
            selected: dict[int, Any] = {}
            for process in processes:
                try:
                    info = process.info
                    pid = int(info["pid"])
                    mem = info.get("memory_info")
                    result["procs"].append({
                        "pid": pid, "name": "unknown",
                        "cpu_pct": float(info.get("cpu_percent") or 0.0),
                        "ram_gb": round(getattr(mem, "rss", 0) / GIB, 3),
                        "io_write_bps": 0.0, "net_bps": None,
                    })
                    selected[pid] = process
                except (psutil.Error, OSError, KeyError, TypeError, ValueError) as exc:
                    _error(errors, "process", exc)
            result["procs"].sort(key=lambda proc: (proc["cpu_pct"], proc["ram_gb"]), reverse=True)
            result["procs"] = result["procs"][:15]
            seen_io: dict[int, int] = {}
            for rank, entry in enumerate(result["procs"]):
                pid = entry["pid"]
                entry["name"] = _try(errors, f"process_name:#{rank}", "unknown",
                                      lambda process=selected[pid]: process.name())
            if self._process_io_available:
                for rank, entry in enumerate(result["procs"]):
                    pid = entry["pid"]
                    io = _try(errors, f"process_io:#{rank}", None,
                              lambda process=selected[pid]: process.io_counters())
                    write_bytes = getattr(io, "write_bytes", None)
                    if write_bytes is None:
                        continue
                    seen_io[pid] = write_bytes
                    previous = self._previous_proc_io.get(pid)
                    if elapsed and previous is not None:
                        entry["io_write_bps"] = max(0.0, (write_bytes - previous) / elapsed)
            self._previous_proc_io = seen_io
        except Exception as exc:  # noqa: BLE001 - iterator may fail on protected processes
            _error(errors, "processes", exc)
        measurements = _validated_measurements(
            {
                "cpu_pct": cpu_pct,
                "ram_pct": getattr(memory, "percent", None),
                "ram_used_gb": round(memory.used / GIB, 3) if memory is not None else None,
                "swap_used_gb": round(swap.used / GIB, 3) if swap is not None else None,
                "disk_busy_pct": disk_busy_pct,
                "net_sent_bps": net_sent_bps,
                "net_recv_bps": net_recv_bps,
                "temp_c": temp_c,
                "cpu_mhz": cpu_mhz,
                "cpu_mhz_base": cpu_mhz_base,
            },
            collected_at,
        )
        result.update(legacy_snapshot(measurements))
        self._append_sample(result, measurements)
        self._previous_time = now
        return result

    def snapshot(self) -> dict[str, Any]:
        try:
            return self._snapshot()
        except Exception as exc:  # noqa: BLE001 - public snapshot always returns the contract
            _error(self.errors, "snapshot", exc)
            return {
                "os": "unknown", "cpu_model": "unknown", "cpu_cores": 0,
                "ram_gb": 0.0, "uptime_days": 0.0, "power_mode": "unknown",
                "net_link_mbps": None, "samples": list(self.samples),
                "system_mount": self._system_mount,
                "startup_items": None, "errors": list(self.errors),
            }

    def _snapshot(self) -> dict[str, Any]:
        errors = self.errors
        memory = _try(errors, "memory_total", None, psutil.virtual_memory)
        boot = _try(errors, "boot_time", None, psutil.boot_time)
        battery = _try(errors, "battery", None, psutil.sensors_battery)
        power_mode = "unknown"
        if battery is not None:
            power_mode = "ac" if battery.power_plugged else "battery"
        cpu_model: str | None = None
        startup = None
        module = _platform_module(errors)
        if module is not None:
            startup = _try(errors, "startup", None, module.startup_items)
            platform_power = _try(errors, "power_mode", "unknown", module.power_mode)
            if platform_power != "unknown":
                power_mode = platform_power
            platform_cpu = _try(errors, "platform_cpu_model", None, module.cpu_model)
            if isinstance(platform_cpu, str) and platform_cpu.strip():
                cpu_model = platform_cpu.strip()
        if cpu_model is None:
            cpu_model = _try(errors, "cpu_model", "unknown", platform.processor) or "unknown"
        return {
            "os": _try(errors, "os", "unknown", platform.platform),
            "cpu_model": cpu_model,
            "cpu_cores": _try(errors, "cpu_cores", 0, lambda: psutil.cpu_count(logical=True) or 0),
            "ram_gb": round(memory.total / GIB, 3) if memory else 0.0,
            "uptime_days": round(max(0.0, time.time() - boot) / 86400, 3) if boot else 0.0,
            "power_mode": power_mode,
            "net_link_mbps": _net_link_mbps(errors, module),
            "system_mount": self._system_mount,
            "samples": list(self.samples),
            "startup_items": startup, "errors": list(errors),
        }

    def start(self) -> None:
        try:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop.clear()
            self.sample()
            self._thread = threading.Thread(target=self._loop, daemon=True)
            self._thread.start()
        except Exception as exc:  # noqa: BLE001 - degraded sampler remains readable
            _error(self.errors, "start", exc)

    def _loop(self) -> None:
        while not self._stop.wait(self.interval_s):
            self.sample()

    def stop(self) -> None:
        try:
            self._stop.set()
            if self._thread is not None:
                self._thread.join()
                self._thread = None
        except Exception as exc:  # noqa: BLE001 - degraded sampler remains readable
            _error(self.errors, "stop", exc)


def collect(duration_s: float = 30.0, interval_s: float = 5.0) -> dict[str, Any]:
    sampler = Sampler(interval_s=interval_s)
    sampler.start()
    try:
        sampler._stop.wait(max(0.0, duration_s))
    except Exception as exc:  # noqa: BLE001 - public collector returns partial data
        _error(sampler.errors, "collect", exc)
    finally:
        sampler.stop()
    return sampler.snapshot()
