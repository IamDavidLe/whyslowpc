# fixing_problem
# WhySlowPC — Execution Roadmap and Work Ownership

## Objective

Restore a reliable delivery pipeline first, then make WhySlowPC truthful about incomplete evidence, give it retained history, and finally build continuous monitoring on that foundation.

The team must not treat a cancelled macOS job as a pass, a missing metric as a healthy result, or local-only work as completed work.

## Current work map

| Work item | Owner | Current status | Dependency / note |
|---|---|---|---|
| #36 — CI timeout, concurrency, macOS strategy | **Unassigned** | Highest priority | Must land before normal delivery can resume |
| #35 — Textual dependency bound | Lead | Completed or in branch | Extend the same dependency policy to all direct dependencies |
| #31 — privacy hotfix and frozen core contract | Lead | Open PR / awaiting macOS result | Merge only after one meaningful macOS result for its macOS collector change |
| #24 — surface evaluation limits | codex2 | Completed branch, needs PR | Must land before #32; outputs `detected`, `not_detected`, `not_checked` |
| #32 — payload v2 privacy contract | codex2 | Todo | Waits on #24; remove/replace raw PIDs and mount paths |
| #33 — AI quota refund | Available worker | Todo | Small, isolated work; preserve pre-call reservation |
| #34 — small defects, formatting, dependency bounds | Available worker | Todo | Can proceed after dependency policy is agreed |
| #3 — SQLite retained history | codex1 or available worker | Todo | Pull forward after CI/specs are stable |
| #4 — background watcher and alerts | Later | Todo | Depends on #3 history store |
| #5 — resource-budget CI gate | Later | Todo | Regression protection; not an immediate performance repair |
| #22 — native platform adapters | codex1 | Todo | Depends on shared contracts/capability work |
| #25 — unreachable detection rules | codex2 | Todo | Depends on rules and platform adapters |
| #26 — cross-platform tests and benchmarks | codex1 | In progress | Avoid overlapping its tests/workflows without coordination |

## Phase 0 — Delivery freeze

### Why

`main` cannot be trusted as a release baseline while macOS jobs are repeatedly cancelled and CI has no bounded completion policy. No macOS-specific change should be merged without a real macOS result.

### Rules for this phase

- Do not merge a macOS collector, macOS path, LaunchAgent, or macOS probe change based only on local results.
- A cancelled macOS job means **coverage unavailable**, not pass and not confirmed failure.
- Do not start broad new features while finished work is unpushed, specifications are absent from worktrees, or CI is unbounded.

### Exit criteria

- A single merge policy is agreed.
- Every finished branch is pushed.
- No work exists only in a shared Git stash.

---

## Phase 1 — Unblock macOS CI: #36

### Owner

Take this next. It is unassigned and more valuable than new feature work because every other improvement needs a working route to `main`.

### Problem

The project currently runs a full Python matrix on macOS for every pull request. Hosted macOS capacity is unreliable, obsolete runs are not cancelled, and jobs may wait or run far beyond the normal test time.

### Required changes

1. Add a timeout to every test job:

```yaml
timeout-minutes: 15
```

2. Cancel obsolete runs for the same PR or branch:

```yaml
concurrency:
  group: tests-${{ github.workflow }}-${{ github.event.pull_request.number || github.ref }}
  cancel-in-progress: true
```

3. Keep Ubuntu and Windows on the full supported Python matrix.
4. Run macOS on one chosen supported Python version for normal PRs.
5. Run the full macOS matrix on `main`, nightly, or manual dispatch.
6. If runner availability remains unreliable, temporarily use:

```yaml
continue-on-error: ${{ matrix.os == 'macos-latest' }}
```

### Important exception

For changes to `collector/macos.py`, macOS data directories, `LaunchAgents`, platform-only probes, or macOS-only tests, require at least one completed macOS job before merging. A non-blocking macOS job keeps unrelated PRs moving; it does not remove the need for real macOS evidence on macOS-specific work.

### Exit criteria

- A small PR completes in bounded time.
- A newer push cancels older runs for that PR.
- Ubuntu and Windows remain required checks.
- macOS results are clearly reported as pass, fail, timeout, or unavailable.

---

## Phase 2 — Pin dependencies and stabilize environments

### Owner

Assign to the worker handling #34, coordinated with the lead's #35 dependency work.

### Problem

Bare dependencies allow local development and CI to resolve different package versions. This already caused a `psutil` mismatch around `cpu_freq`.

### Required changes

1. Add compatible lower bounds for all direct runtime dependencies.
2. Keep the existing `textual>=0.80` policy.
3. Verify the oldest permitted version for each dependency rather than guessing a bound.
4. Define supported Python versions explicitly.
5. Add a clean-install CI smoke check:
   - create a fresh environment;
   - install the package;
   - run `whyslowpc --version`;
   - run a small import/scan smoke test.

### Exit criteria

- A fresh environment resolves tested dependency versions.
- CI and local development no longer produce opposite results because of an unbounded dependency update.

---

## Phase 3 — Commit shared specifications and repair agent integration

### Owner

Human owner or lead. These are project coordination tasks, not feature work.

### Required changes

1. Commit these files to Git:

```text
notes/architecture-rule.md
notes/fixing-problem.md
```

2. Confirm both files exist in every agent worktree.
3. Add a pointer in `AGENTS.md` telling workers to read them before changing collectors, rules, UI/report output, AI behavior, or CI.
4. Install Herdr integrations:

```sh
herdr integration install claude
herdr integration install codex
```

5. Open fresh panes and verify that agents can receive work, show approval prompts, and continue after approval.

### Exit criteria

- Workers can read the exact specification they are cited against.
- Approval prompts no longer strand workers.

---

## Phase 4 — Recover and review finished work

### Owner

Lead, with human merge approval.

### Required changes

1. Open PRs for every completed pushed branch.
2. Open the PR for #24 immediately if its branch is complete and locally verified.
3. Push any branch with no upstream before switching tasks.
4. Do not leave a stash as the only copy of work.
5. Add `whyslowpc-report.html` to `.gitignore` so a local machine report is not accidentally committed.

### Privacy ownership decision

There must be one coordinated output-contract owner:

- #31 handles immediate collector/probe-label privacy fixes.
- #24 handles truthful rendering of outcomes and limits.
- #32 owns payload version 2 and removal/replacement of raw PIDs and mount paths.

Do not implement overlapping redaction logic independently in the collector, report, and payload layers.

### Required merge order

1. #31 — privacy hotfix and core contract
2. #24 — evaluation outcomes in every interface
3. #32 — payload v2 privacy contract

### Exit criteria

- All completed work is reviewable in PRs.
- One owner owns each public output boundary.
- Privacy changes have regression tests against identifiers.

---

## Phase 5 — Give diagnostics retained history: #3

### Owner

Assign to codex1 once #26 does not conflict, or to an available worker with a separate worktree.

### Why this matters

The current scan has a hardcoded 30-second collection period. Most of that time is sleeping. The `runaway_process` rule needs approximately 115 seconds of observation, so a default cold scan cannot establish that a process is sustained.

History changes the product from a current-resource viewer into a time-based diagnostic tool.

### Strict scope

- SQLite database in the application data folder.
- Store one-minute averages only; never store every raw five-second sample.
- Retain seven days of history and prune old rows automatically.
- Include schema versioning and a migration path.
- Implement `whyslowpc history` with a readable timeline.
- If the database is unavailable, corrupt, or unwritable, continue live rules-only diagnostics and show a clear limitation.
- Include tests for a simulated week of data, storage size, corrupt storage, and unwritable storage.

### Explicit non-scope

- No watcher/service installation.
- No desktop notifications.
- No AI chat feature.
- No changes to unrelated collectors or diagnostic rules.

### Exit criteria

- The tool can distinguish a brief spike from sustained resource pressure.
- Historical data stays within the storage budget.
- Storage failure never crashes a live scan.

---

## Phase 6 — Make output truthful everywhere: #24 and #32

### Owner

codex2, unless ownership is reassigned before work starts.

### #24 — Evaluation limits

Expose the same result model across CLI, dashboard, reports, JSON, MCP, and AI context:

- `detected`
- `not_detected`
- `not_checked`

Every `not_checked` result needs a human-readable reason: unavailable metric, missing permission, unsupported platform, sparse samples, or too-short observation window.

### #32 — Payload v2 privacy contract

After #24 establishes the new public outcome shape:

- remove or replace raw PIDs;
- remove or replace mount-path dictionary keys;
- bump `PAYLOAD_VERSION` to 2;
- document the payload change;
- add tests rejecting paths, usernames, bare process IDs, command lines, and volume names.

### Exit criteria

- A user can see what was measured, what was not measured, and why.
- Shareable reports and JSON do not expose personal machine identifiers.

---

## Phase 7 — Redesign scan behavior

### Owner

Lead or interface owner, after #3 and #24.

### New behavior

1. Default `whyslowpc scan` should return a fast current snapshot.
2. It should combine the current sample with retained history when history exists.
3. It must list sustained rules as `not_checked` when the observation window is too short.
4. Add an intentional long-observation option:

```sh
whyslowpc scan --duration 120
```

5. Do not imply that a 2-second, 30-second, or otherwise short window proves sustained behavior.

### Exit criteria

- Users understand whether a conclusion came from current evidence, retained evidence, or insufficient evidence.

---

## Phase 8 — Continuous monitoring and alerts: #4

### Owner

Assign only after #3 history is merged and stable.

### Required behavior

- `whyslowpc watch` collects lightweight measurements.
- It feeds the same history store used by `history` and `scan`.
- It alerts only after a finding persists for the configured period.
- It applies cooldowns to prevent notification spam.
- Notification failure is non-fatal.
- AI runs only after opt-in or an explicit user request.
- Ctrl-C stops cleanly and does not leave an orphaned process.

### Exit criteria

- A short resource spike does not produce an alert.
- A sustained bottleneck produces one useful, evidence-based alert.

---

## Phase 9 — Protect the measured resource budget: #5

### Owner

Test/CI owner, after the workflow is reliable.

### Current evidence

| Measurement | Measured | Published target |
|---|---:|---:|
| CLI startup | 60–90 ms | Under 1 second |
| One sample | 6.9 ms every 5 seconds | Under 0.5% CPU |
| Sampling CPU | About 0.14% of one core | Under 0.5% CPU |

### Purpose

Do not optimize these measurements now. They are already within budget. Add CI gates so later changes cannot silently make startup, CPU use, memory use, or disk writes worse.

### Exit criteria

- CI fails for a deliberate resource-budget regression.

---

## Work that can run in parallel

| Task | Can begin when | Notes |
|---|---|---|
| #33 AI quota refund | Immediately | Isolated; keep pre-call reservation and refund only non-billable failures |
| #34 small correctness fixes | After dependency policy is agreed | Avoid colliding with #26 workflow/test changes |
| #15 real CPU model | Immediately if collector ownership is clear | Small, contained collector improvement |
| #26 tests/benchmarks | Already in progress | Coordinate before editing shared tests or workflows |

## Work to defer

- Runtime speed optimization: current measurements already meet the budget.
- #4 watcher/service work before #3 history is ready.
- #22 and #25 until shared contracts, capabilities, and platform evidence are stable.
- Publishing/release automation until CI and payload/privacy work are reliable.

## Final dependency chain

```text
#36 CI safety
  -> dependency pinning
  -> committed specifications + Herdr integration
  -> recover/open completed PRs
  -> #31 privacy hotfix
  -> #24 truthful outcomes
  -> #32 payload v2 privacy
  -> #3 retained history
  -> scan redesign
  -> #4 watch and alerts
  -> #5 resource-budget regression gate
```

