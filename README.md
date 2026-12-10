# whyslowpc

Find out why your PC is slow, explained in plain English, with optional AI (Claude, OpenAI, Ollama).

Task Manager and Activity Monitor show you *what* is happening. `whyslowpc` tells you **why it
matters and what to do**, and it is careful to use almost nothing itself while doing so.

```
$ whyslowpc scan
CRITICAL  RAM is 94% full and swap use is rising. The PC may move work to slower storage.
          Try: Close unused tabs or apps, then check whether memory use falls.
WARNING   The disk was over 90% busy for the last 3 checks (98% now), so files and apps may
          open slowly.
          Try: Pause large downloads or file copies and check whether disk busy time drops.
INFO      Battery saver is capping CPU speed.
          Try: Plug in the laptop.
```

When nothing is wrong, it says so:

```
$ whyslowpc scan
No clear problem found in the available measurements. CPU 20%, RAM 66%.
```

## Install

```bash
pipx install whyslowpc              # recommended: isolated, command on your PATH
pip install whyslowpc               # rules only, no AI, no network
pip install "whyslowpc[claude]"     # + Claude
pip install "whyslowpc[openai]"     # + OpenAI
pip install "whyslowpc[ollama]"     # + a free local model via Ollama
pip install "whyslowpc[all]"        # every provider
```

Python 3.10 or newer. Windows 10/11, macOS 12+, and Ubuntu 22.04+ are tested on every change.

## Commands

| Command | What it does |
| --- | --- |
| `whyslowpc` | The live dashboard: tabs for overview, processes, limits, and asking the AI |
| `whyslowpc status` | A one-shot overview of what this computer is doing right now |
| `whyslowpc scan` | A 30-second check, then the findings in plain English |
| `whyslowpc history` | When slowdowns happened over the last seven days, and what was found |
| `whyslowpc top` | Live view of the heaviest processes |
| `whyslowpc ask` | Send the findings to your chosen AI model for a fuller explanation |
| `whyslowpc ask --dry-run` | Print exactly what *would* be sent, and send nothing |
| `whyslowpc report` | Save a shareable report (`--format html`, `markdown`, or `json`) |
| `whyslowpc config` | Choose an AI provider, model, and daily call cap |
| `whyslowpc --json` | The documented [machine-readable payload](docs/json-payload.md), for scripts |
| `whyslowpc-mcp` | Serve the read-only tools to an AI assistant (see below) |

Run `whyslowpc` with no arguments and you get the dashboard, as long as you are at a terminal.
Pipe it, redirect it, or add `--json`, and it falls back to the one-shot scan instead, so
scripts keep working unchanged.

`service install` is in progress.

## It never changes anything

Version 1 is strictly read-only. It never ends a process, edits a setting, or deletes a file. It
tells you what it found and leaves the decision to you.

## Resource budget

A tool that diagnoses slowness must never become the cause of it. These are hard limits, measured
on every release (the CI job that fails the build on a regression is in progress):

| Budget | Target | Measured over a full hour |
| --- | --- | --- |
| Average CPU | under 0.5% | **0.42%** |
| Memory | under 40 MB | **17.3 MB** steady state (23.5 MB start-up peak) |
| Startup time | under 1 s | **0.15 s** |
| Network | zero unless you ask | zero |

It samples every 5 seconds, keeps ten minutes in a fixed-size buffer, and imports the AI libraries
only when an AI call actually happens.

## Privacy

**Nothing leaves your computer unless you run `whyslowpc ask` or `whyslowpc report --ai`.** The
rule engine is entirely local and offline, and there is no telemetry of any kind — not to the
author, not to anyone.

<details>
<summary>What gets sent when you do ask an AI, and what never does</summary>

Before anything is sent, the data passes through a filter that builds a fresh summary containing
**only** approved numeric measurements and app names. It is an allowlist, not a blocklist, so a new
field is excluded until someone deliberately adds it.

Never sent: file paths, your username, process IDs, command-line arguments (they can contain
tokens and passwords), drive and volume names, timestamps, or raw error text.

Sent: your OS name and version, CPU model and core count, total RAM, uptime in days, power mode,
averaged CPU/RAM/disk/network/temperature numbers, up to five app names with their CPU and memory
totals, and the local findings.

Run `whyslowpc ask --dry-run` to see the exact payload for your own machine before any key is set
up. The summary is capped at 4 KB.

For complete privacy, run `whyslowpc config --provider ollama`: the model runs on your own
machine and the request never touches the internet.
</details>

<details>
<summary>API keys</summary>

Keys are stored in your operating system's keychain (Windows Credential Manager, macOS Keychain,
or the Linux secret service) via `whyslowpc config --set-key`, never in a plain-text file. They are
never logged and never printed, including by `whyslowpc config`.

A ChatGPT or Claude chat subscription does **not** include API access. You need either an API key
from the provider's developer console, or Ollama, which is free.

A diagnosis is a few thousand tokens. There is a daily cap (20 calls by default,
`--daily-cap` to change it), answers are cached while nothing has changed, and the estimated cost
is shown before each call.
</details>

## Or let your own assistant do it

Instead of giving whyslowpc an API key, you can let Claude Desktop, Claude Code or Codex call
whyslowpc with the subscription you already have:

```bash
pip install "whyslowpc[mcp]"
```

Then point your assistant at the `whyslowpc-mcp` command and ask it "why is my PC slow?". It gets
three **read-only** tools — `get_snapshot`, `get_findings`, `get_history` — and no tool that can
change anything. Setup for each assistant is in [docs/mcp.md](docs/mcp.md).

The same privacy filter applies: an assistant is a third party just as an API is.

## The AI never speaks alone

`whyslowpc ask` always prints the local rule findings alongside the AI's explanation. The rules are
the diagnosis; the AI only puts it into words. If a model contradicts the measurements, you can see
that it has. The prompt also forbids suggesting that you delete system files or disable security
software, and the measurements are passed to the model as untrusted data rather than as
instructions.

## Development

```bash
git clone https://github.com/IamDavidLe/whyslowpc
cd whyslowpc
python -m venv .venv && . .venv/bin/activate
pip install -e '.[dev]'
pytest && ruff check src tests && mypy src/whyslowpc
```

Tests use recorded snapshots in `tests/fixtures/`, so no test needs a genuinely slow machine and
none of them touch the network. Nothing in the suite writes to your real application data
folder: `tests/conftest.py` redirects it for every test.

### The specifications

Four documents in `notes/` govern this project, and a change that contradicts one is wrong
even if the tests pass. Read the relevant one before changing anything it covers:

| File | Read it before changing |
|---|---|
| `notes/product-vision.md` | What the tool is for, and what it must never claim |
| `notes/architecture-rule.md` | Collectors, rules, AI behaviour, process boundaries |
| `notes/ui.md` | Any screen, report, prompt or log |
| `notes/fixing-problem.md` | Delivery order, ownership, and what is blocked on what |

The rule they share, and the one worth memorising: **never turn missing data into
"healthy."** A metric this computer cannot measure is reported as not checked, with a
reason — never as zero, and never silently dropped.

### What CI checks

A pull request runs the full Python matrix (3.10 to 3.13) on Ubuntu and Windows, and **one**
macOS job. `required` is the single check that gates a merge, and it deliberately excludes
macOS: runners for it are heavily contended here, and a job that never got a runner should
read as missing coverage rather than as a broken change. Pushes to `main` and a nightly run
still cover the whole macOS matrix.

A macOS job that genuinely fails still shows red, and it still matters. **Do not merge a
change to the collector, a platform adapter or the platform data folder until at least one
real macOS job has completed** — not queued, not cancelled. Re-run the workflow, or trigger
the full matrix by hand with `workflow_dispatch`, until one does.

## Licence

MIT.
