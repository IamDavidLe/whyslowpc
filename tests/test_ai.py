import io
import json
import re
import sys
import types
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event

import pytest
from rich.console import Console

from whyslowpc.ai.base import ProviderUnavailable
from whyslowpc.ai.claude import ClaudeProvider
from whyslowpc.ai.commands import run_ask, run_config
from whyslowpc.ai.ollama import OllamaProvider
from whyslowpc.ai.openai_provider import OpenAIProvider
from whyslowpc.ai.prompt import SYSTEM_PROMPT, build_prompt
from whyslowpc.ai.redact import compact_summary
from whyslowpc.ai.service import _fingerprint, diagnose_once


def ai_fixture() -> dict:
    return json.loads((Path(__file__).parent / "fixtures" / "ai_memory_pressure.json").read_text())


def private_snapshot() -> dict:
    return {
        "os": "Windows 11 C:\\Users\\Alice\\private.txt",
        "cpu_model": "Example CPU",
        "cpu_cores": 4,
        "ram_gb": 16,
        "uptime_days": 2,
        "power_mode": "ac",
        "samples": [{
            "cpu_pct": 95,
            "ram_pct": 92,
            "swap_used_gb": 2,
            "disk_busy_pct": 80,
            "net_sent_bps": 500,
            "net_recv_bps": 600,
            "temp_c": None,
            "procs": [{"pid": 8, "name": "C:\\Users\\Alice\\app.exe --token SECRET", "cpu_pct": 90, "ram_gb": 3, "net_bps": 500}],
        }],
        "errors": [{"probe": "private", "reason": "Alice"}],
    }


def private_findings() -> list[dict]:
    return [{"cause": "memory_pressure", "severity": "critical", "evidence": "C:\\Users\\Alice\\secret.txt --password hunter2", "suggested_fix": "Review /home/Alice/private/file"}]


def test_compact_summary_never_copies_paths_arguments_or_usernames() -> None:
    summary = compact_summary(private_snapshot(), private_findings())
    text = json.dumps(summary)
    assert set(summary) == {"os", "cpu", "ram_gb", "uptime_days", "power_mode", "last_10_min", "top_apps", "findings"}
    assert len(text.encode()) <= 4096
    for secret in ("Alice", "private.txt", "secret.txt", "hunter2", "SECRET", "--token", "--password", "\\Users", "/home"):
        assert secret not in text
    assert "app.exe" in text


def test_prompt_does_not_demand_three_causes_when_one_is_supported() -> None:
    assert "one cause is a complete answer" in SYSTEM_PROMPT
    assert "choose causes only from those findings" in SYSTEM_PROMPT
    assert "exactly 1 local rule finding" in build_prompt(ai_fixture(), private_findings())


def test_prompt_includes_scrubbed_rule_outcomes_and_observation_duration() -> None:
    snapshot = private_snapshot()
    snapshot["samples"].append({**snapshot["samples"][0]})
    snapshot["samples"][0]["t"] = "2026-12-08T22:00:00+00:00"
    snapshot["samples"][1]["t"] = "2026-12-08T22:00:05+00:00"
    snapshot["_rule_outcomes"] = [{
        "rule": "disk_bottleneck", "outcome": "not_checked",
        "reason": "no busy time on /Users/Alice/private", "missing_metrics": ("disk_busy_pct",),
    }, {"rule": "memory_pressure", "outcome": "not_detected"}]
    prompt = build_prompt(snapshot, [])
    assert '"observation_duration_s":5.0' in prompt
    assert '"evaluated_rules":["memory_pressure"]' in prompt
    assert '"not_checked":[{"missing_metrics":["disk_busy_pct"]' in prompt
    assert "/Users/Alice/private" not in prompt
    assert "Alice" not in prompt


def test_cache_fingerprint_changes_with_rule_coverage() -> None:
    """The cache key must include the same coverage the prompt gives the model."""
    provider = FakeProvider()
    short = private_snapshot()
    short["_rule_outcomes"] = [{
        "rule": "runaway_process", "outcome": "not_checked",
        "reason": "The scan was too short.", "missing_metrics": ["observation_duration_s"],
    }]
    complete = {**short, "_rule_outcomes": [{"rule": "runaway_process", "outcome": "not_detected"}]}

    assert _fingerprint(short, [], provider, "test") != _fingerprint(complete, [], provider, "test")


def test_redaction_drops_text_with_spaced_paths() -> None:
    findings = [{"cause": "runaway_process", "severity": "warning", "evidence": "C:\\Users\\Alice Smith\\secret.txt used CPU", "suggested_fix": "Review /home/Alice Smith/file"}]
    text = json.dumps(compact_summary(private_snapshot(), findings))
    assert "Alice" not in text
    assert "Smith" not in text
    assert "secret.txt" not in text


def test_multiword_app_names_use_the_shared_map_without_collisions(monkeypatch) -> None:
    names = {"Google Chrome": "Chrome", "Microsoft Edge": "Edge", "Code Helper": "VS Code"}
    monkeypatch.setitem(sys.modules, "whyslowpc.analyzer", types.SimpleNamespace(friendly_name=lambda name: names.get(name, name)))
    snapshot = private_snapshot()
    snapshot["samples"][0]["procs"] = [
        {"name": name, "cpu_pct": 10.0, "ram_gb": 1.0, "net_bps": 0.0}
        for name in ("Google Chrome", "Google Drive", "Microsoft Edge", "Code Helper")
    ]
    apps = compact_summary(snapshot, [])["top_apps"]
    assert {app["name"] for app in apps} == {"Chrome", "Google Drive", "Edge", "VS Code"}
    assert all(app["cpu_pct"] == 10.0 for app in apps)


def test_multiword_names_stay_distinct_through_the_shared_map() -> None:
    """Chrome and Drive share a first word; they must not be summed as one app."""
    snapshot = private_snapshot()
    snapshot["samples"][0]["procs"] = [
        {"name": name, "cpu_pct": 10.0, "ram_gb": 1.0, "net_bps": 0.0}
        for name in ("Google Chrome", "Google Drive")
    ]
    apps = {app["name"]: app for app in compact_summary(snapshot, [])["top_apps"]}
    assert set(apps) == {"Chrome", "Google Drive"}
    assert apps["Chrome"]["ram_gb"] == 1.0
    assert apps["Google Drive"]["ram_gb"] == 1.0


def test_parenthesised_helper_names_are_grouped_instead_of_dropped() -> None:
    """Real macOS helper labels, which carry Chrome's actual footprint."""
    snapshot = private_snapshot()
    real_names = [
        "Google Chrome Helper (Aperitif Renderer)",
        "Google Chrome Helper (Aperitif)",
        "Codex (Aperitif Renderer)",
        "Claude Helper (Renderer)",
        "GitHub Desktop Helper (Renderer)",
    ]
    snapshot["samples"][0]["procs"] = [
        {"name": name, "cpu_pct": 10.0, "ram_gb": 1.0, "net_bps": 0.0} for name in real_names
    ]
    apps = {app["name"]: app for app in compact_summary(snapshot, [])["top_apps"]}
    assert set(apps) == {"Chrome", "Codex", "Claude Helper", "GitHub Desktop Helper"}
    assert apps["Chrome"]["cpu_pct"] == 20.0
    assert apps["Chrome"]["ram_gb"] == 2.0


def test_path_flags_are_removed_before_basename_extraction() -> None:
    """A flag value must never become the apparent app name."""
    snapshot = private_snapshot()
    snapshot["samples"][0]["procs"] = [
        {"name": "/usr/bin/chrome.exe --user-data-dir=/Users/bob/Work Profile", "cpu_pct": 10.0, "ram_gb": 1.0, "net_bps": 0.0}
    ]
    apps = compact_summary(snapshot, [])["top_apps"]
    assert apps[0]["name"] == "Chrome"
    serialized = json.dumps(apps)
    for leak in ("bob", "Work Profile", "/usr/bin", "user-data-dir"):
        assert leak not in serialized


def test_low_disk_finding_keeps_numbers_without_mount_path() -> None:
    snapshot = ai_fixture()
    snapshot["system_mount"] = "/"
    snapshot["samples"][-1]["disk_free_pct"] = {"/": 60.0, "/Volumes/Backup": 4.0}
    snapshot["samples"][-1]["disk_free_gb"] = {"/": 120.0, "/Volumes/Backup": 4.0}
    finding = {"cause": "low_disk_space", "severity": "warning", "evidence": "/Volumes/Backup has 4.0 GB free", "suggested_fix": "Move files from /Volumes/Backup"}
    summary = compact_summary(snapshot, [finding])
    safe = summary["findings"][0]
    assert (safe["free_gb"], safe["free_pct"], safe["is_system_drive"]) == (4.0, 4.0, False)
    text = build_prompt(snapshot, [finding])
    assert "/Volumes/Backup" not in text
    assert "free_gb" in text and "free_pct" in text


def test_low_system_disk_finding_marks_system_without_path() -> None:
    snapshot = ai_fixture()
    snapshot["system_mount"] = "/"
    snapshot["samples"][-1]["disk_free_pct"] = {"/": 4.0}
    snapshot["samples"][-1]["disk_free_gb"] = {"/": 4.0}
    finding = {"cause": "low_disk_space", "severity": "critical", "evidence": "/ has 4.0 GB free", "suggested_fix": "Move personal files"}
    safe = compact_summary(snapshot, [finding])["findings"][0]
    assert (safe["free_gb"], safe["free_pct"], safe["is_system_drive"]) == (4.0, 4.0, True)


def test_dry_run_shows_exact_safe_prompt_without_provider_call(monkeypatch) -> None:
    from whyslowpc.ai import commands

    monkeypatch.setattr(commands, "_collect_ask_snapshot", private_snapshot)
    monkeypatch.setattr(commands, "_findings", lambda snapshot: private_findings())
    output = io.StringIO()
    run_ask(dry_run=True, console=Console(file=output, force_terminal=False, width=200))
    rendered = output.getvalue()
    assert "friendly PC technician" in rendered
    assert "memory_pressure" in rendered
    assert "Alice" not in rendered
    assert "--token" not in rendered
    assert "hunter2" not in rendered


def fake_anthropic(monkeypatch, *, stop_reason="end_turn", error=None, text="## Diagnosis\nA safe fix."):
    calls = {"client": [], "count": [], "create": []}

    class AnthropicError(Exception):
        pass

    class APIStatusError(AnthropicError):
        status_code = 500

    class NotFoundError(APIStatusError):
        pass

    class RateLimitError(APIStatusError):
        pass

    class APIConnectionError(AnthropicError):
        pass

    class Messages:
        def count_tokens(self, **kwargs):
            calls["count"].append(kwargs)
            if error == "missing_auth":
                raise TypeError("Could not resolve authentication method")
            return types.SimpleNamespace(input_tokens=3000)

        def create(self, **kwargs):
            calls["create"].append(kwargs)
            if error == "connection":
                raise APIConnectionError()
            if error:
                raise error
            return types.SimpleNamespace(stop_reason=stop_reason, content=[types.SimpleNamespace(type="text", text=text)])

    class Anthropic:
        def __init__(self, **kwargs):
            calls["client"].append(kwargs)
            self.messages = Messages()
            self.beta = types.SimpleNamespace(messages=Messages())

    module = types.SimpleNamespace(Anthropic=Anthropic, AnthropicError=AnthropicError, APIStatusError=APIStatusError, NotFoundError=NotFoundError, RateLimitError=RateLimitError, APIConnectionError=APIConnectionError)
    monkeypatch.setitem(sys.modules, "anthropic", module)
    return calls, module


def test_claude_uses_sdk_counting_and_current_request_shape(monkeypatch) -> None:
    from whyslowpc.ai import claude

    calls, _ = fake_anthropic(monkeypatch)
    monkeypatch.setattr(claude, "api_key", lambda name: None)
    provider = ClaudeProvider("claude-opus-5-5")
    estimate = provider.estimate_cost(private_snapshot(), private_findings())
    assert estimate == pytest.approx((3000 * 4 + 700 * 20) / 1_000_000)
    assert provider.diagnose(private_snapshot(), private_findings()).startswith("## Diagnosis")
    assert calls["client"] == [{}, {}]  # bare SDK client can use Console sign-in
    assert calls["count"][0]["model"] == "claude-opus-5-5"
    request = calls["create"][0]
    assert request["model"] == "claude-opus-5-5"
    assert request["max_tokens"] == 4096
    assert request["output_config"] == {"effort": "low"}
    assert request["betas"] == ["server-side-fallback-2026-07-01"]
    assert request["fallbacks"] == "default"
    assert all(key not in request for key in ("temperature", "top_p", "top_k", "thinking", "budget_tokens"))
    assert "Alice" not in str(request)


def test_claude_refusal_and_network_error_fall_back(monkeypatch) -> None:
    from whyslowpc.ai import claude

    fake_anthropic(monkeypatch, stop_reason="refusal")
    monkeypatch.setattr(claude, "api_key", lambda name: None)
    with pytest.raises(ProviderUnavailable, match="declined") as refusal:
        ClaudeProvider("claude-opus-5-5").diagnose({}, [])
    assert refusal.value.billed is True
    # Use the SDK's typed connection error, not generic exception handling.
    fake_anthropic(monkeypatch, error="connection")
    with pytest.raises(ProviderUnavailable, match="unreachable"):
        ClaudeProvider("claude-opus-5-5").diagnose({}, [])


def test_claude_keeps_partial_text_when_output_limit_is_hit(monkeypatch) -> None:
    from whyslowpc.ai import claude

    fake_anthropic(monkeypatch, stop_reason="max_tokens")
    monkeypatch.setattr(claude, "api_key", lambda name: None)
    answer = ClaudeProvider("claude-opus-5-5").diagnose({}, [])
    assert answer.startswith("## Diagnosis")
    assert "cut short" in answer
    fake_anthropic(monkeypatch, stop_reason="max_tokens", text="")
    with pytest.raises(ProviderUnavailable, match="no diagnosis") as empty:
        ClaudeProvider("claude-opus-5-5").diagnose({}, [])
    assert empty.value.billed is True
    fake_anthropic(monkeypatch, stop_reason="unexpected")
    with pytest.raises(ProviderUnavailable, match="did not finish") as incomplete:
        ClaudeProvider("claude-opus-5-5").diagnose({}, [])
    assert incomplete.value.billed is True


def test_claude_bare_client_reports_missing_credentials_after_sdk_failure(monkeypatch) -> None:
    from whyslowpc.ai import claude

    fake_anthropic(monkeypatch, error="missing_auth")
    monkeypatch.setattr(claude, "api_key", lambda name: None)
    with pytest.raises(ProviderUnavailable, match="credentials are unavailable"):
        ClaudeProvider("claude-opus-5-5").estimate_cost({}, [])


class FakeProvider:
    name = "fake"

    def __init__(self):
        self.calls = 0

    def estimate_cost(self, snapshot, findings):
        return 0.01

    def diagnose(self, snapshot, findings):
        self.calls += 1
        return "Safe diagnosis"


def test_daily_cap_and_cache(tmp_path) -> None:
    provider = FakeProvider()
    estimates = []
    path = tmp_path / "state.json"
    first = diagnose_once(provider, "test", {"samples": []}, [], 1, estimates.append, path)
    cached = diagnose_once(provider, "test", {"samples": []}, [], 1, estimates.append, path)
    assert first == ("Safe diagnosis", False)
    assert cached == ("Safe diagnosis", True)
    assert provider.calls == 1
    assert len(estimates) == 1
    with pytest.raises(ProviderUnavailable, match="cap"):
        diagnose_once(provider, "test", {"samples": [], "ram_gb": 8}, [], 1, estimates.append, path)
    assert provider.calls == 1


def test_failed_provider_call_refunds_the_daily_reservation(tmp_path) -> None:
    class FailingProvider(FakeProvider):
        def diagnose(self, snapshot, findings):
            self.calls += 1
            raise ProviderUnavailable("provider unavailable")

    path = tmp_path / "state.sqlite3"
    failed = FailingProvider()
    with pytest.raises(ProviderUnavailable, match="provider unavailable"):
        diagnose_once(failed, "test", {"samples": []}, [], 1, lambda message: None, path)
    succeeding = FakeProvider()
    answer, cached = diagnose_once(succeeding, "test", {"ram_gb": 8}, [], 1,
                                   lambda message: None, path)
    assert (answer, cached) == ("Safe diagnosis", False)
    assert succeeding.calls == 1


def test_billed_provider_failure_keeps_the_daily_reservation(tmp_path) -> None:
    class BilledFailure(FakeProvider):
        def diagnose(self, snapshot, findings):
            self.calls += 1
            raise ProviderUnavailable("provider declined", billed=True)

    path = tmp_path / "state.sqlite3"
    with pytest.raises(ProviderUnavailable, match="declined"):
        diagnose_once(BilledFailure(), "test", {"samples": []}, [], 1, lambda message: None, path)
    with pytest.raises(ProviderUnavailable, match="cap"):
        diagnose_once(FakeProvider(), "test", {"ram_gb": 8}, [], 1, lambda message: None, path)


def test_keyboard_interrupt_keeps_the_daily_reservation(tmp_path) -> None:
    class CancelledProvider(FakeProvider):
        def diagnose(self, snapshot, findings):
            self.calls += 1
            raise KeyboardInterrupt()

    path = tmp_path / "state.sqlite3"
    with pytest.raises(KeyboardInterrupt):
        diagnose_once(CancelledProvider(), "test", {"samples": []}, [], 1, lambda message: None, path)
    with pytest.raises(ProviderUnavailable, match="cap"):
        diagnose_once(FakeProvider(), "test", {"ram_gb": 8}, [], 1, lambda message: None, path)


def test_local_provider_error_refunds_the_daily_reservation(tmp_path) -> None:
    class BrokenProvider(FakeProvider):
        def diagnose(self, snapshot, findings):
            self.calls += 1
            raise RuntimeError("local prompt bug")

    path = tmp_path / "state.sqlite3"
    with pytest.raises(RuntimeError, match="local prompt bug"):
        diagnose_once(BrokenProvider(), "test", {"samples": []}, [], 1, lambda message: None, path)
    answer, cached = diagnose_once(FakeProvider(), "test", {"ram_gb": 8}, [], 1,
                                   lambda message: None, path)
    assert (answer, cached) == ("Safe diagnosis", False)


def test_normal_refusal_string_is_cached_and_keeps_the_daily_reservation(tmp_path) -> None:
    class RefusalProvider(FakeProvider):
        def diagnose(self, snapshot, findings):
            self.calls += 1
            return "I cannot help with that request."

    provider = RefusalProvider()
    path = tmp_path / "state.sqlite3"
    first = diagnose_once(provider, "test", {"samples": []}, [], 1, lambda message: None, path)
    cached = diagnose_once(provider, "test", {"samples": []}, [], 1, lambda message: None, path)
    assert first == ("I cannot help with that request.", False)
    assert cached == ("I cannot help with that request.", True)
    assert provider.calls == 1
    with pytest.raises(ProviderUnavailable, match="cap"):
        diagnose_once(provider, "test", {"ram_gb": 8}, [], 1, lambda message: None, path)


def test_unavailable_cost_estimate_does_not_block_diagnosis(tmp_path) -> None:
    class FlakyEstimate(FakeProvider):
        def estimate_cost(self, snapshot, findings):
            raise ProviderUnavailable("token count network failure")

    provider = FlakyEstimate()
    messages = []
    answer, cached = diagnose_once(provider, "test", {"samples": []}, [], 1, messages.append, tmp_path / "state.json")
    assert (answer, cached) == ("Safe diagnosis", False)
    assert provider.calls == 1
    assert messages == ["Cost estimate unavailable. Trying the diagnosis; it may still succeed or fall back to local findings."]


def test_daily_cap_is_atomic_across_concurrent_asks(tmp_path) -> None:
    started = Event()
    release = Event()

    class SlowProvider(FakeProvider):
        def diagnose(self, snapshot, findings):
            started.set()
            assert release.wait(5)
            return super().diagnose(snapshot, findings)

    provider = SlowProvider()
    path = tmp_path / "state.sqlite3"
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(diagnose_once, provider, "test", {"ram_gb": 8}, [], 1, lambda message: None, path)
        assert started.wait(5)
        second = pool.submit(diagnose_once, provider, "test", {"ram_gb": 16}, [], 1, lambda message: None, path)
        try:
            with pytest.raises(ProviderUnavailable, match="cap"):
                second.result(timeout=5)
        finally:
            release.set()
        assert first.result(timeout=5) == ("Safe diagnosis", False)
    assert provider.calls == 1


def test_openai_uses_responses_api_with_redacted_input(monkeypatch) -> None:
    from whyslowpc.ai import openai_provider

    calls = []

    class OpenAIError(Exception):
        pass

    class APIStatusError(OpenAIError):
        pass

    class NotFoundError(APIStatusError):
        pass

    class RateLimitError(APIStatusError):
        pass

    class APIConnectionError(OpenAIError):
        pass

    class OpenAI:
        def __init__(self, **kwargs):
            assert kwargs == {"api_key": "test-key"}
            self.responses = self

        def create(self, **kwargs):
            calls.append(kwargs)
            return types.SimpleNamespace(output_text="## Diagnosis\nCheck memory pressure.")

    module = types.SimpleNamespace(OpenAI=OpenAI, OpenAIError=OpenAIError, APIStatusError=APIStatusError, NotFoundError=NotFoundError, RateLimitError=RateLimitError, APIConnectionError=APIConnectionError)
    monkeypatch.setitem(sys.modules, "openai", module)
    monkeypatch.setattr(openai_provider, "api_key", lambda name: "test-key")
    answer = OpenAIProvider("gpt-5.4-mini").diagnose(ai_fixture(), private_findings())
    assert answer.startswith("## Diagnosis")
    assert calls[0]["model"] == "gpt-5.4-mini"
    assert '"ram_latest_pct":94.0' in str(calls[0])
    assert "Alice" not in str(calls[0])
    assert "--token" not in str(calls[0])


def test_openai_empty_response_is_marked_as_billed(monkeypatch) -> None:
    from whyslowpc.ai import openai_provider

    class OpenAI:
        def __init__(self, **kwargs):
            self.responses = self

        def create(self, **kwargs):
            return types.SimpleNamespace(output_text="")

    monkeypatch.setitem(sys.modules, "openai", types.SimpleNamespace(OpenAI=OpenAI))
    monkeypatch.setattr(openai_provider, "api_key", lambda name: "test-key")
    with pytest.raises(ProviderUnavailable, match="no diagnosis") as empty:
        OpenAIProvider("gpt-5.4-mini").diagnose({}, [])
    assert empty.value.billed is True


def test_ollama_uses_local_http_and_redacted_prompt(monkeypatch) -> None:
    calls = []

    class HTTPStatusError(Exception):
        pass

    class RequestError(Exception):
        pass

    class TimeoutException(RequestError):
        pass

    def post(url, **kwargs):
        calls.append((url, kwargs))
        if url.endswith("/api/show"):
            return types.SimpleNamespace(raise_for_status=lambda: None, json=lambda: {"thinking": {"values": [False, True], "default": True}})
        return types.SimpleNamespace(raise_for_status=lambda: None, json=lambda: {"response": "## Diagnosis\nCheck memory pressure."})

    monkeypatch.setitem(sys.modules, "httpx", types.SimpleNamespace(post=post, HTTPStatusError=HTTPStatusError, RequestError=RequestError, TimeoutException=TimeoutException))
    assert OllamaProvider("llama3.2").diagnose(ai_fixture(), private_findings()).startswith("## Diagnosis")
    assert calls[0][0] == "http://127.0.0.1:11434/api/show"
    assert calls[1][0] == "http://127.0.0.1:11434/api/generate"
    assert calls[1][1]["json"]["stream"] is False
    assert calls[1][1]["json"]["think"] is False
    assert '"ram_latest_pct":94.0' in str(calls[1])
    assert "Alice" not in str(calls[0])


def test_ollama_plain_model_does_not_receive_think(monkeypatch) -> None:
    calls = []

    class HTTPStatusError(Exception):
        pass

    class RequestError(Exception):
        pass

    def post(url, **kwargs):
        calls.append((url, kwargs))
        data = {} if url.endswith("/api/show") else {"response": "Safe diagnosis"}
        return types.SimpleNamespace(raise_for_status=lambda: None, json=lambda: data)

    monkeypatch.setitem(sys.modules, "httpx", types.SimpleNamespace(post=post, HTTPStatusError=HTTPStatusError, RequestError=RequestError, TimeoutException=RequestError))
    assert OllamaProvider("plain-model").diagnose(ai_fixture(), []) == "Safe diagnosis"
    assert "think" not in calls[-1][1]["json"]


def test_ollama_empty_response_is_marked_as_billed(monkeypatch) -> None:
    class HTTPStatusError(Exception):
        pass

    class RequestError(Exception):
        pass

    def post(url, **kwargs):
        data = {} if url.endswith("/api/show") else {"response": ""}
        return types.SimpleNamespace(raise_for_status=lambda: None, json=lambda: data)

    monkeypatch.setitem(sys.modules, "httpx", types.SimpleNamespace(
        post=post, HTTPStatusError=HTTPStatusError, RequestError=RequestError,
        TimeoutException=RequestError,
    ))
    with pytest.raises(ProviderUnavailable, match="no diagnosis") as empty:
        OllamaProvider("plain-model").diagnose({}, [])
    assert empty.value.billed is True


def test_ollama_retries_once_without_rejected_think_field(monkeypatch) -> None:
    calls = []

    class HTTPStatusError(Exception):
        def __init__(self, response):
            self.response = response

    class RequestError(Exception):
        pass

    def post(url, **kwargs):
        calls.append((url, kwargs))
        if url.endswith("/api/show"):
            return types.SimpleNamespace(raise_for_status=lambda: None, json=lambda: {"thinking": {"values": [False, True], "default": True}})
        if len([call for call in calls if call[0].endswith("/api/generate")]) == 1:
            error_response = types.SimpleNamespace(status_code=400, text="think is not supported")
            return types.SimpleNamespace(raise_for_status=lambda: (_ for _ in ()).throw(HTTPStatusError(error_response)))
        return types.SimpleNamespace(raise_for_status=lambda: None, json=lambda: {"response": "Safe diagnosis"})

    monkeypatch.setitem(sys.modules, "httpx", types.SimpleNamespace(post=post, HTTPStatusError=HTTPStatusError, RequestError=RequestError, TimeoutException=RequestError))
    assert OllamaProvider("old-model").diagnose(ai_fixture(), []) == "Safe diagnosis"
    generates = [call for call in calls if call[0].endswith("/api/generate")]
    assert len(generates) == 2
    assert generates[0][1]["json"]["think"] is False
    assert "think" not in generates[1][1]["json"]


def test_openai_missing_key_falls_back(monkeypatch) -> None:
    from whyslowpc.ai import openai_provider

    monkeypatch.setitem(sys.modules, "openai", types.SimpleNamespace(OpenAI=object))
    monkeypatch.setattr(openai_provider, "api_key", lambda name: None)
    with pytest.raises(ProviderUnavailable, match="key not found"):
        OpenAIProvider("gpt-5.4-mini").diagnose({}, [])


@pytest.mark.parametrize(
    ("module", "call", "extra"),
    [
        ("anthropic", lambda: ClaudeProvider("claude-opus-5-5").estimate_cost({}, []), "whyslowpc[claude]"),
        ("openai", lambda: OpenAIProvider("gpt-5.4-mini").diagnose({}, []), "whyslowpc[openai]"),
        ("httpx", lambda: OllamaProvider("llama3.2").diagnose({}, []), "whyslowpc[ollama]"),
    ],
)
def test_missing_optional_extra_has_install_message(monkeypatch, module, call, extra) -> None:
    monkeypatch.setitem(sys.modules, module, None)
    with pytest.raises(ProviderUnavailable, match=rf"{re.escape(extra)}"):
        call()


def test_config_is_off_by_default_and_never_echoes_key(monkeypatch) -> None:
    saved = []
    settings = types.SimpleNamespace(ai_provider="none", model="", daily_ai_call_cap=20)
    monkeypatch.setitem(sys.modules, "whyslowpc.config", types.SimpleNamespace(load=lambda: settings, save=saved.append))
    output = io.StringIO()
    run_config(provider="claude", daily_cap=3, console=Console(file=output, force_terminal=False))
    assert settings.ai_provider == "claude"
    assert settings.model == "claude-opus-5-5"
    assert settings.daily_ai_call_cap == 3
    assert saved == [settings]
    assert "cheaper Claude model or local Ollama" in output.getvalue()


def test_ask_provider_failure_prints_rules(monkeypatch) -> None:
    from whyslowpc.ai import commands

    settings = types.SimpleNamespace(ai_provider="claude", model="claude-opus-5-5", daily_ai_call_cap=20)
    monkeypatch.setitem(sys.modules, "whyslowpc.config", types.SimpleNamespace(load=lambda: settings))
    monkeypatch.setattr(commands, "_collect_ask_snapshot", private_snapshot)
    monkeypatch.setattr(commands, "_findings", lambda snapshot: private_findings())
    monkeypatch.setattr(commands, "diagnose_once", lambda *args: (_ for _ in ()).throw(ProviderUnavailable("Claude is unreachable. Showing local findings instead.")))
    output = io.StringIO()
    run_ask(console=Console(file=output, force_terminal=False, width=200))
    rendered = output.getvalue()
    assert "Claude is unreachable" in rendered
    assert "Local rule evidence" in rendered
    assert "memory_pressure" not in rendered
    assert "CRITICAL:" in rendered
