"""History and Diagnostics UI contracts that must hold without a live TTY."""

from __future__ import annotations

from whyslowpc.core.evidence import Finding
from whyslowpc.core.rules import RuleResult
from whyslowpc.store import FindingCount, MinuteRecord
from whyslowpc.ui import render
from whyslowpc.ui.diagnostics import finding_rows
from whyslowpc.ui.history import HistoryPanel, render_records
from whyslowpc.ui.model import build_view
from whyslowpc.ui.theme import build_console


def _plain(renderable) -> str:
    console = build_console(force_terminal=False, width=120)
    with console.capture() as captured:
        console.print(renderable)
    return captured.get()


def test_diagnostic_detail_explains_uncertainty_without_inventing_a_score() -> None:
    view = build_view({"samples": [], "errors": []}, [
        RuleResult.detected(
            "memory_pressure",
            Finding("memory_pressure", "warning", "RAM remained high", "Close unused apps"),
        ),
    ])
    _, _, fields = finding_rows(view)[0]
    detail = dict(fields)

    assert "Confidence" in detail
    assert "numeric confidence" in detail["Confidence"]
    assert "would raise it" in detail["Confidence"]
    assert "Potential cause" in detail
    assert "not established" in detail["Potential cause"]
    rendered = _plain(render.finding_detail(view))
    assert "Longer observation and corroborating" in rendered


def test_history_preserves_metric_and_timestamp_gaps_instead_of_zeroing_them() -> None:
    records = [
        MinuteRecord(1_700_000_000, 1, cpu_pct=31.0, ram_pct=52.0, swap_used_gb=1.2),
        MinuteRecord(1_700_000_060, 1, cpu_pct=None, ram_pct=54.0, swap_used_gb=1.2),
        # A missing minute is distinct from a row with an unmeasured CPU.
        MinuteRecord(1_700_000_180, 1, cpu_pct=42.0, ram_pct=56.0, swap_used_gb=1.4),
    ]
    text = _plain(render_records(records, {}))

    assert "WINDOW:" in text
    assert "1 missing minute" in text
    assert "CPU  [range 31.0–42.0 %]" in text
    assert "low 31.0 % · high 42.0 % · 1 missing" in text
    assert "· = missing" in text


def test_history_never_draws_a_disk_chart_from_absent_disk_measurements() -> None:
    records = [
        MinuteRecord(1_700_000_000, 1, cpu_pct=31.0, ram_pct=52.0, swap_used_gb=1.2),
        MinuteRecord(1_700_000_060, 1, cpu_pct=42.0, ram_pct=54.0, swap_used_gb=1.3),
    ]
    text = _plain(render_records(records, {}))

    assert "DISK ACTIVITY" in text
    assert "NOT CHECKED — no recorded measurement; graph unavailable." in text
    assert "DISK ACTIVITY  [range" not in text


def test_history_timeline_uses_stored_causes_not_live_evidence() -> None:
    records = [MinuteRecord(1_700_000_000, 1, cpu_pct=31.0, ram_pct=52.0)]
    text = _plain(render_records(records, {
        1_700_000_000: [FindingCount("memory_pressure", "warning", 2)],
    }))

    assert "ALERT / EVENT TIMELINE" in text
    assert "WARNING  memory pressure (2 times)" in text


def test_history_panel_does_not_reopen_the_store_on_every_dashboard_paint() -> None:
    calls: list[str] = []
    moments = iter((0.0, 2.0, 59.9, 60.0))
    panel = HistoryPanel(
        clock=lambda: next(moments),
        load=lambda: calls.append("read") or "history",
    )

    assert panel.render() == panel.render() == panel.render() == "history"
    assert calls == ["read"]
    assert panel.render() == "history"
    assert calls == ["read", "read"]
