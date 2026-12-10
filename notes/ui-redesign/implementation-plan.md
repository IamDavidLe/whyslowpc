# UI redesign — implementation plan

Section 8 of `WhySlowPC-UI-Redesign.md` requires a plan before code: affected
modules, proposed components, dependencies, regressions and acceptance
criteria. This is that plan, written after reading the existing code rather
than inventing module paths.

## What already exists

The dashboard shipped in #35 and is not a blank slate.

| Module | Lines | Role today |
|---|---|---|
| `ui/dashboard.py` | 263 | `Dashboard(App)`, `TabbedContent`, bindings, refresh |
| `ui/model.py` | 180 | `HealthView` — the snapshot a screen may read |
| `ui/render.py` | 158 | Rich renderables per panel |
| `ui/theme.py` | 165 | Semantic palette, `Gauge`, Textual theme |
| `ui/tabs.py` | 102 | `TABS` registry, `Selection`, `AskRequest` |
| `ui/safe.py` | 65 | Name sanitising, ordinals, ANSI stripping |

Four things the redesign must preserve rather than rebuild:

1. **`Selection` carries no PID, path, command line or username.** A screen
   that wanted to leak one would have to change a shared contract, which is a
   visible diff. Section 6.3 asks for exactly this property; it is already met.
2. **`STYLE` holds concrete colours, not Rich theme names.** Textual renders
   Rich renderables on its own console, so a style of `"muted"` raises
   `MissingStyle` at layout time and takes the dashboard down.
3. **`run_test()` swallows layout failures.** A green Textual suite proves very
   little. Screenshots are the real check, and this plan budgets for them.
4. **`Text.__add__` keeps the left operand's base style** and applies it to the
   whole result. `Text.assemble` is the safe form.

## Gap analysis against the spec

| Spec | Status |
|---|---|
| Five tabs (§3) | **Gap.** Four exist: overview, processes, limits, ask. Needs Diagnostics and History; `limits` folds into Diagnostics. |
| Palette tokens (§5) | **Gap.** Six of seven hexes differ, and `Border #30363D` does not exist. |
| `NO_COLOR`, light terminals (§5.1) | **Partial.** `theme.py` reads `NO_COLOR` for Rich; the Textual theme ignores it. |
| Non-colour severity labels (§5.1) | **Partial.** Some panels rely on colour alone. |
| Process sort / search / details (§4) | **Gap.** Table is static, no sort, no search, no detail pane. |
| Diagnostics master/detail (§3.3) | **Gap.** |
| History graphs (§3.4) | **Gap.** The store landed in #39, so the data exists. |
| Responsive layout (§7) | **Gap.** No width breakpoints. |
| Never show missing as zero (§6.3) | **Met.** `model.py` keeps `None` distinct and `not_checked` is already surfaced. |

## Division of work

Three agents, disjoint files, to avoid the collision that cost a rebase today.

**Lead (this branch) — P0 foundation.** `theme.py`, `tabs.py`, `dashboard.py`
skeleton, footer and `?` help. Everything else depends on the tab registry and
the tokens, so this lands first and the workers branch from it.

**codex1 — §4 process explorer.** Sort by CPU/memory, `/` search, detail pane.
Owns a new `ui/processes.py` plus its tests.

**codex2 — §3.3 and §3.4.** Diagnostics master/detail and History graphs.
Owns new `ui/diagnostics.py` and `ui/history.py` plus tests.

## Regressions to watch

- `status` and `scan` share `model.py` and `render.py` with the dashboard.
  Changing a renderer changes both, which is the point, but it means CLI tests
  can fail from a UI edit.
- Changing `TABS` changes the key bindings, because they are generated from it.
- The palette is asserted in existing tests; those assertions move with it.
- `limits` disappearing as a tab must not remove the limits *information*. It
  moves into Diagnostics, which is where §3.3 wants it.

## Acceptance criteria

1. Five tabs, reachable by `1`–`5` and by clicking, active tab visibly marked.
2. Palette matches §5 exactly, including `Border`, with no raw hex outside
   `theme.py`.
3. Severity is never communicated by colour alone; a text label always exists.
4. `NO_COLOR=1` produces a readable screen with no escape codes.
5. A missing measurement never renders as `0`.
6. Screenshots at 120+, 100 and 72 columns, committed to the PR.
7. Existing CLI and JSON contracts unchanged; full suite green.
