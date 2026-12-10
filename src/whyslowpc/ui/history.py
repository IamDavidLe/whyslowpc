"""Truthful history rendering for the dashboard.

The store preserves ``None`` for metrics which were not measured.  This
renderer deliberately preserves that distinction: a dot is a gap, never a
zero, and a metric with no values gets no invented chart.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from datetime import datetime, timezone
from itertools import pairwise
from time import monotonic
from typing import Literal

from rich.console import Group, RenderableType
from rich.text import Text

from whyslowpc.store import FindingCount, HistoryStore, MinuteRecord
from whyslowpc.ui.theme import STYLE, style_for

_SPARK = "▁▂▃▄▅▆▇█"
_MAX_POINTS = 48
_REFRESH_S = 60.0
MetricName = Literal["cpu_pct", "ram_pct", "swap_used_gb", "disk_busy_pct"]


class HistoryPanel:
    """Cache a rendered minute history between its meaningful update points.

    The dashboard redraws every two seconds, while the store's retention unit
    is one minute. Reopening the SQLite store for every paint would repeatedly
    invoke its maintenance path without discovering a new minute, so this
    cache makes UI redraws read-only and cheap.
    """

    def __init__(
        self,
        *,
        refresh_s: float = _REFRESH_S,
        clock: Callable[[], float] = monotonic,
        load: Callable[[], RenderableType] | None = None,
    ) -> None:
        self._refresh_s = refresh_s
        self._clock = clock
        self._load = load or render_history
        self._next_refresh = 0.0
        self._rendered: RenderableType | None = None

    def render(self) -> RenderableType:
        now = self._clock()
        if self._rendered is None or now >= self._next_refresh:
            self._rendered = self._load()
            self._next_refresh = now + self._refresh_s
        return self._rendered


def render_history(*, days: int = 1) -> RenderableType:
    """Read the bounded minute store and render its most recent window."""
    with HistoryStore() as store:
        if not store.available:
            # Store errors can include a local path. The dashboard needs only
            # the state, not the implementation detail.
            return Group(
                Text("HISTORY", style=STYLE["heading"]),
                Text("History is not available on this computer.", style=style_for("not_checked")),
            )
        return render_records(store.minutes(days=days), store.findings(days=days), days=days)


def render_records(
    records: Sequence[MinuteRecord],
    findings: Mapping[int, Sequence[FindingCount]],
    *,
    days: int = 1,
) -> RenderableType:
    """Render supplied store data; public and pure so it can be tested safely."""
    title = Text("HISTORY", style=STYLE["heading"])
    if not records:
        return Group(
            title,
            Text(
                f"WINDOW: last {days} day" + ("" if days == 1 else "s")
                + " · no recorded measurements yet",
                style=STYLE["muted"],
            ),
            Text("No history is not evidence of a healthy computer.", style=style_for("not_checked")),
        )

    window = _window_label(records)
    blocks: list[RenderableType] = [title, Text(window, style=STYLE["muted"])]
    blocks.extend(_chart(records, "cpu_pct", "CPU", "%"))
    blocks.extend(_chart(records, "ram_pct", "RAM", "%"))
    blocks.extend(_chart(records, "swap_used_gb", "SWAP USED", "GB"))
    blocks.extend(_chart(records, "disk_busy_pct", "DISK ACTIVITY", "%"))
    blocks.extend(_timeline(findings))
    return Group(*blocks)


def _chart(
    records: Sequence[MinuteRecord], metric: MetricName, label: str, unit: str
) -> list[RenderableType]:
    shown = records[-_MAX_POINTS:]
    values = [float(value) for record in shown if isinstance((value := getattr(record, metric)), (int, float))]
    if not values:
        return [
            Text(label, style=STYLE["heading"]),
            Text("NOT CHECKED — no recorded measurement; graph unavailable.",
                 style=style_for("not_checked")),
        ]

    low, high = min(values), max(values)
    points = _points(shown, metric, low, high)
    missing = sum(1 for record in shown if getattr(record, metric) is None)
    range_label = f"range {low:.1f}–{high:.1f} {unit}"
    gaps = f" · {missing} missing" if missing else ""
    status: Literal["critical", "healthy"] = (
        "critical" if metric != "swap_used_gb" and high >= 90 else "healthy"
    )
    return [
        Text(f"{label}  [{range_label}]", style=STYLE["heading"]),
        Text(points, style=style_for(status)),
        Text(f"low {low:.1f} {unit} · high {high:.1f} {unit}{gaps} · · = missing", style=STYLE["muted"]),
    ]


def _points(records: Sequence[MinuteRecord], metric: MetricName, low: float, high: float) -> str:
    """Render observed samples and timestamp/metric gaps using a dot."""
    out: list[str] = []
    previous: int | None = None
    span = high - low
    for record in records:
        if previous is not None and record.minute_utc - previous > 60:
            # Cap long outages: their existence matters more than their length,
            # and an unbounded run would push the chart off screen.
            out.append("·" * min(3, (record.minute_utc - previous) // 60 - 1))
        value = getattr(record, metric)
        if not isinstance(value, (int, float)):
            out.append("·")
        elif span < 0.000_001:
            out.append(_SPARK[0])
        else:
            index = min(len(_SPARK) - 1, int((float(value) - low) / span * (len(_SPARK) - 1)))
            out.append(_SPARK[index])
        previous = record.minute_utc
    return "".join(out)


def _window_label(records: Sequence[MinuteRecord]) -> str:
    start = datetime.fromtimestamp(records[0].minute_utc, tz=timezone.utc).strftime("%Y-%m-%d %H:%M")
    end = datetime.fromtimestamp(records[-1].minute_utc, tz=timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    elapsed = max(0, (records[-1].minute_utc - records[0].minute_utc) // 60)
    gaps = sum(max(0, (right.minute_utc - left.minute_utc) // 60 - 1)
               for left, right in pairwise(records))
    gap_label = f" · {gaps} missing minute" + ("" if gaps == 1 else "s") if gaps else ""
    return f"WINDOW: {start}–{end} · {elapsed} minutes covered{gap_label}"


def _timeline(findings: Mapping[int, Sequence[FindingCount]]) -> list[RenderableType]:
    title = Text("ALERT / EVENT TIMELINE", style=STYLE["heading"])
    if not findings:
        return [title, Text("No findings were recorded in this window.", style=STYLE["muted"])]
    entries: list[RenderableType] = [title]
    for minute in sorted(findings)[-_MAX_POINTS:]:
        when = datetime.fromtimestamp(minute, tz=timezone.utc).strftime("%H:%M UTC")
        for finding in findings[minute]:
            severity = finding.severity.upper()
            count = "once" if finding.count == 1 else f"{finding.count} times"
            entries.append(Text(
                f"{when}  {severity}  {finding.cause.replace('_', ' ')} ({count})",
                style=style_for("critical" if finding.severity == "critical" else "warning"),
            ))
    return entries
