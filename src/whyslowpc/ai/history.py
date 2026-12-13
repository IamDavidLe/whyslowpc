"""Explicit, opt-in AI analysis of the aggregate retained-history summary.

History requests intentionally use the existing single ``cache`` entry in
``ai.service``. A history answer can evict a live diagnosis answer (and the
reverse), which costs a cache hit but keeps #62's reservation/cache schema and
its billing semantics unchanged.
"""

from __future__ import annotations

import hashlib
import json
import time
from collections.abc import Callable
from dataclasses import asdict
from pathlib import Path
from typing import TYPE_CHECKING

from whyslowpc.store import HistoryStore

from .commands import DEFAULT_MODELS, PROVIDERS
from .history_summary import HistorySummary, summarize_history
from .service import diagnose_once

if TYPE_CHECKING:
    from whyslowpc.ui.tabs import AskRequest

HISTORY_SYSTEM_PROMPT = (
    "You analyze retained PC history using only the supplied aggregate summary and question. "
    "Lead with observations, label any hypotheses as hypotheses, state limitations, and offer "
    "only safe investigation steps. Never recommend ending, suspending, or modifying a process. "
    "An empty episodes list means no episode was recorded; it does not mean every rule ran or "
    "found nothing. episode_coverage and unclassified_episodes state that limitation. "
    "start_is_lower_bound means an episode began at least the stated minutes ago, not exactly then. "
    "A metric with state not_measured is unknown, never zero and never healthy. Direction is "
    "supported only by first_half_mean and second_half_mean; do not assert a trend those values "
    "do not support. If sufficient_for_trend is false, plainly say there is not enough recorded "
    "history and stop rather than diagnosing a long-term trend. Keep the response concise Markdown."
)

EXTERNAL_DISCLOSURE = """**This sends a summary of your stored history to {provider}.**
What leaves this computer: the time range you selected; how many minute records exist and what fraction of the range they cover; the age of the oldest and newest record and any gaps; the minimum, maximum, mean and first-half/second-half mean of CPU, RAM and swap; which metrics were never measured; and the rule name, severity, duration and peak CPU/RAM of each recorded episode.
What never leaves this computer: the history database itself, individual samples, process names, PIDs, usernames, file paths, mount names, drive labels, timestamps, error text, and anything you have typed outside your question.
This is aggregate numbers only. Your question is sent as you wrote it."""

LOCAL_DISCLOSURE = """What leaves this computer: the time range you selected; how many minute records exist and what fraction of the range they cover; the age of the oldest and newest record and any gaps; the minimum, maximum, mean and first-half/second-half mean of CPU, RAM and swap; which metrics were never measured; and the rule name, severity, duration and peak CPU/RAM of each recorded episode.
What never leaves this computer: the history database itself, individual samples, process names, PIDs, usernames, file paths, mount names, drive labels, timestamps, error text, and anything you have typed outside your question.
This is aggregate numbers only. Your question is sent as you wrote it."""


def build_history_prompt(summary: HistorySummary, question: str) -> str:
    """Serialize the typed allowlist summary as the exact provider payload."""
    return json.dumps(
        {"history_summary": asdict(summary), "question": question},
        ensure_ascii=True, sort_keys=True, separators=(",", ":"),
    )


def history_fingerprint(
    provider_name: str, model: str, summary: HistorySummary, question: str,
) -> str:
    """Hash every history fact and limitation that the model receives."""
    serialized = asdict(summary)
    evidence = {
        "request_kind": "history",
        "range_label": summary.range_label,
        "summary": serialized,
        "coverage_pct": summary.coverage_pct,
        "gaps": serialized["gaps"],
        "availability": summary.availability,
        "rule_coverage": {
            "episode_coverage": summary.episode_coverage,
            "unclassified_episodes": summary.unclassified_episodes,
        },
        "question": question,
    }
    content = json.dumps([provider_name, model, evidence], sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def history_disclosure() -> str | None:
    """Return the required pre-send disclosure, or None when AI is unavailable."""
    from whyslowpc.config import load

    settings = load()
    if settings.ai_provider not in PROVIDERS:
        return None
    if settings.ai_provider == "ollama":
        return LOCAL_DISCLOSURE
    labels = {"claude": "Claude", "openai": "OpenAI"}
    return EXTERNAL_DISCLOSURE.format(provider=labels[settings.ai_provider])


def ask_history(
    request: AskRequest,
    store: HistoryStore,
    *,
    now: float,
    state_file: Path | None = None,
    notify: Callable[[str], None] | None = None,
) -> str:
    """Send one explicitly confirmed history request through the settled quota path."""
    if request.history_range is None:
        raise ValueError("A history range is required for history analysis.")
    from whyslowpc.config import load

    summary = summarize_history(store, range_label=request.history_range, now=now)
    settings = load()
    provider_class = PROVIDERS.get(settings.ai_provider)
    if provider_class is None:
        return "AI analysis is not enabled, so nothing was sent anywhere."
    model = settings.model or DEFAULT_MODELS[settings.ai_provider]
    prompt = build_history_prompt(summary, request.question)
    messages: list[str] = []
    answer, cached = diagnose_once(
        provider_class(model), model,
        {"_ai_system_prompt": HISTORY_SYSTEM_PROMPT, "_ai_user_prompt": prompt}, [],
        settings.daily_ai_call_cap, messages.append, state_file,
        fingerprint=history_fingerprint(settings.ai_provider, model, summary, request.question),
    )
    for message in messages:
        if notify is not None:
            notify(message)
    label = "Cached history analysis:" if cached else "History analysis:"
    return f"{label}\n\n{answer}"


def make_history_handler(
    store: HistoryStore, *, clock: Callable[[], float] = time.time, state_file: Path | None = None,
) -> Callable[[AskRequest], str]:
    """Bind one dashboard's store without collecting or sending on refresh."""
    return lambda request: ask_history(request, store, now=clock(), state_file=state_file)
