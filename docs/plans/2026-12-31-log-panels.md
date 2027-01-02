# Log and metadata panels: implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:executing-plans. Steps use checkbox syntax.

**Goal:** The log viewer and the raw metadata tree become a light panel in light mode and keep the dark well in dark mode, every text at 4.5:1 or better, and the log viewer gains level tags, day dividers, collapsed repeats and labelled filter groups.

**Architecture:** Mode-aware terminal tokens in `tokens.css` first, audited by the token contrast test on the terminal panel. The block CSS and the four log components then read the tokens. The readability changes are a pure row model (`logs/rows.ts`) that LogView renders.

**Tech Stack:** Svelte 5, Vitest + Testing Library, Tailwind 4 `@theme`.

**Spec:** `docs/plans/2026-12-31-log-panels-design.md`

## Global constraints

- TDD: every step's test is written and seen failing before its code.
- Kebab-case modules; tests in `__tests__/`; 100% line and branch coverage of touched symbols; cognitive complexity 15 or less.
- `style-guide-drift.test.ts`: every new token name in `docs/developers/ui/ui-neu-style-guide.md` or `static/style-guide.html`; every new rgb literal in the html swatches.
- Okabe-Ito's sheet and entry stay byte-identical.
- No em dashes in UI copy or docs. Comments describe the code as it is now.
- One commit per task; docs in the commit of the change they describe. Commit bodies end `Co-Authored-By: Claude Fable 5.1 <noreply@anthropic.com>`.

## Review focus

- A line with a null `ts` joins the current day (no divider) and shows an empty time.
- A level the map does not know (`notice`) leaves the tag column empty and keeps the info tone.
- Two identical lines on different days do not collapse across the divider.
- A collapsed group's pill click does not change the follow state or scroll position.
- Rows rebuilt on a new live line keep the groups the user expanded.

## Tasks

### Task 1: terminal tokens and the audit
**Files:** `tokens.css`, `tokens.test.ts`, `contrast-audit.ts`, `token-contrast.test.ts`, `__fixtures__/contrast-known-failures.ts`, `static/style-guide.html`, `docs/developers/ui/ui-neu-theming.md` 2.1, `docs/developers/ui/ui-neu-style-guide.md` tokens list.

- [ ] RED `tokens.test.ts`: `@theme` declares `--color-terminal-bg: var(--color-surface-raised)`, `--color-terminal-ink: var(--color-text)`, `--color-terminal-dim: var(--color-text-muted)`, `--color-terminal-placeholder: var(--color-text-faint)`, `--color-terminal-field: rgb(255, 255, 255)`, `--color-terminal-warning: var(--color-warning-text)`, `--color-terminal-danger: var(--color-danger-text)`, `--color-terminal-success: var(--color-success-text)`, `--color-terminal-link: var(--color-primary-text)`, `--color-terminal-selected: color-mix(in srgb, var(--color-primary) 16%, transparent)`, `--color-on-terminal-selected: var(--color-btn-pressed-label)`, `--color-terminal-tag-backend: var(--color-info-soft)` / `--color-on-terminal-tag-backend: var(--color-on-info-soft)`, ripper `warning-soft` / `on-warning-soft`, transcode `color-mix(in srgb, var(--color-accent-3) 30%, transparent)` / `var(--color-accent-3-text)`; `.dark` declares bg `color-mix(in srgb, var(--color-primary) 8%, var(--color-terminal-base))`, ink `rgb(226, 228, 233)`, dim `color-mix(in srgb, var(--color-terminal-ink) 66%, var(--color-terminal-bg))`, placeholder 62%, field `color-mix(in srgb, var(--color-terminal-ink) 4%, transparent)`, warning `color-mix(in srgb, var(--color-warning) 80%, var(--color-terminal-ink))`, danger 75%, success 70%, link primary 55%, selected primary 32% transparent, on-selected primary 40% with ink, tags backend primary 26% / primary 45% with ink, ripper accent-1 28% / 60%, transcode accent-3 22% / 45%. Roles in `COLOR_ROLES`; the dark-flip list gains every terminal role but `terminal-base`.
- [ ] RED `token-contrast.test.ts`: `terminalPairs()` returns `[['terminal-ink','terminal-bg'], ['terminal-dim','terminal-bg'], ['terminal-warning','terminal-bg'], ['terminal-danger','terminal-bg'], ['terminal-success','terminal-bg'], ['terminal-link','terminal-bg'], ['terminal-placeholder','terminal-field'], ['on-terminal-selected','terminal-selected'], ['on-terminal-tag-backend','terminal-tag-backend'], ['on-terminal-tag-ripper','terminal-tag-ripper'], ['on-terminal-tag-transcode','terminal-tag-transcode']]`; the audit composites a translucent fill over `terminal-bg` and reports `<text> on <fill> over terminal-bg`.
- [ ] GREEN: tokens; `ModeAudit.terminal()`; the other schemes' lists regenerated (they may only grow by terminal pairs); the html swatch for the new rgb literal and the token names; theming 2.1 rows; style guide tokens bullet.
- [ ] Run: `npx vitest run src/lib/styles src/lib/themes` → PASS. Commit "ui: terminal tokens for a light panel in light mode".

### Task 2: the code block and the metadata tree
**Files:** `code-block.css`, `blocks.test.ts` (if it pins the terminal), `JobRawMetadata.test.ts`.
- [ ] RED: `.code-block-terminal` sets `--code-key: var(--color-terminal-link)`, `--code-string: var(--color-terminal-success)`, `--code-number: var(--color-terminal-warning)`, `--code-punct: var(--color-terminal-dim)`, `border-color: color-mix(in srgb, var(--color-primary) 30%, transparent)`.
- [ ] GREEN; header comment. Commit "ui: the metadata tree's well follows the mode".

### Task 3: the log components read the tokens
**Files:** `view.ts` + test, `LogView.svelte` + tests, `LogSearchField.svelte`, `LogSegmentGroup.svelte`, `JobLogPanel.svelte`, `LogView.branches.test.ts`.
- [ ] RED `view.test`: `chipBackground('backend') === 'var(--color-terminal-tag-backend)'`, ripper, transcode; other unchanged; `chipText` the `on-` partners; other `var(--color-terminal-dim)`.
- [ ] RED CSS facts (a source test like `button-css.test`): no `color:` in the four components reads `color-mix(... var(--color-terminal-ink) N%, transparent)`.
- [ ] GREEN: every text colour a token (time, count, message, debug: dim; line: ink; warning/danger: terminal roles; links, pill: link; tools: ink, pressed: selected pair; search bg: field, placeholder and prompt: placeholder, count and clear: dim; segments: dim, selected pair; panel count: dim, live: success, toggle: ink). Commit "ui: the log viewer's text reads the terminal roles".

### Task 4: level tags, day dividers, collapsed repeats
**Files:** `logs/rows.ts` (new) + test, `view.ts` + test, `LogView.svelte` + tests.
- [ ] RED `view.test`: `levelTag`: debug DEBUG, info INFO, warning WARN, error ERROR, critical CRIT, case-insensitive, unknown and null ''. `dayLabel(entry)`: `toLocaleDateString(undefined, { weekday: 'short', day: 'numeric', month: 'short', year: 'numeric' })` or '' without a parseable ts. `countLabel(4, 28) === '28 lines, 4 shown'`, `countLabel(3, 3) === '3 lines'`. `formatCopyText`: `YYYY-MM-DD HH:MM:SS [Ripper] msg`, a line without ts `[Ripper] msg` after two spaces... (exact: date and time each '' then trimmed: `[Ripper] msg`).
- [ ] RED `rows.test`: `buildRows(entries, { collapse, expanded })`: a day row before the first line and wherever the day label changes; null-ts lines join the current day; consecutive lines with the same group, level and msg become one line row with `count`, `until` (the last line's time) and `collapsed: true` when `collapse` and the key is not in `expanded`; an expanded or non-collapsing group yields every line, the first carrying `count`; `key` is `${index}` of the first entry; `shownLines(rows)` counts the line rows.
- [ ] GREEN; LogView: the level span (`data-testid="job-log-level"`, `.log-view-level`, 38px, 10px, 700, same tone), day rows (`job-log-day`), the pill button (`job-log-repeats`, `aria-expanded`, `aria-label="N repeats, expand|collapse"`, `×N`), `until HH:MM:SS` (`.log-view-until`, dim), the counter from `shownLines`; a query opens every group. Commit "ui: the log viewer tags levels, splits days and folds repeats".

### Task 5: labelled filter groups
**Files:** `LogSegmentGroup.svelte` + test, `LogView.svelte` + tests.
- [ ] RED: the group renders `<span id class="log-view-segment-label">{label}</span>` before the radios and the radiogroup carries `aria-labelledby` to it; LogView's groups are named Source and Level.
- [ ] GREEN. Commit "ui: the log filters are labelled Source and Level".

### Task 6: docs, gates, probes
- [ ] Style guide: terminal tokens bullet (done in Task 1), the Iconography/log viewer notes if any, theming 2.1. Gates: `npx vitest run`, `npm run check`, `npm run lint`, `npm run lint:styles`, `uv run pre-commit run --all-files`. Coverage of touched files. Probes on the dev stack both modes: job page log, full log page, raw metadata.
