"""What this machine can actually measure.

A capability is only ``verified`` when a probe ran and its response was
inspected. Matching on an operating system name is a guess, not a
verification: psutil's ``cpu_freq()`` succeeds on Apple Silicon yet reports
``current == max`` forever, so the call working proves nothing about whether
the metric means anything. See notes/architecture-rule.md section 6.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Capability:
    """One answer to "can we measure this here, and do we know for sure?"."""

    identifier: str
    supported: bool
    verified: bool
    detail: str

    def __post_init__(self) -> None:
        if not self.identifier or not self.identifier.strip():
            raise ValueError("Capability.identifier must be a non-empty string")
        if not self.detail or not self.detail.strip():
            raise ValueError(
                f"Capability {self.identifier!r} must carry a detail string explaining "
                "what was probed and what came back"
            )

    @classmethod
    def available(cls, identifier: str, *, detail: str) -> Capability:
        """A probe ran and returned usable data."""
        return cls(identifier=identifier, supported=True, verified=True, detail=detail)

    @classmethod
    def missing(cls, identifier: str, *, detail: str) -> Capability:
        """A probe ran and proved the metric unusable here. Verified, but unsupported."""
        return cls(identifier=identifier, supported=False, verified=True, detail=detail)

    @classmethod
    def unverified(cls, identifier: str, *, detail: str) -> Capability:
        """Not probed yet, or probing failed for an unrelated reason.

        Treated as unsupported by consumers, but flagged so it is never reported
        as a confirmed absence.
        """
        return cls(identifier=identifier, supported=False, verified=False, detail=detail)

    @property
    def usable(self) -> bool:
        """Only a verified, supported capability may be relied on by a rule."""
        return self.supported and self.verified
