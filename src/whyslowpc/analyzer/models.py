"""A finding can be displayed by the CLI, notifications, or reports."""

from dataclasses import dataclass
from typing import Literal

Severity = Literal["info", "warning", "critical"]


@dataclass(frozen=True)
class Finding:
    cause: str
    severity: Severity
    evidence: str
    suggested_fix: str
