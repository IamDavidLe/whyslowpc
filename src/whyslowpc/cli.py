"""Public command surface for the small system monitor."""

import sys
from pathlib import Path
from typing import TYPE_CHECKING

import typer
from rich.console import Console
from rich.markup import escape

from whyslowpc import __version__
from whyslowpc.analyzer import analyze_results, healthy_message, result_payload

if TYPE_CHECKING:
    from whyslowpc.store import HistoryStore

app = typer.Typer(help="See a read-only snapshot of your computer's resource use.",
                  invoke_without_command=True, no_args_is_help=False)
service_app = typer.Typer(help="Manage the background watcher (coming later).")
app.add_typer(service_app, name="service")
SEVERITY_STYLE = {"critical": "bold red", "warning": "yellow", "info": "cyan"}


def _collect_scan_snapshot() -> dict:
    """Keep the collector boundary in one place for live scan integration."""
    from whyslowpc.collector import collect

    return collect(duration_s=30.0, interval_s=5.0)


def _analyze_snapshot(snapshot: dict) -> list:
    """Inject observed capabilities; rules must never infer them from an OS name."""
    from whyslowpc.collector.capabilities import detect_capabilities

    return analyze_results(snapshot, detect_capabilities())


def _debug(ctx: typer.Context) -> bool:
    return bool((ctx.obj or {}).get("debug", False))


def _ai_diagnosis(console: Console, snapshot: dict, findings: list, results: list) -> str | None:
    """Best-effort AI text for a report; a failure is reported, never fatal."""
    from dataclasses import asdict

    from whyslowpc.ai.base import ProviderUnavailable
    from whyslowpc.ai.commands import diagnose_for_report

    try:
        return diagnose_for_report(
            snapshot, [asdict(finding) for finding in findings], console.print,
            [result_payload(result) for result in results],
        )
    except ProviderUnavailable as exc:
        console.print(f"{exc} The report will contain the local findings only.")
        return None


def _remember(snapshot: dict, findings: list) -> None:
    """Fold this scan into the seven-day history. Never fatal.

    History is a convenience, not a dependency: a database that cannot be
    opened or written must not cost the user the diagnosis they asked for.
    HistoryStore already degrades silently after saying one line, so this only
    has to guard against the import or construction itself failing.
    """
    try:
        from whyslowpc.store import HistoryStore

        with HistoryStore() as store:
            store.record(snapshot, findings)
    except Exception as exc:  # noqa: BLE001 - history must never break a scan
        print(f"whyslowpc: history not updated ({type(exc).__name__}).", file=sys.stderr)


def _scan(as_json: bool) -> None:
    console = Console()
    if as_json:
        snapshot = _collect_scan_snapshot()
    else:
        with console.status("Checking your PC for 30 seconds…"):
            snapshot = _collect_scan_snapshot()
    results = _analyze_snapshot(snapshot)
    findings = [result.finding for result in results if result.finding is not None]
    _remember(snapshot, findings)
    if as_json:
        from whyslowpc import report as report_module

        typer.echo(report_module.to_json(snapshot, findings, results=results))
        return
    if not findings:
        skipped = [result for result in results if result.outcome == "not_checked"]
        if skipped:
            console.print("No problem was found in the checks that completed.")
        else:
            console.print(healthy_message(snapshot))
    else:
        for finding in findings:
            style = SEVERITY_STYLE[finding.severity]
            console.print(f"[{style}]{finding.severity.upper()}[/] {escape(finding.evidence)}")
            console.print(f"  Try: {escape(finding.suggested_fix)}")
    skipped = [result for result in results if result.outcome == "not_checked"]
    if skipped:
        console.print("What Could Not Be Checked on This Computer:")
        for result in skipped:
            console.print(f"- {escape(result.rule.replace('_', ' '))}: {escape(result.reason or '')}")


@app.callback()
def main(ctx: typer.Context,
         json_output: bool = typer.Option(False, "--json", help="Debug: print the raw snapshot as JSON."),
         debug: bool = typer.Option(False, "--debug", help="Show full errors instead of one line."),
         version: bool = typer.Option(False, "--version", help="Show the version and exit.")) -> None:
    ctx.obj = {"json": json_output, "debug": debug}
    if version:
        typer.echo(__version__)
        raise typer.Exit()
    if ctx.invoked_subcommand is None:
        # notes/ui.md makes the bare command the live dashboard. --json and a
        # non-interactive stdout keep the old one-shot behaviour, so piping and
        # scripting are unaffected and no TUI is started where none can render.
        if json_output or not sys.stdout.isatty():
            _scan(json_output)
        else:
            from whyslowpc.ui.dashboard import run_dashboard
            run_dashboard(__version__)


@app.command(help="Show a quick, one-shot overview of this computer's resource use.")
def status(seconds: float = typer.Option(6.0, "--seconds", help="How long to observe.")) -> None:
    """The non-interactive counterpart to the dashboard.

    Same view model, same renderers, so the two can never disagree about what
    was measured or about what could not be checked.
    """
    from whyslowpc.analyzer.rules import analyze
    from whyslowpc.collector import collect
    from whyslowpc.ui import render
    from whyslowpc.ui.model import build_view
    from whyslowpc.ui.theme import build_console

    console = build_console()
    snapshot = collect(duration_s=max(2.0, seconds), interval_s=2.0)
    view = build_view(snapshot, analyze(snapshot))
    console.print(render.header(view, __version__))
    console.print()
    console.print(render.health_summary(view))
    console.print()
    console.print(render.cpu_history(view))
    console.print()
    console.print(render.processes(view))
    console.print()
    console.print(render.limits(view))


@app.command(help="Check this PC for 30 seconds and explain what may be slowing it down.")
def scan(ctx: typer.Context) -> None:
    _scan(bool((ctx.obj or {}).get("json", False)))


@app.command(help="Show the top resource-using processes live.")
def top(once: bool = typer.Option(False, "--once", help="Render one sample and exit.")) -> None:
    from rich.live import Live
    from rich.table import Table

    from whyslowpc.collector import Sampler

    sampler = Sampler()
    sampler.start()

    def render() -> Table:
        sample = sampler.snapshot()["samples"][-1]
        table = Table(title="Top processes")
        for heading in ("PID", "Name", "CPU %", "RAM GB", "Write B/s"):
            table.add_column(heading)
        for process in sample["procs"]:
            table.add_row(str(process["pid"]), process["name"],
                          f'{process["cpu_pct"]:.1f}', f'{process["ram_gb"]:.2f}',
                          f'{process["io_write_bps"]:.0f}')
        return table

    try:
        if once:
            Console().print(render())
            return
        with Live(render(), refresh_per_second=1) as live:
            while True:
                import time

                time.sleep(5)
                live.update(render())
    finally:
        sampler.stop()


def _pending() -> None:
    typer.echo("Not implemented yet.")
    raise typer.Exit(code=2)


@app.command(help="Ask your chosen AI provider to explain the findings.")
def ask(dry_run: bool = typer.Option(False, "--dry-run",
                                     help="Show exactly what would be sent, and send nothing.")) -> None:
    from whyslowpc.ai.commands import run_ask

    run_ask(dry_run=dry_run)


@app.command(help="Save a shareable report of this PC's findings.")
def report(
    ctx: typer.Context,
    output: str | None = typer.Option(None, "--output", "-o",
                                      help="Where to save it. Defaults to the current folder."),
    report_format: str = typer.Option("html", "--format",
                                      help="html, markdown, or json."),
    with_ai: bool = typer.Option(False, "--ai",
                                 help="Include an AI explanation, if a provider is configured."),
) -> None:
    from whyslowpc import report as report_module

    formats = {"html": ".html", "markdown": ".md", "md": ".md", "json": ".json"}
    suffix = formats.get(report_format.strip().lower())
    if suffix is None:
        typer.echo("Format must be html, markdown, or json.", err=True)
        raise typer.Exit(code=2)
    # An explicit --format wins; otherwise the filename decides, so that
    # `report -o notes.md` does not quietly write HTML into a .md file.
    source = ctx.get_parameter_source("report_format")
    if (source is None or source.name == "DEFAULT") and output:
        from_name = Path(output).suffix.lower()
        if from_name in set(formats.values()):
            suffix = from_name

    console = Console()
    with console.status("Checking your PC for 30 seconds…"):
        snapshot = _collect_scan_snapshot()
    results = _analyze_snapshot(snapshot)
    findings = [result.finding for result in results if result.finding is not None]

    ai_text: str | None = None
    if with_ai:
        ai_text = _ai_diagnosis(console, snapshot, findings, results)

    builder = {".html": report_module.to_html, ".md": report_module.to_markdown,
               ".json": report_module.to_json}[suffix]
    text = builder(snapshot, findings, ai_text, results)

    target = Path(output) if output else Path.cwd() / f"whyslowpc-report{suffix}"
    if target.is_dir():
        target = target / f"whyslowpc-report{suffix}"
    try:
        target.write_text(text, encoding="utf-8")
    except OSError as exc:
        typer.echo(f"Could not save the report to {target}: {exc.strerror or exc}", err=True)
        if _debug(ctx):
            raise
        raise typer.Exit(code=1) from exc
    console.print(f"Saved {target}")


@app.command(help="Show when slowdowns happened over the last 7 days and what was recorded.")
def history(
    days: int = typer.Option(7, "--days", min=1, max=7,
                             help="How many days back to show (7 is all that is kept)."),
) -> None:
    from whyslowpc.store import HistoryStore

    console = Console()
    with HistoryStore() as store:
        if not store.available:
            # Not an error exit: history is optional and the rest of the tool
            # works. Saying "no slowdowns" here would be the exact dishonesty
            # notes/product-vision.md forbids.
            console.print("[yellow]History is not available, so nothing can be shown "
                          "about the past.[/]")
            console.print(f"  Reason: {escape(store.unavailable_reason or 'unknown')}")
            console.print("  Live checks still work: run [bold]whyslowpc scan[/].")
            raise typer.Exit(code=0)
        _render_history(console, store, days)


def _render_history(console: Console, store: "HistoryStore", days: int) -> None:
    """Print the timeline. Separates "nothing was wrong" from "nothing was recorded"."""
    from whyslowpc.store import iter_days

    records = store.minutes(days=days)
    episodes = store.episodes(days=days)
    console.print(f"[bold]SLOWDOWN HISTORY — LAST {days} DAY{'' if days == 1 else 'S'}[/]")
    if not records:
        console.print("\nNothing has been recorded yet, so there is nothing to compare "
                      "against. This is not a clean bill of health.")
        console.print("Run [bold]whyslowpc scan[/] a few times and history will build up.")
        return

    by_day: dict[str, list] = {}
    for episode in episodes:
        day = _local(episode.start_utc).strftime("%Y-%m-%d")
        by_day.setdefault(day, []).append(episode)

    for day, day_records in iter_days(records):
        heading = _local(day_records[0].minute_utc).strftime("%a %d %b")
        covered = len(day_records)
        console.print(f"\n[bold]{heading}[/]  "
                      f"[dim]{covered} minute{'' if covered == 1 else 's'} recorded[/]")
        found = by_day.get(day, [])
        if not found:
            console.print("  No problem was detected in the minutes that were recorded.")
            continue
        for episode in found:
            style = SEVERITY_STYLE.get(episode.severity, "")
            start = _local(episode.start_utc).strftime("%H:%M")
            end = _local(episode.end_utc).strftime("%H:%M")
            span = f"{start}–{end}" if episode.end_utc != episode.start_utc else start
            peaks = []
            if episode.peak_cpu_pct is not None:
                peaks.append(f"peak CPU {episode.peak_cpu_pct:.0f}%")
            if episode.peak_ram_pct is not None:
                peaks.append(f"peak RAM {episode.peak_ram_pct:.0f}%")
            detail = f"  [dim]{', '.join(peaks)}[/]" if peaks else ""
            console.print(f"  {span:<13} [{style}]{episode.severity.upper():<8}[/] "
                          f"{escape(episode.cause):<20} "
                          f"{episode.minutes} min{detail}")

    recorded_days = {day for day, _ in iter_days(records)}
    missing = days - len(recorded_days)
    if missing > 0:
        console.print(f"\n[dim]{missing} of the last {days} days have no records at all. "
                      "That means the tool was not running, not that the computer was "
                      "fine.[/]")


def _local(epoch: int):
    from datetime import datetime, timezone

    return datetime.fromtimestamp(epoch, tz=timezone.utc).astimezone()


@app.command(name="config", help="View or change settings. Shows them when given no options.")
def config_command(
    provider: str | None = typer.Option(None, "--provider",
                                           help="claude, openai, ollama, or none."),
    model: str | None = typer.Option(None, "--model", help="Model name for that provider."),
    daily_cap: int | None = typer.Option(None, "--daily-cap",
                                            help="Most AI calls to allow per day."),
    set_key: bool = typer.Option(False, "--set-key",
                                 help="Type an API key to store in your OS keychain."),
) -> None:
    from whyslowpc.ai.base import ProviderUnavailable
    from whyslowpc.ai.commands import run_config

    try:
        run_config(provider=provider, model=model, daily_cap=daily_cap, set_key=set_key)
    except (ValueError, ProviderUnavailable) as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(code=2) from exc


@service_app.callback(invoke_without_command=True)
def service(ctx: typer.Context) -> None:
    if ctx.invoked_subcommand is None:
        _pending()


@service_app.command(help="Start the watcher at login (coming later).")
def install() -> None:
    _pending()


@service_app.command(help="Stop starting the watcher at login (coming later).")
def uninstall() -> None:
    _pending()


if __name__ == "__main__":
    app()
