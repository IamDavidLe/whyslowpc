# WhySlowPC — Terminal UI Redesign Specification

**Scope:** Sections 3–9 of the original WhySlowPC UI feedback, expanded into an implementation-ready reference for Claude or another coding worker.  
**Product direction:** Diagnostic-first, monitoring-second; terminal-native; keyboard accessible; evidence-driven and privacy-preserving.

> This specification is based on the supplied WhySlowPC v0.1.0 screenshot and the prior design discussion, not a repository audit. The screen designs and charts are illustrative; CPU 38%, RAM 78%, swap 6.2 GB and the process values are from the example screenshot. No bottleneck is confirmed by these readings alone. The original chat-rendered pictures could not be exported as image files. The external reference screenshots below are newly located examples of the same five tools, linked from their sources; the local PNGs recreate the proposed visual concepts and diagrams. External images require network access; all WhySlowPC mockups are included in the accompanying `assets/` folder.

## 3. Redesign the navigation system

Expand the application to five main tabs. Use the existing TUI framework unless an inspection shows a compelling reason to replace it. Keep the navigation order consistent across all layouts.

| Key | Tab | Primary purpose |
|---|---|---|
| `1` | Overview | Understand the current system status and possible bottlenecks at a glance. |
| `2` | Processes | Explore, sort, search and understand running processes. |
| `3` | Diagnostics | Inspect findings, evidence, uncertainty and recommendations. |
| `4` | History | Investigate previous slowdowns and resource trends. |
| `5` | Ask AI | Ask evidence-aware questions using sanitized context. |

### 3.1 Overview — btop inspiration

**Reference UI:** btop's compact resource panels, time-series graphs and process table.

![btop terminal reference](https://s-ihara.github.io/chisiki/Pasted-image-20251203075250.png)

Reference: [Screenshot source](https://s-ihara.github.io/chisiki/linux/btop) · [btop repository](https://github.com/aristocratos/btop).

**Proposed WhySlowPC screen:**

![WhySlowPC Overview concept](assets/overview-concept.png)

- Display system status first, including whether the diagnostic coverage is sufficient and whether any detected issues require review.
- Display CPU and memory utilization, recent trends, swap allocation and disk metrics in compact resource panels. Include numeric readings and units alongside charts and bars.
- Show top resource-consuming processes and indicate the active sort order.
- Present potential bottlenecks and recommended investigation steps directly on Overview instead of hiding all insights behind Ask AI.
- Preserve the refresh interval, platform/architecture and local/remote status in the header. Use a footer to expose keyboard shortcuts.
- Separate measured values from interpretations. Do not label a system healthy solely because there are zero active alerts if coverage is incomplete.
- Use time and utilization scales on graphs. A missing sample is not zero. Historical curves in this mockup are illustrative and must not be hard-coded as real data.

### 3.2 Processes — htop inspiration

**Reference UI:** htop's sortable process table, highlighted selection and visible function-key shortcuts.

![htop terminal reference](https://s.yimg.com/ny/api/res/1.2/zysSF0GsyW3gKW7NmBAIMw--/YXBwaWQ9aGlnaGxhbmRlcjt3PTk2MDtoPTY1Mw--/https%3A/media.zenfs.com/en/how_to_geek_999/edfe2d6d0661e0d63d382462c21adcaa)

Reference: [Screenshot source](https://www.yahoo.com/tech/htop-command-linux-151512767.html) · [htop repository](https://github.com/htop-dev/htop).

![WhySlowPC Process explorer concept](assets/process-explorer.png)

- Support keyboard navigation, sorting by CPU or memory, search and filtering.
- Clearly highlight the selected row and show which column is currently sorted.
- Display contextual information about the selected process in a separate panel, including usage, likely role, uncertainty and recommended safe actions.
- Explain system services and background applications rather than assuming the user understands unfamiliar process names.
- Keep selection stable when live metrics update; if a process exits, display a clear state and move selection safely.
- Do not implement automatic process termination. Local process inspection must not leak identifiers or sensitive paths into exports or remote AI requests.

See Section 4 for the full interactive process explorer specification and all five examples.

### 3.3 Diagnostics — lazygit inspiration

**Reference UI:** lazygit's master/detail panel layout, visible keyboard focus, and separation of overview from detailed content.

![lazygit terminal reference](https://habrastorage.org/r/w1560/getpro/habr/upload_files/4f1/212/ead/4f1212ead8e9551db3d361c9c5f7230b.png)

Reference: [Screenshot source](https://habr.com/ru/companies/flant/articles/712874/) · [lazygit repository](https://github.com/jesseduffield/lazygit).

![WhySlowPC Diagnostics concept](assets/diagnostics-concept.png)

- Present a findings list on the left and the selected finding's details on the right in a wide terminal.
- Each finding should include a human-readable title, severity, evidence, confidence or uncertainty, possible cause, recommended action, source and optional AI explanation.
- Show collection limitations and distinguish missing metrics from measured normal conditions.
- Allow the user to navigate to affected processes or related historical data.
- When evidence is insufficient, explain what additional observation is needed instead of confidently naming a root cause.
- Keep local diagnostic results available without requiring an AI provider or a network connection.

### 3.4 History — s-tui inspiration

**Reference UI:** s-tui's labeled, compact time-series graphs, aligned metric panels and easy-to-scan visual trends.

![s-tui terminal reference](https://1.bp.blogspot.com/--Rb1vFEvxpw/Xig_i4YdV7I/AAAAAAAAD14/FHKRoIgqQyoPSolM76vcNLsJGNrgAl5KgCLcBGAsYHQ/s1600/s-tui-100.png)

Reference: [Screenshot source](https://www.linuxuprising.com/2020/01/s-tui-cpu-monitoring-and-stress-testing.html) · [s-tui repository](https://github.com/amanusk/s-tui).

![WhySlowPC History concept](assets/history-concept.png)

- Display historical CPU, RAM, swap and disk activity when metrics are supported and collected.
- Clearly label the selected time window, units, scale and gaps in data.
- Use an alert/event timeline so users can correlate changes in workload with reported slowdowns.
- Use bounded in-memory buffers and avoid unbounded storage or unnecessary disk writes. Historical session persistence and comparisons are later priorities.
- Distinguish allocated swap capacity from current swap-in/out activity. Never fabricate disk I/O charts when disk metrics are unavailable.

### 3.5 Ask AI — OpenCode inspiration

**Reference UI:** OpenCode's terminal-native conversation, keyboard-driven interaction, readable message history and clear input field.

![OpenCode terminal reference](https://images.microcms-assets.io/assets/df755e0cde8149688d7ec30f3853e3c7/a89a3e993f0c4995afef1fe33eb3ec9c/opencode-tui-screenshot.webp)

Reference: [Screenshot source](https://ai-revolution.co.jp/media/what-is-opencode/) · [OpenCode website](https://opencode.ai/).

![WhySlowPC Ask AI concept](assets/ask-ai-concept.png)

- Create a terminal conversation view with a scrollable message history and clear prompt input.
- Provide relevant, sanitized diagnostic context so users do not have to manually copy resource measurements.
- Distinguish verified findings, AI hypotheses and recommendations. Explain uncertainty and identify missing information.
- Clearly identify local versus remote AI mode, what data is shared and the status of context sanitization. Obtain explicit authorization before sending data to a remote provider.
- Keep the UI responsive while AI analysis is in progress. Show loading, error and cancellation states.
- Never execute AI-generated commands or automatically terminate processes. Provide explanatory, reviewable advice.

### 3.6 Navigation and keyboard shortcuts

The following proposed bindings are a design default, not a claim about the current implementation. Inspect existing shortcuts before adopting them.

| Shortcut | Action |
|---|---|
| `1`–`5` | Switch between the five main tabs. |
| `↑` / `↓` | Move selection within the focused panel. |
| `Enter` | Open details / activate the selected item. |
| `Tab` / `Shift+Tab` | Move focus between panels or controls. |
| `/` | Search processes where applicable. |
| `C` / `M` | Sort processes by CPU / memory (proposed). |
| `A` | Ask AI about the current diagnostic context. |
| `R` | Refresh metrics. |
| `?` | Open keyboard help. |
| `Q` | Quit from navigation mode; do not intercept typed text in an input. |

Show a persistent footer with context-relevant shortcuts. Ensure focus is visible and shortcuts do not interfere with text entry in search or Ask AI. Keep all core workflows usable without a mouse.

---

## 4. Make the Processes tab interactive

Currently, a list of process names and CPU/RAM values does not explain what a process does or whether it is safe to intervene. A selected process should have a detail pane that answers the user's practical questions.

![Interactive process explorer reconstructed as a static mockup](assets/process-explorer.png)

The original chat demo allowed the user to select each process; the PNG is a static reconstruction of the `bird` selection. The intended application must update its detail pane for every selected row.

### 4.1 Example data and expected content

| Process | CPU | RAM | Type |
|---|---:|---:|---|
| bird | 88.6% | 0.3 GB | macOS system service |
| Google Chrome Helper | 23.0% | 0.2 GB | Application subprocess |
| Google Chrome | 19.2% | 0.4 GB | User application |
| Python | 13.0% | 0.1 GB | Runtime process |
| Terminal | 12.1% | 0.1 GB | User application |

**bird**

- Description: A background service associated with iCloud Drive synchronization.
- Recommended action: Check whether iCloud is actively synchronizing files. Observe CPU usage over time before taking action.
- Do not assume that this instantaneous measurement is a confirmed cause of system-wide slowdown.

**Google Chrome Helper**

- Description: A helper process used by Chrome for tasks such as rendering web content.
- Recommended action: Inspect Chrome's task manager to identify resource-intensive tabs or extensions.

**Google Chrome**

- Description: The main Google Chrome browser process.
- Recommended action: Review unnecessary tabs and extensions.

**Python**

- Description: A running Python interpreter. Its specific workload has not been identified.
- Recommended action: Inspect the associated workload locally before deciding whether it can be stopped.

**Terminal**

- Description: The terminal application hosting command-line sessions.
- Recommended action: Check running terminal workloads and output rendering activity.

### 4.2 Behavioral and implementation requirements

1. Render a process table with an active sort column, focused selection and a readable CPU/RAM display. A compact usage bar can supplement numeric values, but must not replace them.
2. Update the details panel when the selection changes; ensure scrolling, searching and sorting continue to work during background refreshes.
3. Use a stable internal process identity when available. Avoid exporting raw PIDs or other private identifiers; an internal identity is not permission to display it in external reports.
4. Handle exited processes, insufficient permissions, name truncation and unknown processes gracefully. Do not invent descriptions for unidentified workloads.
5. Explain the CPU normalization scale. Total system CPU utilization and per-process CPU utilization may be normalized differently. A process reported near 100% of one core does not necessarily use 100% of the machine; a multi-threaded process may exceed 100% on a per-core scale.
6. Allow details to expand or become a separate screen on narrow terminals. Keep the selected row visible.
7. Separate deterministic process facts from optional AI interpretation and clearly label each source.

**Acceptance criteria:** Selection changes update details; search and sorting are predictable; refreshes do not freeze input; unknown and exited processes have meaningful states; missing measurements are never displayed as zero; users can access the details without a mouse.

---

## 5. Create a consistent design system

Keep the color palette relatively simple. Every color should communicate something meaningful.

![WhySlowPC semantic color palette](assets/design-system.png)

| Token | Hex | Semantic purpose |
|---|---|---|
| Background | `#0D1117` | Main terminal surface. |
| Border | `#30363D` | Panel separation. |
| Primary | `#5EEAD4` | Navigation and branding. |
| Healthy | `#4ADE80` | Normal system behavior. |
| Warning | `#EAB308` | Potential performance issue. |
| Critical | `#F87171` | Serious detected issue. |
| AI | `#A78BFA` | AI-generated insights. |
| Muted | `#8B949E` | Metadata and unavailable information. |

### 5.1 Styling and readability

- Use a consistent monospaced terminal typeface supplied by the user's terminal; do not require a particular font to make the layout usable.
- Align numeric columns, units, graph scales, headings and panel borders. Use consistent padding and spacing.
- Use teal for the active tab or focused primary interaction. Apply yellow and red only when the status warrants them, not for decorative accents.
- Use purple to identify AI output, not to imply that AI has verified a finding.
- Provide a text label such as `WARNING`, `CRITICAL`, `NOT CHECKED` or `AI HYPOTHESIS`. Never communicate severity through color alone.
- Support light terminal themes, limited color support, and `NO_COLOR`. Respect user terminal capabilities. Provide simple ASCII fallbacks if box-drawing or graph characters render poorly.
- Use a clear non-color focus marker, for example `>` or reverse video, when a row or panel is selected.

**Implementation suggestion:** Centralize semantic color tokens and styles. Widgets should use semantic roles instead of scattering raw hexadecimal values across rendering code.

---

## 6. Make AI the biggest selling point

The AI component should not just be a chatbot embedded in the terminal. It should understand diagnostic evidence. WhySlowPC must remain useful even without AI access.

![Diagnostic architecture and data flow](assets/diagnostic-architecture.png)

### 6.1 Proposed architecture

1. **System collectors:** Collect CPU, RAM, disk, process and other supported metrics. Capture units, timestamps and collection outcomes.
2. **Normalized system snapshot:** Validate and normalize metrics and preserve collection limitations. Apply privacy filtering before data enters an exported report or remote AI context. Keep raw data internal where required and authorized.
3. **Diagnostic engine:** Use deterministic rules, trend analysis and evidence to detect potential performance problems and assess coverage.
4. **AI reasoning layer:** Interpret evidence, explain technical terminology, express uncertainty and suggest safe next steps. This layer is optional; deterministic diagnostics must continue to work if it is disabled or unavailable.
5. **Terminal user interface:** Present findings, evidence, status and recommendations. The UI receives local findings even when the AI layer is bypassed.

The architecture diagram is a conceptual sequence, not a requirement that all UI data pass through AI. A direct local diagnostic-engine-to-UI path is mandatory.

### 6.2 Diagnostic finding contract

For every detected issue, display a structured explanation:

| Field | Example |
|---|---|
| Finding | Possible memory bottleneck |
| Severity | Warning |
| Evidence | RAM 78%; swap allocated 6.2 GB |
| Confidence | Low until pressure and paging are measured |
| Potential cause | Memory-intensive applications |
| Recommendation | Investigate memory pressure |
| Source | Local diagnostic engine |
| AI explanation | Optional, on demand |

These are illustrative finding fields, not measured proof of a problem. High memory utilization and allocated swap alone do not establish active memory pressure or a bottleneck.

### 6.3 AI safety, privacy and accuracy

- Clearly indicate whether AI is running locally or remotely and what context would be shared.
- Preserve existing privacy and sanitization rules for reports and AI payloads. In particular, do not expose raw PIDs, usernames or sensitive file paths in exported reports or remote AI requests.
- Do not send raw system snapshots to a remote provider by default. Use an explicitly reviewed and sanitized context representation.
- Never present AI-generated hypotheses as verified findings. Clearly distinguish measured evidence, diagnostic inference and optional AI explanations.
- Do not invent values for unsupported metrics. Distinguish `unavailable`, `unsupported`, `unchecked`, `collecting` and `measured` states; use a stale/error state when the implementation supports it.
- Avoid automatic process termination, command execution or destructive remediation. Provide safe investigation steps and explain their purpose.
- When a model is unavailable, report the error without blocking the main monitor or disabling local diagnostics.

### 6.4 Example end-user explanation

**User:** Why is my computer slow?

**Evidence-aware response:** Memory utilization is 78%, and 6.2 GB of swap is allocated. This may justify checking memory pressure, but it does not establish current paging activity. The `bird` process shows 88.6% CPU on the process measurement scale, so observe whether its activity persists and whether iCloud is syncing. Disk metrics have not been checked, so a storage bottleneck cannot be ruled out. These are investigation targets, not confirmed causes.

---

## 7. Responsive terminal layout

The dashboard should automatically adapt to terminal dimensions rather than wasting space. The previous visual design showed wide and narrow terminal configurations; this reconstruction preserves both.

![Wide and narrow terminal layout diagrams](assets/responsive-layouts.png)

### 7.1 Wide terminal — 120+ columns

- Full navigation bar and persistent keyboard shortcut footer.
- Multiple resource panels side by side: CPU, RAM and swap/disk where available.
- Process table and diagnostic insights displayed side by side.
- Process and diagnostic details can use master/detail panels.
- Preserve graph scales and full metric labels where possible.

### 7.2 Narrow terminal — under 80 columns

- Stack resource panels vertically and prioritize essential metrics.
- Display compact usage bars and abbreviated but understandable labels.
- Move process/diagnostic details to a separate view or expandable panel instead of squeezing columns until they become unreadable.
- Keep the selected tab visible, allow vertical scrolling and show the essential keyboard shortcuts.
- Do not cut off the user input field in Ask AI.

### 7.3 Intermediate terminal and resize behavior

As an implementation default, use a compact two-column layout at 80–119 columns when height and content permit. The original recommendation specified the wide and narrow examples; this intermediate range is an added design choice for the worker to validate against the actual framework.

- React to resize events without restarting collectors or losing user selection, scroll position, chat input or existing history.
- Consider terminal height as well as width. If the window is too short, prioritize status/navigation and allow remaining content to scroll.
- Reflow layout instead of using hard-coded absolute positions or requiring a mouse.
- Test wide, medium, narrow, very short, and dynamically resized terminals. Also test long process names and missing measurements.

---

## 8. Prompt to give your Claude worker

The following is the complete worker prompt from the prior response, with the section structure and requirements preserved. The preceding design sections and accompanying assets are the visual and behavioral reference.

### WhySlowPC — Terminal UI Redesign

#### Objective

Redesign the existing WhySlowPC terminal user interface into a professional, interactive, diagnostic-first TUI. Take design inspiration from btop, lazygit, and modern terminal AI agents while maintaining WhySlowPC's own identity.

The application must remain a terminal-native tool, not a web application.

#### Requirements

##### 1. Overview dashboard

- Create responsive panels for CPU, RAM, swap, and disk metrics.
- Add historical CPU and memory graphs with readable time and utilization scales.
- Introduce a system status panel containing detected issues, diagnostic coverage, and potential bottlenecks.
- Display the top resource-consuming processes.
- Introduce a diagnostic insights panel with evidence-based recommendations.

##### 2. Process explorer

- Implement keyboard navigation and process selection.
- Support sorting by CPU and memory consumption.
- Add process search and filtering.
- Create a process details panel containing resource usage, description, diagnostic evidence, and recommended actions.

##### 3. Navigation

- Overview
- Processes
- Diagnostics
- History
- Ask AI

Include a persistent keyboard shortcut footer and clearly indicate the active tab.

##### 4. Visual design

- Use teal as the primary branding color.
- Use green for healthy, yellow for warning, red for critical, purple for AI-generated insights, and gray for unavailable information.
- Use consistent panel borders, spacing, typography, and alignment.
- Support terminal resizing and graceful degradation on narrow terminals.
- Support keyboard-only navigation and NO_COLOR.

##### 5. Diagnostic accuracy

- Never represent unavailable metrics as zero.
- Distinguish unavailable, unsupported, unchecked, collecting, and successfully measured metrics.
- Do not equate high memory utilization or allocated swap with a confirmed bottleneck.
- Show diagnostic evidence and uncertainty.
- Never present AI-generated hypotheses as verified findings.

##### 6. Performance and security

- Keep the interface responsive while collecting metrics.
- Avoid blocking the UI event loop.
- Maintain bounded historical data buffers.
- Avoid unnecessary repeated rendering.
- Preserve existing privacy and sanitization rules.
- Never expose raw PIDs, usernames, or sensitive file paths in exported reports or remote AI payloads.
- Do not automatically terminate processes or execute AI-generated commands.

##### 7. Implementation strategy

- Inspect the existing codebase and TUI architecture before implementing changes.
- Reuse the existing UI framework where practical.
- Separate collection, diagnostic logic, presentation state, and rendering.
- Preserve compatibility with existing CLI commands and JSON output contracts.
- Implement the redesign incrementally rather than rewriting the entire project.
- Add tests for resizing, navigation, missing metrics, privacy, and rendering behavior.

Before modifying code, produce an implementation plan identifying affected modules, proposed components, dependencies, potential regressions, and acceptance criteria.

### 8.1 Additional worker handoff and verification notes

These notes expand the original prompt into concrete review gates without assuming the repository structure, dependency versions or available platform capabilities.

- Inspect the repository's existing contribution instructions and architectural conventions before making changes. List the actual files and components to modify rather than inventing module paths.
- Identify the current TUI framework, refresh mechanism, metric collectors, snapshot types, diagnostic logic, report sanitization and AI integration points.
- Establish current test results and a baseline before changing the UI. Preserve behavior of existing CLI/report commands and distinguish necessary privacy fixes from unrelated schema changes.
- Implement the priority stages in Section 9. Keep changes small and independently testable; avoid broad dependency updates or new UI frameworks without justification.
- Add fixtures for normal, missing, unsupported, and erroneous measurements. Test rendering and state transitions without relying solely on one developer's hardware.
- Verify that process refresh, resizing, history updates and provider failures do not block keyboard input. Test that remote AI payloads and exports contain only permitted data.
- Demonstrate the actual UI at representative terminal sizes and include before/after screenshots in the implementation report. List remaining limitations and platform-specific behavior honestly.

---

## 9. Implementation priorities

The following priority table preserves the original recommendation. Difficulty labels are estimates, not verified engineering effort; validate after inspecting the repository.

| Priority | Feature | Difficulty |
|---|---|---|
| P0 | Responsive dashboard panels | Medium |
| P0 | System status and diagnostic coverage | Medium |
| P0 | Consistent colors and keyboard shortcuts | Easy |
| P1 | Interactive process explorer | Medium |
| P1 | CPU and RAM historical graphs | Medium |
| P1 | Evidence-based diagnostic cards | Medium |
| P2 | AI conversation interface | High |
| P2 | Historical session comparison | High |
| P3 | Customizable themes and layouts | Medium |

### P0 — Foundation

Deliver a responsive, diagnostic-first Overview, accurate metric states, shared design tokens, visible navigation and keyboard help. Verify rendering and interaction at representative terminal sizes. Do not compromise privacy or diagnostic accuracy for presentation.

### P1 — Investigation workflows

Deliver a process explorer with search/sort/selection, bounded history graphs with labeled axes and time windows, and diagnostic evidence panels. Verify that missing samples and uncertain findings are clearly indicated. Add automated regression tests around process and diagnostic state changes.

### P2 — AI and session history

Deliver a conversation interface with sanitized diagnostic context, clear local/remote status, error handling and optional evidence-aware explanations. Add historical session comparison only after deciding how history will be stored and protected. Keep local diagnostics available when the AI provider fails or is disabled.

### P3 — Customization

Add optional themes, customizable layouts and further usability refinements once core functionality is stable. Maintain accessibility, keyboard navigation and readable fallback behavior.

### Final product direction

WhySlowPC should be a **diagnostic-first, monitoring-second** terminal application. Existing resource monitors already show detailed system usage. WhySlowPC's differentiation is helping people understand what their computer is doing, why a slowdown may be happening, what evidence supports that hypothesis and what safe action to take next. That distinction also makes the project a stronger AI engineering portfolio project.

