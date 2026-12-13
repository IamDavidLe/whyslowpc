"""Cost and privacy controls around an explicitly requested AI diagnosis.

Reservations limit spend, not convenience. A failure before any provider
response is received is refunded because it was not billed. A failure after a
response may have consumed tokens (including a refusal, empty or unparseable
response) keeps the reservation. User cancellation and ``KeyboardInterrupt``
also keep it: an in-flight request may already have been billed. A provider
that returns a refusal as a normal string is a successful, billed call and is
cached normally.

Providers currently request complete responses (``stream=False`` where that
option exists), so partial streaming cannot be represented by this interface.
Post-response failures are nevertheless treated as potentially billed.

Claude SDK errors before a response are currently classified as unbilled and
refunded. A client-side timeout can still have reached the provider and been
billed; the SDK gives this layer no receipt to distinguish that case. This is
an explicit provider-contract assumption, not evidence that a timeout was
free, and must be revisited if billing-status information becomes available.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import sqlite3
from collections.abc import Callable
from contextlib import closing
from datetime import date
from pathlib import Path

from .base import Provider, ProviderUnavailable
from .redact import compact_summary


def state_path() -> Path:
    from platformdirs import user_cache_dir

    return Path(user_cache_dir("whyslowpc")) / "ai-state.sqlite3"


def _load(connection: sqlite3.Connection, key: str) -> dict:
    row = connection.execute("SELECT value FROM state WHERE key = ?", (key,)).fetchone()
    if row is None:
        return {}
    try:
        value = json.loads(row[0])
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def _save(connection: sqlite3.Connection, key: str, value: dict) -> None:
    connection.execute("INSERT OR REPLACE INTO state (key, value) VALUES (?, ?)", (key, json.dumps(value)))


def _fingerprint(snapshot: dict, findings: list[dict], provider: Provider, model: str) -> str:
    outcomes = snapshot.get("_rule_outcomes")
    summary = compact_summary(snapshot, findings, outcomes if isinstance(outcomes, list) else None)
    content = json.dumps([provider.name, model, summary], sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def _cached_answer(connection: sqlite3.Connection, fingerprint: str) -> str | None:
    cache = _load(connection, "cache")
    answer = cache.get("answer")
    return answer if cache.get("fingerprint") == fingerprint and isinstance(answer, str) else None


def _reserve_call(connection: sqlite3.Connection, fingerprint: str, daily_cap: int, today: str) -> str | None:
    """Atomically check cache and reserve one call across CLI processes."""
    connection.execute("BEGIN IMMEDIATE")
    cached = _cached_answer(connection, fingerprint)
    if cached is not None:
        connection.rollback()
        return cached
    quota = _load(connection, "quota")
    used = quota.get("calls", 0) if quota.get("date") == today else 0
    if not isinstance(used, int) or used < 0:
        used = 0
    if used >= max(0, daily_cap):
        connection.rollback()
        raise ProviderUnavailable(f"Daily AI call cap ({daily_cap}) reached. Showing local findings instead.")
    _save(connection, "quota", {"date": today, "calls": used + 1})
    connection.commit()
    return None


def _refund_call(connection: sqlite3.Connection, today: str) -> None:
    """Best-effort rollback of a reservation known not to have been billed."""
    try:
        connection.execute("BEGIN IMMEDIATE")
        quota = _load(connection, "quota")
        used = quota.get("calls", 0) if quota.get("date") == today else 0
        if isinstance(used, int) and used > 0:
            _save(connection, "quota", {"date": today, "calls": used - 1})
        connection.commit()
    except sqlite3.Error:
        connection.rollback()


def diagnose_once(
    provider: Provider,
    model: str,
    snapshot: dict,
    findings: list[dict],
    daily_cap: int,
    show_estimate: Callable[[str], None],
    path: Path | None = None,
    fingerprint: str | None = None,
) -> tuple[str, bool]:
    """Return (Markdown answer, cache hit), enforcing the daily call limit."""
    path = path or state_path()
    fingerprint = fingerprint or _fingerprint(snapshot, findings, provider, model)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(path, timeout=10.0)) as connection:
            os.chmod(path, 0o600)
            connection.execute("CREATE TABLE IF NOT EXISTS state (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
            connection.commit()
            cached = _cached_answer(connection, fingerprint)
            if cached is not None:
                return cached, True
            try:
                estimate = provider.estimate_cost(snapshot, findings)  # type: ignore[attr-defined]
            except ProviderUnavailable:
                show_estimate("Cost estimate unavailable. Trying the diagnosis; it may still succeed or fall back to local findings.")
            else:
                if math.isfinite(estimate):
                    show_estimate(f"Estimated AI cost: ${estimate:.4f} for this diagnosis (actual cost may vary).")
                else:
                    show_estimate("Cost estimate unavailable for this custom model; check your provider's current pricing.")
            today = date.today().isoformat()
            cached = _reserve_call(connection, fingerprint, daily_cap, today)
            if cached is not None:
                return cached, True
            try:
                answer = provider.diagnose(snapshot, findings)
            except ProviderUnavailable as exc:
                if not exc.billed:
                    _refund_call(connection, today)
                raise
            except Exception:
                # A local error escaped before the provider could return a
                # response, so this reservation cannot represent billed work.
                # Do not catch BaseException: cancellation may interrupt an
                # in-flight request after the provider has billed it.
                _refund_call(connection, today)
                raise
            with connection:
                _save(connection, "cache", {"fingerprint": fingerprint, "answer": answer})
            return answer, False
    except (OSError, sqlite3.Error) as exc:
        raise ProviderUnavailable("AI cost controls are unavailable. Showing local findings instead.") from exc
