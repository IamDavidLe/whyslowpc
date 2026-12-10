"""A read-only MCP server, so an AI assistant can diagnose this PC itself.

This is the second way to connect an AI: instead of whyslowpc calling a model
with your API key, your assistant calls whyslowpc with the subscription you
already have. Three tools, no writes, and every payload goes through the same
privacy filter as `whyslowpc ask` -- the assistant on the other end is a third
party, so it sees allowlisted measurements and app names, never paths, process
IDs, command lines, usernames or volume names.

Run it with `whyslowpc-mcp` after `pip install "whyslowpc[mcp]"`.
"""

from __future__ import annotations

from typing import Any

from whyslowpc import __version__
from whyslowpc.ai.redact import compact_summary
from whyslowpc.analyzer import result_payload

SERVER_NAME = "whyslowpc"
_MAX_HISTORY_DAYS = 7


def _collect(duration_s: float) -> dict:
    from whyslowpc.collector import collect

    return collect(duration_s=duration_s, interval_s=5.0)


def _results(snapshot: dict) -> list[dict]:
    from whyslowpc.analyzer import analyze_results
    from whyslowpc.collector.capabilities import detect_capabilities

    return [result_payload(result) for result in analyze_results(snapshot, detect_capabilities())]


def snapshot_payload(duration_s: float = 10.0) -> dict:
    """Redacted measurements only: no findings, no interpretation."""
    snapshot = _collect(duration_s)
    summary = compact_summary(snapshot, [])
    summary.pop("findings", None)
    return {"whyslowpc_version": __version__, "measurements": summary}


def findings_payload(duration_s: float = 30.0) -> dict:
    """Redacted measurements plus what the local rules concluded."""
    snapshot = _collect(duration_s)
    results = _results(snapshot)
    findings = [result["finding"] for result in results if result["finding"] is not None]
    summary = compact_summary(snapshot, findings, results)
    evaluation = summary.pop("rule_evaluation")
    return {
        "whyslowpc_version": __version__,
        "healthy": not findings and not evaluation["not_checked"],
        "findings": summary.pop("findings", []),
        "evaluated_rules": evaluation["evaluated_rules"],
        "not_checked": evaluation["not_checked"],
        "observation_duration_s": evaluation["observation_duration_s"],
        "measurements": summary,
    }


def history_payload(days: int = 7) -> dict:
    """Past slowdowns from the local store, when that store exists yet."""
    span = max(1, min(int(days), _MAX_HISTORY_DAYS))
    try:
        from whyslowpc import store  # type: ignore[attr-defined]
    except ImportError:
        return {
            "whyslowpc_version": __version__,
            "available": False,
            "reason": ("History is not available in this version. Call get_findings for the "
                       "current state of the machine."),
            "days": span,
            "entries": [],
        }
    reader = getattr(store, "recent_findings", None)
    if reader is None:
        return {
            "whyslowpc_version": __version__,
            "available": False,
            "reason": "This build of whyslowpc has no history reader.",
            "days": span,
            "entries": [],
        }
    try:
        entries = reader(days=span)
    except Exception as exc:  # noqa: BLE001 - a broken store must not break the server
        return {
            "whyslowpc_version": __version__,
            "available": False,
            "reason": f"The history database could not be read: {type(exc).__name__}.",
            "days": span,
            "entries": [],
        }
    safe: list[dict[str, Any]] = []
    for entry in entries if isinstance(entries, list) else []:
        if not isinstance(entry, dict):
            continue
        redacted = compact_summary({}, [entry.get("finding", {})])
        safe.append({"minute": str(entry.get("minute", "")),
                     "findings": redacted.get("findings", [])})
    return {"whyslowpc_version": __version__, "available": True, "days": span, "entries": safe}


SNAPSHOT_DESCRIPTION = """\
Measure this computer's current resource use and return the numbers, with no diagnosis.

Returns averaged CPU, memory, swap, disk and network figures for the sampling window, the
operating system, CPU model and core count, total RAM, uptime in days, power mode, and up to
five app names with their CPU and memory totals. Takes about `duration_s` seconds to answer
because it samples the machine live.

A value of null means that measurement is genuinely unavailable on this platform (CPU
temperature and disk-busy time often are) -- treat it as unknown, never as zero. Paths,
process IDs, command lines, usernames and drive names are deliberately absent.

Prefer get_findings when the user asks why the computer is slow; this tool is for when you
want the raw numbers.\
"""

FINDINGS_DESCRIPTION = """\
Diagnose why this computer is slow and return the local rule engine's conclusions.

Each finding has a `cause`, a `severity` of critical, warning or info, the `evidence` that
triggered it, and one safe `suggested_fix`. `healthy` is true when nothing was found, which
is a real answer and not a failure. The same measurements used to reach those conclusions
come back alongside them, so you can quote specific numbers.

`evaluated_rules` says which checks completed. `not_checked` gives the checks that could not
complete and why, so an absent finding means "not detected", not "ruled out". Severity
reflects the effect on the user's machine: critical is slowing them down now, info is worth
knowing.

These findings are read-only observations. Nothing is changed, no process is stopped, and
you should not suggest deleting system files or disabling security software.\
"""

HISTORY_DESCRIPTION = """\
Show when slowdowns happened on this computer over the last few days, up to seven.

Use it to answer "when did this start" or "is this new", for example to connect a slowdown
to a recent update. Each entry is a minute plus the findings recorded then.

If `available` is false, this build keeps no history; `reason` says why, and get_findings
still reports the machine's current state.\
"""


def build_server() -> Any:
    """Register the three read-only tools. Imports the MCP SDK lazily."""
    try:
        from mcp.server.mcpserver import MCPServer
        from mcp.types import ToolAnnotations
    except ImportError as exc:  # pragma: no cover - exercised by the extra being absent
        raise SystemExit(
            "MCP support is not installed. Install whyslowpc[mcp] and run whyslowpc-mcp again."
        ) from exc

    server = MCPServer(
        name=SERVER_NAME,
        instructions=(
            "whyslowpc explains why this computer is slow, in plain language. Call "
            "get_findings first for a diagnosis, get_snapshot for raw numbers, and "
            "get_history to see when slowdowns happened before. Every tool is read-only "
            "and returns only allowlisted measurements: no file paths, process IDs, "
            "command lines or usernames. A null measurement is unavailable on this "
            "platform, not zero."
        ),
    )
    read_only = ToolAnnotations(read_only_hint=True, destructive_hint=False, open_world_hint=False)

    @server.tool(name="get_snapshot", description=SNAPSHOT_DESCRIPTION, annotations=read_only)
    def get_snapshot(duration_s: float = 10.0) -> dict:
        return snapshot_payload(duration_s=max(5.0, min(float(duration_s), 60.0)))

    @server.tool(name="get_findings", description=FINDINGS_DESCRIPTION, annotations=read_only)
    def get_findings(duration_s: float = 30.0) -> dict:
        return findings_payload(duration_s=max(5.0, min(float(duration_s), 60.0)))

    @server.tool(name="get_history", description=HISTORY_DESCRIPTION, annotations=read_only)
    def get_history(days: int = 7) -> dict:
        return history_payload(days=days)

    return server


def main() -> None:
    """Entry point for the `whyslowpc-mcp` command: stdio transport."""
    build_server().run(transport="stdio")


if __name__ == "__main__":
    main()
