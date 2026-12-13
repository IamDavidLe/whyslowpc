"""The explicit retained-history AI path sends only its typed allowlist summary."""

from __future__ import annotations

import json
import sys
import types
from dataclasses import replace
from datetime import datetime, timezone

from whyslowpc.ai import history
from whyslowpc.ai.history_summary import Gap, summarize_history
from whyslowpc.ai.service import diagnose_once
from whyslowpc.core.evidence import Finding
from whyslowpc.store import MINUTE, HistoryStore
from whyslowpc.ui.tabs import AskRequest

NOW = 1_800_000_000


def _stamp(epoch: int) -> str:
    return datetime.fromtimestamp(epoch, tz=timezone.utc).isoformat()


def _summary(tmp_path):
    path = tmp_path / "alice@example.test" / "history.sqlite3"
    path.parent.mkdir(parents=True, exist_ok=True)
    store = HistoryStore(path, clock=lambda: NOW)
    finding = Finding("memory_pressure", "critical", "ignored", "ignored")
    for index in range(60):
        store.record({"samples": [{
            "t": _stamp(NOW - 60 * MINUTE + index * MINUTE),
            "cpu_pct": 20.0, "ram_pct": 60.0,
        }]}, [finding] if index == 30 else [])
    store.flush(now=NOW)
    summary = summarize_history(store, range_label="last_hour", now=NOW)
    return store, summary


def test_history_prompt_is_exact_aggregate_only_payload(tmp_path):
    store, summary = _summary(tmp_path)
    try:
        prompt = history.build_history_prompt(summary, "Has memory pressure been getting worse?")
    finally:
        store.close()

    payload = json.loads(prompt)
    assert set(payload) == {"history_summary", "question"}
    assert payload["question"] == "Has memory pressure been getting worse?"
    assert payload["history_summary"]["range_label"] == "last_hour"
    assert "memory_pressure" in prompt
    for forbidden in ("/", "\\", "@", "alice", "example", "history.sqlite3", "pid", "token"):
        assert forbidden not in prompt


def test_history_fingerprint_covers_every_prompt_evidence_dimension(tmp_path):
    store, summary = _summary(tmp_path)
    try:
        base = history.history_fingerprint("fake", "test", summary, "why?")
        assert base != history.history_fingerprint("fake", "test", replace(summary, range_label="last_24_hours"), "why?")
        assert base != history.history_fingerprint("fake", "test", replace(summary, coverage_pct=99.0), "why?")
        assert base != history.history_fingerprint("fake", "test", replace(summary, gaps=(Gap(10, 2),)), "why?")
        assert base != history.history_fingerprint("fake", "test", replace(summary, availability="sparse"), "why?")
        assert base != history.history_fingerprint("fake", "test", replace(summary, unclassified_episodes=1), "why?")
        assert base != history.history_fingerprint("fake", "test", replace(summary, record_count=59), "why?")
        assert base != history.history_fingerprint("fake", "test", summary, "what changed?")
    finally:
        store.close()


def test_history_system_prompt_preserves_evidence_boundaries():
    """Pin the constraints that keep a history answer from overstating evidence."""
    for required in (
        "no episode was recorded",
        "episode_coverage",
        "start_is_lower_bound",
        "not_measured",
        "first_half_mean",
        "sufficient_for_trend",
        "Never recommend ending, suspending, or modifying a process",
    ):
        assert required in history.HISTORY_SYSTEM_PROMPT


def test_history_disclosure_names_external_provider_before_send(monkeypatch):
    settings = types.SimpleNamespace(ai_provider="claude", model="test", daily_ai_call_cap=1)
    monkeypatch.setitem(sys.modules, "whyslowpc.config", types.SimpleNamespace(load=lambda: settings))
    disclosure = history.history_disclosure()
    assert disclosure is not None
    assert disclosure.startswith("**This sends a summary of your stored history to Claude.**")
    assert "What never leaves this computer" in disclosure


def test_history_handler_uses_existing_reservation_path_and_custom_fingerprint(monkeypatch, tmp_path):
    store, _summary_value = _summary(tmp_path)
    settings = types.SimpleNamespace(ai_provider="fake", model="model", daily_ai_call_cap=1)
    seen = {}

    class FakeProvider:
        name = "fake"

    def diagnose_once(provider, model, snapshot, findings, cap, show_estimate, path, *, fingerprint):
        seen.update({"provider": provider, "model": model, "snapshot": snapshot, "findings": findings,
                     "cap": cap, "fingerprint": fingerprint})
        return "observations", False

    monkeypatch.setitem(sys.modules, "whyslowpc.config", types.SimpleNamespace(load=lambda: settings))
    monkeypatch.setitem(history.PROVIDERS, "fake", lambda model: FakeProvider())
    monkeypatch.setattr(history, "diagnose_once", diagnose_once)
    try:
        answer = history.ask_history(
            AskRequest("what changed?", history_range="last_24_hours"), store,
            now=NOW, state_file=tmp_path / "state.sqlite3",
        )
    finally:
        store.close()

    assert answer.startswith("History analysis:")
    assert seen["findings"] == []
    assert seen["snapshot"]["_ai_system_prompt"] == history.HISTORY_SYSTEM_PROMPT
    assert "history_summary" in seen["snapshot"]["_ai_user_prompt"]
    assert isinstance(seen["fingerprint"], str)


def test_history_uses_the_existing_single_cache_slot_deliberately(tmp_path):
    class Provider:
        name = "fake"

        def __init__(self):
            self.calls = 0

        def estimate_cost(self, snapshot, findings):
            return 0.0

        def diagnose(self, snapshot, findings):
            self.calls += 1
            return f"answer {self.calls}"

    provider = Provider()
    state = tmp_path / "state.sqlite3"
    diagnose_once(provider, "test", {}, [], 4, lambda _message: None, state, fingerprint="live")
    diagnose_once(provider, "test", {}, [], 4, lambda _message: None, state, fingerprint="history")
    cached, hit = diagnose_once(provider, "test", {}, [], 4, lambda _message: None, state, fingerprint="history")
    live, live_hit = diagnose_once(provider, "test", {}, [], 4, lambda _message: None, state, fingerprint="live")

    assert (cached, hit) == ("answer 2", True)
    assert (live, live_hit) == ("answer 3", False)
    assert provider.calls == 3
