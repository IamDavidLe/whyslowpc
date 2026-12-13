"""Claude provider using the official Anthropic Python SDK."""

from __future__ import annotations

from .base import ProviderUnavailable
from .credentials import api_key
from .prompt import prompts

MAX_TOKENS = 4096
ESTIMATED_ANSWER_TOKENS = 700
OPUS_INPUT_USD_PER_MILLION = 4.0
OPUS_OUTPUT_USD_PER_MILLION = 20.0


class ClaudeProvider:
    name = "claude"

    def __init__(self, model: str):
        self.model = model

    def _client(self):
        try:
            from anthropic import Anthropic
        except ImportError as exc:
            raise ProviderUnavailable("Claude support is not installed. Install whyslowpc[claude].") from exc
        key = api_key(self.name)
        # A bare client can resolve a Console sign-in profile even with no env key.
        return Anthropic(api_key=key) if key else Anthropic()

    def estimate_cost(self, snapshot: dict, findings: list[dict]) -> float:
        """Count model-specific input tokens before the paid diagnosis call."""
        try:
            import anthropic
        except ImportError as exc:
            raise ProviderUnavailable("Claude support is not installed. Install whyslowpc[claude].") from exc

        system, user = prompts(snapshot, findings)
        try:
            count = self._client().messages.count_tokens(
                model=self.model,
                system=system,
                messages=[{"role": "user", "content": user}],
            )
        except anthropic.NotFoundError as exc:
            raise ProviderUnavailable(f"Claude model {self.model} was not found.") from exc
        except anthropic.RateLimitError as exc:
            raise ProviderUnavailable("Claude is rate limited. Showing local findings instead.") from exc
        except anthropic.APIStatusError as exc:
            raise ProviderUnavailable(f"Claude could not count tokens (HTTP {exc.status_code}). Showing local findings instead.") from exc
        except anthropic.APIConnectionError as exc:
            raise ProviderUnavailable("Claude is unreachable. Showing local findings instead.") from exc
        except TypeError as exc:
            # A bare SDK client may construct successfully, then discover at
            # request time that neither a key nor a Console profile is usable.
            if "Could not resolve authentication method" not in str(exc):
                raise
            raise ProviderUnavailable("Claude credentials are unavailable. Showing local findings instead.") from exc
        except anthropic.AnthropicError as exc:
            raise ProviderUnavailable("Claude credentials are unavailable. Showing local findings instead.") from exc
        if self.model == "claude-opus-5-5":
            return (count.input_tokens * OPUS_INPUT_USD_PER_MILLION + ESTIMATED_ANSWER_TOKENS * OPUS_OUTPUT_USD_PER_MILLION) / 1_000_000
        # A custom model has an unknown rate; return a conservative NaN marker
        # so the CLI can explain that its pricing must be checked separately.
        return float("nan")

    def diagnose(self, snapshot: dict, findings: list[dict]) -> str:
        system, user = prompts(snapshot, findings)
        try:
            import anthropic
        except ImportError as exc:
            raise ProviderUnavailable("Claude support is not installed. Install whyslowpc[claude].") from exc

        try:
            response = self._client().beta.messages.create(
                model=self.model,
                max_tokens=MAX_TOKENS,
                output_config={"effort": "low"},
                system=system,
                messages=[{"role": "user", "content": user}],
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
            )
        except anthropic.NotFoundError as exc:
            raise ProviderUnavailable(f"Claude model {self.model} was not found.") from exc
        except anthropic.RateLimitError as exc:
            raise ProviderUnavailable("Claude is rate limited. Showing local findings instead.") from exc
        except anthropic.APIStatusError as exc:
            raise ProviderUnavailable(f"Claude returned HTTP {exc.status_code}. Showing local findings instead.") from exc
        except anthropic.APIConnectionError as exc:
            raise ProviderUnavailable("Claude is unreachable. Showing local findings instead.") from exc
        except TypeError as exc:
            if "Could not resolve authentication method" not in str(exc):
                raise
            raise ProviderUnavailable("Claude credentials are unavailable. Showing local findings instead.") from exc
        except anthropic.AnthropicError as exc:
            raise ProviderUnavailable("Claude credentials are unavailable. Showing local findings instead.") from exc
        if response.stop_reason == "refusal":
            raise ProviderUnavailable("Claude declined the request. Showing local findings instead.", billed=True)
        if response.stop_reason not in ("end_turn", "max_tokens"):
            raise ProviderUnavailable("Claude did not finish the diagnosis. Showing local findings instead.", billed=True)
        answer = "\n".join(block.text for block in response.content if block.type == "text").strip()
        if not answer:
            raise ProviderUnavailable("Claude returned no diagnosis. Showing local findings instead.", billed=True)
        if response.stop_reason == "max_tokens":
            return answer + "\n\n_Note: This diagnosis was cut short at the output limit._"
        return answer
