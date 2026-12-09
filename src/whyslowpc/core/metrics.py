"""The unified metric schema.

Every measurement carries its meaning, unit, source, scope, timestamp,
availability status, and a failure reason when it has one. A valid zero and an
unavailable reading are different objects that never compare equal, because
conflating them is how a diagnostic tool ends up reporting a broken probe as a
healthy computer. See notes/architecture-rule.md section 5.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from math import isfinite
from types import MappingProxyType
from typing import Literal

MetricStatus = Literal["ok", "unavailable", "invalid"]
"""ok: a real reading. unavailable: not measurable here. invalid: rejected by validation."""

Provenance = Literal["measured", "derived", "estimated"]
"""How the value was obtained. Derived and estimated values must not be presented as measured."""


@dataclass(frozen=True)
class Measurement:
    """One metric reading, or one explicit absence of a reading.

    Construct through :meth:`ok`, :meth:`unavailable` or :meth:`invalid` rather
    than calling the initializer directly; the classmethods make the intent
    explicit and the invariants are enforced either way.
    """

    name: str
    unit: str
    source: str
    scope: str
    collected_at: str
    status: MetricStatus = "ok"
    value: float | None = None
    reason: str | None = None
    provenance: Provenance = "measured"
    metadata: Mapping[str, str] = field(default_factory=dict)

    def __hash__(self) -> int:
        # frozen=True alone cannot hash or protect a mapping field: the generated
        # __hash__ hashes every field and raises on the dict, and the dict stays
        # mutable through the proxy-free reference. __post_init__ copies it behind
        # a MappingProxyType and this hashes its sorted items instead.
        return hash((self.name, self.unit, self.source, self.scope, self.collected_at,
                     self.status, self.value, self.reason, self.provenance,
                     tuple(sorted(self.metadata.items()))))

    def __post_init__(self) -> None:
        object.__setattr__(self, "metadata", MappingProxyType(dict(self.metadata)))
        for label, text in (("name", self.name), ("unit", self.unit),
                            ("source", self.source), ("scope", self.scope),
                            ("collected_at", self.collected_at)):
            if not text or not text.strip():
                raise ValueError(f"Measurement.{label} must be a non-empty string")
        if self.status == "ok":
            if self.value is None:
                raise ValueError(
                    f"Measurement {self.name!r} has status 'ok' but no value. "
                    "Use Measurement.unavailable() instead of substituting zero."
                )
            if not isfinite(self.value):
                raise ValueError(
                    f"Measurement {self.name!r} has status 'ok' but a non-finite "
                    f"value {self.value!r}. Use Measurement.invalid()."
                )
            if self.reason is not None:
                raise ValueError(f"Measurement {self.name!r} is 'ok' and must not carry a reason")
        else:
            if self.value is not None:
                raise ValueError(
                    f"Measurement {self.name!r} has status {self.status!r} and must "
                    f"not carry a value; got {self.value!r}"
                )
            if not self.reason or not self.reason.strip():
                raise ValueError(
                    f"Measurement {self.name!r} has status {self.status!r} and must "
                    "explain why. An unexplained absence is indistinguishable from a bug."
                )

    @property
    def is_available(self) -> bool:
        """True only for a real reading. A valid zero is available; an absence is not."""
        return self.status == "ok"

    def require(self) -> float:
        """Return the value, or raise if this measurement is not available."""
        if self.value is None:
            raise ValueError(
                f"Measurement {self.name!r} is {self.status!r} ({self.reason}); "
                "check is_available before reading value"
            )
        return self.value

    @classmethod
    def ok(cls, name: str, value: float, *, unit: str, source: str, scope: str,
           collected_at: str, provenance: Provenance = "measured",
           metadata: dict[str, str] | None = None) -> Measurement:
        return cls(name=name, unit=unit, source=source, scope=scope,
                   collected_at=collected_at, status="ok", value=value,
                   provenance=provenance, metadata=metadata or {})

    @classmethod
    def unavailable(cls, name: str, *, reason: str, unit: str, source: str, scope: str,
                    collected_at: str, metadata: dict[str, str] | None = None) -> Measurement:
        """Not measurable in this environment: unsupported API, missing permission, no sensor."""
        return cls(name=name, unit=unit, source=source, scope=scope,
                   collected_at=collected_at, status="unavailable", value=None,
                   reason=reason, metadata=metadata or {})

    @classmethod
    def invalid(cls, name: str, *, reason: str, unit: str, source: str, scope: str,
                collected_at: str, metadata: dict[str, str] | None = None) -> Measurement:
        """A reading arrived but validation rejected it: out of range, NaN, counter reset."""
        return cls(name=name, unit=unit, source=source, scope=scope,
                   collected_at=collected_at, status="invalid", value=None,
                   reason=reason, metadata=metadata or {})
