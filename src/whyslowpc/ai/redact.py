"""Allowlist metrics before they can leave the machine."""

from __future__ import annotations

import json
import math
import re
from collections import defaultdict
from datetime import datetime
from typing import Any

from whyslowpc.analyzer import friendly_name

_WIN_PATH = re.compile(r"(?i)\b([a-z]:)[\\/][^\s,;]*")
_UNIX_PATH = re.compile(r"(?<!\w)/(?:[^\s,;]+)")
_EMAIL = re.compile(r"\b[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}\b")
_FLAG = re.compile(r"\s--?[\w-]+(?:=[^\s,;]+|\s+[^\s,;]+)?")
_CPU_MODEL_MAX_LEN = 80
_CPU_MODEL_ANSI = re.compile(
    r"\x1b\[[0-9;?]*[ -/]*[@-~]"
    r"|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)"
    r"|\x1b[@-_]"
    r"|\x9b[0-9;?]*[ -/]*[@-~]"
)
_CPU_MODEL_UNSAFE = re.compile(
    r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\u200b-\u200f\u2028-\u202e\u2066-\u2069]"
)
_CPU_MODEL_ALLOWED = re.compile(r"[A-Za-z0-9 ._,+@()-]+")


def safe_cpu_model(value: object) -> str:
    """Normalise a collector-supplied CPU model identically for all outputs."""
    if not isinstance(value, str):
        return "unknown"
    cleaned = _CPU_MODEL_ANSI.sub("", value)
    cleaned = _CPU_MODEL_UNSAFE.sub("", cleaned)
    label = " ".join(cleaned.split())
    if (
        not label
        or "/" in label
        or "\\" in label
        or "--" in label
        or not _CPU_MODEL_ALLOWED.fullmatch(label)
    ):
        return "unknown"
    return label[:_CPU_MODEL_MAX_LEN].rstrip() or "unknown"


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return round(float(value), 2) if math.isfinite(float(value)) else None


def _clean_text(value: Any, limit: int = 180) -> str:
    if not isinstance(value, str):
        return ""
    # A path can contain spaces or command arguments. Dropping the full text is
    # safer than trying to retain fragments after a partially matched path.
    if any(pattern.search(value) for pattern in (_WIN_PATH, _UNIX_PATH, _EMAIL, _FLAG)):
        return "[private details removed]"
    return " ".join(value.split())[:limit]


def _app_name(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    # Remove command-line flags before taking a basename. Otherwise a flag
    # value such as --user-data-dir=/Users/alice/Work Profile could become the
    # apparent app name after splitting on the final slash.
    name = re.split(r"\s+--?[A-Za-z0-9]", value, maxsplit=1)[0].strip()
    name = name.replace("\\", "/").rsplit("/", 1)[-1]
    executable = re.match(r"^(.+?\.(?:exe|app))(?:\s|$)", name, re.IGNORECASE)
    if executable:
        name = executable.group(1)
    # macOS commonly appends helper-role qualifiers. They are not part of the
    # app identity, and retaining them would prevent process grouping.
    while re.search(r"\s*\([^()]*\)\s*$", name):
        name = re.sub(r"\s*\([^()]*\)\s*$", "", name).strip()
    if not name or re.search(r"[^A-Za-z0-9 ._+-]", name):
        return ""
    return friendly_name(name[:60].strip())


def _low_disk_metrics(snapshot: dict, latest: dict) -> dict:
    """Copy the chosen drive's numbers without sending its mount path."""
    percentages = latest.get("disk_free_pct")
    if not isinstance(percentages, dict):
        return {}
    low = [(mount, pct) for mount, raw in percentages.items() if isinstance(mount, str) and (pct := _number(raw)) is not None and pct < 10]
    if not low:
        return {}
    system_mount = snapshot.get("system_mount")
    chosen = next(((mount, pct) for mount, pct in low if mount == system_mount), None)
    mount, pct = chosen if chosen is not None else min(low, key=lambda item: item[1])
    free_gb = latest.get("disk_free_gb")
    gb = _number(free_gb.get(mount)) if isinstance(free_gb, dict) else None
    is_system = mount == system_mount if isinstance(system_mount, str) else None
    return {"free_gb": gb, "free_pct": pct, "is_system_drive": is_system}


def _samples(snapshot: dict) -> list[dict]:
    samples = snapshot.get("samples")
    return [item for item in samples[-120:] if isinstance(item, dict)] if isinstance(samples, list) else []


def _average(samples: list[dict], key: str) -> float | None:
    values = [_number(sample.get(key)) for sample in samples]
    known = [value for value in values if value is not None]
    return round(sum(known) / len(known), 2) if known else None


def rule_evaluation(snapshot: dict, outcomes: list[dict]) -> dict:
    """Expose rule coverage using only fixed identifiers and scrubbed reasons."""
    samples = _samples(snapshot)
    times: list[datetime] = []
    for sample in samples:
        value = sample.get("t")
        if isinstance(value, str):
            try:
                times.append(datetime.fromisoformat(value))
            except ValueError:
                pass
    duration = (max(times) - min(times)).total_seconds() if len(times) > 1 else 0.0
    evaluated: list[str] = []
    not_checked: list[dict[str, object]] = []
    for outcome in outcomes:
        if not isinstance(outcome, dict):
            continue
        rule = _clean_text(outcome.get("rule"), 60)
        if not rule:
            continue
        if outcome.get("outcome") == "not_checked":
            missing = outcome.get("missing_metrics")
            not_checked.append({
                "rule": rule,
                "reason": _clean_text(outcome.get("reason")),
                "missing_metrics": [
                    _clean_text(item, 80) for item in missing[:20]
                    if _clean_text(item, 80)
                ] if isinstance(missing, (list, tuple)) else [],
            })
        else:
            evaluated.append(rule)
    return {
        "observation_duration_s": round(max(0.0, duration), 2),
        "evaluated_rules": evaluated,
        "not_checked": not_checked,
    }


def compact_summary(
    snapshot: dict, findings: list[dict], outcomes: list[dict] | None = None,
) -> dict:
    """Keep only approved numeric metrics, safe app labels, and scrubbed findings.

    The JSON representation is capped at 4 KB even for malformed input. Paths,
    PIDs, command lines, usernames, timestamps, and raw errors are never copied.
    """
    samples = _samples(snapshot)
    latest = samples[-1] if samples else {}
    app_totals: dict[str, dict[str, float]] = defaultdict(lambda: {"cpu_pct": 0.0, "ram_gb": 0.0, "net_bps": 0.0})
    procs = latest.get("procs")
    if isinstance(procs, list):
        for proc in procs[:15]:
            if not isinstance(proc, dict) or not (name := _app_name(proc.get("name"))):
                continue
            for key in ("cpu_pct", "ram_gb", "net_bps"):
                value = _number(proc.get(key))
                if value is not None and value >= 0:
                    app_totals[name][key] += value
    top_apps = [
        {"name": name, **{key: round(value, 2) for key, value in totals.items()}}
        for name, totals in sorted(app_totals.items(), key=lambda item: item[1]["cpu_pct"] + item[1]["ram_gb"] * 10, reverse=True)[:5]
    ]
    safe_findings = []
    for finding in findings[:9]:
        if not isinstance(finding, dict):
            continue
        safe_finding = {
            "cause": _clean_text(finding.get("cause"), 40),
            "severity": finding.get("severity") if finding.get("severity") in ("info", "warning", "critical") else "info",
            "evidence": _clean_text(finding.get("evidence")),
            "suggested_fix": _clean_text(finding.get("suggested_fix")),
            "metric_refs": [
                _clean_text(metric, 80) for metric in finding.get("metric_refs", [])[:20]
                if _clean_text(metric, 80)
            ] if isinstance(finding.get("metric_refs"), (list, tuple)) else [],
        }
        if safe_finding["cause"] == "low_disk_space":
            safe_finding.update(_low_disk_metrics(snapshot, latest))
        safe_findings.append(safe_finding)
    summary: dict[str, Any] = {
        "os": _clean_text(snapshot.get("os"), 60),
        "cpu": {"model": safe_cpu_model(snapshot.get("cpu_model")), "cores": _number(snapshot.get("cpu_cores")), "avg_pct": _average(samples, "cpu_pct")},
        "ram_gb": _number(snapshot.get("ram_gb")),
        "uptime_days": _number(snapshot.get("uptime_days")),
        "power_mode": snapshot.get("power_mode") if snapshot.get("power_mode") in ("ac", "battery", "battery_saver", "unknown") else "unknown",
        "last_10_min": {
            "sample_count": len(samples),
            "cpu_latest_pct": _number(latest.get("cpu_pct")),
            "ram_avg_pct": _average(samples, "ram_pct"),
            "ram_latest_pct": _number(latest.get("ram_pct")),
            "swap_latest_gb": _number(latest.get("swap_used_gb")),
            "disk_avg_busy_pct": _average(samples, "disk_busy_pct"),
            "net_sent_latest_bps": _number(latest.get("net_sent_bps")),
            "net_recv_latest_bps": _number(latest.get("net_recv_bps")),
            "temp_latest_c": _number(latest.get("temp_c")),
        },
        "top_apps": top_apps,
        "findings": safe_findings,
    }
    while len(json.dumps(summary, ensure_ascii=True).encode("utf-8")) > 4096 and summary["findings"]:
        summary["findings"].pop()
    if outcomes is not None:
        summary["rule_evaluation"] = rule_evaluation(snapshot, outcomes)
        while (len(json.dumps(summary, ensure_ascii=True).encode("utf-8")) > 4096
               and summary["rule_evaluation"]["not_checked"]):
            summary["rule_evaluation"]["not_checked"].pop()
    return summary
