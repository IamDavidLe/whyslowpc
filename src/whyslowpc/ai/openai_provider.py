"""Optional OpenAI provider using the Responses API."""

from .base import ProviderUnavailable
from .credentials import api_key
from .prompt import prompts


class OpenAIProvider:
    name = "openai"

    def __init__(self, model: str):
        self.model = model

    def _client(self):
        try:
            from openai import OpenAI
        except ImportError as exc:
            raise ProviderUnavailable("OpenAI support is not installed. Install whyslowpc[openai].") from exc
        key = api_key(self.name)
        if not key:
            raise ProviderUnavailable("OpenAI API key not found in the environment or keyring. Showing local findings instead.")
        return OpenAI(api_key=key)

    def estimate_cost(self, snapshot: dict, findings: list[dict]) -> float:
        # The default GPT-5.4 mini price is $0.75/$4.50 per million tokens.
        # A text-length estimate is intentionally labeled as approximate.
        if self.model != "gpt-5.4-mini":
            return float("nan")
        system, user = prompts(snapshot, findings)
        chars = len(system) + len(user)
        return ((chars / 4) * 0.75 + 700 * 4.5) / 1_000_000

    def diagnose(self, snapshot: dict, findings: list[dict]) -> str:
        try:
            import openai
        except ImportError as exc:
            raise ProviderUnavailable("OpenAI support is not installed. Install whyslowpc[openai].") from exc

        system, user = prompts(snapshot, findings)
        try:
            response = self._client().responses.create(
                model=self.model,
                instructions=system,
                input=user,
                max_output_tokens=4096,
            )
        except ProviderUnavailable:
            raise
        except openai.NotFoundError as exc:
            raise ProviderUnavailable(f"OpenAI model {self.model} was not found.") from exc
        except openai.RateLimitError as exc:
            raise ProviderUnavailable("OpenAI is rate limited. Showing local findings instead.") from exc
        except openai.APIStatusError as exc:
            raise ProviderUnavailable(f"OpenAI returned HTTP {exc.status_code}. Showing local findings instead.") from exc
        except openai.APIConnectionError as exc:
            raise ProviderUnavailable("OpenAI is unreachable. Showing local findings instead.") from exc
        except openai.OpenAIError as exc:
            raise ProviderUnavailable("OpenAI credentials or configuration are unavailable. Showing local findings instead.") from exc
        answer = response.output_text.strip() if isinstance(response.output_text, str) else ""
        if not answer:
            raise ProviderUnavailable("OpenAI returned no diagnosis. Showing local findings instead.", billed=True)
        return answer
