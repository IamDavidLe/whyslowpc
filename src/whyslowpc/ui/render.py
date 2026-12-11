"""Rich rendering of a HealthView.

This is the degraded path and the testable path at once. One-shot commands use
it directly, the dashboard falls back to it when Textual cannot start, and the
tests assert on it because it needs no TTY. notes/ui.md requires that one-shot
commands never demand a full-screen terminal.
"""

from __future__ import annotations

from typing import Any

from rich.console import Group, RenderableType
from rich.table import Table
from rich.text import Text

from whyslowpc.ui.model import HealthView
from whyslowpc.ui.safe import rich_sentence, rich_text, safe_name
from whyslowpc.ui.tabs import Selection
from whyslowpc.ui.theme import STYLE, Gauge, Status, label_for, style_for

#: Rich's ``Text.__add__`` keeps the LEFT operand's base style and applies it
#: to the whole result, so ``Text("you ", style=bold) + Text(question)`` drew
#: the user's own words in bold teal. A span of "none" does not undo a base
#: style. ``Text.assemble`` has no base style, so every two-tone line is built
#: with it instead of with ``+``.
PLAIN = "default"

_SPARK = "▁▂▃▄▅▆▇█"


def header(view: HealthView, version: str) -> RenderableType:
    title = Text(f"WHYSLOWPC v{version}", style=STYLE["heading"])
    refresh = Text(f"{view.platform_line} · Refresh: 2s", style=STYLE["muted"])
    return Group(title, refresh)


def health_summary(view: HealthView) -> RenderableType:
    state = Text(view.state, style=style_for(view.state_status))
    if view.state_status in ("warning", "critical"):
        state = Text("! ", style=style_for(view.state_status)) + state
    alerts = Text(
        f"{view.alert_count} active alert" + ("" if view.alert_count == 1 else "s"),
        style=STYLE["muted"],
    )
    line = Table.grid(expand=True)
    line.add_column(justify="left")
    line.add_column(justify="right")
    line.add_row(state, alerts)
    return Group(line, Text(""), gauges(view.gauges))


def gauges(items: tuple[Gauge, ...], width: int = 24) -> RenderableType:
    table = Table.grid(padding=(0, 2))
    table.add_column(width=6)
    table.add_column(width=width)
    table.add_column(justify="right", width=12)
    for gauge in items:
        label, bar, reading = gauge.render_text(width)
        style = style_for(gauge.status)
        table.add_row(Text(label, style=STYLE["muted"]), Text(bar, style=style), Text(reading, style=style))
    return table


def cpu_history(view: HealthView, width: int = 48) -> RenderableType:
    """A sparkline labelled with the duration actually observed.

    notes/ui.md forbids implying a 60-second history when fewer samples exist,
    so the label comes from the sample count and never from a constant.
    """
    title = Text(view.history_label, style=STYLE["muted"])
    if not view.cpu_history:
        return Group(title, Text("not checked", style=STYLE["muted"]))
    points = view.cpu_history[-width:]
    low, peak = min(points), max(points)
    # Scale to the observed range, not to 0-100. Eight glyphs over a hundred
    # points is 12.5 points per glyph, so a machine idling between 31% and 42%
    # drew one flat bar and looked like a dead probe. The range is printed
    # beside it, because a shape without a scale is not a measurement.
    span = peak - low
    if span < 1.0:
        spark = _SPARK[0] * len(points)
    else:
        top = len(_SPARK) - 1
        spark = "".join(_SPARK[min(top, int((p - low) / span * top))] for p in points)
    level = "critical" if peak >= 90 else "warning" if peak >= 75 else "healthy"
    style = STYLE[level]
    scale = Text(f"  {low:.0f}% – {peak:.0f}% over the window", style=STYLE["muted"])
    return Group(title, Text(spark, style=style), scale)


def processes(view: HealthView) -> RenderableType:
    """TOP PROCESSES. No PID column: notes/ui.md forbids it outright."""
    title = Text("TOP PROCESSES", style=STYLE["heading"])
    if not view.processes:
        return Group(title, Text("not checked", style=STYLE["muted"]))
    table = Table(expand=False, pad_edge=False, box=None, header_style=STYLE["muted"])
    table.add_column("#", width=3, justify="right")
    table.add_column("PROCESS", width=26)
    table.add_column("CPU%", width=7, justify="right")
    table.add_column("RAM", width=7, justify="right")
    for row in view.processes:
        cpu = row.get("cpu_pct")
        ram = row.get("ram_gb")
        table.add_row(
            Text(str(row["rank"]), style=STYLE["muted"]),
            rich_text(row["name"]),
            Text(f"{cpu:.1f}" if isinstance(cpu, (int, float)) else "—"),
            Text(f"{ram:.1f}G" if isinstance(ram, (int, float)) else "—"),
        )
    return Group(title, table)


def limits(view: HealthView) -> RenderableType:
    """What could not be checked. Never silently omitted.

    The wording of each reason belongs to the rule engine (#24); this only
    renders it, so the two cannot drift apart.
    """
    title = Text("WHAT COULD NOT BE CHECKED ON THIS COMPUTER", style=STYLE["heading"])
    if view.sample_count == 0:
        # Claiming everything was checked when nothing was collected is exactly
        # the "missing data becomes healthy" failure notes/ui.md forbids.
        return Group(title, Text("No measurements were collected, so nothing could be checked.",
                                 style=STYLE["warning"]))
    if not view.not_checked and not view.failures:
        return Group(title, Text("Everything available on this computer was checked.", style=STYLE["muted"]))
    body: list[RenderableType] = []
    for rule, reason in view.not_checked:
        body.append(Text(f"  {rule}: ", style=STYLE["muted"]) + Text(reason or "no reason given", style=STYLE["muted"]))
    for failure in view.failures:
        body.append(Text(f"  probe failed — {failure}", style=STYLE["warning"]))
    return Group(title, *body)


def history(store: Any, days: int = 7) -> RenderableType:
    """Render persisted history without mistaking an empty store for health."""
    title = Text(f"SLOWDOWN HISTORY — LAST {days} DAYS", style=STYLE["heading"])
    if not getattr(store, "available", False):
        reason = getattr(store, "unavailable_reason", None) or "unknown reason"
        return Group(title, Text(f"History is unavailable: {reason}", style=STYLE["warning"]),
                     Text("Live checks still work.", style=STYLE["muted"]))
    records = store.minutes(days=days)
    if not records:
        return Group(title, Text(
            "No stored history yet. Keep WhySlowPC running or use watch to collect history.",
            style=STYLE["muted"],
        ))
    rows: list[RenderableType] = [title, Text(f"{len(records)} minute records available.", style=STYLE["muted"])]
    for label, field, unit in (("CPU", "cpu_pct", "%"), ("RAM", "ram_pct", "%"),
                               ("SWAP", "swap_used_gb", "G")):
        values = [getattr(record, field, None) for record in records]
        points = [value for value in values if isinstance(value, (int, float))]
        if not points:
            rows.append(Text(f"{label}: not measured", style=STYLE["muted"]))
            continue
        low, high = min(points), max(points)
        span = high - low
        spark = "".join("·" if value is None else _SPARK[0 if span < 1 else min(7, int((value - low) / span * 7))]
                        for value in values)
        rows.append(Text(f"{label:<5} {spark}  {low:.1f}{unit}–{high:.1f}{unit}", style=STYLE["primary"]))
    return Group(*rows)


def selection(choice: Selection | None) -> RenderableType:
    """What the user has selected, or how to select something."""
    title = Text("SELECTED PROCESS", style=STYLE["heading"])
    if choice is None:
        return Group(title, Text(
            "Nothing selected. Open the PROCESSES tab and click a row, "
            "or move with the arrow keys and press Enter.",
            style=STYLE["muted"]))
    headline = Text.assemble(
        (safe_name(choice.name), STYLE["primary"]),
        ("  " + choice.label, STYLE["muted"]),
    )
    return Group(title, headline, Text(choice.evidence(), style=STYLE["muted"]))


def conversation(turns: tuple[tuple[str, str], ...]) -> RenderableType:
    """The question-and-answer log for the ASK tab.

    Questions are the user's own words and answers come from a provider, so
    both are rendered as Text objects: a provider that returned "[red]" must
    not be able to restyle the rest of the screen.
    """
    if not turns:
        return Text(
            "Ask anything about what is on screen. Nothing is sent anywhere "
            "until AI analysis is enabled.",
            style=STYLE["muted"])
    body: list[RenderableType] = []
    for role, text in turns:
        if role == "you":
            body.append(Text.assemble(("you  ", STYLE["primary"]), (text, PLAIN)))
        else:
            body.append(Text.assemble(("✦    ", STYLE["ai"]), (text, STYLE["muted"])))
        body.append(Text(""))
    return Group(*body)


# -- redesign panels (notes/ui-redesign) ---------------------------------


def system_status(view: HealthView) -> RenderableType:
    """The banner at the top of Overview: verdict, sentence, coverage.

    Section 3.1 is explicit that zero active alerts is not a clean bill of
    health when coverage is incomplete, so the headline is driven by coverage
    as well as by findings. A machine where nine rules could not run reads
    NEEDS REVIEW, not OK, even though nothing was detected.
    """
    unchecked = len(view.not_checked)
    status: Status
    if view.state_status in ("critical", "warning"):
        verdict, status = "NEEDS REVIEW", view.state_status
    elif unchecked:
        verdict, status = "NEEDS REVIEW", "not_checked"
    else:
        verdict, status = "OK", "healthy"
    head = Text.assemble(
        ("SYSTEM STATUS: ", STYLE["muted"]), (verdict, style_for(status)),
    )
    coverage_bits = [
        f"{len(view.detected)} active alert" + ("" if len(view.detected) == 1 else "s"),
    ]
    if unchecked:
        coverage_bits.insert(0, f"coverage limited · {unchecked} check"
                                + ("" if unchecked == 1 else "s") + " could not run")
    if view.failures:
        coverage_bits.append(f"{len(view.failures)} probe failure"
                             + ("" if len(view.failures) == 1 else "s"))
    return Group(
        head,
        Text(view.state, style=STYLE["muted"] if status == "healthy" else style_for(status)),
        Text(" · ".join(coverage_bits), style=STYLE["muted"]),
    )


def insights(view: HealthView) -> RenderableType:
    """Numbered next steps. Investigation targets, never confirmed causes.

    Built only from what was actually measured or actually missing. When there
    is nothing to suggest it says so, rather than padding the panel with
    generic advice that would read as a diagnosis.
    """
    table = Table.grid(padding=(0, 1))
    table.add_column(width=3, style=STYLE["muted"])
    table.add_column()
    step = 0
    for finding in view.detected:
        step += 1
        fix = getattr(finding, "suggested_fix", None) or getattr(finding, "evidence", "")
        table.add_row(f"{step:02d}", rich_text(str(fix), PLAIN))
    for rule, reason in view.not_checked[:3]:
        step += 1
        table.add_row(
            f"{step:02d}",
            Text.assemble(
                (f"{safe_name(rule)} ", PLAIN),
                (f"not checked — {reason}", STYLE["muted"]),
            ),
        )
    if step == 0:
        return Text("Nothing to investigate from this scan.", style=STYLE["muted"])
    return table


def findings_list(view: HealthView, selected: int = 0) -> RenderableType:
    """The master column of the Diagnostics tab.

    Rules that could not run are listed beside the ones that fired. That is
    the whole point of the screen: "not checked" is a diagnostic result, and
    burying it would be the dishonesty this project exists to avoid.
    """
    rows = _finding_rows(view)
    if not rows:
        return Text("No checks have completed yet.", style=STYLE["muted"])
    out = Table.grid(padding=(0, 1))
    out.add_column(width=2)
    out.add_column()
    for index, (title, status, _detail) in enumerate(rows):
        marker = ">" if index == selected else " "
        style = style_for(status) if index == selected else STYLE["muted"]
        out.add_row(Text(marker, style=style_for(status)), Text(title, style=style))
    return out


def finding_detail(view: HealthView, selected: int = 0) -> RenderableType:
    """The detail column: the section 6.2 contract, field by field."""
    rows = _finding_rows(view)
    if not rows:
        return Text("Nothing selected.", style=STYLE["muted"])
    selected = max(0, min(selected, len(rows) - 1))
    title, status, detail = rows[selected]
    # ``expand`` gives the ratio column a real width to divide. Without it,
    # Rich lets the label claim only its intrinsic minimum and wraps
    # "Recommendation" mid-word on a narrow Diagnostics pane.
    out = Table.grid(padding=(0, 1), expand=True)
    out.add_column(width=14, style=STYLE["muted"], overflow="fold")
    out.add_column(ratio=1, overflow="fold")
    out.add_row("", Text(title.upper(), style=style_for(status)))
    for field, value in detail:
        out.add_row(field, rich_sentence(value, PLAIN))
    out.add_row("Source", Text("local diagnostic engine", style=STYLE["muted"]))
    out.add_row("AI", Text("optional, on demand — press 5", style=STYLE["ai"]))
    return out


def _finding_rows(view: HealthView) -> list[tuple[str, Status, list[tuple[str, str]]]]:
    """Detected findings first, then rules that could not run."""
    rows: list[tuple[str, Status, list[tuple[str, str]]]] = []
    for finding in view.detected:
        severity = str(getattr(finding, "severity", "warning"))
        status: Status = "critical" if severity == "critical" else "warning"
        rows.append((
            str(getattr(finding, "cause", "finding")).replace("_", " "),
            status,
            [
                ("Severity", f"{severity} ({label_for(status)})"),
                ("Evidence", str(getattr(finding, "evidence", "—"))),
                ("Recommendation", str(getattr(finding, "suggested_fix", "—"))),
            ],
        ))
    for rule, reason in view.not_checked:
        rows.append((
            f"{rule.replace('_', ' ')} — not checked",
            "not_checked",
            [
                ("Severity", label_for("not_checked")),
                ("Why", reason),
                ("Missing", "the measurement this rule needs was not available"),
                ("Recommendation", "no conclusion either way; this is not a clean result"),
            ],
        ))
    return rows


def finding_count(view: HealthView) -> int:
    """How many rows the Diagnostics tab will show. Public so the dashboard
    can clamp its selection without reaching into a private helper."""
    return len(_finding_rows(view))


def process_detail(choice: Selection | None, *, exited: bool = False) -> RenderableType:
    """The right-hand pane of the Processes tab.

    Deliberately states no purpose for the process. Section 4.2 forbids
    inventing descriptions for unidentified workloads, and this build has no
    catalogue of process roles, so it reports the measurement and the scale
    caveat and stops there.
    """
    if choice is None:
        if exited:
            return Text("Selected process exited or is no longer uniquely identifiable.", style=STYLE["muted"])
        return Text("Select a process to see its measurements.", style=STYLE["muted"])
    out = Table.grid(padding=(0, 1))
    out.add_column(width=14, style=STYLE["muted"])
    out.add_column(ratio=1, overflow="fold")
    out.add_row("", Text(choice.name, style=STYLE["heading"]))
    out.add_row("Reference", Text(choice.label, style=STYLE["muted"]))
    cpu = f"{choice.cpu_pct:.1f}%" if isinstance(choice.cpu_pct, (int, float)) else label_for("not_checked")
    ram = f"{choice.ram_gb:.1f} GB" if isinstance(choice.ram_gb, (int, float)) else label_for("not_checked")
    out.add_row("CPU", Text(cpu, PLAIN))
    out.add_row("RAM", Text(ram, PLAIN))
    out.add_row("Scale", Text(
        "per-process, where 100% is one core — a figure above 100% is a "
        "multi-threaded process, not a saturated machine", style=STYLE["muted"]))
    out.add_row("Status", Text("no confirmed bottleneck", style=STYLE["warning"]))
    return out
