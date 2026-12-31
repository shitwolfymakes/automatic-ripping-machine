# Contrast defaults: implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:executing-plans. Steps use checkbox syntax.

**Goal:** Default token values and shared block CSS that pass WCAG 1.4.3 and 1.4.11 for text, field borders, disabled controls and small shapes, held by a token contrast unit test.

**Architecture:** New values in `tokens.css` (every scheme inherits), four new colour roles and two shape tokens, consumers migrated in block CSS and components, a pure colour-math module under `lib/themes/` and an audit test that resolves every scheme's effective tokens per mode.

**Tech Stack:** Svelte 5, Vitest, Tailwind 4 `@theme`.

**Spec:** `docs/plans/2026-12-31-contrast-defaults-design.md`

## Global constraints

- TDD: every step's test is written and seen failing before its code.
- Kebab-case modules; tests in `__tests__/`; 100% coverage of touched symbols.
- Okabe-Ito's static sheet and the entry's `css` string stay byte-identical.
- No `opacity` in any disabled rule under `src/`.
- `style-guide-drift.test.ts`: every new token name in the docs, every new rgb literal in `static/style-guide.html`.

## Tasks

### Task 1: colour math (`src/lib/themes/contrast.ts`)
`parseColor(text): Rgba | null` (hex 3/4/6/8, `rgb()`/`rgba()` comma and space syntax with `/ a`, `white`, `black`, `transparent`); `mixSrgb(a, b, pa, pb)` per `color-mix(in srgb)` with premultiplied alpha; `composite(fg, bg)`; `luminance(rgb)`; `contrastRatio(a, b)` (opaque inputs); `resolveColor(value, lookup)` that expands `var(--x)` and `color-mix(in srgb, A P%, B [Q%])` recursively. Tests in `__tests__/contrast.test.ts` with the WCAG reference values (white/black 21, blue-600/white 5.17).

### Task 2: effective tokens (`src/lib/themes/effective-tokens.ts`)
`parseTokensCss(css): { light: Map, dark: Map }` from the `@theme {}` and `.dark {}` blocks; `effectiveTokens(scheme, mode, base)`: `scheme[X-dark]` (dark, not `--color-primary`) else `scheme[X]` else `base.dark[X]` (dark) else `base.light[X]`; `modesOf(scheme)`: `['light','dark']`, or the locked one. Tests.

### Task 3: the audit (`src/lib/themes/__tests__/token-contrast.test.ts`)
Pairs: text roles (`text`, `text-secondary`, `text-muted`, `text-faint`, `primary-text`, `danger-text`, `warning-text`, `success-text`, `info-text`) at 4.5 on `page`, `surface`, `surface-raised`; `on-primary` on `primary`; `on-<tone>` on `<tone>`; `on-status` on each `status-*`; `on-status-deep` on each `status-deep-*`; `on-<tone>-soft` on `<tone>-soft`; `on-tag-X` on `tag-X`; `on-frame-accent` on `frame-accent` (fills composited over each surface); `text-muted` on `disabled-fill` at 4.5; `border-field` at 3 on `surface` and `surface-raised`. Default (`blue`) and `okabe-ito` must have no failures. Other schemes equal `KNOWN_FAILURES[id]` from `__fixtures__/contrast-known-failures.ts` exactly. The file's header states the limit: token values only.

### Task 4: Default values (`tokens.css`, tests, swatches)
Light: `--color-p-gray-600: rgb(75, 85, 99)`; `--color-text-muted: var(--color-p-gray-600)`; `--color-text-faint: rgb(102, 109, 123)`; `--color-danger-text: rgb(185, 28, 28)`; `--color-warning-text: rgb(146, 64, 14)`; `--color-success-text: rgb(22, 101, 52)`; `--color-on-tag-tv: rgb(91, 33, 182)`; `--color-on-tag-video: rgb(21, 94, 117)`; `--color-on-danger: var(--color-on-tone)`; `--color-on-info: var(--color-on-tone)`; `--color-on-warning: rgb(0, 0, 0)`; `--color-on-success: rgb(0, 0, 0)`; `--color-on-status: rgb(0, 0, 0)`; `--color-on-status-deep: var(--color-on-primary)`; `--color-border-field: color-mix(in srgb, var(--color-primary) 78%, var(--color-surface-raised))`; `--color-disabled-fill: color-mix(in srgb, var(--color-text) 5%, var(--color-surface-raised))`. `:root`: `--shape-edge: 0 0 0 1px color-mix(in srgb, var(--color-text) 50%, transparent)`; `--disabled-band: repeating-linear-gradient(135deg, color-mix(in srgb, var(--color-text) 55%, transparent) 0 1.5px, transparent 1.5px 5px) left / 12px 100% no-repeat`. Dark: `--color-text-faint: rgb(138, 145, 158)`; `--color-danger-text: var(--color-danger)` and the warning/success twins; `--color-on-tag-tv: rgb(196, 181, 253)`; `--color-on-tag-video: rgb(34, 211, 238)`; `--color-on-danger: rgb(0, 0, 0)`; `--color-border-field: color-mix(in srgb, var(--color-primary-text) 63%, var(--color-surface-raised))`; `--shape-edge: none`. Okabe-Ito: drop `--color-text-muted`, `-muted-dark`, `-faint`, `-faint-dark`; add `--color-on-status-deep: rgb(0, 0, 0)`. Update `tokens.test.ts`, `builtin-schemes.test.ts`, `color-scheme.test.ts`, `static/style-guide.html` literals. Audit green for Default and Okabe-Ito; commit the generated known-failures list.

### Task 5: text on fills
`badge.css`: `.badge-<tone>` read `--color-on-<tone>`; `.badge-hero` reads `--color-on-status-deep`; `.badge-status` neutral state becomes `border: 1px solid var(--color-border-strong); background: var(--color-surface-raised); color: var(--color-text-secondary)` (the coloured states set their fill and `color: var(--color-on-status)`). `nav.css` `.nav-badge` reads `--color-on-warning`. Components: DiscReviewActions, TrackTitleSearch, ReviewStartButtons, MusicMappingConfirm, MusicReleaseDetail (success) read `--color-on-success`; OrphanFoldersModal, FilesToolbar, MusicReleaseDetail (danger), TranscodeJobCard read `--color-on-danger`. `tone-fill-text.test.ts`: a tone fill pairs only with its own on-colour (`status-*` with `on-status`, `status-deep-*` with `on-status-deep`). Okabe sheet: remove the dark unknown-badge rule and its test case; mirror.

### Task 6: small shapes
`status-dot.css` `.status-dot { box-shadow: var(--shape-edge) }`; `progress.css` `.progress-fill { box-shadow: var(--shape-edge) }`, `overflow: hidden` moves to `.progress-track[data-indeterminate='true']`; `StageRail.svelte` `.stage-rail-bar { box-shadow: var(--shape-edge) }`. Tests: `status-dot-css.test.ts`, new `progress-css.test.ts`, StageRail source test. Browser check of the sidebar bars.

### Task 7: disabled controls
`button.css`: `.btn:disabled:not([data-busy='true'])` = `border-color: transparent; color: var(--color-text-muted); padding-inline-start: 22px; background: var(--disabled-band), var(--color-disabled-fill); cursor: not-allowed`; `[dir='rtl'] .btn:disabled:not([data-busy='true']) { background-position: right }`; `.btn[data-busy='true'] { cursor: progress }`; `.btn-icon:disabled, .btn-link:disabled` quiet (own padding, no band; link no fill). `field.css`: `.field :disabled:not([type='checkbox']):not([type='radio']), .field-control:disabled` hatched; checkbox/radio `cursor: not-allowed`. `toggle.css`: `.toggle:disabled, [role='switch']:disabled > .toggle { background: var(--color-disabled-fill) }`, thumb `background: var(--color-text-muted); box-shadow: none`. `flyout.css`, `list-row.css`, `chip.css` quiet. Components: DriveCardFull (mode-btn, session-select), FileRow (drop the scoped rule), SessionBuilder chip, ChoiceCard, BulkActionsMenu, IsoPicker row. Okabe sheet: `:not(:disabled)` on the four tone-button selectors, delete the disabled rule, update tests, mirror. Shared walker `src/lib/testing/source-files.ts` (`styleFiles(root)`) used by `fill-as-text`, `tone-fill-text` and the new `disabled-opacity.test.ts` (no `opacity:` in a rule whose selector has `:disabled`, `[data-disabled`, `[aria-disabled`).

### Task 8: field borders
`field.css` controls read `--color-border-field`; FilesTable, FileRow, OrphanFoldersModal 1rem boxes and ServiceDropdown trigger read it. New `field-css.test.ts`; component source tests.

### Task 9: docs
`ui-neu-style-guide.md`: borders table (`--color-border-field`), text roles values, Tones (per-tone on-colours), status (`--color-on-status-deep`), tags, interaction states (Disabled, Busy, small shapes). `ui-neu-theming.md`: 2.1 rows, 2.2 (`--shape-edge`, `--disabled-band`), new 2.4 "The contrast floor" (the test, the known-failures rule, how a scheme fixes a pair), 3 note. `static/style-guide.html`: literals, a disabled button and a field in the specimens. Handoff note in `2026-12-30-okabe-ito-handoff.md` where it describes faint text.

## Review focus
- A scheme whose `tokens` carry a `--color-primary-dark` legacy alias: never read as primary's twin.
- A disabled `.btn-primary` and `.btn-danger` are indistinguishable from a disabled `.btn`.
- A 4px rail step still shows 4px of colour under its edge (box-shadow, not border).
- The indeterminate progress sweep stays clipped.
- Okabe-Ito's disabled tone button takes the hatched look, not its own border.
