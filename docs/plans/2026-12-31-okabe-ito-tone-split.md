# Okabe-Ito tone split: plan

Spec: docs/plans/2026-12-31-okabe-ito-tone-split-design.md. Frontend in
services/ui-neu/frontend. Every task: RED test first, then GREEN, then
prettier, eslint, lint:styles; the suite runs at the end of each task.

## Task 1: tone text tokens

- tokens.css: after `--color-on-info-soft`, add `--color-danger-text:
  var(--color-danger)`, `--color-warning-text: var(--color-warning)`,
  `--color-success-text: var(--color-success)`, `--color-info-text:
  var(--color-primary-text)`.
- tokens.test.ts: COLOR_ROLES gains the four; the defaults test pins the
  four values.
- Docs: style-guide.md Tones paragraph names the text tokens; theming.md
  tone rows gain `-text`; style-guide.html defines `--danger-text` etc.
  (aliases) and adds a "tone text" swatch row.

## Task 2: text reads the text tokens

- Scan test: rename primary-as-text.test.ts to fill-as-text.test.ts; the
  regex covers `--color-(primary|danger|warning|success|info|accent-[1-4])`
  as `color:`; FileIcon.svelte is allowed for the accents (glyph colour).
- Migrate the 65 tone rules and the accent sites named in the design.
- HeaderStatus: counts read `--color-text-secondary`, notification reads
  `--color-warning-text` (test: source read).
- SidebarStats: new `lib/layout/cpu-heat.ts` `cpuHeat(temp: number):
  'warm' | 'hot' | null` (70 and 85); the temperature span carries
  `data-heat`; colours: muted, warning-text, danger-text.
- FileRow: `.file-row-permissions` reads muted.

## Task 3: Okabe-Ito tokens

- Entry: tones bright and mode-invariant; `-text` tokens dark/bright;
  `--color-on-tone` black, no dark twin; `--color-border-strong` light
  `rgb(209, 213, 219)`, dark `rgb(75, 85, 99)`.
- builtin-schemes.test.ts: rewrite the tone test; color-scheme.test.ts
  pins on-tone black in both modes and success bright in both.

## Task 4: Okabe-Ito sheet

- Tone buttons read `--color-danger` / `--color-warning` and
  `--color-on-tone`; `.btn-danger:disabled, .btn-warning:disabled` neutral.
- `.data-table-tag[data-tone="builtin"]`: transparent, 1px border
  `--color-border-strong`, `--color-text-secondary`; `[data-tone="custom"]`:
  transparent, 1px border and text `--color-primary-text`.
- okabe-ito-css.test.ts cases for each; sheet mirrored into the entry.

## Finish

Full suite, check, lint; rebuild the stack; walk the dashboard, header,
Sessions and Files boards in both modes; Opus review; merge.
