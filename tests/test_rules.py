import json
from pathlib import Path

import pytest

from whyslowpc.analyzer import friendly_name
from whyslowpc.analyzer.rules import RULE_REQUIREMENTS, RULES, healthy_message
from whyslowpc.analyzer.rules import analyze as analyze_results
from whyslowpc.analyzer.rules import analyze_findings as analyze
from whyslowpc.core import Capability

FIXTURES = Path(__file__).parent / "fixtures"
SNAPSHOT_FIXTURES = tuple(FIXTURES.glob("*.json"))


def snapshot(name: str) -> dict:
    return json.loads((FIXTURES / f"{name}.json").read_text())


def test_fixtures_match_current_collector_contract() -> None:
    for path in SNAPSHOT_FIXTURES:
        data = json.loads(path.read_text())
        assert {"net_link_mbps", "system_mount", "startup_items"} <= data.keys(), path.name
        assert data["samples"], path.name
        for sample in data["samples"]:
            assert {"disk_free_pct", "disk_free_gb"} <= sample.keys(), path.name
        for item in data["startup_items"] or []:
            assert item["last_used_days"] is None, path.name


@pytest.mark.parametrize(
    ("fixture", "cause", "phrase"),
    [
        ("runaway_process", "runaway_process", "Chrome"),
        ("memory_pressure", "memory_pressure", "swap use is rising"),
        ("disk_bottleneck", "disk_bottleneck", "over 90% busy"),
        ("low_disk_space", "low_disk_space", "C:"),
        ("low_system_disk_space", "low_disk_space", "C: has 4 GB free"),
        ("low_data_disk_space", "low_disk_space", "C:"),
        ("thermal_throttling", "thermal_throttling", "96 °C"),
        ("thermal_unknown_busy_ac", "thermal_throttling", "Heat or a power limit"),
        ("startup_overload", "startup_overload", "14 apps"),
        ("battery_saver", "battery_saver", "Battery saver"),
        ("long_uptime", "long_uptime", "23 days"),
        ("network_hog_unknown_link", "network_hog", "measured network traffic"),
        ("network_hog_saturated_link", "network_hog", "link is near capacity"),
    ],
)
def test_rule_fixture(fixture: str, cause: str, phrase: str) -> None:
    findings = analyze(snapshot(fixture))
    matching = [finding for finding in findings if finding.cause == cause]
    assert len(matching) == 1
    assert phrase in matching[0].evidence
    assert matching[0].suggested_fix


def test_healthy_snapshot_has_no_findings() -> None:
    healthy = snapshot("healthy")
    assert analyze(healthy) == []
    assert healthy_message(healthy) == "Your PC looks healthy. CPU 12%, RAM 58%, disk 9% busy."


def test_shared_friendly_names_keep_distinct_apps_distinct() -> None:
    assert friendly_name("Google Chrome") == "Chrome"
    assert friendly_name("Microsoft Edge") == "Edge"
    assert friendly_name("Code Helper") == "VS Code"
    assert friendly_name("Google Drive") == "Google Drive"


def test_findings_include_the_metrics_they_rely_on() -> None:
    finding = analyze(snapshot("memory_pressure"))[0]
    assert finding.metric_refs == ("samples.ram_pct", "samples.swap_used_gb")


def test_unknown_and_short_samples_stay_silent() -> None:
    empty = {"samples": [], "startup_items": None, "power_mode": "unknown"}
    assert analyze(empty) == []
    assert healthy_message(empty) == "There isn't enough data to assess this PC yet."
    partial = snapshot("healthy")
    partial["samples"] = [{"disk_busy_pct": None, "temp_c": None, "procs": None}]
    assert analyze(partial) == []
    assert "healthy" not in healthy_message(partial)


def test_missing_link_does_not_claim_saturation() -> None:
    finding = analyze(snapshot("network_hog_unknown_link"))[0]
    assert "capacity" not in finding.evidence


def test_system_drive_changes_low_space_severity() -> None:
    system = analyze(snapshot("low_system_disk_space"))[0]
    unknown = analyze(snapshot("low_disk_space"))[0]
    data = analyze(snapshot("low_data_disk_space"))[0]
    assert system.severity == "critical"
    assert "4 GB free" in system.evidence
    assert unknown.severity == data.severity == "warning"
    assert "system drive" not in unknown.evidence + data.evidence


def test_thermal_branches() -> None:
    assert analyze(snapshot("thermal_throttling"))[0].severity == "critical"
    uncertain = analyze(snapshot("thermal_unknown_busy_ac"))[0]
    assert uncertain.severity == "warning"
    assert "°C" not in uncertain.evidence
    assert analyze(snapshot("thermal_unknown_idle_ac")) == []
    assert analyze(snapshot("thermal_unknown_busy_battery")) == []


def test_thermal_rule_stays_silent_when_clock_and_temperature_are_unknown() -> None:
    macos_like = snapshot("thermal_unknown_busy_ac")
    for sample in macos_like["samples"]:
        sample["temp_c"] = None
        sample["cpu_mhz"] = None
        sample["cpu_mhz_base"] = None
    assert all(finding.cause != "thermal_throttling" for finding in analyze(macos_like))


def test_disk_free_gb_is_optional() -> None:
    system = snapshot("low_system_disk_space")
    system["samples"][-1].pop("disk_free_gb")
    finding = analyze(system)[0]
    assert finding.severity == "critical"
    assert "4% free space" in finding.evidence


def test_severity_order() -> None:
    combined = snapshot("memory_pressure")
    combined["power_mode"] = "battery_saver"
    combined["samples"][-1]["disk_free_pct"] = {"C:": 4.0}
    assert [finding.severity for finding in analyze(combined)] == ["critical", "warning", "info"]


def test_result_engine_returns_one_explicit_outcome_per_rule() -> None:
    results = analyze_results(snapshot("healthy"))
    assert len(results) == len(RULES) == 9
    assert {result.rule for result in results} == {rule.__name__ for rule in RULES}
    assert set(RULE_REQUIREMENTS) == {rule.__name__ for rule in RULES}
    assert all(result.requirement is RULE_REQUIREMENTS[result.rule] for result in results)
    assert all(result.outcome in {"detected", "not_detected", "not_checked"}
               for result in results)


def test_known_live_gaps_return_specific_not_checked_results() -> None:
    live_like = snapshot("healthy")
    live_like["samples"] = live_like["samples"] * 6
    for index, sample in enumerate(live_like["samples"]):
        sample["t"] = f"2026-12-08T12:00:{index * 5:02d}+00:00"
        sample["disk_busy_pct"] = None
        for proc in sample.get("procs", []):
            proc["net_bps"] = None
    results = {result.rule: result for result in analyze_results(live_like)}
    for rule in ("runaway_process", "network_hog", "disk_bottleneck", "thermal_throttling"):
        assert results[rule].outcome == "not_checked"
        assert results[rule].reason
        assert results[rule].missing_metrics
        assert results[rule].finding is None
    assert "115.0 seconds" in results["runaway_process"].reason
    assert "net_bps" in results["network_hog"].missing_metrics
    assert "disk_busy_pct" in results["disk_bottleneck"].missing_metrics


def test_short_runaway_scan_reports_only_its_short_observation_window() -> None:
    short = snapshot("runaway_process")
    short["samples"] = short["samples"][:2]
    for index, sample in enumerate(short["samples"]):
        sample["t"] = f"2026-12-08T12:00:0{index}+00:00"
    result = {item.rule: item for item in analyze_results(short)}["runaway_process"]
    assert result.outcome == "not_checked"
    assert result.missing_metrics == ("observation_duration_s",)


def test_missing_swap_measurement_is_not_checked_not_healthy() -> None:
    """Losing one required metric makes memory_pressure not_checked.

    Written by codex2 on its own branch for #52 and folded in here. It is
    complementary to the collector-level test rather than a substitute, and
    the distinction is worth stating precisely because it is easy to overclaim:

    This sets swap_used_gb to None on the snapshot directly, so it never goes
    through legacy_snapshot. It therefore does NOT guard the projection fix --
    it passes with the fabricated 0.0 restored. What it does guard is the
    rules-layer contract, which the projection fix depends on: that ONE
    missing required metric is enough for not_checked even when the rest of
    the evidence is intact, and that the result names which metric went
    missing and gives a reason, rather than only reporting an outcome.

    test_a_failed_memory_probe_reports_not_checked_rather_than_healthy in
    test_collect.py is the one that fails if the fabrication returns.
    """
    partial = snapshot("memory_pressure")
    for sample in partial["samples"]:
        sample["swap_used_gb"] = None

    result = {item.rule: item for item in analyze_results(partial)}["memory_pressure"]

    assert result.outcome == "not_checked"
    assert result.missing_metrics == ("swap_used_gb",)
    assert result.reason


def test_capability_set_is_injected_without_platform_probes() -> None:
    fixture = snapshot("disk_bottleneck")
    absent = {result.rule: result for result in analyze_results(fixture)}
    assert absent["disk_bottleneck"].outcome == "not_checked"
    assert absent["disk_bottleneck"].missing_metrics == ("capability:disk_busy_time",)

    capabilities = {"disk_busy_time": Capability.available(
        "disk_busy_time", detail="Test supplied a verified disk busy-time signal.",
    )}
    present = {result.rule: result for result in analyze_results(fixture, capabilities)}
    assert present["disk_bottleneck"].outcome == "detected"
