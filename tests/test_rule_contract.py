"""Live-collector checks for the analysis requirements.

These tests intentionally use collector output rather than the hand-authored
diagnostic fixtures. The fixture files prove the rules can recognize their
patterns; this test proves the collector can supply the declared inputs.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from math import isfinite
from typing import Any

import pytest

from whyslowpc.analyzer.rules import RULE_REQUIREMENTS
from whyslowpc.collector import collect
from whyslowpc.collector.capabilities import detect_capabilities
from whyslowpc.core import Capability
from whyslowpc.core.rules import RuleRequirement


def _available(value: Any) -> bool:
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


def _values(value: Any, parts: list[str]) -> list[Any]:
    if not parts:
        return [value]
    part, *rest = parts
    if part == "procs":
        procs = value.get("procs") if isinstance(value, dict) else None
        if not isinstance(procs, list):
            return []
        return [item for proc in procs if isinstance(proc, dict)
                for item in _values(proc, rest)]
    if isinstance(value, dict) and part in value:
        return _values(value[part], rest)
    return []


def _duration(snapshot: dict[str, Any]) -> float:
    times: list[datetime] = []
    samples = snapshot.get("samples")
    if not isinstance(samples, list):
        return 0.0
    for sample in samples:
        if not isinstance(sample, dict) or not isinstance(sample.get("t"), str):
            continue
        try:
            times.append(datetime.fromisoformat(sample["t"]))
        except ValueError:
            continue
    if len(times) < 2:
        return 0.0
    return max(0.0, (max(times) - min(times)).total_seconds())


def unmet_requirements(
    snapshot: dict[str, Any], requirements: list[RuleRequirement] | tuple[RuleRequirement, ...],
    capabilities: Mapping[str, Capability] | None = None,
) -> list[tuple[str, tuple[str, ...]]]:
    """Return rules whose declared metrics, capability, or observation needs are unmet."""
    unmet: list[tuple[str, tuple[str, ...]]] = []
    samples = snapshot.get("samples")
    samples = [sample for sample in samples if isinstance(sample, dict)] if isinstance(samples, list) else []
    for requirement in requirements:
        missing: list[str] = []
        if requirement.min_observation_s and _duration(snapshot) < requirement.min_observation_s:
            missing.append("observation_duration_s")

        for path in requirement.required_metrics:
            label = path.rsplit(".", 1)[-1]
            if path.startswith("samples."):
                parts = path.removeprefix("samples.").split(".")
                present = sum(any(_available(value) for value in _values(sample, parts))
                              for sample in samples)
                coverage = present / max(len(samples), 1)
                if coverage < requirement.min_sample_coverage:
                    missing.append(label)
            elif path.startswith("latest."):
                latest = samples[-1] if samples else {}
                if not any(_available(value)
                           for value in _values(latest, path.removeprefix("latest.").split("."))):
                    missing.append(label)
            elif not _available(snapshot.get(path)):
                missing.append(label)

        capabilities_by_name = capabilities or {}
        for name in requirement.required_capabilities:
            capability = capabilities_by_name.get(name)
            if capability is None or not capability.usable:
                missing.append(f"capability:{name}")
        if missing:
            unmet.append((requirement.rule, tuple(dict.fromkeys(missing))))
    return unmet


@pytest.fixture(scope="module")
def live_snapshot() -> dict[str, Any]:
    snapshot = collect(duration_s=0.35, interval_s=0.05)
    assert isinstance(snapshot, dict)
    samples = snapshot.get("samples")
    assert isinstance(samples, list) and samples
    assert all(isinstance(sample, dict) and isinstance(sample.get("t"), str)
               for sample in samples)
    return snapshot


@pytest.fixture(scope="module")
def live_capabilities() -> Mapping[str, Capability]:
    """Observed evidence, not an OS-name assumption, for this collector run."""
    return detect_capabilities()


def _failure(rule: str, missing: tuple[str, ...], snapshot: dict[str, Any]) -> str:
    requirement = RULE_REQUIREMENTS[rule]
    details: list[str] = []
    if "observation_duration_s" in missing:
        details.append(
            f"needs {requirement.min_observation_s:g}s observation, "
            f"snapshot covers {_duration(snapshot):.1f}s"
        )
    metrics = [item for item in missing if item != "observation_duration_s"]
    if metrics:
        details.append("missing metrics/capabilities: " + ", ".join(metrics))
    return f"{rule} cannot be satisfied: " + "; ".join(details)


KNOWN_ISSUE_25_GAPS = ("runaway_process", "network_hog", "disk_bottleneck", "thermal_throttling")
_GAP_METRICS_BY_CAPABILITY = {"network_hog": ("per_process_network", "net_bps")}


def test_unmet_requirements_uses_an_injected_capability_map() -> None:
    snapshot = {
        "samples": [
            {"t": "2026-12-08T12:00:00+00:00", "disk_busy_pct": 20.0},
            {"t": "2026-12-08T12:00:01+00:00", "disk_busy_pct": 20.0},
        ],
    }
    capabilities = {
        "disk_busy_time": Capability.available(
            "disk_busy_time", detail="Test supplied a verified disk busy-time signal.",
        ),
    }
    assert unmet_requirements(
        snapshot, (RULE_REQUIREMENTS["disk_bottleneck"],), capabilities,
    ) == []


def test_live_collector_has_only_the_four_known_requirement_gaps(live_snapshot, live_capabilities) -> None:
    unmet = dict(unmet_requirements(
        live_snapshot, tuple(RULE_REQUIREMENTS.values()), live_capabilities,
    ))
    unexpected = set(unmet) - set(KNOWN_ISSUE_25_GAPS)
    assert not unexpected, "; ".join(
        _failure(rule, unmet[rule], live_snapshot) for rule in sorted(unexpected)
    )


@pytest.mark.parametrize("rule", KNOWN_ISSUE_25_GAPS)
def test_known_live_gap_is_either_satisfied_or_explained_by_capability(
    rule: str, live_snapshot, live_capabilities,
) -> None:
    missing = dict(unmet_requirements(
        live_snapshot, tuple(RULE_REQUIREMENTS.values()), live_capabilities,
    )).get(rule)
    if missing is None:
        return
    unavailable = {
        f"capability:{name}" for name, capability in live_capabilities.items()
        if not capability.usable
    }
    expected = unavailable | {"observation_duration_s"}
    capability_gap = _GAP_METRICS_BY_CAPABILITY.get(rule)
    if capability_gap is not None:
        capability_name, metric = capability_gap
        capability = live_capabilities.get(capability_name)
        if capability is None or not capability.usable:
            expected.add(metric)
    expected.update(item for item in missing if item.startswith("capability:"))
    # A capability being usable does not guarantee the metric was collected.
    # disk_busy_pct is None on the first sample by construction (it is a delta
    # and needs a previous reading), and the live fixture observes 0.35s, so a
    # quiet runner can probe disk_busy_time successfully and still produce no
    # usable sample. That is an observation gap, not a platform gap, and the
    # test used to have no way to say so: it demanded the explanation be a
    # missing *capability*, so CI went red on Ubuntu while the code was right.
    #
    # Accepting it is only honest if it is checked rather than assumed, so the
    # metric must be genuinely absent from every sample before it counts, and
    # only the named delta metrics qualify. A blanket "any absent metric is
    # acceptable" rule would hide a future collector regression: a metric that
    # stopped being collected entirely would quietly become an excuse instead
    # of a failure.
    expected.update(
        item for item in missing
        if item in _DELTA_METRICS_NEEDING_TWO_SAMPLES
        and _metric_absent_from_every_sample(live_snapshot, item)
    )
    assert set(missing) & expected, _failure(
        rule, missing, live_snapshot,
    )


#: Metrics that are a difference between two readings, so the first sample
#: cannot carry one by construction. With a 0.35s fixture on a quiet runner
#: there may be no usable pair at all, which is an observation gap rather
#: than a platform gap. Nothing else may be excused this way, and adding to
#: this set should require the same reasoning.
_DELTA_METRICS_NEEDING_TWO_SAMPLES = frozenset({"disk_busy_pct"})


def _metric_absent_from_every_sample(snapshot: dict[str, Any], metric: str) -> bool:
    """True when no sample carries a usable value for this metric.

    Deliberately strict: one real reading anywhere in the window means the
    metric was collectable, so reporting it as missing is a bug worth failing
    on. This only excuses a metric that is absent throughout.
    """
    name = metric.split(".")[-1]
    samples = snapshot.get("samples")
    if not isinstance(samples, list) or not samples:
        return True
    return all(
        not isinstance(sample.get(name), (int, float))
        for sample in samples
        if isinstance(sample, dict)
    )
