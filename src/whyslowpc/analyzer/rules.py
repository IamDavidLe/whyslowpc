"""Conservative, read-only rules over the collector's public snapshot dict.

Unknown or missing measurements never trigger a diagnosis. Each rule uses only
the fields agreed in the collector contract; it does not inspect the host PC.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import asdict
from datetime import datetime
from math import isfinite
from typing import Any

from whyslowpc.core import Capability, RuleRequirement, RuleResult

from .models import Finding

Snapshot = dict[str, Any]

FRIENDLY_NAMES = {
    "msmpeng.exe": "Microsoft Defender antivirus",
    "onedrive.exe": "OneDrive",
    "chrome.exe": "Chrome",
    "google chrome": "Chrome",
    "msedge.exe": "Edge",
    "microsoft edge": "Edge",
    "code.exe": "VS Code",
    "code helper": "VS Code",
    "steam.exe": "Steam",
}


def friendly_name(name: str) -> str:
    """Give common executable and helper names one user-facing app label."""
    value = name.strip()
    lower = value.lower()
    if lower in FRIENDLY_NAMES:
        return FRIENDLY_NAMES[lower]
    if lower.startswith(("chrome helper", "google chrome helper", "chrome renderer")):
        return "Chrome"
    if lower.startswith(("msedge", "microsoft edge helper")):
        return "Edge"
    if lower.startswith(("code helper", "visual studio code")):
        return "VS Code"
    return value


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    result = float(value)
    return result if isfinite(result) else None


def _samples(snapshot: Snapshot) -> list[dict[str, Any]]:
    value = snapshot.get("samples")
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def _latest(snapshot: Snapshot) -> dict[str, Any]:
    samples = _samples(snapshot)
    return samples[-1] if samples else {}


def _group_procs(sample: dict[str, Any]) -> dict[str, dict[str, float]]:
    grouped: dict[str, dict[str, float]] = {}
    procs = sample.get("procs")
    if not isinstance(procs, list):
        return grouped
    for proc in procs:
        if not isinstance(proc, dict) or not isinstance(proc.get("name"), str):
            continue
        name = friendly_name(proc["name"])
        if not name:
            continue
        totals = grouped.setdefault(name, {"cpu_pct": 0.0, "ram_gb": 0.0, "io_write_bps": 0.0, "net_bps": 0.0})
        for key in totals:
            value = _number(proc.get(key))
            if value is not None and value >= 0:
                totals[key] += value
    return grouped


def _consecutive(samples: list[dict[str, Any]], field: str, limit: float, count: int) -> bool:
    if len(samples) < count:
        return False
    return all((value := _number(sample.get(field))) is not None and value > limit for sample in samples[-count:])


def runaway_process(snapshot: Snapshot) -> Finding | None:
    samples = _samples(snapshot)
    if len(samples) < 24:
        return None
    recent = samples[-24:]
    # A process may have different PIDs across ticks. Group browser/editor helpers
    # under their app name before applying the per-core threshold.
    groups = [_group_procs(sample) for sample in recent]
    common = set(groups[0]).intersection(*(set(group) for group in groups[1:]))
    offenders = [name for name in common if all(group[name]["cpu_pct"] > 80 for group in groups)]
    if not offenders:
        return None
    name = max(offenders, key=lambda item: groups[-1][item]["cpu_pct"])
    cpu = groups[-1][name]["cpu_pct"]
    return Finding("runaway_process", "warning", f"{name} has used about {cpu:.0f}% of one CPU core for at least 2 minutes, which can make other apps wait.", f"If you are not using {name}, close its open work and restart that app.", ("samples.procs.cpu_pct",))


def memory_pressure(snapshot: Snapshot) -> Finding | None:
    samples = _samples(snapshot)
    if len(samples) < 2:
        return None
    latest = samples[-1]
    ram = _number(latest.get("ram_pct"))
    swap_now = _number(latest.get("swap_used_gb"))
    swap_then = _number(samples[0].get("swap_used_gb"))
    if ram is None or ram <= 90 or swap_now is None or swap_then is None or swap_now <= swap_then:
        return None
    used = _number(latest.get("ram_used_gb"))
    total = _number(snapshot.get("ram_gb"))
    detail = f" ({used:.1f} of {total:.1f} GB)" if used is not None and total is not None else ""
    groups = _group_procs(latest)
    app = max(groups, key=lambda name: groups[name]["ram_gb"]) if groups else None
    offender = f" {app} is the largest listed app at {groups[app]['ram_gb']:.1f} GB." if app and groups[app]["ram_gb"] > 0 else ""
    return Finding("memory_pressure", "critical", f"RAM is {ram:.0f}% full{detail} and swap use is rising. The PC may move work to slower storage.{offender}", "Close unused tabs or apps, then check whether memory use falls.", ("samples.ram_pct", "samples.swap_used_gb"))


def disk_bottleneck(snapshot: Snapshot) -> Finding | None:
    samples = _samples(snapshot)
    if not _consecutive(samples, "disk_busy_pct", 90, 3):
        return None
    busy = _number(samples[-1].get("disk_busy_pct"))
    assert busy is not None
    groups = _group_procs(samples[-1])
    app = max(groups, key=lambda name: groups[name]["io_write_bps"]) if groups else None
    writer = f" {app} is the largest listed writer." if app and groups[app]["io_write_bps"] > 0 else ""
    return Finding("disk_bottleneck", "warning", f"The disk was over 90% busy for the last 3 checks ({busy:.0f}% now), so files and apps may open slowly.{writer}", "Pause large downloads or file copies and check whether disk busy time drops.", ("samples.disk_busy_pct",))


def low_disk_space(snapshot: Snapshot) -> Finding | None:
    sample = _latest(snapshot)
    free = sample.get("disk_free_pct")
    if not isinstance(free, dict) or not free:
        return None
    low = [(mount, value) for mount, raw in free.items() if isinstance(mount, str) and (value := _number(raw)) is not None and value < 10]
    if not low:
        return None
    system_mount = snapshot.get("system_mount")
    system_low = next(((mount, pct) for mount, pct in low if mount == system_mount), None)
    free_gb = sample.get("disk_free_gb")

    def space_text(mount: str, pct: float) -> str:
        gb = _number(free_gb.get(mount)) if isinstance(free_gb, dict) else None
        if gb is not None and gb >= 0:
            return f"{mount} has {gb:.0f} GB free ({pct:.0f}% of the drive)."
        return f"{mount} has only {pct:.0f}% free space."

    if system_low is not None:
        mount, pct = system_low
        os_name = snapshot.get("os")
        os_label = "Windows" if isinstance(os_name, str) and "windows" in os_name.lower() else "The operating system"
        return Finding("low_disk_space", "critical", f"{space_text(mount, pct)} {os_label} needs room for updates and swap, and may slow down without it.", f"Review large personal files on {mount} and move or remove ones you no longer need.", ("latest.disk_free_pct", "latest.disk_free_gb"))
    mount, pct = min(low, key=lambda item: item[1])
    return Finding("low_disk_space", "warning", f"{space_text(mount, pct)} Files and apps stored there may have trouble saving or updating.", f"Review large personal files on {mount} and move or remove ones you no longer need.", ("latest.disk_free_pct", "latest.disk_free_gb"))


def thermal_throttling(snapshot: Snapshot) -> Finding | None:
    sample = _latest(snapshot)
    temp = _number(sample.get("temp_c"))
    clock = _number(sample.get("cpu_mhz"))
    base = _number(sample.get("cpu_mhz_base"))
    if clock is None or base is None or base <= 0 or clock >= 0.7 * base:
        return None
    if temp is not None:
        if temp < 90:
            return None
        return Finding("thermal_throttling", "critical", f"The CPU is hot ({temp:.0f} °C) and running at {clock / 1000:.1f} GHz versus its {base / 1000:.1f} GHz base speed, which can slow work down.", "Give the vents room to breathe and check for dust or a stalled fan.", ("latest.temp_c", "latest.cpu_mhz", "latest.cpu_mhz_base"))
    if snapshot.get("power_mode") != "ac":
        return None
    recent = _samples(snapshot)[-6:]
    if len(recent) < 6:
        return None
    slow_busy = 0
    for tick in recent:
        tick_clock = _number(tick.get("cpu_mhz"))
        tick_base = _number(tick.get("cpu_mhz_base"))
        cpu = _number(tick.get("cpu_pct"))
        if tick_clock is not None and tick_base is not None and tick_base > 0 and cpu is not None and tick_clock < 0.7 * tick_base and cpu > 70:
            slow_busy += 1
    if slow_busy < 5:
        return None
    return Finding("thermal_throttling", "warning", f"The CPU is running at {clock / 1000:.1f} GHz of its {base / 1000:.1f} GHz base speed while busy. Heat or a power limit may be slowing it down.", "Check that vents are clear and fans are working; also review the plugged-in power mode.", ("latest.cpu_mhz", "latest.cpu_mhz_base", "samples.cpu_pct"))


def startup_overload(snapshot: Snapshot) -> Finding | None:
    items = snapshot.get("startup_items")
    if not isinstance(items, list) or len(items) < 10:
        return None
    # last_used_days is reserved for later enrichment. A None value carries no
    # usage evidence, so only the item count is reported in v1.
    return Finding("startup_overload", "info", f"{len(items)} apps are set to start at login. Starting many apps together can delay a usable desktop.", "Review your startup apps and turn off ones you recognize and do not need at login.", ("startup_items",))


def battery_saver(snapshot: Snapshot) -> Finding | None:
    if snapshot.get("power_mode") != "battery_saver":
        return None
    return Finding("battery_saver", "info", "Battery saver is on and may limit CPU speed to extend battery life.", "If you need more speed, plug in the charger or choose a higher power mode.", ("power_mode",))


def long_uptime(snapshot: Snapshot) -> Finding | None:
    days = _number(snapshot.get("uptime_days"))
    samples = _samples(snapshot)
    if days is None or days < 14 or len(samples) < 2:
        return None
    first = _number(samples[0].get("ram_pct"))
    last = _number(samples[-1].get("ram_pct"))
    if first is None or last is None or last - first < 10:
        return None
    return Finding("long_uptime", "info", f"The PC has been running for {days:.0f} days and RAM use rose {last - first:.0f} points during this check. A memory-hungry app may be accumulating work.", "Save your work and restart the PC when convenient, then see if memory use settles.", ("uptime_days", "samples.ram_pct"))


def network_hog(snapshot: Snapshot) -> Finding | None:
    sample = _latest(snapshot)
    sent = _number(sample.get("net_sent_bps"))
    recv = _number(sample.get("net_recv_bps"))
    if sent is None or recv is None:
        return None
    total = sent + recv
    if total < 1_000_000:
        return None
    groups = _group_procs(sample)
    if not groups:
        return None
    app = max(groups, key=lambda name: groups[name]["net_bps"])
    amount = groups[app]["net_bps"]
    if amount < 0.7 * total:
        return None
    link = _number(snapshot.get("net_link_mbps"))
    if link is not None and link > 0 and total * 8 >= 0.9 * link * 1_000_000:
        explanation = f"The network link is near capacity, which may slow other online work. {app} accounts for about {amount / total:.0%} of measured traffic."
    else:
        explanation = f"{app} accounts for about {amount / total:.0%} of measured network traffic ({amount / 1_000_000:.1f} MB/s). Other online work may feel slower."
    return Finding("network_hog", "warning", explanation, f"Pause {app}'s download or upload if you do not need it right now.", ("latest.net_sent_bps", "latest.net_recv_bps", "latest.procs.net_bps"))


RULES = (runaway_process, memory_pressure, disk_bottleneck, low_disk_space, thermal_throttling, startup_overload, battery_saver, long_uptime, network_hog)
_RANK = {"critical": 0, "warning": 1, "info": 2}


def result_payload(result: RuleResult) -> dict[str, Any]:
    """Serialize only the public rule outcome, never its internal requirement object."""
    return {
        "rule": result.rule,
        "outcome": result.outcome,
        "finding": asdict(result.finding) if result.finding is not None else None,
        "reason": result.reason,
        "missing_metrics": list(result.missing_metrics),
    }


RULE_REQUIREMENTS: dict[str, RuleRequirement] = {
    "runaway_process": RuleRequirement(
        rule="runaway_process",
        required_metrics=("samples.procs.name", "samples.procs.cpu_pct"),
        min_observation_s=115.0,
        min_sample_coverage=1.0,
        thresholds={"sample_interval_s": 5.0, "cpu_pct": 80.0},
    ),
    "memory_pressure": RuleRequirement(
        rule="memory_pressure",
        required_metrics=("samples.ram_pct", "samples.swap_used_gb"),
        min_observation_s=0.1,
        min_sample_coverage=0.8,
        thresholds={"sample_interval_s": 0.1},
    ),
    "disk_bottleneck": RuleRequirement(
        rule="disk_bottleneck",
        required_metrics=("samples.disk_busy_pct",),
        required_capabilities=("disk_busy_time",),
        min_observation_s=0.2,
        min_sample_coverage=0.8,
        thresholds={"sample_interval_s": 5.0, "busy_pct": 90.0},
    ),
    "low_disk_space": RuleRequirement(
        rule="low_disk_space",
        required_metrics=("latest.disk_free_pct",),
        min_sample_coverage=1.0,
        thresholds={"free_pct": 10.0},
    ),
    "thermal_throttling": RuleRequirement(
        rule="thermal_throttling",
        required_metrics=("latest.cpu_mhz", "latest.cpu_mhz_base"),
        optional_metrics=("latest.temp_c",),
        required_capabilities=("thermal_signal",),
        min_sample_coverage=1.0,
        thresholds={"temperature_c": 90.0, "clock_ratio": 0.7},
    ),
    "startup_overload": RuleRequirement(
        rule="startup_overload",
        required_metrics=("startup_items",),
        thresholds={"startup_item_count": 10.0},
    ),
    "battery_saver": RuleRequirement(
        rule="battery_saver",
        required_metrics=("power_mode",),
    ),
    "long_uptime": RuleRequirement(
        rule="long_uptime",
        required_metrics=("uptime_days", "samples.ram_pct"),
        min_observation_s=0.1,
        min_sample_coverage=0.8,
        thresholds={"sample_interval_s": 0.1, "uptime_days": 14.0},
    ),
    "network_hog": RuleRequirement(
        rule="network_hog",
        required_metrics=(
            "latest.net_sent_bps", "latest.net_recv_bps", "latest.procs.net_bps",
        ),
        optional_metrics=("net_link_mbps",),
        min_sample_coverage=1.0,
        thresholds={"host_traffic_bps": 1_000_000.0, "app_share": 0.7},
    ),
}


def _valid_metric(value: Any) -> bool:
    if value is None:
        return False
    if isinstance(value, bool):
        return True
    if isinstance(value, (int, float)):
        return isfinite(float(value))
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (dict, list, tuple, set)):
        return bool(value)
    return False


def _path_values(value: Any, parts: list[str]) -> list[Any]:
    if not parts:
        return [value]
    part, *rest = parts
    if part == "procs":
        procs = value.get("procs") if isinstance(value, dict) else None
        if not isinstance(procs, list):
            return []
        return [leaf for proc in procs if isinstance(proc, dict)
                for leaf in _path_values(proc, rest)]
    if isinstance(value, dict) and part in value:
        return _path_values(value[part], rest)
    return []


def _sample_metric_coverage(snapshot: Snapshot, path: str) -> tuple[int, int]:
    samples = _samples(snapshot)
    parts = path.removeprefix("samples.").split(".")
    valid = sum(
        any(_valid_metric(value) for value in _path_values(sample, parts))
        for sample in samples
    )
    return valid, max(len(samples), 1)


def _metric_available(snapshot: Snapshot, path: str) -> bool:
    if path.startswith("latest."):
        sample = _latest(snapshot)
        return any(_valid_metric(value) for value in _path_values(sample, path[7:].split(".")))
    if path.startswith("samples."):
        valid, total = _sample_metric_coverage(snapshot, path)
        # Coverage is applied by _requirement_status; this boolean only checks
        # that the metric appeared at least once in the observation window.
        return valid > 0 and total > 0
    return any(_valid_metric(value) for value in _path_values(snapshot, path.split(".")))


def _observation_duration(snapshot: Snapshot) -> float:
    times: list[datetime] = []
    for sample in _samples(snapshot):
        value = sample.get("t")
        if not isinstance(value, str):
            continue
        try:
            times.append(datetime.fromisoformat(value))
        except ValueError:
            continue
    if len(times) < 2:
        return 0.0
    return max(0.0, (max(times) - min(times)).total_seconds())


def _capability_map(
    capabilities: Mapping[str, Capability] | Iterable[Capability] | None,
) -> dict[str, Capability]:
    if capabilities is None:
        return {}
    if isinstance(capabilities, Mapping):
        return dict(capabilities)
    return {capability.identifier: capability for capability in capabilities}


def _requirement_status(
    snapshot: Snapshot,
    requirement: RuleRequirement,
    capabilities: Mapping[str, Capability] | Iterable[Capability] | None,
) -> tuple[tuple[str, ...], str | None]:
    missing: list[str] = []
    reasons: list[str] = []
    observed = _observation_duration(snapshot)
    if requirement.min_observation_s and observed < requirement.min_observation_s:
        missing.append("observation_duration_s")
        reasons.append(
            f"The scan covered {observed:.1f} seconds; this check needs "
            f"at least {requirement.min_observation_s:.1f} seconds."
        )

    for path in requirement.required_metrics:
        label = path.rsplit(".", 1)[-1]
        if path.startswith("samples."):
            valid, actual = _sample_metric_coverage(snapshot, path)
            # Duration and coverage are independent facts. A short scan can
            # still collect a metric for every sample it actually has.
            coverage = valid / actual
            if coverage < requirement.min_sample_coverage:
                missing.append(label)
                reasons.append(f"Required measurement {label} is unavailable or too sparse.")
        elif not _metric_available(snapshot, path):
            missing.append(label)
            reasons.append(f"Required measurement {label} is unavailable.")

    capabilities_by_name = _capability_map(capabilities)
    for identifier in requirement.required_capabilities:
        capability = capabilities_by_name.get(identifier)
        if capability is None or not capability.usable:
            label = f"capability:{identifier}"
            missing.append(label)
            reasons.append(f"The {identifier.replace('_', ' ')} capability is not verified.")

    if not missing:
        return (), None
    # Keep the user-facing reason independent of metric values and collector
    # error text, which can contain paths or other machine-specific details.
    return tuple(dict.fromkeys(missing)), " ".join(dict.fromkeys(reasons))


def analyze(
    snapshot: Snapshot,
    capabilities: Mapping[str, Capability] | Iterable[Capability] | None = None,
) -> list[RuleResult]:
    """Evaluate every declared rule and retain explicit gaps in the result."""
    results: list[RuleResult] = []
    for rule in RULES:
        requirement = RULE_REQUIREMENTS[rule.__name__]
        missing, reason = _requirement_status(snapshot, requirement, capabilities)
        if rule is battery_saver and snapshot.get("power_mode") == "unknown":
            missing = tuple(dict.fromkeys((*missing, "power_mode")))
            reason = "The power mode could not be determined on this computer."
        if missing:
            results.append(RuleResult.not_checked(
                rule.__name__, requirement=requirement,
                missing_metrics=missing, reason=reason or "Required information is unavailable.",
            ))
            continue
        finding = rule(snapshot)
        if finding is None:
            results.append(RuleResult.not_detected(rule.__name__, requirement=requirement))
        else:
            results.append(RuleResult.detected(rule.__name__, finding, requirement=requirement))
    return sorted(
        results,
        key=lambda result: (
            _RANK.get(result.finding.severity, 3) if result.finding is not None else 4,
            result.rule,
        ),
    )


def _legacy_capabilities(snapshot: Snapshot) -> dict[str, Capability]:
    """Infer only signal presence for callers using the pre-capability API."""
    capabilities: dict[str, Capability] = {}
    if any(_number(sample.get("disk_busy_pct")) is not None for sample in _samples(snapshot)):
        capabilities["disk_busy_time"] = Capability.available(
            "disk_busy_time", detail="A valid disk busy-time measurement is present.",
        )
    sample = _latest(snapshot)
    recent = _samples(snapshot)[-6:]
    slow_busy = 0
    for tick in recent:
        clock = _number(tick.get("cpu_mhz"))
        base = _number(tick.get("cpu_mhz_base"))
        cpu = _number(tick.get("cpu_pct"))
        if (clock is not None and base is not None and base > 0 and cpu is not None
                and clock < 0.7 * base and cpu > 70):
            slow_busy += 1
    if (_number(sample.get("temp_c")) is not None
            or (snapshot.get("power_mode") == "ac" and len(recent) == 6 and slow_busy >= 5)):
        capabilities["thermal_signal"] = Capability.available(
            "thermal_signal", detail="A usable thermal diagnostic signal is present.",
        )
    return capabilities


def analyze_findings(snapshot: Snapshot) -> list[Finding]:
    """Compatibility shim for the pre-result API used by reports and interfaces."""
    results = analyze(snapshot, _legacy_capabilities(snapshot))
    findings = [result.finding for result in results if result.finding is not None]
    return sorted(findings, key=lambda finding: _RANK[finding.severity])


def healthy_message(snapshot: Snapshot) -> str:
    """Summarize a quiet scan without calling missing measurements healthy."""
    sample = _latest(snapshot)
    parts = []
    for key, label in (("cpu_pct", "CPU"), ("ram_pct", "RAM"), ("disk_busy_pct", "disk")):
        value = _number(sample.get(key))
        if value is not None:
            parts.append(f"{label} {value:.0f}%" + (" busy" if key == "disk_busy_pct" else ""))
    if len(parts) == 3:
        return "Your PC looks healthy. " + ", ".join(parts) + "."
    if parts:
        return "No clear problem found in the available measurements. " + ", ".join(parts) + "."
    return "There isn't enough data to assess this PC yet."
