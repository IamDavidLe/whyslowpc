"""Contract tests for whyslowpc.core.

These assert the invariants the rest of the program relies on. The central one
is that an unavailable measurement can never masquerade as a valid zero.
"""

import pytest

from whyslowpc.core import (
    Capability,
    Finding,
    Measurement,
    RuleRequirement,
    RuleResult,
)

FIELDS = {"unit": "percent", "source": "psutil.cpu_percent",
          "scope": "host", "collected_at": "2026-12-08T23:00:00+00:00"}


def test_core_imports_no_platform_modules():
    """The contract layer must not drag in psutil or any collector."""
    import subprocess
    import sys

    code = ("import sys, whyslowpc.core; "
            "bad = [m for m in ('psutil', 'whyslowpc.collector', 'whyslowpc.analyzer') "
            "if m in sys.modules]; "
            "print(bad)")
    result = subprocess.run([sys.executable, "-c", code], capture_output=True,
                            text=True, check=True)
    assert result.stdout.strip() == "[]", f"core pulled in {result.stdout.strip()}"


class TestZeroIsNotUnavailable:
    def test_valid_zero_is_available(self):
        zero = Measurement.ok("cpu_pct", 0.0, **FIELDS)
        assert zero.is_available
        assert zero.require() == 0.0

    def test_unavailable_is_not_available(self):
        absent = Measurement.unavailable("cpu_pct", reason="probe failed", **FIELDS)
        assert not absent.is_available
        assert absent.value is None

    def test_zero_and_unavailable_never_compare_equal(self):
        zero = Measurement.ok("cpu_pct", 0.0, **FIELDS)
        absent = Measurement.unavailable("cpu_pct", reason="probe failed", **FIELDS)
        assert zero != absent

    def test_reading_an_unavailable_value_raises(self):
        absent = Measurement.unavailable("disk_busy_pct", reason="no busy_time on macOS",
                                         **FIELDS)
        with pytest.raises(ValueError, match="check is_available"):
            absent.require()


class TestMeasurementInvariants:
    def test_ok_without_value_is_rejected(self):
        with pytest.raises(ValueError, match="substituting zero"):
            Measurement(status="ok", value=None, name="cpu_pct", **FIELDS)

    def test_ok_with_nan_is_rejected(self):
        with pytest.raises(ValueError, match="non-finite"):
            Measurement.ok("cpu_pct", float("nan"), **FIELDS)

    def test_ok_with_infinity_is_rejected(self):
        with pytest.raises(ValueError, match="non-finite"):
            Measurement.ok("cpu_pct", float("inf"), **FIELDS)

    def test_unavailable_must_explain_itself(self):
        with pytest.raises(ValueError, match="must explain why"):
            Measurement(status="unavailable", reason="", name="cpu_pct", **FIELDS)

    def test_unavailable_must_not_carry_a_value(self):
        with pytest.raises(ValueError, match="must not carry a value"):
            Measurement(status="unavailable", reason="gone", value=0.0,
                        name="cpu_pct", **FIELDS)

    def test_invalid_status_records_the_rejection(self):
        rejected = Measurement.invalid("disk_busy_pct", reason="counter reset", **FIELDS)
        assert not rejected.is_available
        assert rejected.status == "invalid"

    @pytest.mark.parametrize("missing", ["unit", "source", "scope", "collected_at"])
    def test_provenance_fields_are_mandatory(self, missing):
        fields = dict(FIELDS, **{missing: "  "})
        with pytest.raises(ValueError, match=missing):
            Measurement.ok("cpu_pct", 1.0, **fields)

    def test_derived_values_are_distinguishable_from_measured(self):
        derived = Measurement.ok("disk_queue_depth", 3.2, provenance="derived", **FIELDS)
        assert derived.provenance == "derived"
        assert Measurement.ok("cpu_pct", 1.0, **FIELDS).provenance == "measured"


class TestCapability:
    def test_verified_absence_is_not_the_same_as_unprobed(self):
        probed = Capability.missing("disk_busy_time", detail="psutil exposes no busy_time")
        unprobed = Capability.unverified("disk_busy_time", detail="not probed yet")
        assert probed.verified and not probed.supported
        assert not unprobed.verified
        assert probed != unprobed

    def test_only_verified_support_is_usable(self):
        assert Capability.available("startup_items", detail="5 plists read").usable
        assert not Capability.missing("cpu_temperature", detail="no sensors").usable
        assert not Capability.unverified("cpu_temperature", detail="probe errored").usable

    def test_capability_must_say_what_was_probed(self):
        with pytest.raises(ValueError, match="detail string"):
            Capability.available("cpu_temperature", detail="")


class TestRuleRequirement:
    def test_coverage_must_be_a_fraction(self):
        with pytest.raises(ValueError, match="between 0 and 1"):
            RuleRequirement(rule="runaway_process", min_sample_coverage=24)

    def test_negative_observation_window_is_rejected(self):
        with pytest.raises(ValueError, match="must not be negative"):
            RuleRequirement(rule="runaway_process", min_observation_s=-1)

    def test_a_metric_cannot_be_required_and_optional(self):
        with pytest.raises(ValueError, match="both required and optional"):
            RuleRequirement(rule="network_hog", required_metrics=("net_bps",),
                            optional_metrics=("net_bps",))


class TestRuleResult:
    def test_not_checked_requires_a_reason(self):
        with pytest.raises(ValueError, match="requires a reason"):
            RuleResult(rule="runaway_process", outcome="not_checked")

    def test_not_checked_records_what_was_missing(self):
        result = RuleResult.not_checked(
            "network_hog",
            reason="per-process network attribution is unavailable without privileges",
            missing_metrics=("net_bps",),
        )
        assert result.outcome == "not_checked"
        assert result.missing_metrics == ("net_bps",)

    def test_detected_requires_a_finding(self):
        with pytest.raises(ValueError, match="requires a Finding"):
            RuleResult(rule="memory_pressure", outcome="detected")

    def test_not_detected_must_not_carry_a_finding(self):
        finding = Finding("memory_pressure", "critical", "evidence", "fix")
        with pytest.raises(ValueError, match="must not carry a Finding"):
            RuleResult(rule="memory_pressure", outcome="not_detected", finding=finding)

    def test_missing_metrics_only_apply_to_not_checked(self):
        with pytest.raises(ValueError, match="only applies to 'not_checked'"):
            RuleResult(rule="memory_pressure", outcome="not_detected",
                       missing_metrics=("ram_pct",))

    def test_detected_carries_the_finding_through(self):
        finding = Finding("memory_pressure", "critical", "RAM is 95% full", "Close tabs")
        result = RuleResult.detected("memory_pressure", finding)
        assert result.finding is finding
        assert result.outcome == "detected"


def test_finding_is_shared_with_the_analyzer_layer():
    """One dataclass backs every layer; a second definition could drift."""
    from whyslowpc.analyzer import Finding as AnalyzerFinding

    assert AnalyzerFinding is Finding


def test_measurement_mapping_is_hashable_and_immutable() -> None:
    """frozen=True does not protect a mapping field; __post_init__ and __hash__ must."""
    import pytest

    from whyslowpc.core import Measurement

    measurement = Measurement.ok(
        name="cpu_pct", value=10.0, unit="percent", source="psutil",
        scope="host", collected_at="2026-01-01T00:00:00+00:00",
    )
    assert len({measurement, measurement}) == 1
    with pytest.raises(TypeError):
        measurement.metadata["leak"] = "/Users/someone"  # type: ignore[index]


def test_rule_requirement_mapping_is_hashable_and_immutable() -> None:
    import pytest

    from whyslowpc.core import RuleRequirement

    requirement = RuleRequirement(rule="cpu_saturation", thresholds={"cpu_pct": 85.0})
    assert len({requirement, requirement}) == 1
    with pytest.raises(TypeError):
        requirement.thresholds["cpu_pct"] = 1.0  # type: ignore[index]
