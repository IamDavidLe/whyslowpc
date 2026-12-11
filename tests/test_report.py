"""Reports must be shareable, offline, and safe to open."""

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from whyslowpc import cli, report
from whyslowpc.ai.prompt import build_prompt
from whyslowpc.ai.redact import compact_summary, safe_cpu_model
from whyslowpc.analyzer import Finding
from whyslowpc.core import RuleResult

SNAPSHOT = {
    "os": "Windows 11 23H2",
    "cpu_model": "i5-1135G7",
    "cpu_cores": 4,
    "ram_gb": 16.0,
    "uptime_days": 23.4,
    "power_mode": "battery_saver",
    "net_link_mbps": None,
    "system_mount": "C:",
    "samples": [{
        "t": "2026-12-08T22:00:00+00:00",
        "cpu_pct": 71.0, "per_core": [70.0, 72.0, 71.0, 71.0],
        "ram_pct": 94.0, "ram_used_gb": 15.1, "swap_used_gb": 3.25,
        "disk_busy_pct": 98.0, "disk_free_pct": {"C:": 4.0}, "disk_free_gb": {"C:": 4.2},
        "net_sent_bps": 1000.0, "net_recv_bps": 2000.0,
        "temp_c": None, "cpu_mhz": None, "cpu_mhz_base": None,
        "procs": [{"pid": 1, "name": "chrome.exe", "cpu_pct": 34.0, "ram_gb": 6.2,
                   "io_write_bps": 0.0, "net_bps": 0.0}],
    }],
    "startup_items": None,
    "errors": [{"probe": "temperature", "reason": "unavailable on this platform"}],
}

FINDINGS = [
    Finding("memory_pressure", "critical", "RAM is 94% full and swap is rising.",
            "Close unused tabs or apps."),
    Finding("battery_saver", "info", "Battery saver is capping CPU speed.",
            "Plug in the laptop."),
]


def test_markdown_orders_findings_worst_first_and_states_read_only() -> None:
    text = report.to_markdown(SNAPSHOT, FINDINGS)
    assert text.index("CRITICAL") < text.index("INFO")
    assert "Read-only: nothing was changed." in text
    assert "RAM is 94% full" in text
    assert "| Memory in use | 94% |" in text
    assert "- temperature" in text


def test_markdown_shows_unknown_rather_than_guessing() -> None:
    text = report.to_markdown(SNAPSHOT, FINDINGS)
    assert "| CPU temperature | unknown |" in text


def test_html_is_self_contained_and_makes_no_network_requests() -> None:
    page = report.to_html(SNAPSHOT, FINDINGS)
    assert page.startswith("<!DOCTYPE html>")
    for remote in ("http://", "https://", "//cdn", "<script", "@import", "src="):
        assert remote not in page


def test_html_escapes_evidence_so_a_process_name_cannot_inject_markup() -> None:
    hostile = [Finding("runaway_process", "warning",
                       'A process named <img src=x onerror="alert(1)"> is busy.',
                       "Close it.")]
    page = report.to_html(SNAPSHOT, hostile)
    assert "<img src=x" not in page
    assert "&lt;img src=x" in page


def test_healthy_report_says_so_in_both_formats() -> None:
    assert "healthy" in report.to_markdown(SNAPSHOT, []).lower()
    assert "healthy" in report.to_html(SNAPSHOT, []).lower()


def test_json_payload_shape_is_documented_and_stable() -> None:
    data = json.loads(report.to_json(SNAPSHOT, FINDINGS, "AI says so."))
    assert data["payload_version"] == 2
    assert set(data) == {"payload_version", "whyslowpc_version", "generated_at",
                         "healthy", "findings", "evaluated_rules", "not_checked",
                         "observation_duration_s", "data_quality", "ai_diagnosis", "snapshot"}
    assert data["healthy"] is False
    assert data["findings"][0]["severity"] == "critical"
    assert data["ai_diagnosis"] == "AI says so."
    assert data["snapshot"]["samples"][0]["ram_pct"] == 94.0
    assert "C:" not in json.dumps(data)


def test_json_payload_marks_a_clean_machine_healthy() -> None:
    data = json.loads(report.to_json(SNAPSHOT, []))
    assert data["healthy"] is True
    assert data["findings"] == []
    assert data["ai_diagnosis"] is None


def test_reports_surface_scrubbed_not_checked_results_in_every_format() -> None:
    results = [RuleResult.not_checked(
        "disk_bottleneck", reason="no busy_time on /Users/alice/private",
        missing_metrics=("disk_busy_pct",),
    )]
    markdown = report.to_markdown(SNAPSHOT, [], results=results)
    page = report.to_html(SNAPSHOT, [], results=results)
    hostile = json.loads(json.dumps(SNAPSHOT))
    hostile["system_mount"] = "/Users/alice/private"
    hostile["samples"][0]["procs"] = [{
        "pid": 4242, "name": "/Users/alice/app --token secret", "cpu_pct": 1.0,
        "ram_gb": 1.0, "io_write_bps": 0.0, "net_bps": None,
    }]
    hostile["errors"] = [{"probe": "process_name:4242", "reason": "/Users/alice/private"}]
    data = report.payload(hostile, [], results=results)
    for rendered in (markdown, page):
        assert "What Could Not Be Checked on This Computer" in rendered
        assert "disk bottleneck" in rendered
        assert "/Users/alice/private" not in rendered
        assert "alice" not in rendered
    for private_detail in ("/Users/alice/private", "alice", "4242", "--token", "secret"):
        assert private_detail not in json.dumps(data)
    process = data["snapshot"]["samples"][0]["procs"][0]
    assert process["process_ref"] == "process-1"
    assert "pid" not in process
    assert data["snapshot"]["system_mount"] == "system"
    assert set(data["snapshot"]["errors"][0]) == {"probe"}
    assert data["healthy"] is False
    assert data["not_checked"] == [{
        "rule": "disk_bottleneck", "reason": "[private details removed]",
        "missing_metrics": ["disk_busy_pct"],
    }]


def test_json_process_references_stay_stable_without_exposing_pids() -> None:
    snapshot = json.loads(json.dumps(SNAPSHOT))
    snapshot["samples"].append(json.loads(json.dumps(snapshot["samples"][0])))
    snapshot["samples"][1]["procs"][0]["pid"] = 1
    data = report.payload(snapshot, [])
    refs = [sample["procs"][0]["process_ref"] for sample in data["snapshot"]["samples"]]
    assert refs == ["process-1", "process-1"]
    assert '"pid"' not in json.dumps(data["snapshot"])


def test_ai_section_appears_only_when_text_is_present() -> None:
    assert "AI explanation" not in report.to_markdown(SNAPSHOT, FINDINGS)
    assert "AI explanation" in report.to_markdown(SNAPSHOT, FINDINGS, "Because RAM is full.")
    assert "do not depend on it" in report.to_html(SNAPSHOT, FINDINGS, "Because RAM is full.")


def _patch_collect(monkeypatch) -> None:
    monkeypatch.setattr(cli, "_collect_scan_snapshot", lambda: SNAPSHOT)


def test_report_command_writes_each_format(monkeypatch, tmp_path: Path) -> None:
    _patch_collect(monkeypatch)
    runner = CliRunner()
    for fmt, suffix, marker in (("html", ".html", "<!DOCTYPE html>"),
                                ("markdown", ".md", "# Why is this PC slow?"),
                                ("json", ".json", '"payload_version"')):
        target = tmp_path / f"out{suffix}"
        result = runner.invoke(cli.app, ["report", "--format", fmt, "--output", str(target)])
        assert result.exit_code == 0, result.output
        assert marker in target.read_text(encoding="utf-8")


def test_report_rejects_an_unknown_format(monkeypatch) -> None:
    _patch_collect(monkeypatch)
    result = CliRunner().invoke(cli.app, ["report", "--format", "pdf"])
    assert result.exit_code == 2
    assert "html, markdown, or json" in result.stderr


def test_report_defaults_into_a_directory_given_as_output(monkeypatch, tmp_path: Path) -> None:
    _patch_collect(monkeypatch)
    result = CliRunner().invoke(cli.app, ["report", "--output", str(tmp_path)])
    assert result.exit_code == 0
    assert (tmp_path / "whyslowpc-report.html").exists()


def test_report_explains_an_unwritable_destination_without_a_traceback(monkeypatch, tmp_path: Path) -> None:
    _patch_collect(monkeypatch)
    missing = tmp_path / "no-such-dir" / "out.html"
    result = CliRunner().invoke(cli.app, ["report", "--output", str(missing)])
    assert result.exit_code == 1
    assert "Could not save the report" in result.stderr
    assert "Traceback" not in result.output


def test_report_saves_local_findings_when_ai_is_unavailable(monkeypatch, tmp_path: Path) -> None:
    _patch_collect(monkeypatch)
    import whyslowpc.ai.commands as ai_commands
    from whyslowpc.ai.base import ProviderUnavailable

    def unavailable(*args: object, **kwargs: object) -> str:
        raise ProviderUnavailable("Claude is unreachable.")

    monkeypatch.setattr(ai_commands, "diagnose_for_report", unavailable)
    target = tmp_path / "out.md"
    result = CliRunner().invoke(cli.app, ["report", "--ai", "--format", "markdown",
                                          "--output", str(target)])
    assert result.exit_code == 0
    assert "Claude is unreachable." in result.output
    text = target.read_text(encoding="utf-8")
    # The command runs the real rule engine; battery saver fires on this snapshot.
    assert "Battery saver" in text
    assert "**What to try:**" in text
    assert "AI explanation" not in text


def test_output_extension_picks_the_format_unless_format_is_explicit(monkeypatch, tmp_path: Path) -> None:
    """`report -o notes.md` must not quietly contain HTML."""
    _patch_collect(monkeypatch)
    runner = CliRunner()
    inferred = tmp_path / "notes.md"
    assert runner.invoke(cli.app, ["report", "--output", str(inferred)]).exit_code == 0
    assert inferred.read_text(encoding="utf-8").startswith("# Why is this PC slow?")

    explicit = tmp_path / "forced.md"
    assert runner.invoke(cli.app, ["report", "--format", "html",
                                   "--output", str(explicit)]).exit_code == 0
    assert explicit.read_text(encoding="utf-8").startswith("<!DOCTYPE html>")


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Apple M2", "Apple M2"),
        (
            "Intel(R) Core(TM) i7-8559U CPU @ 2.70GHz",
            "Intel(R) Core(TM) i7-8559U CPU @ 2.70GHz",
        ),
        ("Mac14,7", "Mac14,7"),
        (
            "AMD Ryzen 9 5900X 12-Core Processor with Extended Label Over Sixty Chars",
            "AMD Ryzen 9 5900X 12-Core Processor with Extended Label Over Sixty Chars",
        ),
        ("A" * 95, "A" * 80),
        (
            "\x1b[31mIntel(R) Core(TM) i7-8559U\x00\x07\u202e CPU\t@\n2.70GHz\x1b[0m",
            "Intel(R) Core(TM) i7-8559U CPU @ 2.70GHz",
        ),
        ("\x1b[2J\x1b[H", "unknown"),
        ("/Users/alice/cpu", "unknown"),
        (r"C:\Users\alice\cpu", "unknown"),
        ("Intel --token secret", "unknown"),
        ("<img src=x onerror=alert(1)>", "unknown"),
        ("", "unknown"),
        (None, "unknown"),
        (123, "unknown"),
    ],
)
def test_cpu_model_boundary_contract_agrees_across_all_outputs(
    raw: object, expected: str,
) -> None:
    snapshot = json.loads(json.dumps(SNAPSHOT))
    snapshot["cpu_model"] = raw

    rendered_json = report.to_json(snapshot, [])
    rendered_md = report.to_markdown(snapshot, [])
    rendered_html = report.to_html(snapshot, [])
    ai_summary = compact_summary(snapshot, [])
    ai_prompt = build_prompt(snapshot, [])

    assert safe_cpu_model(raw) == expected
    assert json.loads(rendered_json)["snapshot"]["cpu_model"] == expected
    assert [line for line in rendered_md.splitlines() if line.startswith("| CPU |")] == [
        f"| CPU | {expected} |"
    ]
    assert f"<tr><th>CPU</th><td>{expected}</td></tr>" in rendered_html
    assert ai_summary["cpu"]["model"] == expected
    assert f'"model":"{expected}"' in ai_prompt

    for output in (rendered_json, rendered_md, rendered_html, ai_prompt):
        for forbidden in ("\x1b", "\x00", "\x07", "\u202e", "/Users/alice", "src=x", "--token"):
            assert forbidden not in output


def test_public_json_preserves_intel_apple_m2_and_hw_model_fallback() -> None:
    for model in ("Apple M2", "Intel(R) Core(TM) i7-8559U CPU @ 2.70GHz", "Mac14,7"):
        snapshot = json.loads(json.dumps(SNAPSHOT))
        snapshot["cpu_model"] = model
        assert report.payload(snapshot, [])["snapshot"]["cpu_model"] == model
