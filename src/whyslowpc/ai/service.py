"""Cost and privacy controls around an explicitly requested AI diagnosis."""

from __future__ import annotations

import hashlib
import json
import math
import os
import tempfile
from collections.abc import Callable
from datetime import date
from pathlib import Path

from .base import Provider, ProviderUnavailable
from .redact import compact_summary


def state_path() -> Path:
    from platformdirs import user_cache_dir

    return Path(user_cache_dir("whyslowpc")) / "ai-state.json"


def _load(path: Path) -> dict:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (FileNotFoundError, OSError, ValueError):
        return {}


def _save(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=".ai-state-", dir=path.parent)
    try:
        os.chmod(temp_name, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(value, stream)
        os.replace(temp_name, path)
    finally:
        if os.path.exists(temp_name):
            os.unlink(temp_name)


def _fingerprint(snapshot: dict, findings: list[dict], provider: Provider, model: str) -> str:
    summary = compact_summary(snapshot, findings)
    content = json.dumps([provider.name, model, summary], sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def diagnose_once(
    provider: Provider,
    model: str,
    snapshot: dict,
    findings: list[dict],
    daily_cap: int,
    show_estimate: Callable[[str], None],
    path: Path | None = None,
) -> tuple[str, bool]:
    """Return (Markdown answer, cache hit), enforcing the daily call limit."""
    path = path or state_path()
    state = _load(path)
    today = date.today().isoformat()
    fingerprint = _fingerprint(snapshot, findings, provider, model)
    cached = state.get("cache")
    if isinstance(cached, dict) and cached.get("fingerprint") == fingerprint and isinstance(cached.get("answer"), str):
        return cached["answer"], True
    used = state.get("calls", 0) if state.get("date") == today else 0
    if not isinstance(used, int) or used < 0:
        used = 0
    if used >= max(0, daily_cap):
        raise ProviderUnavailable(f"Daily AI call cap ({daily_cap}) reached. Showing local findings instead.")
    try:
        estimate = provider.estimate_cost(snapshot, findings)  # type: ignore[attr-defined]
    except ProviderUnavailable:
        show_estimate("Cost estimate unavailable. Trying the diagnosis; it may still succeed or fall back to local findings.")
    else:
        if math.isfinite(estimate):
            show_estimate(f"Estimated AI cost: ${estimate:.4f} for this diagnosis (actual cost may vary).")
        else:
            show_estimate("Cost estimate unavailable for this custom model; check your provider's current pricing.")
    # Count the attempt before sending: an uncertain failure may still be billed.
    state = {"date": today, "calls": used + 1, "cache": cached if isinstance(cached, dict) else {}}
    _save(path, state)
    answer = provider.diagnose(snapshot, findings)
    state["cache"] = {"fingerprint": fingerprint, "answer": answer}
    _save(path, state)
    return answer, False
