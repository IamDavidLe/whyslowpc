"""Shareable reports and the documented machine-readable payload.

Nothing here touches the network. The HTML is self-contained so a saved file
keeps working offline and cannot phone home from someone else's machine.
"""

from __future__ import annotations

import html
import json
import re
from dataclasses import asdict
from datetime import datetime, timezone
from typing import Any

from whyslowpc import __version__
from whyslowpc.ai.redact import compact_summary, rule_evaluation, safe_cpu_model
from whyslowpc.analyzer import Finding, result_payload
from whyslowpc.core import RuleResult

PAYLOAD_VERSION = 2
_SEVERITY_ORDER = {"critical": 0, "warning": 1, "info": 2}
_SEVERITY_COLOR = {"critical": "#b3261e", "warning": "#8a6116", "info": "#1c5a73"}


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _latest(snapshot: dict) -> dict:
    samples = snapshot.get("samples")
    if isinstance(samples, list):
        for sample in reversed(samples):
            if isinstance(sample, dict):
                return sample
    return {}


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _metric_rows(snapshot: dict) -> list[tuple[str, str]]:
    """Rows for the summary table, with 'unknown' wherever a probe had no data."""
    latest = _latest(snapshot)
    samples = [s for s in snapshot.get("samples", []) if isinstance(s, dict)]

    def shown(value: Any, suffix: str = "", digits: int = 0) -> str:
        number = _number(value)
        return "unknown" if number is None else f"{number:.{digits}f}{suffix}"

    free = latest.get("disk_free_pct")
    system_mount = snapshot.get("system_mount")
    if isinstance(free, dict) and isinstance(system_mount, str) and system_mount in free:
        disk_free = f"{_number(free[system_mount]):.0f}% free on {system_mount}"
    else:
        disk_free = "unknown"
    return [
        ("Operating system", str(snapshot.get("os") or "unknown")),
        ("CPU", safe_cpu_model(snapshot.get("cpu_model"))),
        ("CPU cores", shown(snapshot.get("cpu_cores"))),
        ("CPU use now", shown(latest.get("cpu_pct"), "%")),
        ("Memory installed", shown(snapshot.get("ram_gb"), " GB", 1)),
        ("Memory in use", shown(latest.get("ram_pct"), "%")),
        ("Swap in use", shown(latest.get("swap_used_gb"), " GB", 2)),
        ("Disk busy", shown(latest.get("disk_busy_pct"), "%")),
        ("System drive", disk_free),
        ("CPU temperature", shown(latest.get("temp_c"), " °C")),
        ("Power mode", str(snapshot.get("power_mode") or "unknown")),
        ("Time since restart", shown(snapshot.get("uptime_days"), " days", 1)),
        ("Samples collected", str(len(samples))),
    ]


def _sorted_findings(findings: list[Finding]) -> list[Finding]:
    return sorted(findings, key=lambda f: _SEVERITY_ORDER.get(f.severity, 3))


def _outcomes(results: list[RuleResult] | None) -> list[dict]:
    return [result_payload(result) for result in results or []]


def _not_checked(results: list[RuleResult] | None) -> list[dict]:
    return rule_evaluation({}, _outcomes(results))["not_checked"]


def _safe_errors(snapshot: dict) -> list[str]:
    """Collapse dynamic probe labels; raw probe errors can contain identifiers."""
    labels: list[str] = []
    for error in snapshot.get("errors", []):
        if not isinstance(error, dict):
            continue
        probe = error.get("probe")
        if not isinstance(probe, str):
            continue
        label = (
            "disk space" if probe.startswith("disk_free:") else
            "process name" if probe.startswith("process_name:") else
            "process I/O" if probe.startswith("process_io:") else
            probe if probe in {
                "battery", "boot_time", "cpu", "cpu_frequency", "disk_busy",
                "memory", "network", "temperature", "platform_temperature",
            } else "a system measurement"
        )
        if label not in labels:
            labels.append(label)
    return labels


def _data_quality(snapshot: dict) -> dict:
    samples = [sample for sample in snapshot.get("samples", []) if isinstance(sample, dict)]
    return {"samples_collected": len(samples), "unavailable_probes": _safe_errors(snapshot)}


def _safe_label(value: object, fallback: str) -> str:
    """Keep ordinary app/platform labels, never paths or command-line text."""
    if not isinstance(value, str):
        return fallback
    label = " ".join(value.split())
    if (not label or "/" in label or "\\" in label or "--" in label
            or not re.fullmatch(r"[A-Za-z0-9 ._+()-]+", label)):
        return fallback
    return label[:80]


def _public_snapshot(snapshot: dict) -> dict:
    """Serialize useful measurements without machine identifiers.

    PIDs and mount points stay in the collector's private snapshot, where rules
    may use them. This report projection uses stable, per-payload references.
    """
    mount_refs: dict[str, str] = {}
    process_refs: dict[int, str] = {}
    next_mount = 1
    next_process = 1
    system_mount = snapshot.get("system_mount")

    def mount_ref(mount: object) -> str:
        nonlocal next_mount
        if isinstance(mount, str) and mount == system_mount:
            return "system"
        key = mount if isinstance(mount, str) else "unknown"
        if key not in mount_refs:
            mount_refs[key] = f"disk-{next_mount}"
            next_mount += 1
        return mount_refs[key]

    def process_ref(process: dict) -> str:
        nonlocal next_process
        pid = process.get("pid")
        if isinstance(pid, int) and not isinstance(pid, bool):
            if pid not in process_refs:
                process_refs[pid] = f"process-{next_process}"
                next_process += 1
            return process_refs[pid]
        reference = f"process-{next_process}"
        next_process += 1
        return reference

    def disk_map(value: object) -> dict[str, float]:
        if not isinstance(value, dict):
            return {}
        return {
            mount_ref(mount): number for mount, raw in value.items()
            if (number := _number(raw)) is not None
        }

    public_samples: list[dict] = []
    for sample in snapshot.get("samples", []):
        if not isinstance(sample, dict):
            continue
        public_sample = {
            key: value for key, value in sample.items()
            if key not in {"pid", "procs", "disk_free_pct", "disk_free_gb"}
        }
        public_sample["disk_free_pct"] = disk_map(sample.get("disk_free_pct"))
        public_sample["disk_free_gb"] = disk_map(sample.get("disk_free_gb"))
        processes = sample.get("procs")
        public_sample["procs"] = [
            {
                "process_ref": process_ref(process),
                "name": _safe_label(process.get("name"), "unidentified app"),
                **{key: value for key, value in process.items()
                   if key not in {"pid", "name"}},
            }
            for process in processes if isinstance(process, dict)
        ] if isinstance(processes, list) else []
        public_samples.append(public_sample)

    return {
        "os": _safe_label(snapshot.get("os"), "unknown"),
        "cpu_model": safe_cpu_model(snapshot.get("cpu_model")),
        "cpu_cores": snapshot.get("cpu_cores"),
        "ram_gb": snapshot.get("ram_gb"),
        "uptime_days": snapshot.get("uptime_days"),
        "power_mode": snapshot.get("power_mode"),
        "net_link_mbps": snapshot.get("net_link_mbps"),
        "system_mount": "system" if isinstance(system_mount, str) else None,
        "samples": public_samples,
        "startup_item_count": len(snapshot.get("startup_items", []))
        if isinstance(snapshot.get("startup_items"), list) else None,
        "errors": [{"probe": label} for label in _safe_errors(snapshot)],
    }


def payload(
    snapshot: dict, findings: list[Finding], ai_diagnosis: str | None = None,
    results: list[RuleResult] | None = None,
) -> dict:
    """The documented `--json` shape. `payload_version` changes only on a break."""
    evaluation = rule_evaluation(snapshot, _outcomes(results))
    return {
        "payload_version": PAYLOAD_VERSION,
        "whyslowpc_version": __version__,
        "generated_at": _now(),
        "healthy": not findings and not evaluation["not_checked"],
        "findings": compact_summary(
            snapshot, [asdict(finding) for finding in _sorted_findings(findings)],
        )["findings"],
        "evaluated_rules": evaluation["evaluated_rules"],
        "not_checked": evaluation["not_checked"],
        "observation_duration_s": evaluation["observation_duration_s"],
        "data_quality": _data_quality(snapshot),
        "ai_diagnosis": ai_diagnosis,
        "snapshot": _public_snapshot(snapshot),
    }


def to_json(
    snapshot: dict, findings: list[Finding], ai_diagnosis: str | None = None,
    results: list[RuleResult] | None = None,
) -> str:
    return json.dumps(payload(snapshot, findings, ai_diagnosis, results), indent=2, sort_keys=True)


def to_markdown(
    snapshot: dict, findings: list[Finding], ai_diagnosis: str | None = None,
    results: list[RuleResult] | None = None,
) -> str:
    lines = [
        "# Why is this PC slow?",
        "",
        f"Checked {_now()} with whyslowpc {__version__}. Read-only: nothing was changed.",
        "",
        "## What was found",
        "",
    ]
    if not findings:
        from whyslowpc.analyzer import healthy_message

        lines += [healthy_message(snapshot), ""]
    else:
        for finding in _sorted_findings(findings):
            lines += [
                f"### {finding.severity.upper()}: {finding.cause.replace('_', ' ')}",
                "",
                finding.evidence,
                "",
                f"**What to try:** {finding.suggested_fix}",
                "",
            ]
    not_checked = _not_checked(results)
    if not_checked:
        lines += ["## What Could Not Be Checked on This Computer", ""]
        lines += [f"- **{item['rule'].replace('_', ' ')}:** {item['reason']}"
                  for item in not_checked]
    if ai_diagnosis:
        lines += ["## AI explanation", "",
                  ("Generated by an AI model from the measurements above. The findings "
                   "above come from local rules and do not depend on it."), "",
                  ai_diagnosis, ""]
    lines += ["## Measurements", "", "| Measurement | Value |", "| --- | --- |"]
    lines += [f"| {name} | {value} |" for name, value in _metric_rows(snapshot)]
    errors = _safe_errors(snapshot)
    if errors:
        lines += ["", "## Measurements that were unavailable", ""]
        lines += [f"- {error}" for error in errors]
    lines += ["", "---", "",
              "Generated by whyslowpc. No data left this computer to produce this report.", ""]
    return "\n".join(lines)


def to_html(
    snapshot: dict, findings: list[Finding], ai_diagnosis: str | None = None,
    results: list[RuleResult] | None = None,
) -> str:
    """A single self-contained file: no scripts, no fonts, no network requests."""
    def esc(value: object) -> str:
        return html.escape(str(value), quote=True)

    if findings:
        blocks = []
        for finding in _sorted_findings(findings):
            color = _SEVERITY_COLOR.get(finding.severity, "#444")
            blocks.append(
                f'<section class="finding" style="border-left-color:{color}">'
                f'<h3><span class="sev" style="color:{color}">{esc(finding.severity.upper())}</span> '
                f"{esc(finding.cause.replace('_', ' '))}</h3>"
                f"<p>{esc(finding.evidence)}</p>"
                f'<p class="fix"><strong>What to try:</strong> {esc(finding.suggested_fix)}</p>'
                "</section>"
            )
        found = "\n".join(blocks)
    else:
        from whyslowpc.analyzer import healthy_message

        found = f'<p class="healthy">{esc(healthy_message(snapshot))}</p>'

    ai_section = ""
    if ai_diagnosis:
        ai_section = (
            "<h2>AI explanation</h2>"
            '<p class="note">Generated by an AI model from the measurements below. The '
            "findings above come from local rules and do not depend on it.</p>"
            f'<pre class="ai">{esc(ai_diagnosis)}</pre>'
        )

    rows = "\n".join(
        f"<tr><th>{esc(name)}</th><td>{esc(value)}</td></tr>" for name, value in _metric_rows(snapshot)
    )
    not_checked = _not_checked(results)
    not_checked_section = ""
    if not_checked:
        items = "\n".join(
            f"<li><strong>{esc(item['rule'].replace('_', ' '))}</strong>: {esc(item['reason'])}</li>"
            for item in not_checked
        )
        not_checked_section = f"<h2>What Could Not Be Checked on This Computer</h2><ul>{items}</ul>"
    errors = _safe_errors(snapshot)
    error_section = ""
    if errors:
        items = "\n".join(f"<li>{esc(error)}</li>" for error in errors)
        error_section = f"<h2>Measurements that were unavailable</h2><ul>{items}</ul>"

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>whyslowpc report</title>
<style>
  :root {{ color-scheme: light dark; }}
  body {{ font: 16px/1.55 system-ui, -apple-system, Segoe UI, Roboto, sans-serif;
         margin: 0 auto; max-width: 46rem; padding: 2rem 1.25rem; }}
  h1 {{ font-size: 1.6rem; margin-bottom: .25rem; }}
  h2 {{ font-size: 1.15rem; margin-top: 2rem; }}
  h3 {{ font-size: 1rem; margin: 0 0 .4rem; }}
  .meta, .note {{ opacity: .75; font-size: .9rem; }}
  .finding {{ border-left: 4px solid #444; padding: .1rem 0 .1rem .9rem; margin: 1.1rem 0; }}
  .sev {{ font-variant: all-small-caps; letter-spacing: .04em; }}
  .fix {{ margin: .35rem 0 0; }}
  .healthy {{ font-size: 1.05rem; }}
  table {{ border-collapse: collapse; width: 100%; margin-top: .5rem; }}
  th, td {{ text-align: left; padding: .4rem .5rem; border-bottom: 1px solid rgba(128,128,128,.3); }}
  th {{ font-weight: 600; width: 45%; }}
  pre.ai {{ white-space: pre-wrap; background: rgba(128,128,128,.12);
            padding: .8rem; border-radius: 6px; }}
  footer {{ margin-top: 2.5rem; font-size: .85rem; opacity: .7; }}
</style>
</head>
<body>
<h1>Why is this PC slow?</h1>
<p class="meta">Checked {esc(_now())} with whyslowpc {esc(__version__)}. Read-only: nothing was changed.</p>
<h2>What was found</h2>
{found}
{not_checked_section}
{ai_section}
<h2>Measurements</h2>
<table>{rows}</table>
{error_section}
<footer>Generated by whyslowpc. No data left this computer to produce this report.</footer>
</body>
</html>
"""
