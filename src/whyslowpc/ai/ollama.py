"""Local Ollama provider, with no cloud request or API key."""

from .base import ProviderUnavailable
from .prompt import SYSTEM_PROMPT, build_prompt


class OllamaProvider:
    name = "ollama"

    def __init__(self, model: str, base_url: str = "http://127.0.0.1:11434"):
        self.model = model
        self.base_url = base_url

    def estimate_cost(self, snapshot: dict, findings: list[dict]) -> float:
        return 0.0

    def _needs_thinking_override(self, httpx) -> bool:
        """Request no thinking only when this local model advertises it."""
        try:
            response = httpx.post(f"{self.base_url}/api/show", json={"model": self.model}, timeout=10.0)
            response.raise_for_status()
            data = response.json()
        except (httpx.HTTPStatusError, httpx.RequestError, ValueError):
            return False
        thinking = data.get("thinking") if isinstance(data, dict) else None
        return isinstance(thinking, dict) and thinking.get("default") not in (None, False)

    def diagnose(self, snapshot: dict, findings: list[dict]) -> str:
        try:
            import httpx
        except ImportError as exc:
            raise ProviderUnavailable("Ollama support is not installed. Install whyslowpc[ollama].") from exc
        payload = {"model": self.model, "system": SYSTEM_PROMPT, "prompt": build_prompt(snapshot, findings), "stream": False, "options": {"num_predict": 512}}
        if self._needs_thinking_override(httpx):
            payload["think"] = False
        try:
            response = httpx.post(
                f"{self.base_url}/api/generate",
                json=payload,
                timeout=90.0,
            )
            try:
                response.raise_for_status()
            except httpx.HTTPStatusError as exc:
                error_text = getattr(exc.response, "text", "")
                if "think" not in payload or exc.response.status_code not in (400, 422) or "think" not in error_text.lower():
                    raise
                # Older/plain local models may reject this optional field.
                retry_payload = {key: value for key, value in payload.items() if key != "think"}
                response = httpx.post(f"{self.base_url}/api/generate", json=retry_payload, timeout=90.0)
                response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            raise ProviderUnavailable(f"Ollama returned HTTP {exc.response.status_code}. Showing local findings instead.") from exc
        except httpx.TimeoutException as exc:
            raise ProviderUnavailable("Ollama took too long to answer. Showing local findings instead.") from exc
        except httpx.RequestError as exc:
            raise ProviderUnavailable("Ollama is unreachable. Start Ollama and try again; showing local findings instead.") from exc
        try:
            data = response.json()
        except ValueError as exc:
            raise ProviderUnavailable("Ollama returned an invalid response. Showing local findings instead.", billed=True) from exc
        answer = data.get("response", "") if isinstance(data, dict) else ""
        if not isinstance(answer, str) or not answer.strip():
            raise ProviderUnavailable("Ollama returned no diagnosis. Showing local findings instead.", billed=True)
        return answer.strip()
