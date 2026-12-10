"""Detail fields for the Diagnostics master/detail screen.

This module only presents the rule engine's results.  In particular, it never
turns a finding into a claimed root cause or attaches a made-up confidence
score.  That separation keeps the UI from becoming a second diagnostic engine.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from whyslowpc.ui.theme import Status, label_for

if TYPE_CHECKING:
    from whyslowpc.ui.model import HealthView


DiagnosticRow = tuple[str, Status, list[tuple[str, str]]]


def finding_rows(view: HealthView) -> list[DiagnosticRow]:
    """Return detected outcomes followed by outcomes that could not run."""
    rows: list[DiagnosticRow] = []
    for finding in view.detected:
        severity = str(getattr(finding, "severity", "warning"))
        status: Status = "critical" if severity == "critical" else "warning"
        rows.append((
            str(getattr(finding, "cause", "finding")).replace("_", " "),
            status,
            [
                ("Severity", f"{severity} ({label_for(status)})"),
                ("Why", str(getattr(finding, "evidence", "—"))),
                (
                    "Confidence",
                    ("No numeric confidence is justified by this scan. Longer "
                     "observation and corroborating measurements would raise it."),
                ),
                (
                    "Potential cause",
                    ("The measured condition is real; its underlying cause was "
                     "not established by this scan."),
                ),
                ("Missing", "No required input for this rule is currently missing."),
                ("Recommendation", str(getattr(finding, "suggested_fix", "—"))),
            ],
        ))
    for rule, reason in view.not_checked:
        rows.append((
            f"{rule.replace('_', ' ')} — not checked",
            "not_checked",
            [
                ("Severity", label_for("not_checked")),
                ("Why", reason),
                (
                    "Confidence",
                    ("Not assessed. Collect the required measurement or observe "
                     "for longer before drawing a conclusion."),
                ),
                ("Potential cause", "Not assessed because this rule could not run."),
                ("Missing", "the measurement or observation this rule requires"),
                ("Recommendation", "No conclusion either way; this is not a clean result."),
            ],
        ))
    return rows
