"""Turning collector data into something safe to print.

Two separate jobs, both mandatory before any process reaches a screen:

1. **Privacy.** No PIDs, paths, mount names, usernames or command lines appear
   in any screen, log, prompt or AI context (notes/ui.md, "Design system").
   A process is identified by a sanitised display name plus a per-scan ordinal.

2. **Terminal safety.** A process name is attacker-influenced text. A name
   containing an ANSI escape, a newline, or a right-to-left override can move
   the cursor, forge output, or break table layout. Everything is stripped to
   printable characters before it is handed to Rich or Textual.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any

from rich.text import Text

#: A complete ANSI/CSI escape sequence. Stripped as a unit: removing only the
#: ESC byte would leave readable residue like "[31m" on screen, and worse,
#: Rich would then parse those brackets as markup.
_ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b[@-_]")

#: C0/C1 control characters, plus the bidirectional overrides that let a name
#: render as something other than what it says.
_UNSAFE = re.compile(r"[\x00-\x1f\x7f-\x9f\u200b-\u200f\u2028-\u202e\u2066-\u2069]")

#: Absolute POSIX path, Windows drive path, or UNC path.
_PATH_LIKE = re.compile(r"^(/|[A-Za-z]:[\\/]|\\\\)")

MAX_NAME = 24


def safe_name(raw: object, *, max_length: int = MAX_NAME) -> str:
    """A process name that cannot alter the terminal or exceed its column."""
    if not isinstance(raw, str) or not raw.strip():
        return "unknown"
    text = _UNSAFE.sub("", _ANSI.sub("", unicodedata.normalize("NFC", raw))).strip()
    # A path-like name ("/usr/libexec/foo", "C:\\Users\\mac\\app.exe") would
    # publish a filesystem layout and possibly the account name, so keep only
    # the final component. Applied only when the name really looks like a path,
    # so an ordinary name containing a slash is not silently truncated.
    if _PATH_LIKE.match(text):
        text = text.replace("\\", "/").rsplit("/", 1)[-1].strip()
    if not text:
        return "unknown"
    return text if len(text) <= max_length else text[: max_length - 1] + "…"


def rich_text(raw: object, style: str = "") -> Text:
    """Untrusted text as a Rich Text object, never as a markup string.

    ``Console.print("[red]x")`` parses markup, so a process literally named
    "[red]" would restyle the rest of the line. A Text object is rendered
    verbatim. Every screen uses this for collector-supplied names.
    """
    return Text(safe_name(raw), style=style)


def process_label(rank: int) -> str:
    """The only permitted way to refer to a specific process. Never a PID."""
    return f"process #{rank + 1}"


def safe_processes(snapshot: dict[str, Any], limit: int = 5) -> list[dict[str, Any]]:
    """Top processes as display rows: rank, sanitised name, cpu, ram. No PID.

    The ordinal is positional within this scan, matching the probe-label
    convention already used in the collector.
    """
    samples = [s for s in snapshot.get("samples", []) if isinstance(s, dict)]
    procs = samples[-1].get("procs", []) if samples else []
    rows: list[dict[str, Any]] = []
    for rank, proc in enumerate(procs[:limit]):
        if not isinstance(proc, dict):
            continue
        rows.append({
            "rank": rank + 1,
            "label": process_label(rank),
            "name": safe_name(proc.get("name")),
            "cpu_pct": proc.get("cpu_pct"),
            "ram_gb": proc.get("ram_gb"),
        })
    return rows
