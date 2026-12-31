# Log and metadata panels: design record

Date: 31 December 2026. Branch `feat/ui-styling-update` (PR #1033 on the fork,
base `integration/all-prs-11`).

The decisions are Sam's, in "ARM v3 log and metadata panels: handoff for
Claude Code" (https://claude.ai/artifact/FBWg9p8FUXYkSJWGqskPnQ) and on the
board "Log and metadata panels: light and dark, with passing contrast" of the
explorations canvas. This file records what they mean for the code, and the
rulings taken where the handoff left a choice.

## Intent

The log viewer and the raw metadata tree are a fixed dark well in both modes,
and three of their text colours fail the 4.5:1 floor in each: timestamps,
the filter placeholder and the line counters. Both panels become a light
panel in light mode and keep the dark well in dark mode, with every text
colour at or above 4.5:1. The log viewer also gains four readability changes
in the same pass: a level tag on every line, day dividers, collapsed repeats
and labelled filter groups.

## The changes

| # | Change | Where |
|---|---|---|
| 1 | The terminal tokens become mode-aware. Light: the panel is the raised surface and its ink is the body text. Dark: the well as built. Secondary text reads `--color-terminal-dim`, placeholders and field icons `--color-terminal-placeholder`, the search field `--color-terminal-field`. | `tokens.css` |
| 2 | The colours that carry meaning get terminal roles of their own, so the components never mix a bright tone with dark ink in light mode: `--color-terminal-warning`, `-danger`, `-success`, `-link`, `-selected` / `--color-on-terminal-selected`, and the source tags `--color-terminal-tag-{backend,ripper,transcode}` / `--color-on-terminal-tag-{...}`. Light values are the tone text roles and the soft tints; dark values are the mixes as built. | `tokens.css`, `code-block.css`, `view.ts` |
| 3 | The token contrast audit checks every terminal pair on the terminal panel, in both modes. | `contrast-audit.ts` |
| 4 | Every text colour in the four log components reads a token; opacity mixes stay only for fills, rules and borders. | `LogView.svelte`, `LogSearchField.svelte`, `LogSegmentGroup.svelte`, `JobLogPanel.svelte` |
| 5 | A level tag (DEBUG, INFO, WARN, ERROR, CRIT) in a fixed 38px column between the time and the source tag, in the line's colour. | `view.ts`, `LogView.svelte` |
| 6 | Day dividers wherever the date changes; timestamps keep the time only; Copy carries the date. | `rows.ts`, `view.ts`, `LogView.svelte` |
| 7 | Adjacent lines with the same source, level and message collapse to the first line, a count pill and "until <time>"; the pill expands and collapses the group. The counter reads "N lines, M shown". | `rows.ts`, `view.ts`, `LogView.svelte` |
| 8 | The two filter groups carry visible labels, Source and Level, that name them for assistive technology. | `LogSegmentGroup.svelte`, `LogView.svelte` |

## Goals, non-goals

Goals: every text in both panels at 4.5:1 or better in Default, light and
dark; the dark well unchanged to the eye; other schemes' light modes follow
their own surfaces; the readability changes as drawn.

Non-goals: the metadata tree's layout; the logs list page; the backend's
download zip; virtualised rendering of long logs.

## Approaches considered

1. **Light values in the components under `.dark` overrides.** Rejected: the
   style guide bans `.dark` in a component, and a scheme could not retune the
   panel.
2. **Only the five handoff tokens, with the meaning colours mixed from the
   ink.** Rejected: in light mode the ink is dark, so warning 80% with ink
   reads about 3.2:1. The light mode needs its own values for every colour
   that carries meaning, and only a token can switch them per mode.
3. **Terminal roles for every colour that carries meaning (chosen).** The
   five handoff tokens plus the tone, link, selection and tag roles. More
   tokens, but each is a real role, the audit can read every pair, and a
   scheme can retune the panel without touching a component.

## Rulings taken while building

1. **Light mode aliases the surface roles.** `--color-terminal-bg` is
   `var(--color-surface-raised)` and `--color-terminal-ink` is
   `var(--color-text)` in light mode (the handoff's values are those two
   roles' Default values), so a scheme whose light mode is itself dark keeps a
   dark panel with its own light text, which settles the handoff's open
   question.
2. **The JSON number shares the warning role.** In dark mode that is warning
   at 80% with the ink rather than the 70% as built (9.60:1 instead of 9.41),
   one token instead of two.
3. **Unselected filter chips read the dim token in both modes** (7.41:1 in
   light) rather than a separate light-only shade (the handoff's 10.11); one
   role fewer.
4. **The toolbar's Wrap, Copy and Aa buttons read the ink**, and their pressed
   state the selection roles, the same as a selected filter chip.
5. **The source tags' light values** are the soft tints: Backend on
   `info-soft` / `on-info-soft`, Ripper on `warning-soft` / `on-warning-soft`
   (as drawn), Transcode on accent-3 at 30% under `--color-accent-3-text`
   (the Series tag's pair). Other keeps its ink mixes, which follow the mode
   through the ink.
6. **The code block's edge matches the log frame's** (primary at 30%) in both
   modes; a white block on a white card needs an edge, and the dark well had
   a transparent one only because it stood out on its own.
7. **The level tag covers every level:** DEBUG, INFO, WARN, ERROR and CRIT; an
   unknown or missing level leaves the column empty.
8. **A text query opens every group**; the service and level filters still
   collapse repeats among the lines they keep.
9. **Copy keeps the filter** (the lines shown) and ignores collapsing; each
   line carries its local date as `YYYY-MM-DD` before the time.
10. **The radiogroup stays a radiogroup**, labelled by the visible label
    through `aria-labelledby`; the handoff's `role="group"` is the generic
    form of the same thing.
11. **The day label** is the viewer's locale's short weekday, day, short
    month and year (`Tue, Dec 29, 2026` in en-US), through
    `toLocaleDateString`; the app has no date-only helper to share.

## Checks

Every text in both panels at or above 4.5:1 in light and dark (the token
contrast test plus a browser probe); the dark well unchanged to the eye;
the level tag, the day divider, the collapsed group with its pill and the
labelled groups present on the job page's log and the full log page; Copy
output carries dates; Okabe-Ito unchanged.
