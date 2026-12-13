"""History summaries are aggregate-only, deterministic, and safe to export."""

from __future__ import annotations

import json
from dataclasses import asdict
from datetime import datetime, timezone

import pytest

from whyslowpc.ai.history_summary import (
    _METRIC_UNITS,
    MIN_RECORDS_FOR_TREND,
    HistorySummary,
    summarize_history,
)
from whyslowpc.core.evidence import Finding
from whyslowpc.store import METRICS, MINUTE, HistoryStore, UnavailableCode

NOW = 1_800_000_000  # 2027-01-15T08:00:00Z; fixed, never the host clock.


def _stamp(epoch: int) -> str:
    return datetime.fromtimestamp(epoch, tz=timezone.utc).isoformat()


def _snapshot(epoch: int, **metrics: float) -> dict:
    return {"samples": [{"t": _stamp(epoch), **metrics}]}


def _store(
    tmp_path, rows: list[tuple[int, dict[str, float], list[Finding]]], *, retention_days: int = 7,
) -> HistoryStore:
    store = HistoryStore(tmp_path / "history.sqlite3", retention_days=retention_days, clock=lambda: NOW)
    for stamp, metrics, findings in rows:
        store.record(_snapshot(stamp, **metrics), findings)
    store.flush(now=NOW)
    return store


def _hour_rows(values: list[dict[str, float]], *, findings_at: dict[int, list[Finding]] | None = None):
    start = NOW - 60 * MINUTE
    findings_at = findings_at or {}
    return [
        (start + index * MINUTE, metrics, findings_at.get(index, []))
        for index, metrics in enumerate(values)
    ]


def _summary(store: HistoryStore, label="last_hour") -> HistorySummary:
    return summarize_history(store, range_label=label, now=NOW)


def _metric(summary: HistorySummary, name: str):
    return next(metric for metric in summary.metrics if metric.metric == name)


def test_brief_spike_keeps_the_range_and_recorded_episode_separate(tmp_path):
    values = [{"cpu_pct": 20.0, "ram_pct": 50.0} for _ in range(60)]
    values[30]["cpu_pct"] = 99.0
    alert = Finding("memory_pressure", "critical", "ignored", "ignored")
    store = _store(tmp_path, _hour_rows(values, findings_at={30: [alert]}))
    try:
        summary = _summary(store)
    finally:
        store.close()

    cpu = _metric(summary, "cpu_pct")
    assert summary.availability == "populated"
    assert (summary.range_minutes, summary.record_count, summary.observed_minutes) == (60, 60, 60)
    assert (cpu.min, cpu.max) == (20.0, 99.0)
    assert summary.episodes[0].cause == "memory_pressure"
    assert summary.episodes[0].started_minutes_ago == 30
    assert summary.episode_coverage == "recorded_findings_only"


def test_sustained_high_cpu_is_measured_without_claiming_an_unseen_cause(tmp_path):
    store = _store(tmp_path, _hour_rows([{"cpu_pct": 92.0} for _ in range(60)]))
    try:
        summary = _summary(store)
    finally:
        store.close()

    cpu = _metric(summary, "cpu_pct")
    assert summary.availability == "populated"
    assert (cpu.min, cpu.max, cpu.mean, cpu.direction) == (92.0, 92.0, 92.0, "flat")
    assert summary.episodes == ()
    assert summary.episode_coverage == "recorded_findings_only"


def test_rising_ram_and_swap_ship_the_half_means_that_support_the_direction(tmp_path):
    values = [
        {"cpu_pct": 30.0, "ram_pct": 50.0, "swap_used_gb": 0.5}
        if index < 30 else {"cpu_pct": 30.0, "ram_pct": 80.0, "swap_used_gb": 3.5}
        for index in range(60)
    ]
    store = _store(tmp_path, _hour_rows(values))
    try:
        summary = _summary(store)
    finally:
        store.close()

    ram = _metric(summary, "ram_pct")
    swap = _metric(summary, "swap_used_gb")
    assert (ram.first_half_mean, ram.second_half_mean, ram.direction) == (50.0, 80.0, "rising")
    assert (swap.first_half_mean, swap.second_half_mean, swap.direction) == (0.5, 3.5, "rising")
    assert _metric(summary, "disk_busy_pct").state == "not_measured"
    assert "disk_busy_pct" in summary.never_measured


def test_recovery_is_a_falling_direction_with_both_halves_visible(tmp_path):
    values = [
        {"cpu_pct": 90.0} if index < 30 else {"cpu_pct": 20.0}
        for index in range(60)
    ]
    store = _store(tmp_path, _hour_rows(values))
    try:
        summary = _summary(store)
    finally:
        store.close()

    cpu = _metric(summary, "cpu_pct")
    assert (cpu.first_half_mean, cpu.second_half_mean, cpu.direction) == (90.0, 20.0, "falling")


def test_recent_dense_history_splits_trends_over_its_observed_span(tmp_path):
    """A sufficient recent run still supports a direction in a wider range."""
    start = NOW - 300 * MINUTE
    rows = [
        (start + index * MINUTE, {"ram_pct": 40.0 + 0.15 * index}, [])
        for index in range(300)
    ]
    store = _store(tmp_path, rows)
    try:
        summary = _summary(store, "last_24_hours")
    finally:
        store.close()

    ram = _metric(summary, "ram_pct")
    assert (summary.availability, summary.sufficient_for_trend, summary.coverage_pct) == (
        "populated", True, 20.83,
    )
    assert ram.first_half_mean is not None and 51.0 < ram.first_half_mean < 52.0
    assert ram.second_half_mean is not None and 73.0 < ram.second_half_mean < 74.0
    assert ram.first_half_mean < ram.second_half_mean
    assert ram.direction == "rising"


def test_gaps_are_explicit_not_averaged_into_a_healthy_line(tmp_path):
    start = NOW - 6 * 60 * MINUTE
    rows = [
        (start + index * MINUTE, {"cpu_pct": 50.0}, [])
        for index in range(30)
    ] + [
        (start + index * MINUTE, {"cpu_pct": 50.0}, [])
        for index in range(330, 360)
    ]
    store = _store(tmp_path, rows)
    try:
        summary = _summary(store, "last_6_hours")
    finally:
        store.close()

    assert summary.availability == "sparse"
    assert summary.insufficiency_reason == "coverage_too_low"
    assert [(gap.starts_minutes_ago, gap.minutes) for gap in summary.gaps] == [(330, 300)]
    assert summary.spanned_minutes == 359


def test_empty_history_is_not_a_clean_bill_of_health(tmp_path):
    store = _store(tmp_path, [])
    try:
        summary = _summary(store, "last_24_hours")
    finally:
        store.close()

    assert summary.availability == "empty"
    assert summary.insufficiency_reason == "no_records"
    assert not summary.sufficient_for_trend
    assert summary.never_measured == ("cpu_pct", "ram_pct", "disk_busy_pct", "swap_used_gb", "temp_c")


def test_sparse_history_reports_too_few_records_even_when_the_metric_is_real(tmp_path):
    values = [{"cpu_pct": 0.0, "ram_pct": 40.0} for _ in range(9)]
    store = _store(tmp_path, _hour_rows(values))
    try:
        summary = _summary(store)
    finally:
        store.close()

    cpu = _metric(summary, "cpu_pct")
    assert summary.availability == "sparse"
    assert summary.insufficiency_reason == "too_few_records"
    assert (cpu.state, cpu.minutes_measured, cpu.mean) == ("measured", 9, 0.0)


def test_sufficiency_requires_a_long_enough_window_after_record_count_is_met(tmp_path):
    values = [{"cpu_pct": 50.0} for _ in range(MIN_RECORDS_FOR_TREND)]
    store = _store(tmp_path, _hour_rows(values))
    try:
        summary = _summary(store)
    finally:
        store.close()

    assert summary.availability == "sparse"
    assert summary.insufficiency_reason == "window_too_short"
    assert summary.spanned_minutes == MIN_RECORDS_FOR_TREND - 1


@pytest.mark.parametrize("code", [
    "database_could_not_be_opened",
    "database_could_not_be_prepared",
    "database_could_not_be_read",
    "database_could_not_be_written",
    "database_schema_is_newer_than_this_build",
])
def test_unavailable_history_uses_only_the_fixed_store_code(tmp_path, code: UnavailableCode):
    store = _store(tmp_path, [])
    try:
        store._disable("/Users/alice@example.test/private\\history.sqlite3 exploded", code)
        summary = _summary(store)
    finally:
        store.close()

    assert summary.availability == "unavailable"
    assert summary.unavailable_reason == code
    assert summary.insufficiency_reason == "history_unavailable"


def test_serialized_summary_excludes_hostile_paths_and_non_allowlisted_episode_data(tmp_path):
    secret_path = tmp_path / "alice@example.test" / "history.sqlite3"
    secret_path.parent.mkdir(parents=True, exist_ok=True)
    store = HistoryStore(secret_path, clock=lambda: NOW)
    safe = Finding("memory_pressure", "critical", "ignored", "ignored")
    hostile = Finding("/Users/alice@example.test/process-name", "warning", "ignored", "ignored")
    store.record(_snapshot(NOW - MINUTE, cpu_pct=95.0, ram_pct=97.0), [safe, hostile])
    store.flush(now=NOW)
    store._disable(f"{secret_path} cannot be read for user alice@example.test",
                   "database_could_not_be_read")
    try:
        serialized = json.dumps(asdict(_summary(store)), sort_keys=True)
    finally:
        store.close()

    for forbidden in ("/", "\\", "@", "alice", "example", "private", "process-name", "cannot be read"):
        assert forbidden not in serialized
    assert "database_could_not_be_read" in serialized


def test_recorded_episodes_use_the_rule_allowlist_not_storage_text(tmp_path):
    secret = "/Users/alice@example.test/process-name"
    safe = Finding("memory_pressure", "critical", "ignored", "ignored")
    hostile = Finding(secret, "warning", "ignored", "ignored")
    store = _store(tmp_path, _hour_rows([
        {"cpu_pct": 95.0, "ram_pct": 97.0} if index == 30 else {"cpu_pct": 20.0}
        for index in range(60)
    ], findings_at={30: [safe, hostile]}))
    try:
        summary = _summary(store)
        serialized = json.dumps(asdict(summary), sort_keys=True)
    finally:
        store.close()

    assert "memory_pressure" in serialized
    assert summary.unclassified_episodes == 1
    for forbidden in ("/", "\\", "@", "alice", "example", "process-name", "minute_utc"):
        assert forbidden not in serialized


def test_unknown_only_episode_stays_visible_as_unclassified_not_calm_history(tmp_path):
    unknown_cause = "gpu_saturation"
    unknown = Finding(unknown_cause, "critical", "ignored", "ignored")
    store = _store(tmp_path, _hour_rows([
        {"cpu_pct": 20.0} for _ in range(60)
    ], findings_at={30: [unknown]}))
    try:
        summary = _summary(store)
        serialized = json.dumps(asdict(summary), sort_keys=True)
    finally:
        store.close()

    assert summary.availability == "populated"
    assert summary.episodes == ()
    assert summary.unclassified_episodes == 1
    assert summary.episode_coverage == "recorded_findings_only"
    assert summary.coverage_pct == 100.0
    assert unknown_cause not in serialized


def test_overlapping_episode_keeps_its_true_start_across_selected_ranges(tmp_path):
    finding = Finding("memory_pressure", "critical", "ignored", "ignored")
    start = NOW - 40 * 60 * MINUTE
    rows = [
        (start + index * MINUTE, {"cpu_pct": 95.0, "ram_pct": 97.0}, [finding])
        for index in range(40 * 60)
    ]
    store = _store(tmp_path, rows)
    try:
        hour = _summary(store, "last_hour")
        week = _summary(store, "last_7_days")
    finally:
        store.close()

    assert hour.episodes[0].started_minutes_ago == 40 * 60
    assert week.episodes[0].started_minutes_ago == 40 * 60
    assert not hour.episodes[0].start_is_lower_bound
    assert not week.episodes[0].start_is_lower_bound


def test_episode_at_retention_edge_marks_its_start_as_a_lower_bound(tmp_path):
    finding = Finding("memory_pressure", "critical", "ignored", "ignored")
    start = NOW - 24 * 60 * MINUTE
    rows = [
        (start + index * 2 * MINUTE, {"cpu_pct": 95.0, "ram_pct": 97.0}, [finding])
        for index in range(12 * 60)
    ]
    store = _store(tmp_path, rows, retention_days=1)
    try:
        summary = _summary(store, "last_24_hours")
    finally:
        store.close()

    assert summary.episodes[0].started_minutes_ago == 24 * 60
    assert summary.episodes[0].start_is_lower_bound


def test_metric_units_cover_every_retained_metric() -> None:
    assert set(_METRIC_UNITS) == set(METRICS)
