"""Small shared interface for optional AI providers."""

from typing import Protocol


class Provider(Protocol):
    name: str

    def diagnose(self, snapshot: dict, findings: list[dict]) -> str:
        """Return a Markdown diagnosis from the privacy-filtered metrics."""
        ...


class ProviderUnavailable(Exception):
    """A provider could not be used; callers should show local rule findings."""
