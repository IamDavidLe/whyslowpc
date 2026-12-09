"""What a rule needs, and what a rule is allowed to conclude.

The three outcomes exist so that "we looked and found nothing" and "we could
not look" stop being the same answer. Missing data must never read as evidence
of a healthy machine. See notes/architecture-rule.md sections 7 and 10.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Literal

from whyslowpc.core.evidence import Finding

RuleOutcome = Literal["detected", "not_detected", "not_checked"]
"""detected: evidence of a problem. not_detected: evaluated, nothing found.
not_checked: could not be evaluated, and the reason says why."""


@dataclass(frozen=True)
class RuleRequirement:
    """Everything a rule needs before it is allowed to run.

    The engine checks this before evaluating, so a rule can no longer silently
    return nothing when its inputs were never there.
    """

    rule: str
    required_metrics: tuple[str, ...] = field(default_factory=tuple)
    optional_metrics: tuple[str, ...] = field(default_factory=tuple)
    required_capabilities: tuple[str, ...] = field(default_factory=tuple)
    min_observation_s: float = 0.0
    min_sample_coverage: float = 1.0
    thresholds: Mapping[str, float] = field(default_factory=dict)

    def __hash__(self) -> int:
        # See Measurement.__hash__: a mapping field defeats the generated one.
        return hash((self.rule, self.required_metrics, self.optional_metrics,
                     self.required_capabilities, self.min_observation_s,
                     self.min_sample_coverage, tuple(sorted(self.thresholds.items()))))

    def __post_init__(self) -> None:
        object.__setattr__(self, "thresholds", MappingProxyType(dict(self.thresholds)))
        if not self.rule or not self.rule.strip():
            raise ValueError("RuleRequirement.rule must be a non-empty string")
        if self.min_observation_s < 0:
            raise ValueError(
                f"{self.rule}: min_observation_s must not be negative, got {self.min_observation_s}"
            )
        if not 0.0 <= self.min_sample_coverage <= 1.0:
            raise ValueError(
                f"{self.rule}: min_sample_coverage is a fraction between 0 and 1, "
                f"got {self.min_sample_coverage}"
            )
        overlap = set(self.required_metrics) & set(self.optional_metrics)
        if overlap:
            raise ValueError(
                f"{self.rule}: {sorted(overlap)} listed as both required and optional; "
                "a metric is either needed to evaluate or it is enrichment"
            )


@dataclass(frozen=True)
class RuleResult:
    """The outcome of evaluating one rule. Every rule returns one, every scan."""

    rule: str
    outcome: RuleOutcome
    finding: Finding | None = None
    reason: str | None = None
    requirement: RuleRequirement | None = None
    missing_metrics: tuple[str, ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        if not self.rule or not self.rule.strip():
            raise ValueError("RuleResult.rule must be a non-empty string")
        if self.outcome == "detected":
            if self.finding is None:
                raise ValueError(f"{self.rule}: outcome 'detected' requires a Finding")
        elif self.finding is not None:
            raise ValueError(
                f"{self.rule}: outcome {self.outcome!r} must not carry a Finding; "
                "only 'detected' reports a problem"
            )
        if self.outcome == "not_checked" and (not self.reason or not self.reason.strip()):
            raise ValueError(
                f"{self.rule}: outcome 'not_checked' requires a reason. An unexplained "
                "skip is what made four rules silently unreachable."
            )
        if self.missing_metrics and self.outcome != "not_checked":
            raise ValueError(
                f"{self.rule}: missing_metrics only applies to 'not_checked', "
                f"got outcome {self.outcome!r}"
            )

    @classmethod
    def detected(cls, rule: str, finding: Finding, *,
                 requirement: RuleRequirement | None = None) -> RuleResult:
        return cls(rule=rule, outcome="detected", finding=finding, requirement=requirement)

    @classmethod
    def not_detected(cls, rule: str, *,
                     requirement: RuleRequirement | None = None) -> RuleResult:
        return cls(rule=rule, outcome="not_detected", requirement=requirement)

    @classmethod
    def not_checked(cls, rule: str, *, reason: str,
                    missing_metrics: tuple[str, ...] = (),
                    requirement: RuleRequirement | None = None) -> RuleResult:
        return cls(rule=rule, outcome="not_checked", reason=reason,
                   missing_metrics=missing_metrics, requirement=requirement)
