"""The MCP payloads go to a third-party assistant, so redaction is the point."""

import json

import pytest

from whyslowpc import mcp_server

HOSTILE = {
    "os": "macOS 15.1",
    "cpu_model": "Apple M2",
    "cpu_cores": 8,
    "ram_gb": 16.0,
    "uptime_days": 5.0,
    "power_mode": "ac",
    "net_link_mbps": None,
    "system_mount": "/",
    "samples": [{
        "t": "2026-12-08T22:00:00+00:00",
        "cpu_pct": 91.0, "per_core": [90.0],
        "ram_pct": 95.0, "ram_used_gb": 15.2, "swap_used_gb": 6.0,
        "disk_busy_pct": 95.0,
        "disk_free_pct": {"/": 4.0, "/Volumes/Phat Backup": 2.0},
        "disk_free_gb": {"/": 3.0, "/Volumes/Phat Backup": 1.0},
        "net_sent_bps": 10.0, "net_recv_bps": 20.0,
        "temp_c": None, "cpu_mhz": None, "cpu_mhz_base": None,
        "procs": [
            {"pid": 4242, "name": "/usr/bin/chrome.exe --user-data-dir=/Users/phat/Work Profile",
             "cpu_pct": 80.0, "ram_gb": 6.2, "io_write_bps": 0.0, "net_bps": 0.0},
            {"pid": 99, "name": "Google Chrome Helper (Renderer)",
             "cpu_pct": 10.0, "ram_gb": 1.0, "io_write_bps": 0.0, "net_bps": 0.0},
        ],
    }],
    "startup_items": [{"name": "Dropbox", "source": "/Users/phat/Library/LaunchAgents",
                       "last_used_days": None}],
    "errors": [{"probe": "temperature", "reason": "/Users/phat/sensors unavailable"}],
}

LEAKS = ("/Users", "/Volumes", "phat", "Phat", "Work Profile", "user-data-dir",
         "LaunchAgents", "4242", "/usr/bin")


def _patch(monkeypatch) -> None:
    monkeypatch.setattr(mcp_server, "_collect", lambda duration_s: HOSTILE)


def test_snapshot_payload_sends_measurements_and_no_identifiers(monkeypatch) -> None:
    _patch(monkeypatch)
    payload = mcp_server.snapshot_payload(duration_s=5.0)
    blob = json.dumps(payload)
    for leak in LEAKS:
        assert leak not in blob, leak
    assert "findings" not in payload["measurements"]
    assert payload["measurements"]["ram_gb"] == 16.0


def test_findings_payload_includes_the_diagnosis_and_still_redacts(monkeypatch) -> None:
    _patch(monkeypatch)
    payload = mcp_server.findings_payload(duration_s=5.0)
    blob = json.dumps(payload)
    for leak in LEAKS:
        assert leak not in blob, leak
    assert payload["healthy"] is False
    assert payload["findings"], "a 95%-RAM, 95%-busy-disk machine should produce findings"
    assert {"severity", "cause", "evidence", "suggested_fix"} <= set(payload["findings"][0])
    assert "not_checked" in payload
    assert "evaluated_rules" in payload


def test_chrome_helpers_group_so_the_assistant_sees_the_real_total(monkeypatch) -> None:
    _patch(monkeypatch)
    apps = {app["name"]: app for app in mcp_server.snapshot_payload()["measurements"]["top_apps"]}
    assert "Chrome" in apps
    assert apps["Chrome"]["ram_gb"] == pytest.approx(7.2)


def test_history_reports_an_empty_store_without_implying_nothing_went_wrong(monkeypatch, tmp_path) -> None:
    """An empty history is not a quiet week. The reader returns no entries and
    the caller must not be able to read that as "no slowdowns happened"."""
    monkeypatch.setattr("whyslowpc.store.data_path", lambda: tmp_path / "history.sqlite3")
    payload = mcp_server.history_payload(days=7)
    assert payload["entries"] == []
    assert payload["days"] == 7


def test_history_clamps_the_requested_window() -> None:
    assert mcp_server.history_payload(days=99)["days"] == 7
    assert mcp_server.history_payload(days=0)["days"] == 1


def test_history_survives_a_broken_store(monkeypatch) -> None:
    def explode(days: int) -> list:
        raise RuntimeError("database is locked")

    # Patched on the module, not in sys.modules: whyslowpc.store is a real
    # module now, so `from whyslowpc import store` resolves the package
    # attribute and never looks at a sys.modules entry.
    monkeypatch.setattr("whyslowpc.store.recent_findings", explode)
    payload = mcp_server.history_payload(days=3)
    assert payload["available"] is False
    assert "could not be read" in payload["reason"]
    assert "RuntimeError" in payload["reason"]


def test_server_exposes_exactly_three_read_only_tools() -> None:
    pytest.importorskip("mcp", reason="the mcp extra is optional")
    import asyncio

    tools = asyncio.run(_list_tools())
    assert [tool.name for tool in tools] == ["get_snapshot", "get_findings", "get_history"]
    for tool in tools:
        assert tool.annotations is not None
        assert tool.annotations.read_only_hint is True
        assert tool.annotations.destructive_hint is False
        # An assistant that has never seen this tool must learn what null means.
        assert tool.description and len(tool.description) > 200


async def _list_tools() -> list:
    return await mcp_server.build_server().list_tools()
