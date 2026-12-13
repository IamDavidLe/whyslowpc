"""A typed allowlist summary of retained history for an explicit AI request.

This module reads only aggregate minute records and fixed store error codes.
It never copies the store's user-facing unavailable reason: that text can
include the local database path.  The summary deliberately records detected
episodes only; history does not retain past rule coverage or not-checked
outcomes, so an empty episode list cannot mean every rule was evaluated.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Literal, cast

from whyslowpc.store import METRICS, MINUTE, Episode, HistoryStore, MinuteRecord, UnavailableCode

RangeLabel = Literal["last_hour", "last_6_hours", "last_24_hours", "last_3_days", "last_7_days"]
Availability = Literal["unavailable", "empty", "sparse", "populated"]
UnavailableReason = UnavailableCode
MetricId = Literal["cpu_pct", "ram_pct", "swap_used_gb", "disk_busy_pct", "temp_c"]
Unit = Literal["percent", "gigabytes", "celsius"]
MetricState = Literal["measured", "not_measured"]
Direction = Literal["rising", "falling", "flat", "indeterminate"]
Severity = Literal["info", "warning", "critical"]
RuleId = Literal[
    "runaway_process", "memory_pressure", "disk_bottleneck", "low_disk_space",
    "thermal_throttling", "startup_overload", "battery_saver", "long_uptime", "network_hog",
]
CollectionMode = Literal["scan_only", "continuous"]
EpisodeCoverage = Literal["recorded_findings_only"]
InsufficiencyReason = Literal[
    "history_unavailable", "no_records", "too_few_records", "window_too_short", "coverage_too_low",
]

# A trend needs enough independent minute records, time between the first and
# last observation, and reasonable coverage of the requested period.  These
# constants make that policy reviewable instead of encoding it in conditionals.
MIN_RECORDS_FOR_TREND = 30
MIN_SPANNED_MINUTES_FOR_TREND = 30
MIN_COVERAGE_PCT_FOR_TREND = 20.0
_DIRECTION_EPSILON = 0.01

_RANGE_MINUTES: dict[RangeLabel, int] = {
    "last_hour": 60,
    "last_6_hours": 6 * 60,
    "last_24_hours": 24 * 60,
    "last_3_days": 3 * 24 * 60,
    "last_7_days": 7 * 24 * 60,
}
_METRIC_UNITS: dict[MetricId, Unit] = {
    "cpu_pct": "percent",
    "ram_pct": "percent",
    "swap_used_gb": "gigabytes",
    "disk_busy_pct": "percent",
    "temp_c": "celsius",
}
_RULE_IDS: tuple[RuleId, ...] = (
    "runaway_process", "memory_pressure", "disk_bottleneck", "low_disk_space",
    "thermal_throttling", "startup_overload", "battery_saver", "long_uptime", "network_hog",
)
_SEVERITIES: tuple[Severity, ...] = ("info", "warning", "critical")


@dataclass(frozen=True)
class MetricTrend:
    metric: MetricId
    unit: Unit
    state: MetricState
    minutes_measured: int
    coverage_pct: float | None
    min: float | None
    max: float | None
    mean: float | None
    first_half_mean: float | None
    second_half_mean: float | None
    direction: Direction


@dataclass(frozen=True)
class Gap:
    starts_minutes_ago: int
    minutes: int


@dataclass(frozen=True)
class EpisodeSummary:
    cause: RuleId
    severity: Severity
    started_minutes_ago: int
    start_is_lower_bound: bool
    ended_minutes_ago: int
    minutes: int
    peak_cpu_pct: float | None
    peak_ram_pct: float | None


@dataclass(frozen=True)
class HistorySummary:
    availability: Availability
    unavailable_reason: UnavailableReason | None
    range_label: RangeLabel
    range_minutes: int
    record_count: int
    # One stored row represents one observed minute. Keep both names because
    # callers need a count and a duration with explicit minute units.
    observed_minutes: int
    coverage_pct: float
    oldest_record_minutes_ago: int | None
    newest_record_minutes_ago: int | None
    spanned_minutes: int
    gaps: tuple[Gap, ...]
    retention_days: int
    collection_mode: CollectionMode
    sufficient_for_trend: bool
    insufficiency_reason: InsufficiencyReason | None
    metrics: tuple[MetricTrend, ...]
    episodes: tuple[EpisodeSummary, ...]
    unclassified_episodes: int
    never_measured: tuple[MetricId, ...]
    episode_coverage: EpisodeCoverage


def summarize_history(
    store: HistoryStore, *, range_label: RangeLabel, now: float,
) -> HistorySummary:
    """Return an aggregate-only summary for one selected history range.

    ``now`` is injected to keep summaries deterministic.  Minute rows describe
    completed minute buckets, so the currently open bucket is excluded.
    """
    range_minutes = _RANGE_MINUTES[range_label]
    range_days = max(1, math.ceil(range_minutes / (24 * 60)))
    end = int(now) // MINUTE * MINUTE
    start = end - range_minutes * MINUTE
    if not store.available:
        return _summary(
            availability="unavailable",
            unavailable_reason=store.unavailable_code,
            range_label=range_label,
            range_minutes=range_minutes,
            retention_days=store.retention_days,
            insufficiency_reason="history_unavailable",
        )

    all_records = store.minutes(days=range_days, now=now)
    if not store.available:
        return _summary(
            availability="unavailable",
            unavailable_reason=store.unavailable_code,
            range_label=range_label,
            range_minutes=range_minutes,
            retention_days=store.retention_days,
            insufficiency_reason="history_unavailable",
        )
    records = [
        record for record in all_records
        if start <= record.minute_utc < end
    ]
    if not records:
        return _summary(
            availability="empty",
            unavailable_reason=None,
            range_label=range_label,
            range_minutes=range_minutes,
            retention_days=store.retention_days,
            insufficiency_reason="no_records",
        )

    records.sort(key=lambda record: record.minute_utc)
    trends = tuple(_metric_trend(metric, records) for metric in METRICS)
    never_measured = tuple(trend.metric for trend in trends if trend.state == "not_measured")
    record_count = len(records)
    coverage_pct = _percent(record_count, range_minutes)
    spanned_minutes = max(0, (records[-1].minute_utc - records[0].minute_utc) // MINUTE)
    enough, insufficiency = _sufficient(record_count, spanned_minutes, coverage_pct)
    availability: Availability = "populated" if enough else "sparse"
    retained_start = end - store.retention_days * 24 * 60 * MINUTE
    episodes, unclassified_episodes = _episodes(
        store, start=start, end=end, retained_start=retained_start, now=now,
    )
    if not store.available:
        return _summary(
            availability="unavailable",
            unavailable_reason=store.unavailable_code,
            range_label=range_label,
            range_minutes=range_minutes,
            retention_days=store.retention_days,
            insufficiency_reason="history_unavailable",
        )
    return HistorySummary(
        availability=availability,
        unavailable_reason=None,
        range_label=range_label,
        range_minutes=range_minutes,
        record_count=record_count,
        observed_minutes=record_count,
        coverage_pct=coverage_pct,
        oldest_record_minutes_ago=_minutes_ago(now, records[0].minute_utc),
        newest_record_minutes_ago=_minutes_ago(now, records[-1].minute_utc),
        spanned_minutes=spanned_minutes,
        gaps=_gaps(records, start=start, end=end, now=now),
        retention_days=store.retention_days,
        collection_mode="scan_only",
        sufficient_for_trend=enough,
        insufficiency_reason=insufficiency,
        metrics=trends,
        episodes=episodes,
        unclassified_episodes=unclassified_episodes,
        never_measured=never_measured,
        # Store only fires. It retains neither a past rule evaluation matrix
        # nor the rules that were not checked, so absence is never all-clear.
        episode_coverage="recorded_findings_only",
    )


def _summary(
    *,
    availability: Availability,
    unavailable_reason: UnavailableReason | None,
    range_label: RangeLabel,
    range_minutes: int,
    retention_days: int,
    insufficiency_reason: InsufficiencyReason,
) -> HistorySummary:
    trends = tuple(_unmeasured_trend(cast(MetricId, metric)) for metric in METRICS)
    return HistorySummary(
        availability=availability,
        unavailable_reason=unavailable_reason,
        range_label=range_label,
        range_minutes=range_minutes,
        record_count=0,
        observed_minutes=0,
        coverage_pct=0.0,
        oldest_record_minutes_ago=None,
        newest_record_minutes_ago=None,
        spanned_minutes=0,
        gaps=(),
        retention_days=retention_days,
        collection_mode="scan_only",
        sufficient_for_trend=False,
        insufficiency_reason=insufficiency_reason,
        metrics=trends,
        episodes=(),
        unclassified_episodes=0,
        never_measured=tuple(trend.metric for trend in trends),
        episode_coverage="recorded_findings_only",
    )


def _metric_trend(metric: str, records: list[MinuteRecord]) -> MetricTrend:
    metric_id = cast(MetricId, metric)
    values = [value for record in records if (value := _number(getattr(record, metric))) is not None]
    if not values:
        return _unmeasured_trend(metric_id)
    # Split the observed span, not the requested range. A user can have enough
    # dense recent history to establish a direction even when it occupies only
    # one half of a wider requested window; coverage and gaps preserve that
    # limitation separately.
    midpoint = records[0].minute_utc + (records[-1].minute_utc - records[0].minute_utc) / 2
    first = [value for record in records if record.minute_utc < midpoint
             if (value := _number(getattr(record, metric))) is not None]
    second = [value for record in records if record.minute_utc >= midpoint
              if (value := _number(getattr(record, metric))) is not None]
    first_mean = _mean(first)
    second_mean = _mean(second)
    return MetricTrend(
        metric=metric_id,
        unit=_METRIC_UNITS[metric_id],
        state="measured",
        minutes_measured=len(values),
        coverage_pct=_percent(len(values), len(records)),
        min=round(min(values), 2),
        max=round(max(values), 2),
        mean=_mean(values),
        first_half_mean=first_mean,
        second_half_mean=second_mean,
        direction=_direction(first_mean, second_mean),
    )


def _unmeasured_trend(metric: MetricId) -> MetricTrend:
    return MetricTrend(
        metric=metric,
        unit=_METRIC_UNITS[metric],
        state="not_measured",
        minutes_measured=0,
        coverage_pct=None,
        min=None,
        max=None,
        mean=None,
        first_half_mean=None,
        second_half_mean=None,
        direction="indeterminate",
    )


def _episodes(
    store: HistoryStore, *, start: int, end: int, retained_start: int, now: float,
) -> tuple[tuple[EpisodeSummary, ...], int]:
    summaries: list[EpisodeSummary] = []
    unclassified = 0
    # Episodes need the whole retained window: a selected range can overlap a
    # run that began earlier, and clipping the query would invent a later
    # start. Minute records stay range-bounded above because they are much
    # more numerous and only feed aggregate trend calculations.
    for episode in store.episodes(days=store.retention_days, now=now):
        if episode.end_utc < start or episode.start_utc >= end:
            continue
        rule = _rule_id(episode.cause)
        severity = _severity(episode.severity)
        if rule is None or severity is None:
            unclassified += 1
            continue
        summaries.append(_episode_summary(
            episode, rule, severity, now,
            start_is_lower_bound=episode.start_utc <= retained_start,
        ))
    return tuple(summaries), unclassified


def _episode_summary(
    episode: Episode, cause: RuleId, severity: Severity, now: float, *, start_is_lower_bound: bool,
) -> EpisodeSummary:
    return EpisodeSummary(
        cause=cause,
        severity=severity,
        started_minutes_ago=_minutes_ago(now, episode.start_utc),
        start_is_lower_bound=start_is_lower_bound,
        ended_minutes_ago=_minutes_ago(now, episode.end_utc),
        minutes=episode.minutes,
        peak_cpu_pct=_number(episode.peak_cpu_pct),
        peak_ram_pct=_number(episode.peak_ram_pct),
    )


def _gaps(records: list[MinuteRecord], *, start: int, end: int, now: float) -> tuple[Gap, ...]:
    gaps: list[Gap] = []
    cursor = start
    for record in records:
        if record.minute_utc > cursor:
            gaps.append(Gap(
                starts_minutes_ago=_minutes_ago(now, cursor),
                minutes=(record.minute_utc - cursor) // MINUTE,
            ))
        cursor = record.minute_utc + MINUTE
    if cursor < end:
        gaps.append(Gap(
            starts_minutes_ago=_minutes_ago(now, cursor),
            minutes=(end - cursor) // MINUTE,
        ))
    return tuple(gap for gap in gaps if gap.minutes > 0)


def _sufficient(record_count: int, spanned_minutes: int, coverage_pct: float) -> tuple[bool, InsufficiencyReason | None]:
    if record_count < MIN_RECORDS_FOR_TREND:
        return False, "too_few_records"
    if spanned_minutes < MIN_SPANNED_MINUTES_FOR_TREND:
        return False, "window_too_short"
    if coverage_pct < MIN_COVERAGE_PCT_FOR_TREND:
        return False, "coverage_too_low"
    return True, None


def _direction(first: float | None, second: float | None) -> Direction:
    if first is None or second is None:
        return "indeterminate"
    difference = second - first
    if abs(difference) <= _DIRECTION_EPSILON:
        return "flat"
    return "rising" if difference > 0 else "falling"


def _number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    result = float(value)
    return round(result, 2) if math.isfinite(result) else None


def _mean(values: list[float]) -> float | None:
    return round(sum(values) / len(values), 2) if values else None


def _percent(part: int, total: int) -> float:
    return round(100 * part / total, 2) if total else 0.0


def _minutes_ago(now: float, stamp: int) -> int:
    return max(0, int((now - stamp) // MINUTE))


def _rule_id(value: str) -> RuleId | None:
    return cast(RuleId, value) if value in _RULE_IDS else None


def _severity(value: str) -> Severity | None:
    return cast(Severity, value) if value in _SEVERITIES else None
