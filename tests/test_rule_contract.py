"""Live-collector checks for the analysis requirements.

These tests intentionally use collector output rather than the hand-authored
diagnostic fixtures. The fixture files prove the rules can recognize their
patterns; this test proves the collector can supply the declared inputs.
"""

from __future__ import annotations

from datetime import datetime
from math import ceil, isfinite
from typing import Any

import pytest

from whyslowpc.analyzer.rules import RULE_REQUIREMENTS
from whyslowpc.collector import collect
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
) -> list[tuple[str, tuple[str, ...]]]:
    """Return rules whose declared metrics, capability, or observation needs are unmet."""
    unmet: list[tuple[str, tuple[str, ...]]] = []
    samples = snapshot.get("samples")
    samples = [sample for sample in samples if isinstance(sample, dict)] if isinstance(samples, list) else []
    for requirement in requirements:
        missing: list[str] = []
        interval = requirement.thresholds.get("sample_interval_s", 5.0)
        expected = (ceil(requirement.min_observation_s / interval) + 1
                    if requirement.min_observation_s > 0 and interval > 0 else 1)
        if requirement.min_observation_s and _duration(snapshot) < requirement.min_observation_s:
            missing.append("observation_duration_s")

        for path in requirement.required_metrics:
            label = path.rsplit(".", 1)[-1]
            if path.startswith("samples."):
                parts = path.removeprefix("samples.").split(".")
                present = sum(any(_available(value) for value in _values(sample, parts))
                              for sample in samples)
                coverage = present / max(len(samples), expected, 1)
                if coverage < requirement.min_sample_coverage:
                    missing.append(label)
            elif path.startswith("latest."):
                latest = samples[-1] if samples else {}
                if not any(_available(value)
                           for value in _values(latest, path.removeprefix("latest.").split("."))):
                    missing.append(label)
            elif not _available(snapshot.get(path)):
                missing.append(label)

        # Capability declarations are not part of the frozen snapshot dict.
        # A collector snapshot alone therefore cannot prove these requirements.
        missing.extend(f"capability:{name}" for name in requirement.required_capabilities)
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


def test_live_collector_has_only_the_four_known_requirement_gaps(live_snapshot) -> None:
    unmet = dict(unmet_requirements(live_snapshot, tuple(RULE_REQUIREMENTS.values())))
    for rule in KNOWN_ISSUE_25_GAPS:
        assert rule in unmet, _failure(rule, (), live_snapshot)
    unexpected = set(unmet) - set(KNOWN_ISSUE_25_GAPS)
    assert not unexpected, "; ".join(
        _failure(rule, unmet[rule], live_snapshot) for rule in sorted(unexpected)
    )


@pytest.mark.parametrize("rule", KNOWN_ISSUE_25_GAPS)
@pytest.mark.xfail(strict=False, reason="Known live requirement gap tracked by issue #25")
def test_known_live_gap_is_repaired_by_issue_25(rule: str, live_snapshot) -> None:
    missing = dict(unmet_requirements(live_snapshot, tuple(RULE_REQUIREMENTS.values()))).get(rule)
    assert missing is None, _failure(rule, missing or (), live_snapshot)
