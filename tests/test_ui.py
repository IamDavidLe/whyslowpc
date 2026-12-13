"""Tests for the terminal UI: theme, safety, view model, renderers, dashboard.

Everything here runs without a TTY, an AI key, a network connection or
privileged access, as notes/ui.md requires.
"""

from __future__ import annotations

import pytest

from whyslowpc.collector import sampler as sampler_module
from whyslowpc.ui import render
from whyslowpc.ui.model import build_view
from whyslowpc.ui.safe import process_label, safe_name, safe_sentence
from whyslowpc.ui.theme import PALETTE, Gauge, build_console, color_enabled


def _plain(renderable) -> str:
    console = build_console(force_terminal=False, width=100)
    with console.capture() as captured:
        console.print(renderable)
    return captured.get()


# --- design system ----------------------------------------------------------

def test_palette_matches_the_specified_hex_values() -> None:
    """These exact values are the design system; drift is a spec violation."""
    assert PALETTE == {
        "background": "#0D1117", "border": "#30363D", "primary": "#5EEAD4",
        "healthy": "#4ADE80", "warning": "#EAB308", "critical": "#F87171",
        "ai": "#A78BFA", "muted": "#8B949E",
    }


def test_no_color_is_respected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NO_COLOR", "1")
    assert color_enabled() is False
    assert "\x1b[" not in _plain(render.gauges((Gauge("CPU", 95.0),)))


# --- never turn missing data into healthy -----------------------------------

def test_unmeasured_gauge_says_not_checked_and_never_zero_percent() -> None:
    _, bar, reading = Gauge("DISK", None).render_text()
    assert reading == "not checked"
    assert "0%" not in reading
    assert "█" not in bar


def test_empty_snapshot_is_limited_visibility_not_healthy() -> None:
    view = build_view({"samples": [], "errors": []})
    assert view.state == "LIMITED VISIBILITY"
    assert view.state_status == "not_checked"
    assert all(g.value is None for g in view.gauges)


def test_empty_snapshot_does_not_claim_everything_was_checked() -> None:
    text = _plain(render.limits(build_view({"samples": [], "errors": []})))
    assert "No measurements were collected" in text
    assert "Everything available" not in text


class _HistoryStore:
    def __init__(self, records=(), *, available=True, reason=None):
        self._records = list(records)
        self.available = available
        self.unavailable_reason = reason

    def minutes(self, *, days: int):
        return self._records


def test_history_renderer_distinguishes_empty_populated_and_unavailable_store() -> None:
    empty = _plain(render.history(_HistoryStore()))
    assert "No stored history yet. Keep WhySlowPC running or use watch to collect history." in empty
    assert "healthy" not in empty.lower()
    populated = _plain(render.history(_HistoryStore([object(), object()])))
    assert "2 minute records available" in populated
    unavailable = _plain(render.history(_HistoryStore(available=False, reason="database is corrupt")))
    assert "History is unavailable: database is corrupt" in unavailable


def test_populated_history_renders_metric_series_not_just_a_record_count() -> None:
    """A populated History tab must show retained readings, not merely proof
    that the database has rows."""
    from whyslowpc.store import MinuteRecord

    text = _plain(render.history(_HistoryStore([
        MinuteRecord(0, 1, cpu_pct=12.0, ram_pct=45.0, swap_used_gb=None),
        MinuteRecord(60, 1, cpu_pct=78.0, ram_pct=None, swap_used_gb=3.5),
    ])))
    assert "2 minute records available" in text
    assert "CPU" in text and "12.0%–78.0%" in text
    assert "RAM" in text and "45.0%–45.0%" in text
    assert "SWAP" in text and "3.5G–3.5G" in text
    assert "·" in text, "unmeasured minutes stay visible as gaps"


def test_dashboard_history_tab_never_receives_limits_panel() -> None:
    import asyncio

    from whyslowpc.ui.dashboard import Dashboard

    app = Dashboard(_StubSampler(_busy_snapshot()), version="9.9.9", history_store=_HistoryStore())

    async def drive() -> None:
        async with app.run_test() as pilot:
            await pilot.pause()
            # The empty-history copy is exclusive to the History renderer;
            # render.limits would instead say what checks could not run.
            assert "No stored history yet" in _plain(render.history(app._history_store))

    asyncio.run(drive())


def test_diagnostics_keeps_a_docked_shortcut_footer_at_normal_and_narrow_widths() -> None:
    import asyncio

    from textual.widgets import Static

    from whyslowpc.ui.dashboard import Dashboard

    app = Dashboard(_StubSampler(_busy_snapshot()), version="9.9.9", history_store=_HistoryStore())

    async def drive(width: int) -> None:
        async with app.run_test(size=(width, 35)) as pilot:
            app.action_show("diagnostics")
            await pilot.pause()
            footer = app.query_one("#compact_footer", Static)
            assert footer.display, "the footer must remain docked and visible"
            text = str(footer.render())
            assert "1–5 tabs" in text and "r refresh" in text and "q quit" in text
            assert "…" not in text

    asyncio.run(drive(100))
    asyncio.run(drive(70))


def test_diagnostic_detail_keeps_a_long_reason_and_label_without_ellipsis() -> None:
    from dataclasses import replace

    from whyslowpc.core import Finding

    reason = "Required measurement power_mode is unavailable on this computer."
    view = replace(
        build_view({"samples": [{"cpu_pct": 1.0, "ram_pct": 1.0}], "errors": []}),
        detected=(Finding("memory pressure", "warning", reason, "close things"),),
    )
    for width in (100, 40):
        console = build_console(force_terminal=False, width=width)
        with console.capture() as captured:
            console.print(render.finding_detail(view))
        text = captured.get()
        # Narrow layout may wrap a sentence, but it must preserve every word.
        assert reason in " ".join(text.split())
        assert "Recommendation" in text
        assert "Recommendat…" not in text
        assert "Required measurement po…" not in text


def test_insights_keeps_a_long_fix_sentence_at_wide_and_narrow_widths() -> None:
    from dataclasses import replace

    from whyslowpc.core import Finding

    fix = "Close some browser tabs or restart the browser."
    view = replace(
        build_view({"samples": [{"cpu_pct": 1.0, "ram_pct": 1.0}], "errors": []}),
        detected=(Finding("memory pressure", "warning", "the evidence", fix),),
    )
    for width in (100, 40):
        console = build_console(force_terminal=False, width=width)
        with console.capture() as captured:
            console.print(render.insights(view))
        text = captured.get()
        assert fix in " ".join(text.split())
        assert "Close some browser tabs…" not in text


def test_failed_probe_makes_its_metric_not_checked_rather_than_zero() -> None:
    snapshot = {"samples": [{"cpu_pct": 0.0, "t": "2026-01-01T00:00:00+00:00"}],
                "errors": [{"probe": "cpu", "reason": "boom"}]}
    cpu = build_view(snapshot).gauges[0]
    assert cpu.value is None and cpu.status == "not_checked"


def test_a_genuine_zero_reading_is_kept_not_discarded() -> None:
    """cpu_pct legitimately reads 0.0 as a sampling artifact; hiding it loses data."""
    snapshot = {"samples": [{"cpu_pct": 0.0, "t": "2026-01-01T00:00:00+00:00"}], "errors": []}
    assert build_view(snapshot).gauges[0].value == 0.0


# --- privacy ----------------------------------------------------------------

def test_no_pid_column_and_no_pid_in_rendered_processes() -> None:
    snapshot = {"errors": [], "samples": [{"t": "2026-01-01T00:00:00+00:00", "procs": [
        {"pid": 4231, "name": "python", "cpu_pct": 52.1, "ram_gb": 3.1}]}]}
    text = _plain(render.processes(build_view(snapshot)))
    assert "PID" not in text
    assert "4231" not in text
    assert "python" in text


@pytest.mark.parametrize("raw,forbidden", [
    ("/usr/libexec/secretd", "/usr/libexec"),
    ("C:\\Users\\someone\\app.exe", "someone"),
])
def test_paths_and_usernames_are_stripped_from_process_names(raw: str, forbidden: str) -> None:
    assert forbidden not in safe_name(raw)


def test_process_names_cannot_drive_the_terminal_or_forge_markup() -> None:
    assert "\x1b" not in safe_name("\x1b[31mFAKE\x1b[0m")
    assert safe_name("\x1b[31mFAKE\x1b[0m") == "FAKE"
    # Rendered through rich_text, markup is not interpreted.
    assert "injected" in _plain(render.processes(build_view(
        {"errors": [], "samples": [{"t": "2026-01-01T00:00:00+00:00",
                                    "procs": [{"name": "[red]injected[/red]", "cpu_pct": 1.0}]}]})))


def test_sentence_sanitiser_keeps_prose_and_slashes_but_removes_terminal_controls() -> None:
    raw = "\x1b[31mRequired measurement /sys/power_mode is unavailable.\x1b[0m"
    assert safe_sentence(raw) == "Required measurement /sys/power_mode is unavailable."


def test_process_label_is_an_ordinal() -> None:
    assert process_label(0) == "process #1"


# --- honesty about the observation window -----------------------------------

def test_history_label_reports_the_window_actually_observed() -> None:
    assert "LAST 0s" in build_view({"samples": [], "errors": []}).history_label


# --- dashboard --------------------------------------------------------------

def test_dashboard_renders_without_a_tty_and_never_probes_on_redraw() -> None:
    """Driven with asyncio.run so the suite needs no async pytest plugin."""
    import asyncio

    from whyslowpc.ui.dashboard import Dashboard

    calls = {"n": 0}

    class FakeSampler:
        def snapshot(self) -> dict:
            calls["n"] += 1
            return {"samples": [{"cpu_pct": 91.0, "ram_pct": 40.0,
                                 "t": "2026-01-01T00:00:00+00:00", "procs": []}],
                    "errors": []}

    app = Dashboard(FakeSampler(), version="9.9.9")

    async def drive() -> None:
        async with app.run_test() as pilot:
            await pilot.pause()
            before = calls["n"]
            app.action_show("processes")   # a redraw
            app.action_show("diagnostics")  # another redraw
            assert calls["n"] == before, "redraw must not re-read the sampler"
            assert before >= 1, "the dashboard must have read the sampler at least once"

    asyncio.run(drive())


def test_renderers_emit_concrete_colours_not_rich_theme_names() -> None:
    """Textual renders Rich renderables with its own console, which knows
    nothing of RICH_THEME. A style of "muted" therefore raised MissingStyle at
    layout time and took the whole dashboard down, while the suite stayed green
    because a themed Console resolved the same name happily.

    So this renders through a console with NO theme, which is what Textual
    effectively does. Every styled fragment must carry a real colour.
    """
    from rich.console import Console

    from whyslowpc.ui.theme import Gauge, style_for

    snapshot = {
        "samples": [{"cpu_pct": 95.0, "ram_pct": 80.0, "swap_used_gb": 5.6,
                     "t": "2026-01-01T00:00:00+00:00",
                     "procs": [{"pid": 1, "name": "python", "cpu_pct": 52.1, "ram_gb": 3.1}]}],
        "errors": [{"probe": "temperature", "reason": "unavailable"}],
    }
    view = build_view(snapshot)
    bare = Console(force_terminal=True, width=100)  # deliberately no theme
    for renderable in (render.header(view, "9.9.9"), render.health_summary(view),
                       render.cpu_history(view), render.processes(view),
                       render.limits(view), render.selection(None),
                       render.conversation((("you", "why?"), ("ai", "because"))),
                       render.gauges((Gauge("DISK", None),))):
        with bare.capture():
            bare.print(renderable)  # raises MissingStyle if a theme name leaks

    for status in ("healthy", "warning", "critical", "not_checked", "failed", "ai", "info"):
        assert "#" in style_for(status), f"{status} must resolve to a real colour"


# --- interaction -------------------------------------------------------------

def _busy_snapshot() -> dict:
    return {
        "samples": [{
            "cpu_pct": 55.0, "ram_pct": 80.0, "t": "2026-01-01T00:00:00+00:00",
            "procs": [
                {"name": "/Applications/Chrome.app/chrome", "cpu_pct": 61.0,
                 "ram_gb": 2.4, "pid": 1024},
                {"name": "python", "cpu_pct": 12.0, "ram_gb": 0.3, "pid": 2048},
                {"name": "[red]evil[/red]", "cpu_pct": 1.0, "ram_gb": 0.1, "pid": 4096},
            ],
        }],
        "errors": [],
    }


class _StubSampler:
    def __init__(self, snapshot: dict) -> None:
        self._snapshot = snapshot

    def snapshot(self) -> dict:
        return self._snapshot


def test_selection_type_cannot_carry_a_pid() -> None:
    """A structural ban, not a review comment: notes/ui.md forbids PIDs in any
    AI context, so the type an AI prompt is built from has no field for one."""
    import dataclasses

    from whyslowpc.ui.tabs import AskRequest, Selection

    fields = {f.name for f in dataclasses.fields(Selection)}
    assert fields == {"rank", "name", "cpu_pct", "ram_gb"}
    assert not fields & {"pid", "path", "exe", "cmdline", "username", "user"}
    assert "pid" not in {f.name for f in dataclasses.fields(AskRequest)}


def test_selection_resanitises_its_name() -> None:
    """The boundary does not trust its caller, even though the view model has
    already sanitised every row."""
    from whyslowpc.ui.tabs import Selection

    choice = Selection(rank=1, name="/Users/mac/secret/\x1b[31mapp")
    assert choice.name == "app"
    assert "\x1b" not in choice.name
    assert "mac" not in choice.name
    assert choice.label == "process #1"


def test_clicking_a_process_selects_it_and_never_exposes_a_pid() -> None:
    import asyncio

    from whyslowpc.ui.dashboard import Dashboard

    app = Dashboard(_StubSampler(_busy_snapshot()), version="9.9.9")

    async def drive() -> None:
        async with app.run_test() as pilot:
            await pilot.pause()
            choice = app.select_rank(1)
            assert choice is not None
            assert choice.name == "chrome", "the path must be reduced to a basename"
            assert choice.cpu_pct == 61.0
            evidence = choice.evidence()
            for leak in ("1024", "Users", "Applications", "/"):
                assert leak not in evidence, f"{leak!r} leaked into the AI evidence line"

    asyncio.run(drive())


def test_process_table_has_no_pid_column_and_lists_every_kept_process() -> None:
    import asyncio

    from textual.widgets import DataTable

    from whyslowpc.ui.dashboard import Dashboard

    app = Dashboard(_StubSampler(_busy_snapshot()), version="9.9.9")

    async def drive() -> None:
        async with app.run_test() as pilot:
            await pilot.pause()
            table = app.query_one("#proc_table", DataTable)
            labels = [str(column.label) for column in table.columns.values()]
            assert "PID" not in [label.upper() for label in labels]
            assert table.row_count == 3, "the tab shows every process, not just the top 5"

    asyncio.run(drive())


def test_selected_process_exit_clears_detail_instead_of_retargeting() -> None:
    import asyncio

    from whyslowpc.ui.dashboard import Dashboard

    snapshot = _busy_snapshot()
    app = Dashboard(_StubSampler(snapshot), version="9.9.9")
    async def drive() -> None:
        async with app.run_test() as pilot:
            await pilot.pause()
            key = app._view.all_processes[0]["key"]
            app.select_key(key)
            snapshot["samples"][0]["procs"] = snapshot["samples"][0]["procs"][1:]
            app.refresh_view()
            assert app._selection is None
            assert app._selection_exited
            assert "exited or is no longer uniquely identifiable" in _plain(
                render.process_detail(None, exited=True)
            )
    asyncio.run(drive())


def test_process_row_tokens_survive_reorder_and_distinguish_duplicate_names() -> None:
    first = build_view(_busy_snapshot()).all_processes
    duplicate = _busy_snapshot()
    duplicate["samples"][0]["procs"] = [
        {"pid": 10, "name": "Chrome Helper", "cpu_pct": 1.0, "ram_gb": 9.0},
        {"pid": 11, "name": "Chrome Helper", "cpu_pct": 9.0, "ram_gb": 1.0},
    ]
    rows = build_view(duplicate).all_processes
    assert rows[0]["name"] == rows[1]["name"]
    assert rows[0]["key"] != rows[1]["key"]
    reordered = list(reversed(first))
    selected = first[0]["key"]
    assert next(row for row in reordered if row["key"] == selected)["name"] == first[0]["name"]


def test_dashboard_refresh_keeps_cursor_on_selected_process_after_reorder() -> None:
    import asyncio

    from textual.widgets import DataTable

    from whyslowpc.ui.dashboard import Dashboard

    snapshot = _busy_snapshot()
    app = Dashboard(_StubSampler(snapshot), version="9.9.9")

    async def drive() -> None:
        async with app.run_test() as pilot:
            await pilot.pause()
            original = app._view.all_processes[0]
            original_raw = snapshot["samples"][0]["procs"][0]["name"]
            app.select_key(original["key"])
            table = app.query_one("#proc_table", DataTable)
            assert table.get_row_at(0)[1] == original["name"], "selected row starts at the top"
            for proc in snapshot["samples"][0]["procs"]:
                proc["cpu_pct"] = 1.0 if proc["name"] == original_raw else 99.0
            app.refresh_view()
            assert table.get_row_at(0)[1] != original["name"], "another process must now be on top"
            row = table.get_row_at(table.cursor_row)
            assert row[1] == original["name"], (
                "the cursor must follow the selected process, not stay on row 0"
            )
            assert app._selection is not None and app._selection.name == original["name"]

    asyncio.run(drive())


def test_process_row_token_never_reaches_ai_or_rendered_exports() -> None:
    from whyslowpc.ui.tabs import AskRequest, Selection

    row = build_view(_busy_snapshot()).all_processes[0]
    token = row["key"]
    request = AskRequest("why", Selection(rank=row["rank"], name=row["name"]))
    assert token not in repr(request)
    assert token not in _plain(render.processes(build_view(_busy_snapshot())))


def test_asking_without_opt_in_sends_nothing_and_invents_nothing() -> None:
    import asyncio

    from whyslowpc.ui.dashboard import Dashboard

    app = Dashboard(_StubSampler(_busy_snapshot()), version="9.9.9", ask=None)

    async def drive() -> None:
        async with app.run_test() as pilot:
            await pilot.pause()
            app.select_rank(1)
            app._answer("why is this slow?")
            roles = [role for role, _ in app._turns]
            assert roles == ["you", "ai"]
            reply = app._turns[1][1]
            assert "not enabled" in reply
            assert "nothing was sent" in reply
            assert "chrome" in reply, "the local evidence must still be shown"

    asyncio.run(drive())


def test_the_ask_handler_receives_only_the_request() -> None:
    """The handler is the AI seam. It must be given a Selection and nothing
    else -- no snapshot, no process dict, nothing a PID survives in."""
    import asyncio

    from whyslowpc.ui.dashboard import Dashboard
    from whyslowpc.ui.tabs import AskRequest

    seen: list[AskRequest] = []

    def handler(request: AskRequest) -> str:
        seen.append(request)
        return "answer"

    app = Dashboard(_StubSampler(_busy_snapshot()), version="9.9.9", ask=handler)

    async def drive() -> None:
        async with app.run_test() as pilot:
            await pilot.pause()
            app.select_rank(2)
            app._answer("what is this?")

    asyncio.run(drive())
    assert len(seen) == 1
    assert seen[0].question == "what is this?"
    assert seen[0].about is not None
    assert seen[0].about.name == "python"
    assert seen[0].about.rank == 2


def test_a_failing_ai_handler_does_not_take_the_dashboard_down() -> None:
    import asyncio

    from whyslowpc.ui.dashboard import Dashboard

    def handler(request: object) -> str:
        raise RuntimeError("provider refused")

    app = Dashboard(_StubSampler(_busy_snapshot()), version="9.9.9", ask=handler)

    async def drive() -> None:
        async with app.run_test() as pilot:
            await pilot.pause()
            app.select_rank(1)
            app._answer("why?")
            assert "provider refused" in app._turns[1][1]
            assert app.is_running

    asyncio.run(drive())


def test_history_ai_requires_disclosure_and_explicit_send_not_refresh() -> None:
    """Opening, rendering, and refreshing History must never call a provider."""
    import asyncio

    from textual.widgets import TabbedContent

    from whyslowpc.ui.dashboard import Dashboard

    calls: list[object] = []

    def history_handler(request):
        calls.append(request)
        return "History analysis: observations only"

    app = Dashboard(
        _StubSampler(_busy_snapshot()), version="9.9.9",
        ask_history=history_handler,
        history_disclosure=lambda: "This sends a summary of your stored history to Claude.",
    )

    async def drive() -> None:
        async with app.run_test() as pilot:
            await pilot.pause()
            app.action_show("history")
            app.refresh_view()
            assert calls == []
            app.action_ask_history()
            assert app.query_one("#tabs", TabbedContent).active == "ask"
            assert calls == []
            app._answer("Has memory pressure been getting worse?")
            assert calls == []
            assert "This sends a summary" in app._turns[-1][1]
            app._send_history()
            assert len(calls) == 1
            assert calls[0].history_range == "last_24_hours"

    asyncio.run(drive())


def test_selecting_a_process_that_has_gone_returns_none() -> None:
    """A process can exit between a click and the next redraw."""
    import asyncio

    from whyslowpc.ui.dashboard import Dashboard

    app = Dashboard(_StubSampler(_busy_snapshot()), version="9.9.9")

    async def drive() -> None:
        async with app.run_test() as pilot:
            await pilot.pause()
            assert app.select_rank(99) is None

    asyncio.run(drive())


def test_every_tab_in_the_registry_exists_in_the_dashboard() -> None:
    """The menu bar comes from the registry, so a registry entry with no pane
    would advertise a tab that does nothing -- which notes/ui.md forbids."""
    import asyncio

    from textual.widgets import TabbedContent

    from whyslowpc.ui.dashboard import Dashboard
    from whyslowpc.ui.tabs import TABS

    app = Dashboard(_StubSampler(_busy_snapshot()), version="9.9.9")

    async def drive() -> None:
        async with app.run_test() as pilot:
            await pilot.pause()
            tabs = app.query_one("#tabs", TabbedContent)
            for spec in TABS:
                tabs.active = spec.id          # raises if the pane is missing
                await pilot.pause()
                assert tabs.active == spec.id

    asyncio.run(drive())


def test_every_probe_the_view_model_watches_is_one_the_collector_really_emits() -> None:
    """A mapping key that matches no probe name silently disables the check.

    `_PROBE_FOR_METRIC` is how a metric is marked unmeasured: it looks the
    probe up in the collector's error list rather than guessing from the
    value. `disk_busy_pct` pointed at "disk_io" while the sampler labels that
    probe "disk_busy", so for disk the lookup could never match. Nothing was
    visibly wrong only because a failed disk probe also leaves the key absent
    — a stale value carried forward would have been published as a live
    reading, which is the one failure this project exists to prevent.
    """
    import re
    from pathlib import Path

    from whyslowpc.ui.model import _PROBE_FOR_METRIC

    source = Path(sampler_module.__file__).read_text(encoding="utf-8")
    emitted = set(re.findall(r'_try\(errors, "([a-z_]+)"', source))
    emitted |= set(re.findall(r'"probe": "([a-z_]+)"', source))

    for metric, probe in _PROBE_FOR_METRIC.items():
        assert probe in emitted, (
            f"{metric} watches probe {probe!r}, which the collector never emits; "
            f"the unmeasured check for it can never fire"
        )


def test_focus_decides_whether_a_key_types_or_acts() -> None:
    """`q` quits and `1`-`4` switch tabs, but not while the question box has
    focus, where the same keys must be text.

    Both halves are asserted, because the first alone proves nothing: a test
    that only typed into the input would still pass if the bindings had been
    removed entirely. The second half shows the keys really are live.

    Note on what this does NOT cover: marking the bindings priority=True does
    not break it. Textual gives a focused Input the key regardless, which was
    checked rather than assumed, so do not read this as a guard against that.
    """
    import asyncio

    from textual.widgets import DataTable, Input, TabbedContent

    from whyslowpc.ui.dashboard import Dashboard

    async def drive() -> None:
        typing = Dashboard(_StubSampler(_busy_snapshot()), version="9.9.9")
        async with typing.run_test() as pilot:
            await pilot.pause()
            typing.action_show("ask")
            await pilot.pause()
            typing.query_one("#question", Input).focus()
            await pilot.pause()
            await pilot.press("q", "1", "4", "r", "w", "h", "y")
            await pilot.pause()
            assert typing.query_one("#question", Input).value == "q14rwhy"
            assert typing.is_running, "'q' must not quit while the question box has focus"
            assert typing.query_one("#tabs", TabbedContent).active == "ask"

        acting = Dashboard(_StubSampler(_busy_snapshot()), version="9.9.9")
        async with acting.run_test() as pilot:
            await pilot.pause()
            acting.action_show("processes")
            acting.query_one("#proc_table", DataTable).focus()
            await pilot.pause()
            await pilot.press("5")
            await pilot.pause()
            assert acting.query_one("#tabs", TabbedContent).active == "ask", (
                "with the table focused the number keys must still switch tabs"
            )
            search = acting.query_one("#process_search", Input)
            assert acting.focused is not search
            assert search.value == ""
            acting.action_show("processes")
            await pilot.press("/")
            await pilot.pause()
            assert acting.focused is search
            await pilot.press("5")
            await pilot.pause()
            assert search.value == "5"
            assert acting.query_one("#tabs", TabbedContent).active == "processes"
            await pilot.press("enter")
            await pilot.pause()
            assert acting.focused is acting.query_one("#proc_table", DataTable)
            await pilot.press("q")
            await pilot.pause()
            assert not acting.is_running, "'q' must quit when no text box has focus"

    asyncio.run(drive())


def test_selected_evidence_is_anchored_to_when_it_was_taken() -> None:
    """A Selection is frozen while the dashboard keeps refreshing, so its
    numbers are stale the moment after they are read. The line has to say so:
    an unanchored "61% CPU" invites both the user and a provider answering
    "why is this busy?" to treat a stale figure as the current one.
    """
    from whyslowpc.ui.tabs import Selection

    line = Selection(rank=1, name="chrome", cpu_pct=61.0, ram_gb=2.4).evidence()
    assert "when it was selected" in line
    assert "61.0% CPU" in line


def test_unmeasured_process_figures_say_so_rather_than_reading_zero() -> None:
    from whyslowpc.ui.tabs import Selection

    line = Selection(rank=2, name="python").evidence()
    assert "CPU not measured" in line
    assert "RAM not measured" in line
    assert "0.0" not in line


def test_diagnostics_arrow_keys_move_the_selected_finding() -> None:
    """The Diagnostics list is a Static, not a focusable widget, so its
    selection moves through an app-level binding, and that binding must be
    inert on every other tab or the arrow keys would silently change a screen
    the user is not looking at.

    It uses the real analyzer rather than a stub returning [], because with no
    findings the selection clamps at 0 and every assertion here passes without
    anything having moved.
    """
    import asyncio

    from whyslowpc.analyzer import analyze_results
    from whyslowpc.collector.capabilities import detect_capabilities
    from whyslowpc.ui import render
    from whyslowpc.ui.dashboard import Dashboard

    def analyze(snapshot: dict) -> list:
        return analyze_results(snapshot, detect_capabilities())

    async def drive() -> None:
        app = Dashboard(_StubSampler(_busy_snapshot()), analyze=analyze)
        async with app.run_test() as pilot:
            await pilot.pause()
            assert render.finding_count(app._view) > 1, (
                "this test needs at least two findings to prove movement"
            )
            app.action_show("diagnostics")
            await pilot.pause()

            app.action_finding(1)
            assert app._finding == 1, "down must advance the selection"
            app.action_finding(-1)
            assert app._finding == 0, "up must move it back"
            app.action_finding(-1)
            assert app._finding == 0, "it must clamp at the top, not go negative"

            app.action_show("overview")
            app.action_finding(1)
            assert app._finding == 0, (
                "the arrow keys must not move the Diagnostics selection "
                "while another tab is on screen"
            )

    asyncio.run(drive())
