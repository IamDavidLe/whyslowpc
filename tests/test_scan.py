import json
from pathlib import Path

from typer.testing import CliRunner

from whyslowpc import cli

FIXTURES = Path(__file__).parent / "fixtures"


def _fixture(name: str) -> dict:
    return json.loads((FIXTURES / f"{name}.json").read_text())


def test_scan_reports_healthy_snapshot(monkeypatch) -> None:
    monkeypatch.setattr(cli, "_collect_scan_snapshot", lambda: _fixture("healthy"))
    result = CliRunner().invoke(cli.app, ["scan"])
    assert result.exit_code == 0
    assert "Your PC looks healthy. CPU 12%, RAM 58%, disk 9% busy." in result.output


def test_scan_prints_findings_worst_first(monkeypatch) -> None:
    snapshot = _fixture("memory_pressure")
    snapshot["power_mode"] = "battery_saver"
    monkeypatch.setattr(cli, "_collect_scan_snapshot", lambda: snapshot)
    result = CliRunner().invoke(cli.app, ["scan"])
    assert result.exit_code == 0
    assert result.output.index("RAM is 94%") < result.output.index("Battery saver")
    assert "Try:" in result.output
