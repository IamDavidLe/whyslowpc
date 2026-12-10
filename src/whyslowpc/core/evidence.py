"""The user-facing conclusion of a rule.

This is the canonical definition. ``whyslowpc.analyzer.models`` re-exports it
so that a single dataclass backs the CLI, the reports, the JSON payload and the
MCP server, rather than two that can drift apart.

Structured evidence identifiers (linking a finding back to the measurements it
rests on) are deliberately NOT added here yet: the report layer serializes this
dataclass directly with ``asdict``, so a new field changes the documented
``--json`` shape. That belongs with the ``PAYLOAD_VERSION`` bump owned by the
interface issue, not here.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

Severity = Literal["info", "warning", "critical"]


@dataclass(frozen=True)
class Finding:
    """One diagnosed cause, the evidence for it, and one safe thing to try."""

    cause: str
    severity: Severity
    evidence: str
    suggested_fix: str
    metric_refs: tuple[str, ...] = field(default_factory=tuple)
