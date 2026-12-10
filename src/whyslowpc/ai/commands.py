"""Handlers used by the public `ask` and `config` Typer commands."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import asdict

from rich.console import Console
from rich.markdown import Markdown

from .base import Provider, ProviderUnavailable
from .claude import ClaudeProvider
from .ollama import OllamaProvider
from .openai_provider import OpenAIProvider
from .prompt import SYSTEM_PROMPT, build_prompt
from .service import diagnose_once

DEFAULT_MODELS = {"claude": "claude-opus-5-5", "openai": "gpt-5.4-mini", "ollama": "llama3.2"}
PROVIDERS: dict[str, Callable[[str], Provider]] = {"claude": ClaudeProvider, "openai": OpenAIProvider, "ollama": OllamaProvider}


def _collect_ask_snapshot() -> dict:
    from whyslowpc.collector import collect

    return collect(duration_s=30.0, interval_s=5.0)


def _findings(snapshot: dict) -> list[dict]:
    from whyslowpc.analyzer import analyze

    return [asdict(finding) for finding in analyze(snapshot)]


def _rule_outcomes(snapshot: dict) -> list[dict]:
    from whyslowpc.analyzer import analyze_results, result_payload
    from whyslowpc.collector.capabilities import detect_capabilities

    return [result_payload(result) for result in analyze_results(snapshot, detect_capabilities())]


def _with_rule_outcomes(snapshot: dict, outcomes: list[dict]) -> dict:
    return {**snapshot, "_rule_outcomes": outcomes}


def _show_rules(console: Console, snapshot: dict, findings: list[dict]) -> None:
    if not findings:
        from whyslowpc.analyzer import healthy_message

        console.print(healthy_message(snapshot), markup=False)
        return
    console.print("Local rule evidence:")
    for finding in findings:
        console.print(f"{finding['severity'].upper()}: {finding['evidence']}", markup=False)
        console.print(f"  Try: {finding['suggested_fix']}", markup=False)


def run_ask(*, dry_run: bool = False, console: Console | None = None) -> None:
    """Collect once, optionally diagnose with AI, and always show rule evidence."""
    console = console or Console()
    with console.status("Checking your PC for 30 seconds…"):
        snapshot = _collect_ask_snapshot()
    findings = _findings(snapshot)
    outcomes = _rule_outcomes(snapshot)
    analysis_snapshot = _with_rule_outcomes(snapshot, outcomes)
    if dry_run:
        console.print(json.dumps({"system": SYSTEM_PROMPT, "user": build_prompt(analysis_snapshot, findings)}, indent=2), markup=False)
        return
    from whyslowpc.config import load

    settings = load()
    if settings.ai_provider == "none":
        console.print("AI is off. Choose a provider with whyslowpc config; showing local findings instead.")
        _show_rules(console, snapshot, findings)
        return
    provider_class = PROVIDERS.get(settings.ai_provider)
    if provider_class is None:
        console.print("Unknown AI provider in config; showing local findings instead.")
        _show_rules(console, snapshot, findings)
        return
    model = settings.model or DEFAULT_MODELS[settings.ai_provider]
    provider = provider_class(model)
    try:
        answer, cached = diagnose_once(provider, model, analysis_snapshot, findings, settings.daily_ai_call_cap, console.print)
    except ProviderUnavailable as exc:
        console.print(str(exc), markup=False)
        _show_rules(console, snapshot, findings)
        return
    console.print("Cached diagnosis:" if cached else "AI diagnosis:")
    console.print(Markdown(answer))
    _show_rules(console, snapshot, findings)


def diagnose_for_report(
    snapshot: dict, findings: list[dict], notify: Callable[[str], None],
    outcomes: list[dict] | None = None,
) -> str | None:
    """AI text for a saved report, or None when no provider is configured.

    Raises ProviderUnavailable so the caller can say so and still save the
    report with its local findings.
    """
    from whyslowpc.config import load

    settings = load()
    if settings.ai_provider == "none":
        notify("AI is off. Choose a provider with whyslowpc config; saving local findings only.")
        return None
    provider_class = PROVIDERS.get(settings.ai_provider)
    if provider_class is None:
        raise ProviderUnavailable(f"Unknown AI provider {settings.ai_provider!r} in config.")
    model = settings.model or DEFAULT_MODELS[settings.ai_provider]
    answer, _cached = diagnose_once(
        provider_class(model), model, _with_rule_outcomes(snapshot, outcomes or []), findings,
        settings.daily_ai_call_cap, notify,
    )
    return answer


def run_config(
    *, provider: str | None = None, model: str | None = None, daily_cap: int | None = None,
    set_key: bool = False, console: Console | None = None,
) -> None:
    """Show or update non-secret settings; keys go only to the OS keychain."""
    from whyslowpc.config import load, save

    console = console or Console()
    settings = load()
    changed = False
    if provider is not None:
        if provider not in (*PROVIDERS, "none"):
            raise ValueError("Provider must be claude, openai, ollama, or none.")
        settings.ai_provider = provider
        settings.model = DEFAULT_MODELS.get(provider, "")
        changed = True
    if model is not None:
        if not model.strip():
            raise ValueError("Model cannot be empty.")
        settings.model = model.strip()
        changed = True
    if daily_cap is not None:
        if daily_cap < 0:
            raise ValueError("Daily cap must be zero or greater.")
        settings.daily_ai_call_cap = daily_cap
        changed = True
    if set_key:
        if settings.ai_provider not in ("claude", "openai"):
            raise ValueError("Select claude or openai before saving an API key.")
        try:
            import getpass

            import keyring
        except ImportError as exc:
            raise ProviderUnavailable("OS keyring support is not installed.") from exc
        secret = getpass.getpass("API key (stored in OS keychain): ")
        if not secret:
            raise ValueError("No key entered.")
        try:
            keyring.set_password("whyslowpc", settings.ai_provider, secret)
        except keyring.errors.KeyringError as exc:
            raise ProviderUnavailable("OS keychain is unavailable; the key was not saved.") from exc
        console.print("API key saved in the OS keychain. The key is never shown in config output.")
    if changed:
        save(settings)
    console.print(f"Provider: {settings.ai_provider}\nModel: {settings.model or '(provider default)'}\nDaily AI call cap: {settings.daily_ai_call_cap}", markup=False)
    console.print("Claude Opus is billed per token. A cheaper Claude model or local Ollama can lower cost.")
