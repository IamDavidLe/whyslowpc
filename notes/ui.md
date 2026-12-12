# UI

See also [`terminal-ui-spec.md`](terminal-ui-spec.md) for the Overview, Processes
and History view targets. Where that document and this one disagree, this one
wins: it resolved three conflicts in the source against these rules.

You are implementing the terminal experience for whyslowpc. Follow this specification exactly. Do not change diagnostic rules, collector semantics, payload contracts, privacy policy, or unrelated files unless a change is required to render an existing result safely.

Goal: create a cohesive terminal UX for four commands, in this exact delivery order:

1. `whyslowpc` — live monitoring dashboard
2. `whyslowpc diagnose` — one-shot AI diagnostic
3. `whyslowpc chat` — interactive AI chat
4. `whyslowpc watch` — background monitoring and alerts

Before editing:
- Read `pyproject.toml`, the existing CLI, report/AI modules, architecture rules, and open issues that own adjacent work.
- Reuse existing collector, rule-engine, redaction, configuration, and report contracts.
- Report overlap or dependency conflicts before changing shared contracts.
- Keep all system access read-only. Never kill processes, alter settings, install a service, change GitHub settings, or send data to an AI provider without the existing user opt-in path.

## Design system

Use a dark terminal interface with these exact semantic colors:

- Background: `#0D1117`
- Primary headings, commands, focus: `#58D6BE`
- Healthy / recovered / success: `#3FB950`
- Warning / degraded performance: `#E3B341`
- Critical / failure: `#F85149`
- AI insights: `#BC8CFF`
- Muted labels and secondary text: `#8B949E`

Use Rich for styled static output, tables, panels, progress bars, and colored status lines.
Use Textual only for the interactive dashboard.
Use Typer for commands.
Use prompt-toolkit for the chat input, history, autocomplete, and Ctrl-C behavior.
Use plotext only if an actual terminal chart improves the dashboard; do not add charts merely for decoration.

Do not expose raw paths, mount names, usernames, command lines, or PIDs in any new screen, report, log, prompt, or AI context. If a process must be identified, use its safely redacted display name plus a per-scan ordinal such as `process #1`. Preserve the project’s payload/privacy rules and redaction boundaries.

All output must distinguish:
- detected problem
- no problem detected from sufficient evidence
- not checked / insufficient evidence
- collector or provider failure

Never turn missing data into “healthy.”

## Shared interaction rules

- Terminal width must degrade gracefully. Do not require a full-screen terminal for one-shot commands.
- Respect `NO_COLOR`; provide usable plain-text output when color is unavailable.
- Ctrl-C exits cleanly without a traceback.
- Do not block forever on subprocesses or provider calls. Use existing timeout/configuration mechanisms.
- AI output must be grounded only in the supplied sanitized measurements, findings, capability limits, and history. It must state uncertainty when evidence is incomplete.
- Keep each command testable without a live AI key, network connection, or privileged system access.
- Preserve existing commands: `status`, `top`, `history`, `alerts`, `doctor`, `config`, and `report`.

## 1. `whyslowpc`: live monitoring dashboard

Implement this first.

Use Textual to create a live, readable dashboard inspired by this structure:

Header:
- `WHYSLOWPC v<version>` in primary color
- platform, architecture, local mode, and refresh interval in muted text
- separator line

Health summary:
- Clear state such as `PERFORMANCE DEGRADED`, `MONITORING`, `NO CONFIRMED ISSUE`, or `LIMITED VISIBILITY`
- active-alert count on the right
- CPU, RAM, disk, and swap rows using horizontal progress bars
- each metric displays its numeric percentage only when that percentage is actually measured
- unknown or unavailable metrics show `not checked`, never `0%`

History:
- compact CPU history for the recent observation window
- use a small Rich/plotext visualization only if it stays legible
- label the actual observed duration, for example `CPU HISTORY — LAST 60s`
- do not imply a 60-second history if fewer samples exist

Processes:
- table headed `TOP PROCESSES`
- columns: rank, process, CPU, RAM
- selected-row styling if navigation is implemented
- no raw PID column
- process names are escaped/sanitized so arbitrary names cannot break terminal layout

AI insight panel:
- title `AI INSIGHT` in AI color
- display only when a configured, permitted AI result exists
- otherwise show a muted explanation of how to enable AI or use `whyslowpc diagnose`
- never invent an AI conclusion

Footer:
- show only implemented keybindings
- desired keys: arrows or `j/k` navigate, `p` processes, `h` history, `a` ask AI, `q` quit
- include an input line only if it works; otherwise direct users to `whyslowpc chat`

Refresh behavior:
- default refresh follows configuration, with a sensible 2-second UI update target
- collection must remain bounded and must not duplicate expensive probes per redraw
- dashboard may display cached sampler data between collection ticks

## 2. `whyslowpc diagnose`: one-shot diagnostic

Implement after the dashboard is working and tested.

Command behavior:
1. Print a short progress checklist:
   - collected system metrics
   - analyzed running processes
   - reviewed available history
   - evaluated potential bottlenecks
2. Clearly separate findings from evaluation limits.
3. If a confirmed issue exists, show:
   - severity heading
   - primary issue
   - safely identified likely contributor, if supported by evidence
   - observed duration
4. Show `AI ANALYSIS` only when AI is configured and opted in.
5. Include `RECOMMENDED ACTIONS` as numbered, reversible investigative actions.
6. End with a muted statement such as `No system modifications performed.`

If AI is unavailable, do not fail the command. Return the evidence-based local diagnosis and state that AI analysis was skipped.

Exit codes must distinguish:
- normal diagnosis completed
- no confirmed diagnosis because evidence was insufficient
- operational failure

## 3. `whyslowpc chat`: interactive AI chat

Implement after `diagnose`.

Purpose: a Claude-Code-like, read-only system-performance assistant.

Start screen:
- title `WhySlowPC AI`
- subtitle: `System-aware assistant · Read-only access`
- show a concise privacy statement: only sanitized, configured diagnostic context may be sent to the configured provider

Behavior:
- chat answers must ground themselves in the latest sanitized snapshot, current findings, not-checked reasons, and available historical telemetry
- the assistant may ask a follow-up question when evidence cannot support a conclusion
- do not present internal tool calls as facts; if shown, render them as compact progress/status lines
- do not show raw process identifiers, paths, mount names, usernames, command lines, API keys, or provider credentials

Commands:
- `/status` — current sanitized monitoring summary
- `/history` — available historical summary and observation limits
- `/clear` — clear local chat display/history only
- `/help` — list commands
- `/exit` — quit cleanly

Input:
- prompt text: `Type a message or /help`
- retain local session history only according to existing configuration/privacy policy
- Ctrl-C and `/exit` must return cleanly to the shell
- provider refusal, timeout, quota exhaustion, or unavailable configuration must produce helpful local messages and must not consume quota incorrectly

Do not implement shell execution, process control, filesystem mutation, or arbitrary tool execution through chat.

## 4. `whyslowpc watch`: background monitoring and alerts

Implement after the first three commands.

Startup display:
- `Monitoring started` in healthy color
- sampling interval and notification status in muted text
- separator line

Event stream format:
`HH:MM:SS  LEVEL  message`

Levels:
- `INFO` muted/primary
- `WARN` warning
- `ALERT` critical
- `AI` AI color
- `OK` healthy

Examples of valid events:
- system operating normally
- sustained CPU utilization detected
- investigating resource use
- a safely named process is the largest observed CPU contributor
- CPU utilization returned to normal
- rule not checked because a required metric is unavailable

Rules:
- alert only for findings that persist for the existing configured duration
- obey cooldown/rate-limit configuration
- notification failure is logged and never fatal
- AI investigation is opt-in and must respect quota, failure refund behavior, and privacy redaction
- print `Ctrl-C to stop monitoring`
- Ctrl-C stops gracefully and leaves no orphaned background process

## Quality requirements

For every command:
- Add focused tests for success, no-data/not-checked, unavailable AI, provider failure, and Ctrl-C/clean shutdown where relevant.
- Run the existing test suite, ruff formatting/lint checks, and mypy.
- Verify all new terminal text uses the design-system semantic colors through shared styling helpers; avoid scattered raw ANSI codes.
- Keep dependencies minimal. Do not add a runtime library unless it is necessary for this specification and recorded in `pyproject.toml`.
- Update command help and README examples only after the implementation is functional.

Deliver in small reviewable commits or PRs in the required order:
1. shared terminal theme/components plus dashboard
2. diagnose
3. chat
4. watch

For each delivery, report:
- files changed
- commands/tests run and results
- what is implemented
- what remains intentionally unavailable
- any dependency or privacy concern requiring a decision
