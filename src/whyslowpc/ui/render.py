"""Rich rendering of a HealthView.

This is the degraded path and the testable path at once. One-shot commands use
it directly, the dashboard falls back to it when Textual cannot start, and the
tests assert on it because it needs no TTY. notes/ui.md requires that one-shot
commands never demand a full-screen terminal.
"""

from __future__ import annotations

from rich.console import Group, RenderableType
from rich.table import Table
from rich.text import Text

from whyslowpc.ui.model import HealthView
from whyslowpc.ui.safe import rich_text, safe_name
from whyslowpc.ui.tabs import Selection
from whyslowpc.ui.theme import STYLE, Gauge, style_for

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
    spark = "".join(_SPARK[min(len(_SPARK) - 1, int(p / 100 * (len(_SPARK) - 1)))] for p in points)
    peak = max(points)
    level = "critical" if peak >= 90 else "warning" if peak >= 75 else "healthy"
    style = STYLE[level]
    return Group(title, Text(spark, style=style))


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


def ai_panel(insight: str | None) -> RenderableType:
    """notes/ui.md: never invent an AI conclusion."""
    title = Text("✦ AI INSIGHT", style=STYLE["ai"])
    if not insight:
        return Group(title, Text(
            "AI analysis is not configured. Run 'whyslowpc config' to enable it, "
            "or 'whyslowpc diagnose' for the evidence-based local diagnosis.",
            style=STYLE["muted"]))
    return Group(title, Text(insight, style=STYLE["warning"]))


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
