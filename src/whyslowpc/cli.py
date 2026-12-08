"""Public command surface for the small system monitor."""

import json

import typer
from rich.console import Console
from rich.markup import escape

from whyslowpc import __version__
from whyslowpc.analyzer import analyze, healthy_message

app = typer.Typer(help="See a read-only snapshot of your computer's resource use.",
                  invoke_without_command=True, no_args_is_help=False)
service_app = typer.Typer(help="Manage the background watcher (coming later).")
app.add_typer(service_app, name="service")
SEVERITY_STYLE = {"critical": "bold red", "warning": "yellow", "info": "cyan"}


def _collect_scan_snapshot() -> dict:
    """Keep the collector boundary in one place for live scan integration."""
    from whyslowpc.collector import collect

    return collect(duration_s=30.0, interval_s=5.0)


def _scan(as_json: bool) -> None:
    if as_json:
        typer.echo(json.dumps(_collect_scan_snapshot()))
        return
    console = Console()
    with console.status("Checking your PC for 30 seconds…"):
        snapshot = _collect_scan_snapshot()
    findings = analyze(snapshot)
    if not findings:
        console.print(healthy_message(snapshot))
        return
    for finding in findings:
        style = SEVERITY_STYLE[finding.severity]
        console.print(f"[{style}]{finding.severity.upper()}[/] {escape(finding.evidence)}")
        console.print(f"  Try: {escape(finding.suggested_fix)}")


@app.callback()
def main(ctx: typer.Context,
         json_output: bool = typer.Option(False, "--json", help="Debug: print the raw snapshot as JSON."),
         version: bool = typer.Option(False, "--version", help="Show the version and exit.")) -> None:
    ctx.obj = {"json": json_output}
    if version:
        typer.echo(__version__)
        raise typer.Exit()
    if ctx.invoked_subcommand is None:
        _scan(json_output)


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


@app.command(help="Save a shareable report (coming later).")
def report() -> None:
    _pending()


@app.command(help="Show recent slowdown history (coming later).")
def history() -> None:
    _pending()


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
