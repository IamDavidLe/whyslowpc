# Terminal UI specification

A target for the three data-dense views — **Overview**, **Processes** and
**History** — supplied by the owner on 2026-12-12 and reconciled here against
[`ui.md`](ui.md) and [`architecture-rule.md`](architecture-rule.md).

The visual language is drawn from `btop`, `htop` and `i7z`: dense bordered
panels, compact bar-plus-number readouts, colour carrying status, and
keyboard-first interaction. They are inspiration, not a target to copy. Their
screenshots are deliberately **not** vendored here — this repository is public,
and those projects carry their own licences. Any future asset addition requires
an explicit licence and attribution review.

## Three resolved conflicts

The source document contradicted binding rules in three places. The owner
decided each. These resolutions take precedence over the source document, and
the source document has no force where it disagrees.

### No process termination. Ever.

WhySlowPC must not **terminate, kill, suspend or modify** a process.

The source required `Terminate` behind confirmation, and a "double-confirmed
termination" in its checklist. **Rejected.** `ui.md` keeps all system access
read-only and never kills processes; `architecture-rule.md` §10 forbids
elevated privileges. Read-only is the product's identity, not a setting — the
dashboard subtitle says so.

The process panel offers `Inspect` and explains safe investigation steps, and
where the platform supports it, hands off to Activity Monitor, Task Manager or
an equivalent system tool. The user acts in a tool that already owns that risk.

**Do not design a confirmation flow for a destructive action the product does
not perform.** There is nothing to confirm.

### No raw PIDs, usernames or paths. In any view.

The source permitted them as optional columns "shown interactively only when
the user deliberately opens process detail". **Rejected.** `ui.md` forbids raw
paths, mount names, usernames, command lines and PIDs in *any* screen, report,
log, prompt or AI context, and states "no raw PID column".

A raw PID must not appear in the dashboard, in process detail, in exports, in
**screenshots**, in AI prompts, or in any other public-facing output.
Deliberate selection does not make PID disclosure safe: the screen is shared,
recorded and screenshotted.

The inspection panel identifies a process by its redacted display name plus its
per-scan ordinal — `process #1` — exactly as `ui.md` already specifies.
Preserve that stable private identity design; do not replace it.

### Five tabs, not four.

The source's navigation was `Overview | Processes | History | Help`, dropping
the shipped DIAGNOSTICS and ASK AI tabs. **Rejected.** The navigation stays
`OVERVIEW · PROCESSES · DIAGNOSTICS · HISTORY · ASK AI`.

ASK AI is the AI opt-in path and the source offers no replacement for it.
DIAGNOSTICS is the rule engine's own view; folding it into Overview as
"potential bottlenecks" would mean rebuilding shipped, tested UI, including
work currently in flight.

**Do not add a Help tab.** Help remains reachable through `?`.

## Shared rules

- Readable at 100 × 30. On narrower terminals **preserve meaning**: stack or
  hide secondary detail where necessary. Never truncate diagnostic prose,
  recommendations, history values or capability explanations merely to fit the
  layout. Follow the sanitiser and output-boundary rules from #67.
- Explicit units everywhere: `%`, `GiB`, `MiB/s`, `ms`, and a local timestamp.
- Colour is a supporting signal, never the only one. Every warning also carries
  a text label: `WARNING`, `CRITICAL`.
- Severity palette: green healthy, yellow watch, red critical, cyan
  neutral/selection, dim grey unavailable or historical.
- Show data freshness (`sampled 3s ago`) and capability limits. An
  unavailable metric reads `not checked` or `Not available on this OS` with a
  reason — never `0%`, and never "healthy".
- Global keys: `1`–`5` tabs, `/` search, `?` help, `q` quit, shown in the footer.

## 1. Overview

One honest answer to "is my computer slow right now, why, and what should I
do?"

- **Status strip** — app name, active view, overall state (`HEALTHY`, `WATCH`,
  `SLOW`, `CRITICAL`), last sample time, interval, OS summary.
- **Resource cards** — CPU, memory, disk, network. Each a compact bar plus a
  number: `RAM  13.8 / 16.0 GiB  [██████████████░░] 86%`. Per-process network
  only where it is measurable without elevated privileges.
- **Recent trend** — sparklines for CPU, RAM, swap, disk I/O and network over
  the recent window, with the range stated and a `no history yet` first-run
  state.
- **Top consumers** — top 5 by the relevant metric, by redacted display name
  and ordinal. Selecting one opens PROCESSES focused on it.
- **Potential bottlenecks** — evidence-backed findings ranked by severity, each
  with title, evidence, confidence and reason. A sustained claim requires
  timestamps actually covering the stated duration.
- **Recommended actions** — safe and specific. Full sentences, never truncated.

## 2. Processes

Find a resource-hungry process and understand it, without turning the table
into unexplained noise.

- **Search and filters** — `/` searches the redacted display name. Filters:
  All, User, System, High CPU, High RAM, High disk I/O, Recently alerted. Show
  active filter and count: `Filter: High CPU · 4 of 167 processes`.
- **Table** — display name, CPU %, RAM, disk R/W, state, runtime. **No PID
  column, no user column, no command path.**
- **Selection stability** — values update without the selected row jumping.
  Selection is preserved by a stable private identity across reordering and
  refreshes. **Do not key selection by row position, visible rank or raw PID.**
  This is a tested invariant (#37); see the reorder test.
- **Inspection panel** — `Enter` opens it. Plain language: what it is, why it
  is consuming resources, whether it is a known background service, why it was
  flagged. Facts and inference stay visibly separate: `Observed: 91% CPU for
  70s.` against `Possible explanation: browser tab or extension workload.`
  Recent mini-trends and alert occurrences. Actions: inspect parent, open in
  the platform's own tool. No terminate.
- **Service explanations** — a short purpose label for recognised services.
  Unknown stays `Unknown process — no trusted description available`. Never
  invent a description from a filename.
- Unavailable per-process metrics show `N/A` with the reason in Help.

## 3. History

"What happened when my computer became slow earlier?"

- **Time range** — presets `15m`, `1h`, `6h`, `24h`, `7d`, and custom where
  persisted history exists. Show local start/end and sample resolution. Zoom
  and pan work without a mouse.
- **Charts** — CPU, RAM and memory pressure, swap and swap activity, disk
  throughput and saturation, network. Aligned time axes so spikes can be
  compared. Downsampling is labelled: `1-minute averages`.
- **Alert timeline** — alerts at their true timestamps. Selecting one
  highlights its evidence window and opens its explanation, retaining rule
  name, severity, observed value, threshold, window and remediation.
- **Investigation mode** — from a spike or alert, a correlation summary: top
  processes around the event, simultaneous resource changes, collector
  confidence. Uncertainty is stated, not implied: `CPU and disk activity rose
  together; the collector cannot establish that one caused the other.` Jump to
  PROCESSES with the relevant filter, and back to the same window.
- **Gaps** — sleep/wake gaps, app-closed periods and missed samples are marked.
  **A gap is never drawn as a flat healthy line.**
- Retention is bounded and documented. If historical collection was never
  enabled, say so and offer the watcher rather than implying nothing happened.

## Acceptance

1. OVERVIEW shows current pressure, recent trend, top consumers and
   evidence-backed actions on one screen.
2. PROCESSES searches, filters and sorts without losing the selection, and
   inspects a process with a clear explanation.
3. HISTORY selects a previous spike or alert, shows its exact evidence window,
   and investigates correlated metrics without a false causal claim.
4. A report exports with no raw PID, username or home path — and no screen
   displays one either.

## Where this lands

This document is a target, not a schedule. Most of it maps onto open issues:
history ranges and the alert timeline to #60 and #4, capability states and
per-process network to #22, redaction boundaries to #67. Genuinely new are the
Processes search, filter and sort bar, the inspection panel and investigation
mode. None of it is assigned here.
