"""Platform-independent data contracts shared by every layer.

This package is the architectural floor: it must never import a collector, a
platform module, psutil, or any interface code. Everything else may depend on
it, and it depends on nothing in the project. See notes/architecture-rule.md
section 3.
"""

from whyslowpc.core.capability import Capability
from whyslowpc.core.evidence import Finding, Severity
from whyslowpc.core.metrics import Measurement, MetricStatus, Provenance
from whyslowpc.core.rules import RuleOutcome, RuleRequirement, RuleResult

__all__ = [
    "Capability",
    "Finding",
    "Measurement",
    "MetricStatus",
    "Provenance",
    "RuleOutcome",
    "RuleRequirement",
    "RuleResult",
    "Severity",
]
