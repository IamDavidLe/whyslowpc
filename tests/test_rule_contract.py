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
    # A capability being usable does not guarantee the rule can run.
    #
    # disk_busy_pct is a delta: it needs a previous reading, so the first
    # sample can never carry one. With n samples the best coverage any correct
    # collector can reach is (n-1)/n, and disk_bottleneck asks for 0.8. The
    # live fixture observes 0.35s at 0.05s intervals, so the sample count
    # depends on how fast the runner is -- and at four samples the ceiling is
    # 0.75, below the threshold. CI went red on a correct collector because the
    # machine was slow, not because anything was broken.
    #
    # Excusing "coverage below threshold" outright would hide a real
    # regression, so the test asks a narrower question: did the collector
    # produce every reading it structurally could, and still fall short? If it
    # did, the gap is the observation window. If it produced fewer than n-1,
    # readings are genuinely missing and that is a failure.
    expected.update(
        item for item in missing
        if item in _DELTA_METRICS_NEEDING_TWO_SAMPLES
        and _delta_coverage_is_structurally_capped(
            live_snapshot, RULE_REQUIREMENTS[rule], item, live_capabilities,
        )
    )
    assert set(missing) & expected, _failure(
        rule, missing, live_snapshot,
    )


#: Metrics that are a difference between two readings, so the first sample
#: cannot carry one by construction. Nothing else may be excused this way,
#: and adding to this set should require the same reasoning.
_DELTA_METRICS_NEEDING_TWO_SAMPLES = frozenset({"disk_busy_pct"})


def _delta_coverage_is_structurally_capped(
    snapshot: dict[str, Any], requirement: RuleRequirement, metric: str,
    capabilities: Mapping[str, Capability],
) -> bool:
    """True when a delta metric produced every reading it could and still fell
    short of the rule's own ``min_sample_coverage``.

    The threshold is read from the requirement rather than hard-coded, so
    tightening a rule cannot silently widen this excuse.

    Returns False -- meaning "not excused" -- in the two cases that matter:

    * A required capability is unusable. That is a platform gap and it is
      explained by the capability itself, not by the observation window.
    * Fewer than ``n-1`` samples carry a reading. A correct collector emits
      one for every sample after the first, since a quiet disk still yields a
      genuine ``0.0``. Missing readings beyond the first sample mean the
      collector regressed, and that must fail.
    """
    for name in requirement.required_capabilities:
        capability = capabilities.get(name)
        if capability is None or not capability.usable:
            return False
    samples = snapshot.get("samples")
    samples = [item for item in samples if isinstance(item, dict)] if isinstance(samples, list) else []
    if len(samples) < 2:
        # One sample can never carry a delta, so the window is the whole story.
        return True
    present = sum(any(_available(value) for value in _values(sample, [metric]))
                  for sample in samples)
    achievable = len(samples) - 1
    if present < achievable:
        return False
    return present / len(samples) < requirement.min_sample_coverage


# --- the disk_busy_pct coverage exception -----------------------------------
# Deterministic: the live collector cannot be asked for a chosen sample count
# or a chosen capability state, and that is exactly what decides this logic.

_DISK = RULE_REQUIREMENTS["disk_bottleneck"]
_DISK_USABLE = {"disk_busy_time": Capability.available(
    "disk_busy_time", detail="Test supplied a verified disk busy-time signal.")}
_DISK_UNUSABLE = {"disk_busy_time": Capability.missing(
    "disk_busy_time", detail="Test withheld the disk busy-time signal.")}


def _disk_snapshot(*values: float | None) -> dict[str, Any]:
    return {"samples": [
        {"t": f"2026-12-08T12:00:{index:02d}+00:00", "disk_busy_pct": value}
        for index, value in enumerate(values)
    ]}


def _capped(snapshot: dict[str, Any], capabilities: Mapping[str, Capability]) -> bool:
    return _delta_coverage_is_structurally_capped(
        snapshot, _DISK, "disk_busy_pct", capabilities)


def test_no_disk_readings_at_all_is_a_collector_regression_not_a_window_gap() -> None:
    """The capability works, so every sample after the first owed a reading.

    None of them produced one. That is the regression this exception must not
    be allowed to hide.
    """
    snapshot = _disk_snapshot(None, None, None, None, None, None)
    assert _capped(snapshot, _DISK_USABLE) is False


def test_one_usable_reading_short_of_coverage_is_still_a_regression() -> None:
    """Five samples owed a reading and one arrived.

    This is the case the previous implementation got wrong in the other
    direction: it excused the gap because it only asked whether the metric was
    absent *everywhere*, and one real value is not nowhere.
    """
    snapshot = _disk_snapshot(None, 10.0, None, None, None, None)
    assert _capped(snapshot, _DISK_USABLE) is False


def test_every_achievable_reading_present_but_still_under_threshold() -> None:
    """Four samples, three readings: the ceiling is 0.75 against a 0.8 demand.

    The collector did everything it could. The shortfall is the observation
    window, and this is the only shape that earns the excuse.
    """
    snapshot = _disk_snapshot(None, 10.0, 20.0, 30.0)
    assert 3 / 4 < _DISK.min_sample_coverage, "fixture must sit under the threshold"
    assert _capped(snapshot, _DISK_USABLE) is True


def test_enough_usable_readings_is_not_excused() -> None:
    """Five samples, four readings: coverage 0.8 meets the threshold exactly.

    Nothing to excuse, so a failure here would be a real one.
    """
    snapshot = _disk_snapshot(None, 10.0, 20.0, 30.0, 40.0)
    assert 4 / 5 >= _DISK.min_sample_coverage
    assert _capped(snapshot, _DISK_USABLE) is False


def test_genuine_zero_readings_count_as_measurements() -> None:
    """An idle disk reports 0.0, which is a measurement and not a gap.

    Treating 0.0 as missing would make a quiet machine look unmeasured, and
    coverage would collapse exactly when the disk is behaving.
    """
    snapshot = _disk_snapshot(None, 0.0, 0.0, 0.0, 0.0)
    assert _capped(snapshot, _DISK_USABLE) is False, "0.0 is data, so coverage is met"
    assert unmet_requirements(snapshot, (_DISK,), _DISK_USABLE) == [], (
        "the rule itself must also accept zeroes as coverage"
    )


def test_unavailable_capability_is_a_platform_gap_not_a_window_gap() -> None:
    """With no disk busy-time signal the metric is explained by the capability.

    The distinction matters: the capability branch names the real reason, and
    routing it through the observation-window excuse would report a permanent
    platform limit as a timing artefact.
    """
    snapshot = _disk_snapshot(None, None, None, None, None, None)
    assert _capped(snapshot, _DISK_UNUSABLE) is False
    missing = dict(unmet_requirements(snapshot, (_DISK,), _DISK_UNUSABLE))["disk_bottleneck"]
    assert "capability:disk_busy_time" in missing
