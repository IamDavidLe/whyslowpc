"""A finding can be displayed by the CLI, notifications, or reports.

The definition now lives in :mod:`whyslowpc.core.evidence` so that one
dataclass backs every layer. These names are re-exported for the existing
callers, which keep importing from here unchanged.
"""

from whyslowpc.core.evidence import Finding, Severity
from whyslowpc.core.rules import RuleOutcome, RuleRequirement, RuleResult

__all__ = ["Finding", "RuleOutcome", "RuleRequirement", "RuleResult", "Severity"]
