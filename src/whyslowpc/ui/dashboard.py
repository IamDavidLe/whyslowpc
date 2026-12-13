"""The live monitoring dashboard: `whyslowpc` with no arguments.

Textual is used only here, as notes/ui.md requires. Everything it shows is
produced by ui.model and ui.render, so the dashboard cannot disagree with the
one-shot commands about what was measured.

Sampling runs on the sampler's own cadence, not on the redraw path: the UI
updates every 2 seconds from whatever the sampler last produced. A redraw
therefore never triggers a probe, which is what keeps an expensive probe from
running many times a second.

**Navigation.** The screens come from ``ui.tabs.TABS``, not from a list here,
so a new screen is one registry entry. Tabs are clickable and also bound to
the number keys. Selecting a process row anywhere sets one piece of shared
state, ``self._selection``, which the ASK tab reads; screens never pass
process data to each other directly, and never hold anything a PID could be
recovered from.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, ClassVar

from textual.app import App, ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.widgets import Button, DataTable, Footer, Input, Static, TabbedContent, TabPane

from whyslowpc.ui import render
from whyslowpc.ui.model import HealthView, build_view
from whyslowpc.ui.tabs import TABS, AskRequest, Selection
from whyslowpc.ui.theme import AI, BACKGROUND, BORDER, MUTED, PRIMARY, textual_theme

UI_REFRESH_S = 2.0

#: Answering a question is the one thing the dashboard does not do itself.
#: An implementation must enforce the existing AI opt-in and may see nothing
#: beyond the AskRequest it is handed. Absent, the ASK tab says so plainly
#: rather than inventing an answer.
AskHandler = Callable[[AskRequest], str]
HistoryDisclosure = Callable[[], str | None]


class Dashboard(App[None]):
    """Live view. Read-only: it starts no process and changes no setting."""

    CSS = f"""
    Screen {{ background: {BACKGROUND}; }}
    Tabs {{ background: {BACKGROUND}; }}
    Tab {{ color: {MUTED}; }}
    /* A filled chip loses: when the tab bar has focus Textual paints a
       second highlight rect over the label and it vanishes. Keep the
       background transparent and mark the active tab with colour, weight and
       the underline bar below. */
    Tab.-active {{ color: {PRIMARY}; background: transparent; text-style: bold; }}
    Tabs:focus Tab.-active {{ color: {PRIMARY}; background: transparent; }}
    Underline > .underline--bar {{ color: {PRIMARY}; background: {BACKGROUND}; }}
    /* Every link in the chain needs a real height. With any of them left at
       auto the pane grew past the screen and the ASK input was laid out below
       the bottom edge, where it rendered as a single stray border line. */
    TabbedContent {{ height: 1fr; }}
    ContentSwitcher {{ height: 1fr; }}
    TabPane {{ padding: 1 2; height: 1fr; }}
    .block {{ margin-bottom: 1; }}
    /* Panels carry a border in the Border token, which is what gives the
       screen the panelled look of the mockups. Borders cost two rows each,
       so panes that hold several of them scroll rather than clip. */
    .panel {{
        border: round {BORDER};
        padding: 0 1;
        margin-bottom: 1;
        height: auto;
    }}
    /* Master/detail. The left column is sized and the right takes the
       slack, so a long finding wraps instead of squeezing the list. */
    #overview_bottom {{ height: auto; }}
    .half {{ width: 1fr; }}
    /* Section 7.2: under 80 columns, stack instead of squeezing. Two
       side-by-side panels at 72 columns left the process table about 30
       wide, which Rich resolved by truncating every cell to an ellipsis --
       a table of "..." is worse than no table. */
    Screen.narrow #overview_bottom {{ layout: vertical; }}
    Screen.narrow .half {{ width: 100%; }}
    Screen.narrow #proc_left {{ width: 100%; height: auto; }}
    Screen.narrow #proc_right {{ width: 100%; height: auto; }}
    Screen.narrow #diag_left {{ width: 100%; height: auto; }}
    Screen.narrow #diag_right {{ width: 100%; height: auto; }}
    Screen.narrow #diagnostics_split {{ layout: vertical; }}
    /* Textual's Footer only reduces margins in compact mode; it still renders
       every long binding label and clips navigation at both normal and narrow
       widths. This concise, context-aware footer is the single docked
       inventory of real keys instead. */
    #compact_footer {{ background: {BACKGROUND}; color: {PRIMARY}; dock: bottom; height: 1; }}
    Footer {{ display: none; }}
    #proc_left {{ width: 55%; height: 1fr; }}
    #proc_right {{ width: 1fr; height: 1fr; }}
    #diag_left {{ width: 38%; height: 1fr; }}
    #diag_right {{ width: 1fr; height: 1fr; }}
    DataTable {{ background: {BACKGROUND}; height: auto; max-height: 20; }}
    DataTable > .datatable--cursor {{ background: {PRIMARY}; color: {BACKGROUND}; }}
    DataTable > .datatable--header {{ background: {BACKGROUND}; color: {MUTED}; }}
    #ask_scroll {{ height: 1fr; }}
    #ask_log {{ height: auto; }}
    #history_consent {{ display: none; height: auto; }}
    /* Not docked: docking lifts it out of the pane's flow and collapses it
       onto the footer. It is the last child of a Vertical instead, with the
       log taking the remaining space. */
    #question {{ border: round {AI}; background: {BACKGROUND}; height: 3; }}
    Footer {{ background: {BACKGROUND}; color: {PRIMARY}; dock: bottom; }}
    """

    # Only keys that are actually implemented appear here; notes/ui.md requires
    # the footer to advertise nothing that does not work. The number keys come
    # from the tab registry so the footer cannot fall out of step with it.
    BINDINGS: ClassVar = [
        # tab.label verbatim: title-casing it turned "ASK AI" into "Ask Ai".
        *[(tab.key, f"show('{tab.id}')", tab.label) for tab in TABS],
        ("down", "finding(1)", "Next finding"),
        ("up", "finding(-1)", "Previous finding"),
        ("r", "refresh_now", "Refresh"),
        ("c", "sort_cpu", "Sort CPU"),
        ("m", "sort_memory", "Sort memory"),
        ("slash", "search_processes", "Search"),
        ("a", "ask_history", "Ask history"),
        ("q", "quit", "Quit"),
    ]

    def __init__(
        self,
        sampler: Any,
        version: str = "0.1.0",
        analyze: Any = None,
        ask: AskHandler | None = None,
        ask_history: AskHandler | None = None,
        history_disclosure: HistoryDisclosure | None = None,
        history_store: Any = None,
    ) -> None:
        super().__init__()
        self._sampler = sampler
        self._version = version
        self._analyze = analyze
        self._ask = ask
        self._ask_history = ask_history
        self._history_disclosure = history_disclosure
        if history_store is None:
            from whyslowpc.store import HistoryStore
            history_store = HistoryStore()
        self._history_store = history_store
        self._view: HealthView | None = None
        self._selection: Selection | None = None
        self._selected_key: str | None = None
        self._selection_exited = False
        self._process_sort = "cpu_pct"
        self._process_search = ""
        self._turns: tuple[tuple[str, str], ...] = ()
        self._history_range: str | None = None
        self._pending_history_question: str | None = None
        #: Which finding the Diagnostics tab has open. An index, not an
        #: object: the view is rebuilt every two seconds, so holding a
        #: finding would pin a stale copy on screen.
        self._finding = 0

    def compose(self) -> ComposeResult:
        yield Static(id="header", classes="block")
        with TabbedContent(initial="overview", id="tabs"):
            with TabPane(TABS[0].label, id="overview"), VerticalScroll():
                yield Static(id="status_banner", classes="panel")
                yield Static(id="health", classes="panel")
                yield Static(id="cpu_spark", classes="panel")
                with Horizontal(id="overview_bottom"):
                    yield Static(id="top", classes="panel half")
                    yield Static(id="insights", classes="panel half")
            with TabPane(TABS[1].label, id="processes"), Horizontal():
                with Vertical(id="proc_left"):
                    yield Static(
                        "Every process the scan kept, by CPU. "
                        "Click a row (or press Enter) to ask about it.",
                        classes="block", id="processes_hint")
                    yield Input(placeholder="Search processes", id="process_search", disabled=True)
                    yield DataTable(id="proc_table", cursor_type="row", zebra_stripes=False)
                with VerticalScroll(id="proc_right"):
                    yield Static(id="proc_detail", classes="panel")
            with TabPane(TABS[2].label, id="diagnostics"), Horizontal(id="diagnostics_split"):
                with VerticalScroll(id="diag_left"):
                    yield Static(id="diag_list", classes="panel")
                with VerticalScroll(id="diag_right"):
                    yield Static(id="diag_detail", classes="panel")
                    yield Static(id="diag_limits", classes="panel")
            with TabPane(TABS[3].label, id="history"), VerticalScroll():
                yield Static(id="history_body", classes="panel")
            with TabPane(TABS[4].label, id="ask"), Vertical():
                yield Static(id="ask_selection", classes="block")
                # The log takes the slack and the input keeps its three
                # rows. Without an explicit 1fr the scroll region grew to
                # fill the pane and pushed the input off the bottom edge.
                with VerticalScroll(id="ask_scroll"):
                    yield Static(id="ask_log")
                yield Input(placeholder="Ask about this process…", id="question")
                with Horizontal(id="history_consent"):
                    yield Button("Send summary", id="history_send")
                    yield Button("Cancel", id="history_cancel")
        yield Static(id="compact_footer")
        yield Footer(id="footer")

    def on_mount(self) -> None:
        self.register_theme(textual_theme())  # type: ignore[arg-type]
        self.theme = "whyslowpc"
        table = self.query_one("#proc_table", DataTable)
        # No PID column. notes/ui.md forbids it outright, and the view model
        # carries no PID to put in one even if a column were added here.
        table.add_column("REF", width=5)
        table.add_column("PROCESS", width=26)
        table.add_column("CPU% ↓", width=8)
        table.add_column("RAM", width=8)
        self._apply_width()
        self.refresh_view()
        self.set_interval(UI_REFRESH_S, self.refresh_view)

    #: Below this width the side-by-side panels stack. Section 7.2 names 80
    #: columns as the narrow breakpoint.
    NARROW_COLUMNS = 80

    def on_resize(self, event: object) -> None:
        """Stack the master/detail panes on a narrow terminal.

        A class on the Screen rather than branching in compose(), so a resize
        reflows what is already there and never rebuilds a widget. Rebuilding
        would drop the user's selection and scroll position, which section 7.3
        forbids.
        """
        self._apply_width()

    def _apply_width(self) -> None:
        narrow = self.size.width < self.NARROW_COLUMNS
        self.screen.set_class(narrow, "narrow")
        # The dashboard uses its own concise, context-aware footer. Textual
        # compact mode only squeezes its full labels together, which clips
        # words and falsely advertises incomplete shortcuts.
        self.query_one("#footer", Footer).compact = False
        self._paint_compact_footer()

    def refresh_view(self) -> None:
        """Redraw from the sampler's existing buffer. Never probes."""
        snapshot = self._sampler.snapshot()
        results = self._analyze(snapshot) if self._analyze else []
        self._view = build_view(snapshot, results)
        self._paint()

    def _paint(self) -> None:
        view = self._view
        if view is None:
            return
        self.query_one("#header", Static).update(render.header(view, self._version))
        self.query_one("#status_banner", Static).update(render.system_status(view))
        self.query_one("#health", Static).update(render.gauges(view.gauges))
        self.query_one("#cpu_spark", Static).update(render.cpu_history(view))
        self.query_one("#top", Static).update(render.processes(view))
        self.query_one("#insights", Static).update(render.insights(view))
        self.query_one("#diag_list", Static).update(
            render.findings_list(view, self._finding))
        self.query_one("#diag_detail", Static).update(render.finding_detail(view, self._finding))
        self.query_one("#diag_limits", Static).update(render.limits(view))
        self.query_one("#history_body", Static).update(render.history(self._history_store))
        self.query_one("#proc_detail", Static).update(render.process_detail(
            self._selection, exited=self._selection_exited))
        self._paint_table(view)
        self.query_one("#ask_selection", Static).update(self._ask_context())
        self.query_one("#ask_log", Static).update(render.conversation(self._turns))
        self._paint_compact_footer()

    def _paint_compact_footer(self) -> None:
        """Show every relevant narrow-screen shortcut without clipping words."""
        active = self.query_one("#tabs", TabbedContent).active
        hints = ["1–5 tabs"]
        if active == "diagnostics":
            hints.append("↑↓ findings")
        elif active == "processes":
            hints.extend(("c/m sort", "/ search"))
        elif active == "history":
            hints.append("a ask last 24h")
        hints.extend(("r refresh", "q quit", "^p palette"))
        self.query_one("#compact_footer", Static).update(" · ".join(hints))

    def _paint_table(self, view: HealthView) -> None:
        """Rebuild the process table without retargeting a selected process.

        Rows use a session-only opaque key, not their changing ordinal rank.
        The REF column remains the per-scan ``process #N`` reference used by
        Selection; it is intentionally not a sort position.
        """
        table = self.query_one("#proc_table", DataTable)
        keep = self._selected_key
        table.clear()
        rows = [row for row in view.all_processes if self._process_search.casefold() in str(row["name"]).casefold()]
        rows.sort(key=lambda row: float(row[self._process_sort])
                  if isinstance(row.get(self._process_sort), (int, float)) else -1.0,
                  reverse=True)
        found = False
        for index, row in enumerate(rows):
            cpu = row.get("cpu_pct")
            ram = row.get("ram_gb")
            table.add_row(
                str(row["rank"]),
                row["name"],
                f"{cpu:.1f}" if isinstance(cpu, (int, float)) else "—",
                f"{ram:.1f}G" if isinstance(ram, (int, float)) else "—",
                key=str(row["key"]),
            )
            if keep == row["key"]:
                table.move_cursor(row=index)
                found = True
        if keep and not found:
            self._selected_key = None
            self._selection = None
            self._selection_exited = True

    # -- events -----------------------------------------------------------

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        """A click or Enter on a process row: select it and open ASK."""
        self.select_key(str(event.row_key.value))

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id == "process_search":
            self._process_search = event.value
            self._paint()
            event.input.disabled = True
            self.query_one("#proc_table", DataTable).focus()
            return
        question = event.value.strip()
        if not question:
            return
        self.query_one("#question", Input).value = ""
        self._answer(question)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "history_send":
            self._send_history()
        elif event.button.id == "history_cancel":
            self._pending_history_question = None
            self._set_history_confirmation(False)
            self._turns = (*self._turns, ("ai", "History request cancelled. Nothing was sent anywhere."))
            self._paint()

    # -- actions ----------------------------------------------------------

    def action_show(self, tab_id: str) -> None:
        self.query_one("#tabs", TabbedContent).active = tab_id
        self._paint_compact_footer()

    def action_sort_cpu(self) -> None:
        self._process_sort = "cpu_pct"
        self._paint()

    def action_sort_memory(self) -> None:
        self._process_sort = "ram_gb"
        self._paint()

    def action_search_processes(self) -> None:
        if self.query_one("#tabs", TabbedContent).active == "processes":
            search = self.query_one("#process_search", Input)
            search.disabled = False
            search.focus()

    def action_finding(self, delta: int) -> None:
        """Move the Diagnostics selection. A no-op on every other tab.

        Bound to the arrow keys, which the process table also uses. The table
        is a focusable widget and consumes them first, so this only ever runs
        when the Diagnostics pane is the one on screen.
        """
        if self.query_one("#tabs", TabbedContent).active != "diagnostics":
            return
        view = self._view
        total = render.finding_count(view) if view else 0
        if total:
            self._finding = max(0, min(self._finding + delta, total - 1))
            self._paint()

    def action_refresh_now(self) -> None:
        self.refresh_view()

    def action_ask_history(self) -> None:
        """Route an explicit History action into ASK; it never sends by itself."""
        if self.query_one("#tabs", TabbedContent).active != "history":
            return
        self._history_range = "last_24_hours"
        self._pending_history_question = None
        self._set_history_confirmation(False)
        self.action_show("ask")
        self.query_one("#question", Input).placeholder = "Ask AI about the last 24 hours…"
        self._paint()

    # -- helpers, also the test surface -----------------------------------

    def select_rank(self, rank: int) -> Selection | None:
        """Select the process at a displayed rank. Returns None if it is gone."""
        view = self._view
        row = view.process_at(rank) if view else None
        if row is None:
            self._selection = None
        else:
            self._selection = Selection(
                rank=int(row["rank"]),
                name=str(row["name"]),
                cpu_pct=row.get("cpu_pct"),
                ram_gb=row.get("ram_gb"),
            )
        self._paint()
        return self._selection

    def select_key(self, key: str) -> Selection | None:
        view = self._view
        row = next((item for item in view.all_processes if item.get("key") == key), None) if view else None
        if row is None:
            self._selection = None
            self._selected_key = None
        else:
            self._selected_key = key
            self._selection_exited = False
            self._selection = Selection(rank=int(row["rank"]), name=str(row["name"]),
                                        cpu_pct=row.get("cpu_pct"), ram_gb=row.get("ram_gb"))
        self._paint()
        return self._selection

    def _answer(self, question: str) -> None:
        """Record the question, then answer it -- or say why it cannot be.

        notes/ui.md forbids sending anything to a provider outside the
        existing opt-in path, so with no handler installed this states that
        and shows the local evidence instead. It never guesses an answer.
        """
        self._turns = (*self._turns, ("you", question))
        if self._history_range is not None:
            disclosure = self._history_disclosure() if self._history_disclosure else None
            if self._ask_history is None or disclosure is None:
                self._turns = (*self._turns, ("ai", "AI analysis is not enabled, so nothing was sent anywhere."))
                self._paint()
                return
            self._pending_history_question = question
            self._turns = (*self._turns, ("ai", disclosure + "\n\nSelect Send summary to continue, or Cancel."))
            self._set_history_confirmation(True)
            self._paint()
            return
        request = AskRequest(question=question, about=self._selection)
        if self._ask is None:
            reply = (
                "AI analysis is not enabled, so nothing was sent anywhere. "
                "Run 'whyslowpc config' to enable it. Measured locally: "
                + (request.about.evidence() if request.about
                   else "no process is selected; open the PROCESSES tab and pick one.")
            )
        else:
            try:
                reply = self._ask(request)
            # Deliberately broad: a provider can raise anything its HTTP or
            # JSON stack raises, and a monitoring dashboard that dies because
            # an optional AI call failed is worse than one that says so.
            except Exception as exc:  # noqa: BLE001
                reply = f"The AI request failed, so there is no answer: {exc}"
        self._turns = (*self._turns, ("ai", reply))
        self._paint()

    def _send_history(self) -> None:
        question = self._pending_history_question
        if question is None or self._history_range is None or self._ask_history is None:
            return
        self._pending_history_question = None
        self._set_history_confirmation(False)
        try:
            reply = self._ask_history(AskRequest(question=question, history_range="last_24_hours"))
        except Exception as exc:  # noqa: BLE001
            reply = f"The AI request failed, so there is no answer: {exc}"
        self._turns = (*self._turns, ("ai", reply))
        self._paint()

    def _set_history_confirmation(self, visible: bool) -> None:
        self.query_one("#history_consent", Horizontal).display = visible

    def _ask_context(self) -> Any:
        if self._history_range == "last_24_hours":
            return "Ask AI about the last 24 hours. Your question is sent only after you review and confirm the summary disclosure."
        return render.selection(self._selection)


def run_dashboard(
    version: str = "0.1.0", ask: AskHandler | None = None,
    ask_history: AskHandler | None = None, history_disclosure: HistoryDisclosure | None = None,
) -> None:
    """Entry point. Starts the sampler, guarantees it is stopped on exit."""
    from whyslowpc.ai.history import history_disclosure as default_history_disclosure
    from whyslowpc.ai.history import make_history_handler
    from whyslowpc.analyzer.rules import analyze
    from whyslowpc.collector.sampler import Sampler
    from whyslowpc.store import HistoryStore

    sampler = Sampler(interval_s=2.0)
    sampler.start()
    try:
        with HistoryStore() as history_store:
            Dashboard(
                sampler, version=version, analyze=analyze, ask=ask,
                ask_history=ask_history or make_history_handler(history_store),
                history_disclosure=history_disclosure or default_history_disclosure,
                history_store=history_store,
            ).run()
    except KeyboardInterrupt:  # pragma: no cover - Textual handles this itself
        pass
    finally:
        sampler.stop()
