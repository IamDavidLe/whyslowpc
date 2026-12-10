"""The view model: one honest reading of a snapshot, shared by every screen.

Screens render this. They never reach into a snapshot themselves, so the four
states required by notes/ui.md -- detected, no problem from sufficient
evidence, not checked, and collector failure -- are decided in exactly one
place and cannot drift between the dashboard, diagnose, chat and watch.
"""

from __future__ import annotations

import hashlib
import platform
import secrets
from dataclasses import dataclass
from typing import Any

from whyslowpc.ui.safe import safe_name
from whyslowpc.ui.theme import Gauge, Status

#: Which probe failure makes a metric unmeasured. Availability is decided from
#: the collector's own error list, never by guessing from the value: cpu_pct
#: legitimately reads 0.0 as a sampling artifact (observed: 20.0, 0.0, 28.4 in
#: one scan), so treating a zero as "unavailable" hides real data, while
#: treating the legacy projection's substituted 0.0 as real invents it.
#: #24 replaces this with per-metric Measurement status.
_PROBE_FOR_METRIC = {
    "cpu_pct": "cpu",
    "ram_pct": "memory",
    # "disk_busy", not "disk_io": the sampler labels this probe after the
    # metric it feeds, and a name that matches nothing silently disables the
    # check below. Locked by a test against the collector's real labels.
    "disk_busy_pct": "disk_busy",
}

# Session-only opaque process identity.  It never leaves this view-model row:
# dashboard uses it only to retain a cursor across refreshes.
_PROCESS_KEY_SALT = secrets.token_bytes(16)


@dataclass(frozen=True)
class HealthView:
    """Everything a screen needs, already decided and already safe to print."""

    state: str
    state_status: Status
    gauges: tuple[Gauge, ...]
    processes: tuple[dict[str, Any], ...]
    #: Every process the sampler kept (it keeps 15), for the PROCESSES tab.
    #: ``processes`` stays the short overview list so the two screens cannot
    #: disagree about the top rows: it is a slice of this, not a second read.
    all_processes: tuple[dict[str, Any], ...]
    cpu_history: tuple[float, ...]
    observed_s: float
    sample_count: int
    detected: tuple[Any, ...] = ()
    not_checked: tuple[tuple[str, str], ...] = ()
    failures: tuple[str, ...] = ()
    platform_line: str = ""

    def process_at(self, rank: int) -> dict[str, Any] | None:
        """The row the user selected, by its displayed rank. None if it is gone.

        A process can leave between a click and the next redraw, so callers
        must handle None rather than assume the rank is still valid.
        """
        for row in self.all_processes:
            if row.get("rank") == rank:
                return row
        return None

    @property
    def alert_count(self) -> int:
        return len(self.detected)

    @property
    def history_label(self) -> str:
        """Label the duration actually observed, never an aspirational one."""
        return f"CPU HISTORY — LAST {round(self.observed_s)}s"


def _metric(latest: dict[str, Any], key: str, failed: set[str]) -> float | None:
    if _PROBE_FOR_METRIC.get(key) in failed:
        return None
    value = latest.get(key)
    return float(value) if isinstance(value, (int, float)) else None


def build_view(snapshot: dict[str, Any], results: list[Any] | None = None) -> HealthView:
    samples = [s for s in snapshot.get("samples", []) if isinstance(s, dict)]
    latest = samples[-1] if samples else {}

    failed_probes = {str(e.get("probe", "")).split(":")[0]
                     for e in snapshot.get("errors", []) if isinstance(e, dict)}

    detected, not_checked, failures = [], [], []
    for result in results or []:
        outcome = getattr(result, "outcome", None)
        if outcome == "detected":
            detected.append(result)
        elif outcome == "not_checked":
            not_checked.append((getattr(result, "rule", "?"), getattr(result, "reason", "") or ""))
    for error in snapshot.get("errors", []):
        if isinstance(error, dict):
            failures.append(f"{error.get('probe', '?')}: {error.get('reason', '')}")

    gauges = (
        Gauge("CPU", _metric(latest, "cpu_pct", failed_probes)),
        Gauge("RAM", _metric(latest, "ram_pct", failed_probes)),
        # DISK is disk *busy time*, i.e. utilisation. It is deliberately not
        # disk free space: conflating the two is how a full-but-idle disk gets
        # reported as a bottleneck. busy_time is unavailable on macOS.
        Gauge("DISK", _metric(latest, "disk_busy_pct", failed_probes)),
        # Swap has no percentage because the sampler collects used GB and no
        # total, so a percentage would have to be invented. Show the real
        # number instead and leave the bar unmeasured.
        Gauge("SWAP", None, display=_swap_display(latest)),
    )

    all_rows = tuple(_safe_rows(latest))

    measured = [g for g in gauges if g.value is not None]
    if detected:
        worst = max((getattr(f, "severity", "") for r in detected
                     for f in [getattr(r, "finding", None)] if f), default="")
        state = "PERFORMANCE DEGRADED"
        state_status: Status = "critical" if worst == "critical" else "warning"
    elif not measured or not_checked:
        state, state_status = "LIMITED VISIBILITY", "not_checked"
    else:
        state, state_status = "NO CONFIRMED ISSUE", "healthy"

    history = tuple(float(s["cpu_pct"]) for s in samples
                    if isinstance(s.get("cpu_pct"), (int, float)))

    return HealthView(
        state=state,
        state_status=state_status,
        gauges=gauges,
        processes=tuple(all_rows[:5]),
        all_processes=all_rows,
        cpu_history=history,
        observed_s=_observed_seconds(snapshot),
        sample_count=len(samples),
        detected=tuple(detected),
        not_checked=tuple(not_checked),
        failures=tuple(dict.fromkeys(failures)),
        platform_line=f"{platform.system()} · {platform.machine()} · Local mode",
    )


def _observed_seconds(snapshot: dict[str, Any]) -> float:
    """The window actually observed, taken from the rule engine's own function.

    Deliberately not reimplemented. The dashboard header once read "LAST 10s"
    beside a rule saying "the scan covered 4.1 seconds" because this module
    computed its own duration from the requested interval. Two answers to one
    question is the class of bug the rule engine exists to remove, so the
    renderer asks the engine rather than guessing.
    """
    from whyslowpc.analyzer.rules import _observation_duration

    return float(_observation_duration(snapshot))


def _swap_display(latest: dict[str, Any]) -> str | None:
    used = latest.get("swap_used_gb")
    return f"{used:.1f}G used" if isinstance(used, (int, float)) else None


def _safe_rows(latest: dict[str, Any], limit: int = 15) -> list[dict[str, Any]]:
    """Display rows for every process kept, sanitised, with no PID field.

    The limit matches the sampler's own cap. Nothing is re-read or re-sorted
    here: the order is the collector's, so the rank shown is the rank the
    probe labels used.
    """
    rows = []
    for rank, proc in enumerate(latest.get("procs", [])[:limit]):
        if isinstance(proc, dict):
            rows.append({
                "rank": rank + 1,
                "key": hashlib.blake2s(
                    str(proc.get("pid", "")).encode(), key=_PROCESS_KEY_SALT, digest_size=8,
                ).hexdigest(),
                "name": safe_name(proc.get("name")),
                "cpu_pct": proc.get("cpu_pct"),
                "ram_gb": proc.get("ram_gb"),
            })
    return rows
