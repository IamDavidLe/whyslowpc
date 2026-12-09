"""The live monitoring dashboard: `whyslowpc` with no arguments.

Textual is used only here, as notes/ui.md requires. Everything it shows is
produced by ui.model and ui.render, so the dashboard cannot disagree with the
one-shot commands about what was measured.

Sampling runs on the Textual thread-worker, not on the redraw path: the UI
updates every 2 seconds from whatever the sampler last produced, while
collection keeps its own slower cadence. A redraw therefore never triggers a
probe, which is what keeps an expensive probe from running many times a second.
"""

from __future__ import annotations

from typing import Any, ClassVar

from textual.app import App, ComposeResult
from textual.containers import Vertical
from textual.widgets import Footer, Static

from whyslowpc.ui import render
from whyslowpc.ui.model import HealthView, build_view
from whyslowpc.ui.theme import BACKGROUND, MUTED, PRIMARY

UI_REFRESH_S = 2.0


class Dashboard(App[None]):
    """Live view. Read-only: it starts no process and changes no setting."""

    CSS = f"""
    Screen {{ background: {BACKGROUND}; }}
    #body {{ padding: 1 2; }}
    .block {{ margin-bottom: 1; }}
    .rule {{ color: {MUTED}; }}
    Footer {{ background: {BACKGROUND}; color: {PRIMARY}; }}
    """

    # Only keys that are actually implemented appear here; notes/ui.md requires
    # the footer to advertise nothing that does not work.
    BINDINGS: ClassVar = [
        ("q", "quit", "Quit"),
        ("r", "refresh_now", "Refresh"),
        ("h", "toggle_history", "History"),
        ("p", "toggle_processes", "Processes"),
    ]

    def __init__(self, sampler: Any, version: str = "0.1.0", analyze: Any = None) -> None:
        super().__init__()
        self._sampler = sampler
        self._version = version
        self._analyze = analyze
        self._view: HealthView | None = None
        self._show_history = True
        self._show_processes = True

    def compose(self) -> ComposeResult:
        with Vertical(id="body"):
            yield Static(id="header", classes="block")
            yield Static(id="health", classes="block")
            yield Static(id="history", classes="block")
            yield Static(id="processes", classes="block")
            yield Static(id="limits", classes="block")
            yield Static(id="ai", classes="block")
        yield Footer()

    def on_mount(self) -> None:
        self.refresh_view()
        self.set_interval(UI_REFRESH_S, self.refresh_view)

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
        self.query_one("#health", Static).update(render.health_summary(view))
        history = self.query_one("#history", Static)
        history.display = self._show_history
        history.update(render.cpu_history(view))
        processes = self.query_one("#processes", Static)
        processes.display = self._show_processes
        processes.update(render.processes(view))
        self.query_one("#limits", Static).update(render.limits(view))
        # No AI result is fetched here: notes/ui.md forbids sending anything to a
        # provider without the existing opt-in path, and a dashboard that called
        # out on a timer would bill the user every two seconds.
        self.query_one("#ai", Static).update(render.ai_panel(None))

    def action_refresh_now(self) -> None:
        self.refresh_view()

    def action_toggle_history(self) -> None:
        self._show_history = not self._show_history
        self._paint()

    def action_toggle_processes(self) -> None:
        self._show_processes = not self._show_processes
        self._paint()


def run_dashboard(version: str = "0.1.0") -> None:
    """Entry point. Starts the sampler, guarantees it is stopped on exit."""
    from whyslowpc.analyzer.rules import analyze
    from whyslowpc.collector.sampler import Sampler

    sampler = Sampler(interval_s=2.0)
    sampler.start()
    try:
        Dashboard(sampler, version=version, analyze=analyze).run()
    except KeyboardInterrupt:  # pragma: no cover - Textual handles this itself
        pass
    finally:
        sampler.stop()
