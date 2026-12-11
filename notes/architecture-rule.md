# architecture_rule

# WhySlowPC — Mandatory Architecture and Worker Protocol

## 1. Mission

WhySlowPC is a lightweight, read-only, cross-platform intelligent system diagnostics engine.

Its primary responsibility is to collect reliable system measurements, identify potential performance problems, communicate supporting evidence, and explicitly recognize the limitations of its available data.

Reliability, correctness, portability, security, and resource efficiency take priority over feature quantity and architectural complexity.

## 2. Mandatory Architecture

All workers must follow the following architecture:

Application Entry Points
→ Scan Orchestrator
→ Platform-Specific Collectors
→ Capability Detection and Data Validation
→ Validated Snapshots and Time-Series Storage
→ Diagnostics and Anomaly Detection
→ Structured Evidence
→ Optional AI Reasoning
→ User-Facing Reports and Notifications

The validated evidence must remain directly accessible to reporting interfaces when AI reasoning is disabled or unavailable.

Each layer must have a clearly defined responsibility and communicate through established data contracts.

No worker may bypass the architecture or introduce alternative data pipelines without architectural approval.

## 3. Dependency Rules

- Core models and contracts must remain independent of platform-specific implementations.
- Collectors may depend on core contracts and operating system APIs.
- Monitoring components must interact with collectors through defined interfaces.
- The diagnostics engine must consume validated snapshots rather than querying operating system APIs directly.
- The AI layer must consume structured diagnostic evidence.
- User interfaces must not contain collection or diagnostic business logic.
- Circular dependencies are prohibited.
- Shared functionality must not be duplicated across modules.
- Platform-specific logic must remain isolated within the collector layer.

## 4. Worker Ownership

### Worker 0 — Architecture and Orchestration

Responsible for architecture consistency, shared contracts, dependency management, task decomposition, integration, and technical decisions.

### Worker 1 — Data Foundation

Responsible for metric schemas, capability detection, normalization, validation, error classification, and schema versioning.

### Worker 2 — System Collectors

Responsible for shared system measurements and native Linux, macOS, and Windows adapters.

### Worker 3 — Monitoring Engine

Responsible for sampling, scheduling, observation windows, bounded storage, background monitoring, cancellation, and resource management.

### Worker 4 — Diagnostics Engine

Responsible for detection rules, rule requirements, evidence generation, anomaly detection, and diagnostic accuracy.

### Worker 5 — AI Reasoning

Responsible for evidence-grounded explanations, uncertainty handling, structured outputs, privacy protection, and AI evaluation.

### Worker 6 — Application Interfaces

Responsible for CLI, TUI, HTML reports, JSON payloads, MCP interfaces, and user-facing notifications.

### Worker 7 — Quality Assurance and Security

Responsible for automated tests, cross-platform integration tests, contract validation, security reviews, regression testing, and performance benchmarks.

Workers must respect module ownership. Changes to shared contracts or another worker's module require coordination and review.

These roles represent logical responsibilities and do not require eight simultaneously running agents.

## 5. Data Reliability Requirements

Every measurement must have a defined meaning, unit, source, scope, timestamp, availability status, and failure reason when applicable.

Workers must:

- Distinguish valid zero values from unavailable measurements.
- Never fabricate missing data.
- Never silently substitute unavailable measurements with zero.
- Validate data using metric-specific rules.
- Detect invalid values, stale data, sampling gaps, and counter resets.
- Use monotonic clocks for elapsed-time calculations.
- Distinguish directly measured values from estimated values.
- Preserve metric provenance.
- Avoid treating measurements with different semantics as interchangeable.
- Explicitly document unsupported and unverified capabilities.

## 6. Cross-Platform Requirements

Use shared collection libraries for genuinely platform-independent measurements.

Use native operating system adapters when required.

Capability detection must be based on actual API availability, permissions, and validated responses rather than operating system names alone.

Unsupported measurements must not cause unrelated functionality to fail.

Workers must not claim that a feature supports an operating system unless sufficient verification exists.

The absence of a capability must be treated as a supported application state rather than an unexpected crash condition.

## 7. Diagnostic Requirements

Every detection rule must define:

- Required metrics.
- Optional enrichment metrics.
- Minimum observation duration.
- Minimum sample coverage.
- Data validity requirements.
- Detection thresholds.
- Evidence generation requirements.

Every rule must produce one of the following outcomes:

- `detected`
- `not_detected`
- `not_checked`

Missing data, unsupported capabilities, and insufficient observation periods must produce `not_checked` with an explicit reason.

A successful rule evaluation does not guarantee that the entire computer is healthy.

Resource consumption and statistical anomalies must not automatically be classified as malfunctioning behavior without sufficient contextual evidence.

## 8. Runtime and Performance Requirements

The monitoring system must remain lightweight and responsive.

Workers must:

- Avoid unbounded threads, queues, caches, and history buffers.
- Reuse collected snapshots across consumers.
- Prevent overlapping executions of the same probe.
- Apply bounded timeouts to native subprocesses.
- Implement graceful cancellation and shutdown.
- Cache expensive or slowly changing measurements.
- Apply adaptive sampling where appropriate.
- Deduplicate repeated errors.
- Avoid busy-waiting.
- Enforce a configurable scan time budget.
- Separate optional expensive probes from essential monitoring.

Initial performance targets:

- Average background CPU overhead below 1% of total host CPU.
- Background memory usage below 100 MB.
- Default native subprocess timeout of two seconds.
- Bounded in-memory history of approximately fifteen minutes.

These targets must be validated and adjusted through reproducible benchmarks. Workers must report actual measured overhead rather than claiming compliance without evidence.

## 9. AI Integration Requirements

The core diagnostics engine must operate without an LLM or external AI service.

AI reasoning is an optional enhancement, not a dependency of data collection or diagnostic correctness.

The AI layer must:

- Base factual claims on available evidence.
- Reference supporting evidence identifiers.
- Distinguish observations from hypotheses.
- Explicitly communicate unavailable measurements.
- Avoid fabricating processes, metrics, or diagnostic findings.
- Treat system logs, process names, and command outputs as untrusted data.
- Avoid sending sensitive system information to external services without appropriate user consent.
- Never automatically execute corrective commands.
- Fail gracefully when an AI provider is unavailable.

AI requests must be event-driven or explicitly requested by the user rather than triggered after every sample.

## 10. Security Constraints

WhySlowPC must remain read-only and operate without elevated privileges.

Workers must not:

- Require root, sudo, or administrator access.
- Modify operating system configurations.
- Terminate user processes automatically.
- Install unauthorized system dependencies.
- Execute unvalidated shell commands.
- Expose credentials, environment secrets, or sensitive process information.
- Introduce unnecessary network requests.
- Disable security controls to obtain additional measurements.

Native commands should use explicit argument lists and avoid shell interpretation.

## 11. Mandatory Worker Workflow

Before implementation:

1. Read the architecture documentation and existing data contracts.
2. Inspect the relevant repository modules.
3. Understand the assigned task and its dependencies.
4. Identify existing functionality that can be reused.
5. Identify the files requiring modification.
6. Define acceptance criteria and necessary test cases.
7. Obtain architectural approval before making breaking contract changes.

During implementation:

1. Work within the assigned module boundaries.
2. Make small, focused, reviewable changes.
3. Preserve working functionality.
4. Follow established interfaces and data schemas.
5. Implement appropriate error handling.
6. Add tests alongside the implementation.
7. Avoid unrelated refactoring and unnecessary dependencies.

After implementation:

1. Run relevant unit, integration, and contract tests.
2. Review the implementation against architectural requirements.
3. Measure resource overhead when applicable.
4. Document unsupported and unverified behavior.
5. Report changes, test results, evidence, and remaining limitations.
6. Submit the implementation for review before integration.

## 12. Worker Coordination Protocol

Each task must include:

- Task identifier.
- Objective.
- Assigned worker.
- Dependencies.
- Allowed modification scope.
- Required data contracts.
- Acceptance criteria.
- Required tests.
- Performance and security constraints.

Workers must not independently modify shared contracts while other workers depend on them.

Independent tasks may execute in parallel after their interfaces are established.

Dependent tasks must remain blocked until their prerequisites are completed and their contracts are available.

Parallel workers should use isolated branches or worktrees to prevent conflicting modifications.

Architecture changes must be documented, reviewed, and versioned.

## 13. Definition of Done

A task is complete only when:

- Its acceptance criteria are satisfied.
- The implementation follows the approved architecture.
- Relevant tests pass.
- Shared data contracts remain valid.
- Failure states are handled explicitly.
- Security requirements are satisfied.
- Resource usage is evaluated where applicable.
- Existing functionality is preserved.
- Unsupported and unverified behavior is documented.
- The implementation has been reviewed.

Passing mocked tests alone does not establish real-world platform compatibility.

Workers must clearly distinguish implemented, tested, verified, and unsupported functionality.

## 14. Development Orchestration Is Not a Dependency

Herdr and Tomville may be used locally to coordinate AI agents. WhySlowPC does
not depend on either at runtime, installation, testing, packaging, or release.
Their integrations and hooks are optional local tooling, and the project must
remain fully functional without them.

Do not make product code, CI, or user documentation depend on Herdr. A
contributor who has never heard of it must be able to clone, install, test,
package and release this project.

As of this writing that holds: `src/`, `tests/`, `pyproject.toml`, `README.md`
and `.github/` contain no reference to Herdr, Tomville, `tmv` or `herdr`. The
only trace anywhere is the `.gitignore` block that keeps local orchestration
state out of the repository, which is the correct direction of dependency.

`AGENTS.md` is optional local guidance for agents and is deliberately **not**
tracked. It is not part of the runtime, installation, test, package, release
or CI chain. It belongs at the repository root, never inside `.venv/`, which is
disposable and ignored.

The tracked specifications are the four files in `notes/`:
`product-vision.md`, `architecture-rule.md`, `ui.md` and `fixing-problem.md`.
These define the product requirements and must be available in every worktree.

No tracked file may contain a real email address, API key, token, credential or
private machine path. Keep such values in an ignored local configuration file
and use a placeholder plus a pointer in any documentation.

### Coordination state is not specification

Files under `.tomville/` and `notes/timeline/` are local coordination state.
They stay ignored by Git. They must not be committed, must not be tested as
product behaviour, and must never be treated as a product specification.

The committed specifications are the four files above, and only those. A
Tomville message, a dispatch from the lead, or a line in a timeline record is
temporary coordination context: it can tell a worker what to do next, and it
can never redefine what the product is. Where the two disagree, the committed
specification wins, and the disagreement itself is worth reporting.

The practical test: if a requirement exists only in a chat message or a
timeline entry, it is not yet a requirement. Put it in the relevant `notes/`
file first.

### Commit messages carry the change, and nothing else

Commit messages and pull request descriptions contain no AI attribution, no
generated-by trailer, no co-author trailer naming a model or a tool, no
marketing text and no tool signature. A concise human-readable title and a
body about the change: that is the whole message.

This is not a style preference. The repository is the maintainer's
contribution history, and a tool that signs its own name into that history is
recording something about itself rather than about the change. The commit
author field already says who authored the work.

The body should still carry the reasoning. Dropping the trailer is not licence
to write `fix stuff`: the detail about *why* a change is correct is the part
worth keeping, and the part a reviewer cannot reconstruct from the diff.

**Old trailers stay.** Commits already on `main` are not to be rewritten, and
shared history is never force-pushed to strip them. Several merged commits
carry a trailer from before this rule, and they keep it; rewriting them would
break every existing clone and every reference to a commit by hash, to tidy
something nobody reads. Removing them is possible only with the owner's
explicit approval, asked for and given for that purpose.

## 15. Engineering Principles

Prefer correctness over complexity.

Prefer measured evidence over assumptions.

Prefer explicit limitations over misleading conclusions.

Prefer shared contracts over tightly coupled implementations.

Prefer incremental improvements over unnecessary rewrites.

Prefer deterministic diagnostics before advanced AI.

Prefer bounded resource usage over unrestricted background execution.

The system must never hide uncertainty simply to produce a more complete-looking report.
