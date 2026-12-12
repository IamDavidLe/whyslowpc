"""Small shared interface for optional AI providers."""

from typing import Protocol


class Provider(Protocol):
    name: str

    def diagnose(self, snapshot: dict, findings: list[dict]) -> str:
        """Return a Markdown diagnosis from the privacy-filtered metrics."""
        ...


class ProviderUnavailable(Exception):
    """A provider could not be used; callers should show local rule findings.

    ``billed`` is true only when a provider returned a response which may have
    consumed tokens. The service uses it to preserve a daily spending cap when
    no complete answer can be shown.
    """

    def __init__(self, message: str, *, billed: bool = False) -> None:
        super().__init__(message)
        self.billed = billed
