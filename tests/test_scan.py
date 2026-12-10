import json
from pathlib import Path

from typer.testing import CliRunner

from whyslowpc import cli
from whyslowpc.core import Capability

FIXTURES = Path(__file__).parent / "fixtures"


def _fixture(name: str) -> dict:
    return json.loads((FIXTURES / f"{name}.json").read_text())


def test_scan_reports_healthy_snapshot(monkeypatch) -> None:
    monkeypatch.setattr(cli, "_collect_scan_snapshot", lambda: _fixture("healthy"))
    result = CliRunner().invoke(cli.app, ["scan"])
    assert result.exit_code == 0
    assert "No problem was found in the checks that completed." in result.output
    assert "What Could Not Be Checked on This Computer:" in result.output


def test_bare_command_uses_plain_english_scan(monkeypatch) -> None:
    monkeypatch.setattr(cli, "_collect_scan_snapshot", lambda: _fixture("healthy"))
    result = CliRunner().invoke(cli.app, [])
    assert result.exit_code == 0
    assert "No problem was found in the checks that completed." in result.output
    assert '"samples"' not in result.output


def test_scan_prints_findings_worst_first(monkeypatch) -> None:
    snapshot = _fixture("memory_pressure")
    snapshot["power_mode"] = "battery_saver"
    monkeypatch.setattr(cli, "_collect_scan_snapshot", lambda: snapshot)
    result = CliRunner().invoke(cli.app, ["scan"])
    assert result.exit_code == 0
    assert result.output.index("RAM is 94%") < result.output.index("Battery saver")
    assert "CRITICAL RAM is 94%" in result.output
    assert "INFO Battery saver" in result.output
    assert "Try:" in result.output


def test_scan_injects_detected_capabilities_into_rule_evaluation(monkeypatch) -> None:
    from whyslowpc.collector import capabilities

    monkeypatch.setattr(cli, "_collect_scan_snapshot", lambda: _fixture("disk_bottleneck"))
    monkeypatch.setattr(capabilities, "detect_capabilities", lambda: {
        "disk_busy_time": Capability.available(
            "disk_busy_time", detail="Test supplied a verified disk busy-time signal.",
        ),
    })
    result = CliRunner().invoke(cli.app, ["scan"])
    assert result.exit_code == 0
    assert "The disk was over 90% busy" in result.output


def test_scan_keeps_bracketed_evidence(monkeypatch) -> None:
    snapshot = _fixture("runaway_process")
    for tick in snapshot["samples"]:
        for proc in tick["procs"]:
            proc["name"] = "My [work] app"
    monkeypatch.setattr(cli, "_collect_scan_snapshot", lambda: snapshot)
    result = CliRunner().invoke(cli.app, ["scan"])
    assert result.exit_code == 0
    assert "WARNING My [work] app" in result.output
