# Icons in place for ui-neu: implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The components that exist today draw the icons the design boards show, at the board's sizes: one status-to-icon map behind the job page badge and the track rows, an icon that names the state on the review status bar, a tone icon on every notice through one shared `Alert`, marked colour dots on result chips and the drive card's status strip through one `StatusMark`, and a spinning loader on a job action while it runs.

**Architecture:** Three small pure modules carry the decisions (`statusIcon` in `jobs/status-format.ts`, `reviewStatus` in `jobs/review-card.ts`, `ui/status-mark.ts`), two new shared components render them (`shared/Alert.svelte`, `shared/StatusMark.svelte`), and `StatusStrip` gains an opt-in marked presentation. Every hand-written `.alert` moves onto `Alert`, and a new ESLint rule `arm/no-inline-alert` keeps it that way, mirroring `arm/no-inline-svg`. Everything else is a call-site change: a name, a size class, or a glyph removed.

**Tech Stack:** SvelteKit / Svelte 5 runes, TypeScript, Vitest + Testing Library (jsdom), ESLint flat config with the repo's own `arm` rules (`eslint-rules/`), Tailwind 4 sizing utilities (fractional spacing such as `h-4.5` and `h-6.5` is valid in v4), Prettier.

**Spec:** [docs/plans/2026-12-30-icons-in-place-handoff.md](2026-12-30-icons-in-place-handoff.md) (copy of the Claude Doc "ARM v3 icons in place: handoff for Claude Code", with the rulings taken at planning appended). Read it first; its tables are the data this plan installs. The first handoff, [2026-12-30-icon-system-handoff.md](2026-12-30-icon-system-handoff.md), defines the names.

**Branch:** `feat/icons-in-place`, cut from `all-prs-11-dev` at a9dc913ca (the merged icon-pack work). All paths below are relative to `services/ui-neu/frontend/` unless they start with `docs/` or `.claude/`.

## Global constraints

- CLAUDE.md development guidelines apply to every task: single responsibility, cognitive complexity 15 or less (`npm run lint`), 100% line and branch coverage of every touched symbol (`npx vitest run --coverage --coverage.include='src/lib/<file>'`; a migrated component counts as touched, so add the test that exercises an uncovered branch rather than leaving it), kebab-case module files, PascalCase components, tests in `__tests__/` beside the code, fixtures in `__fixtures__/`.
- No em dashes or unicode symbols in UI copy or comments in touched code (ESLint `arm/no-banned-copy-chars`). Comments describe the code as it is now.
- Sizes from the spec's placement table, as Tailwind classes: 26px `h-6.5 w-6.5`, 20px `h-5 w-5`, 18px `h-4.5 w-4.5`, 16px `h-4 w-4`, 14px `h-3.5 w-3.5`, 12px `h-3 w-3`. The Ripping track chip and the job card's disc tag draw at 14px; chevrons stay at 12px.
- An icon beside text is decorative (`Glyph` with no `label` is `aria-hidden`). Only `loader` spins, plus `refresh` while Run Check / Run system check is busy, which the code already does by swapping to `loader`.
- Outline is the default. `filled` is passed only for the inline warning beside text (EpisodesFact, DriveDiagnosticsPanel), play/pause in CountdownTimer, `error-circle` in TranscodeCard, and the marks `StatusMark` draws.
- Colours, fills and borders are out of scope: chips keep their tone classes, strips keep their soft backgrounds. Only icons, dots and sizes change.
- "Where the designs show no icon" (spec) is binding: small status badges, session tags, result badges, the drive header pill, stage rail steps, neutral chips and labelled track buttons get none.
- Commit messages: imperative subject, body as needed, end with `Co-Authored-By: Claude Fable 5.1 <noreply@anthropic.com>`. No session links.
- Zero-infra: `npm run check`, `npx vitest run`, `npm run lint`, `npm run format`, `npm run test:lint-rules`, `npm run lint:styles`. Never run a bare `docker compose down`.

## Review focus

Inputs the spec implies but no table lists. Each has a pinned test in the owning task.

1. `statusIcon()` for a status outside the map (`queued`, `in_progress`, `running`, `cancelled`, `skipped`, `null`, `''`) is `undefined`, and the hero badge then renders no `svg` at all (Task 3, `status-format.test.ts`, `StatusBadge.test.ts`).
2. `reviewStatus()` with two flags set keeps the first-match order: `previouslyRipped` with `titles === 'failed'` is `refresh`, `suggestion` with `titles === 'pending'` is `question-circle` (Task 4, `review-card.test.ts`).
3. `StatusStrip` with `marked` and tone `muted` has no mark to draw and keeps its `info` glyph (Task 5, `StatusStrip.test.ts`).
4. `StatusMark` with a `label` is `role="img"` carrying it; without one it is `aria-hidden` (Task 5, `StatusMark.test.ts`).
5. `Alert` with neither `title` nor children still renders the tone icon and passes `role` and `data-testid` through to its root (Task 6, `Alert.test.ts`).

## Not in this plan

- `drives/drive-lifecycle/DriveLifecycleRow.svelte` draws `hard-drive` for a candidate drive; no board covers it. `ActiveJobRow.svelte` draws the disc tag at 12px; the spec names only the job card. Both are left as they are.
- The "large status pill on the token sheet" has no component in the app; `statusIcon()` serves it when one appears.
- Lettered disc placements, a sign of motion on the Ripping/Transcoding hero badge, and the greyscale check (manual, against the boards) are open questions for the owner.

---

### Task 1: The Episodes guess row sits on one line with a 16px filled warning

The regression: Tailwind's preflight makes `svg` `display: block`, so the `Glyph` inside the inline `span` pushes "Episodes placed, a guess" onto its own line.

**Files:**
- Modify: `src/lib/components/jobs/facts/EpisodesFact.svelte`
- Test: `src/lib/components/jobs/facts/__tests__/EpisodesFact.test.ts`

- [ ] **Step 1: Change the existing test and add the layout assertion**

In the test `puts a filled warning mark before "Episodes placed, a guess"`: the icon has class `h-4` and `w-4` (not `h-3 w-3`), keeps `data-icon="warning"` and the filled path, and its parent element has classes `disc-review-widget-attention`, `inline-flex`, `items-center` and `gap-1.5`; the icon's parent text content is `Episodes placed, a guess`.

- [ ] **Step 2: Run it to see it fail**

Run: `npx vitest run src/lib/components/jobs/facts/__tests__/EpisodesFact.test.ts`
Expected: FAIL on the `h-4` class.

- [ ] **Step 3: Change the markup**

The `guess` branch: `<span class="disc-review-widget-attention inline-flex items-center gap-1.5"><Glyph name="warning" filled class="h-4 w-4" />Episodes placed, a guess</span>`. The glyph no longer carries the `disc-review-widget-attention` class; it inherits the span's colour.

- [ ] **Step 4: Run the test and the fact tests**

Run: `npx vitest run src/lib/components/jobs/facts`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add services/ui-neu/frontend/src/lib/components/jobs/facts
git commit -m "ui: the episodes guess warning sits inline at 16px"
```

---

### Task 2: Renames and sizes with no visual decision

**Files:**
- Modify: `src/lib/components/jobs/JobTabs.svelte`, `src/lib/components/jobs/JobActions.svelte`, `src/lib/components/jobs/MatchWhy.svelte`, `src/lib/components/jobs/JobRawMetadata.svelte`, `src/lib/components/logs/log-view/LogSearchField.svelte`, `src/lib/components/dashboard/BulkActionsMenu.svelte`
- Modify: `src/lib/components/drives/drive-card/DriveCardEssentials.svelte`, `src/lib/components/drives/drive-card/DriveCardHeader.svelte`, `src/lib/components/shared/ServiceItem.svelte`, `src/lib/dashboard/system-health.ts`, `src/lib/components/settings/DriveDiagnosticsPanel.svelte`
- Test: the matching files under each `__tests__/` (`JobTabs.test.ts`, `JobActions.test.ts`, `MatchWhy.test.ts`, `JobRawMetadata.test.ts`, `LogSearchField.test.ts`, `BulkActionsMenu.test.ts`, `DriveCardEssentials.test.ts`, `DriveCardHeader.test.ts`, `drives/__tests__/DriveCard.test.ts`, `ServiceItem.test.ts`, `dashboard/__tests__/system-health.test.ts`, `settings/__tests__/DriveDiagnosticsPanel*.test.ts`)

**Interfaces:**
- Produces: `serviceBadge(status): { text: string; tone: string }` (the `glyph` field is removed).

Work it as two commits: 2a the job editor and dashboard, 2b the drives and System health. For each file, write the failing assertion first, watch it fail, change the markup, watch it pass.

- [ ] **Step 1 (2a): Job editor and dashboard tests**

Assertions, one per file:
- `JobTabs.test.ts`: the Metadata tab's svg has `data-icon="metadata"`.
- `JobActions.test.ts`: the Rip again button's svg has `data-icon="rip"`.
- `MatchWhy.test.ts`: the `summary` ends with an svg `data-icon="chevron-right"` with classes `h-3 w-3 chevron`, after the text "Why this match".
- `JobRawMetadata.test.ts`: the toggle's chevron has classes `h-3.5 w-3.5`.
- `LogSearchField.test.ts`: the field has an svg `data-icon="search"` with classes `h-3.5 w-3.5` and no element with text `/`; the input keeps `aria-label="Filter lines"` and gains `title="Filter lines (press / to focus)"`.
- `BulkActionsMenu.test.ts` (`shows a spinner and is disabled while busy`): the trigger holds `svg[data-icon="loader"]` with class `spin` and no `.bulk-actions-spinner`.

- [ ] **Step 2 (2a): Run them**

Run: `npx vitest run src/lib/components/jobs/__tests__/JobTabs.test.ts src/lib/components/jobs/__tests__/JobActions.test.ts src/lib/components/jobs/__tests__/MatchWhy.test.ts src/lib/components/jobs/__tests__/JobRawMetadata.test.ts src/lib/components/logs/log-view/__tests__/LogSearchField.test.ts src/lib/components/dashboard/__tests__/BulkActionsMenu.test.ts`
Expected: FAIL, one assertion per file.

- [ ] **Step 3 (2a): Change the markup**

- `JobTabs.svelte`: `ICONS.metadata = 'metadata'`.
- `JobActions.svelte`: Rip again draws `<Glyph name="rip" />` (the working-state swap is Task 7).
- `MatchWhy.svelte`: `<summary>Why this match<Glyph name="chevron-right" class="h-3 w-3 chevron" /></summary>`; the summary becomes `display: inline-flex; align-items: center; gap: 0.25rem`, and a scoped rule `.match-why[open] summary :global(.chevron) { transform: rotate(90deg); }` with the `:global` comment the lint asks for.
- `JobRawMetadata.svelte`: the chevron class `h-3.5 w-3.5 chevron`.
- `LogSearchField.svelte`: the `/` prompt span becomes `<Glyph name="search" class="h-3.5 w-3.5 log-view-search-prompt" />`; the prompt rule keeps its colour and drops its `font`; the input gets `title="Filter lines (press / to focus)"`.
- `BulkActionsMenu.svelte`: `{#if bulkBusy}<Glyph name="loader" class="h-3.5 w-3.5" />{:else}<Glyph name="gear" class="h-3.5 w-3.5" />{/if}`, which is `<Glyph name={bulkBusy ? 'loader' : 'gear'} class="h-3.5 w-3.5" />`; delete `.bulk-actions-spinner`, its media query and `@keyframes bulk-actions-spin`.

- [ ] **Step 4 (2a): Run the same tests, then commit**

Expected: PASS.

```bash
git add services/ui-neu/frontend/src/lib/components/jobs services/ui-neu/frontend/src/lib/components/logs services/ui-neu/frontend/src/lib/components/dashboard
git commit -m "ui: metadata tab, rip again, chevrons, log search and the bulk menu loader at the board's sizes"
```

- [ ] **Step 5 (2b): Drives and System health tests**

- `DriveCardEssentials.test.ts`: the tile svg has `data-icon="optical-drive"` and `h-5 w-5`; with `media_status: 'loaded'` the media chip holds `svg[data-icon="disc"]` with `h-3.5 w-3.5` and the text "Disc in drive"; with `media_status: 'no_disc'` the chip holds no svg and the text "No disc".
- `DriveCard.test.ts` (the detached pill test near line 107): the pill holds no `svg`; `DriveCardHeader.test.ts` the same if it asserts on the circle.
- `system-health.test.ts`: `serviceBadge('ok')` equals `{ text: 'OK', tone: 'success' }`, and the same for `error` and `warning` without `glyph`.
- `ServiceItem.test.ts`: the result badge holds no `svg` and reads `OK`; the detail chips are unchanged here (Task 5 changes them).
- `DriveDiagnosticsPanel` tests: the Run Check svg has `h-3.5 w-3.5` (both `refresh` idle and `loader` while running), and an unhealthy drive's note icon has `h-4 w-4`, `data-icon="warning"` and the filled path.

- [ ] **Step 6 (2b): Run them**

Expected: FAIL, one assertion per file.

- [ ] **Step 7 (2b): Change the code**

- `DriveCardEssentials.svelte`: tile `<Glyph name="optical-drive" class="h-5 w-5" />`; the media chip `<span class="chip chip-sm">{#if drive.media_status === 'loaded'}<Glyph name="disc" class="h-3.5 w-3.5" />{/if}{mediaLabel(drive)}</span>`.
- `DriveCardHeader.svelte`: the detached pill is `<span class="flex-shrink-0 badge badge-warning badge-sm drive-card-status-pill">{statusText}</span>`.
- `system-health.ts`: `serviceBadge` returns `{ text, tone }` only; its doc comment says the badge is text on a tone fill.
- `ServiceItem.svelte`: `<span class="badge badge-sm badge-{b.tone}">{b.text}</span>`.
- `DriveDiagnosticsPanel.svelte`: Run Check `<Glyph name={diagnostics.running ? 'loader' : 'refresh'} class="h-3.5 w-3.5" />`; the note icon `class="mt-0.5 h-4 w-4 flex-shrink-0 settings-page-diag-warn-icon"`.

- [ ] **Step 8 (2b): Run the tests, then commit**

Run: `npx vitest run src/lib/components/drives src/lib/components/shared/__tests__/ServiceItem.test.ts src/lib/dashboard src/lib/components/settings`
Expected: PASS.

```bash
git add services/ui-neu/frontend/src/lib/components/drives services/ui-neu/frontend/src/lib/components/shared services/ui-neu/frontend/src/lib/dashboard services/ui-neu/frontend/src/lib/components/settings
git commit -m "ui: optical drive tile, disc chip only with a disc in, text-only result and status pills"
```

---

### Task 3: One status-to-icon map behind the hero badge and the track rows

**Files:**
- Modify: `src/lib/jobs/status-format.ts`, `src/lib/components/shared/StatusBadge.svelte`, `src/lib/components/jobs/TrackProgressRow.svelte`, `src/lib/components/jobs/TrackRipRow.svelte`
- Test: `src/lib/jobs/__tests__/status-format.test.ts`, `src/lib/components/shared/__tests__/StatusBadge.test.ts`, `src/lib/components/jobs/__tests__/TrackProgressRow.test.ts`, `src/lib/components/jobs/__tests__/TrackRipRow.test.ts`

**Interfaces:**
- Produces:
  ```ts
  // status-format.ts
  export function statusIcon(status: string | null | undefined): IconName | undefined;
  // TrackProgressRow.svelte props
  icon?: IconName; // drawn at 14px before the label, in the label's strong
  ```

- [ ] **Step 1: Failing tests for the map**

In `status-format.test.ts`, `describe('statusIcon')`:
- `it.each` over the spec's table plus the five suggested statuses: `created` and `preparing` are `loader`; `awaiting_review`, `identified`, `awaiting_user_id`, `ripped_awaiting_identify`, `waiting_identify` are `clock`; `ripping` is `rip`; `ripped`, `complete`, `done` are `check-circle`; `ripped_partial`, `done_partial` are `warning`; `transcoding` is `transcode`; `transcode_failed`, `failed` are `x-circle`; `transcode_cancelled`, `abandoned` are `ban`.
- `it('is case-insensitive')`: `statusIcon('RIPPING')` is `rip`.
- `it('has no icon for the statuses the design leaves plain')`: `queued`, `in_progress`, `running`, `cancelled`, `skipped`, `null`, `undefined`, `''` are `undefined`.
- `it('covers every status statusColor colours, or lists it as plain')`: for each of the 22 keys above plus the plain five, `statusColor(key)` is defined and `statusIcon(key) === undefined` only for the plain five.

- [ ] **Step 2: Run to see them fail**

Run: `npx vitest run src/lib/jobs/__tests__/status-format.test.ts`
Expected: FAIL, `statusIcon is not a function`.

- [ ] **Step 3: Implement `statusIcon`**

A `STATUS_ICONS: Partial<Record<string, IconName>>` table beside `statusColor`, keyed by lower-case status, and `statusIcon` returning `STATUS_ICONS[status?.toLowerCase() ?? '']`. The comment above the table names the five deliberately plain statuses.

- [ ] **Step 4: Run, expect PASS, then the badge tests**

Change `StatusBadge.test.ts`:
- `the hero size shows no icon once the work is done` becomes `the hero size draws the status's icon at 26px`: for `awaiting_review` the svg has `data-icon="clock"` and classes `h-6.5 w-6.5`, no `spin`.
- Add `it.each([['ripped', 'check-circle'], ['ripped_partial', 'warning'], ['failed', 'x-circle'], ['abandoned', 'ban']])` on the hero size.
- Keep: `null` hero renders no svg; `created`/`preparing` spin; `ripping` is `rip` without `spin`; the sm size renders no svg for `ripping` (add this one).

Run: `npx vitest run src/lib/components/shared/__tests__/StatusBadge.test.ts`
Expected: FAIL on the class and the clock.

- [ ] **Step 5: StatusBadge uses the map**

Delete `HERO_ICON`; `let heroIcon = $derived(statusIcon(status));`; the hero glyph is `<Glyph name={heroIcon} class="h-6.5 w-6.5" />`. The import of `IconName` goes if nothing else uses it.

- [ ] **Step 6: Run, expect PASS, then the track row tests**

`TrackProgressRow.test.ts`: `it('draws an icon at 14px before the label when given one')`: render the harness with `label: 'Ripping', icon: 'rip', sample: null`; the `strong` holds `svg[data-icon="rip"]` with `h-3.5 w-3.5` followed by the text `Ripping`; without `icon` the `strong` holds no svg.
`TrackRipRow.test.ts`: the row's `strong` holds `svg[data-icon="rip"]`.

Run both. Expected: FAIL.

- [ ] **Step 7: Implement**

`TrackProgressRow.svelte`: prop `icon?: IconName`; the `labelText` snippet becomes `<strong class="inline-flex items-center gap-1.5">{#if icon}<Glyph name={icon} class="h-3.5 w-3.5" />{/if}{label}</strong>`. `TrackRipRow.svelte` passes `icon={statusIcon('ripping')}`.

- [ ] **Step 8: Run the jobs and shared suites, then commit**

Run: `npx vitest run src/lib/jobs src/lib/components/jobs src/lib/components/shared`
Expected: PASS.

```bash
git add services/ui-neu/frontend/src/lib/jobs services/ui-neu/frontend/src/lib/components/shared/StatusBadge.svelte services/ui-neu/frontend/src/lib/components/shared/__tests__/StatusBadge.test.ts services/ui-neu/frontend/src/lib/components/jobs
git commit -m "ui: one status-to-icon map behind the hero badge and the ripping track row"
```

---

### Task 4: The review status bar names its state with an icon

**Files:**
- Modify: `src/lib/jobs/review-card.ts`, `src/lib/components/dashboard/disc-review/DiscReviewStatusBar.svelte`, `src/lib/components/dashboard/DiscReviewWidget.svelte`
- Test: `src/lib/jobs/__tests__/review-card.test.ts`, `src/lib/components/dashboard/disc-review/__tests__/DiscReviewStatusBar.test.ts`, the `DiscReviewWidget` tests that call `reviewStatusLabelOf`

**Interfaces:**
- Produces:
  ```ts
  // review-card.ts
  export interface ReviewStatus { label: string; icon: IconName }
  export function reviewStatus(flags: StatusLabelFlags): ReviewStatus;        // replaces reviewStatusLabel
  export function reviewStatusOf(job, gate, previouslyRipped, titles): ReviewStatus; // replaces reviewStatusLabelOf
  // DiscReviewStatusBar.svelte props
  icon: IconName; // 20px, before the label; the loader spins
  ```

- [ ] **Step 1: Failing tests**

`review-card.test.ts`: rewrite the `reviewStatusLabel` tests as `reviewStatus`, asserting `{ label, icon }` for all eight rows of the spec's table, plus the two precedence cases from Review focus 2. `reviewStatusOf` tests assert the object.
`DiscReviewStatusBar.test.ts`: `baseProps` gains `icon: 'clock'`; `it('draws the state icon at 20px and no dot')`: `svg[data-icon="clock"]` with `h-5 w-5`, `.disc-review-widget-status-dot` is null; `it('spins only the loader')`: with `icon: 'loader'` the svg has `spin`, with `clock` it does not.

- [ ] **Step 2: Run to see them fail**

Run: `npx vitest run src/lib/jobs/__tests__/review-card.test.ts src/lib/components/dashboard/disc-review/__tests__/DiscReviewStatusBar.test.ts`
Expected: FAIL.

- [ ] **Step 3: Implement**

`review-card.ts`: `reviewStatus` keeps the first-match order and returns the table's pairs; `reviewStatusOf` returns it. `DiscReviewStatusBar.svelte`: prop `icon`, `<Glyph name={icon} class="h-5 w-5" />` in place of the dot div, delete `.disc-review-widget-status-dot` and `@keyframes pulse`. `DiscReviewWidget.svelte`: `let status = $derived(reviewStatusOf(...))` and `<DiscReviewStatusBar label={status.label} icon={status.icon} ... />`.

- [ ] **Step 4: Run the dashboard and jobs suites, then commit**

Run: `npx vitest run src/lib/jobs src/lib/components/dashboard`
Expected: PASS.

```bash
git add services/ui-neu/frontend/src/lib/jobs services/ui-neu/frontend/src/lib/components/dashboard
git commit -m "ui: the review status bar draws the icon of its state in place of the pulsing dot"
```

---

### Task 5: StatusMark, and the marked dots on chips and the drive strip

**Files:**
- Create: `src/lib/ui/status-mark.ts`, `src/lib/components/shared/StatusMark.svelte`
- Modify: `src/lib/components/shared/StatusStrip.svelte`, `src/lib/components/shared/StoragePathItem.svelte`, `src/lib/components/shared/ServiceItem.svelte`, `src/lib/components/drives/drive-card/DriveCardFull.svelte`, `src/lib/components/drives/drive-card/DriveCardEssentials.svelte`, `src/lib/components/settings/DriveDiagnosticsPanel.svelte`
- Test: `src/lib/ui/__tests__/status-mark.test.ts`, `src/lib/components/shared/__tests__/StatusMark.test.ts`, `StatusStrip.test.ts`, `StoragePathItem.test.ts`, `ServiceItem.test.ts`, `drives/drive-card/__tests__/DriveCardEssentials.test.ts`, `drives/__tests__/DriveCard.test.ts`, `settings/__tests__/DriveDiagnosticsPanel*.test.ts`

**Interfaces:**
- Produces:
  ```ts
  // ui/status-mark.ts
  export type MarkResult = 'pass' | 'fail' | 'caution' | 'busy';
  export const MARK_GLYPH: Record<Exclude<MarkResult, 'busy'>, IconName>; // pass: check, fail: x, caution: alert-mark
  export function markResult(ok: boolean): MarkResult;                       // pass | fail
  export type StripTone = 'ok' | 'busy' | 'danger' | 'warning' | 'muted';     // moved here from StatusStrip
  export function markForTone(tone: StripTone): MarkResult | null;            // ok: pass, warning: caution, danger: fail, busy: busy, muted: null
  // StatusMark.svelte props
  result: MarkResult; size?: 'sm' | 'md' (14px | 16px, default sm); label?: string
  // StatusStrip.svelte props
  marked?: boolean; // default false: a StatusMark (md) in place of the tone glyph when the tone has a mark
  ```

- [ ] **Step 1: Failing tests for the module**

`status-mark.test.ts`: `MARK_GLYPH` equals `{ pass: 'check', fail: 'x', caution: 'alert-mark' }`; `markResult(true)` is `pass`, `markResult(false)` is `fail`; `markForTone` maps the five tones as above.

- [ ] **Step 2: Run, expect FAIL (module missing); implement; run, expect PASS**

- [ ] **Step 3: Failing tests for the component**

`StatusMark.test.ts`:
- `it.each` over pass/fail/caution: the root `span.status-mark` has `data-result`, `data-size="sm"`, `aria-hidden="true"`, and holds `svg[data-icon=<glyph>]` with the filled path and classes `status-mark-glyph h-full w-full`.
- `busy`: the root holds no svg.
- `size: 'md'` sets `data-size="md"`.
- `label: 'Writable'` makes the root `role="img"` with `aria-label="Writable"` and no `aria-hidden` (Review focus 4).

- [ ] **Step 4: Run, expect FAIL; implement `StatusMark.svelte`**

Markup: `<span class="status-mark" data-result={result} data-size={size} role={label ? 'img' : undefined} aria-label={label} aria-hidden={label ? undefined : 'true'}>{#if result !== 'busy'}<Glyph name={MARK_GLYPH[result]} filled class="status-mark-glyph h-full w-full" />{/if}</span>`.

Scoped style, tokens only:
- `.status-mark`: `display: inline-flex; flex: none; align-items: center; justify-content: center; width: 0.875rem; height: 0.875rem; border-radius: 9999px; color: var(--color-on-frame-accent);` and `[data-size='md']` 1rem square.
- Dot colours by `data-result`: pass `var(--color-status-success)`, fail `var(--color-status-error)`, caution `var(--color-warning)`, busy `var(--color-status-ripping)` (the same scale `status-dot.css` uses, for the same reason its comment gives).
- The thickened mark, with the `:global` comment the lint asks for: `.status-mark :global(.status-mark-glyph) { stroke: currentColor; stroke-width: 50; stroke-linejoin: round; }` (50 units on Material's 960 grid is about 0.75px at 14px, the board's same-colour outline).
- Busy: `.status-mark[data-result='busy']::after { content: ''; width: 37.5%; height: 37.5%; border-radius: 9999px; background: currentColor; }`.

- [ ] **Step 5: Run, expect PASS; failing tests for StatusStrip**

`StatusStrip.test.ts`: `it.each([['ok', 'pass'], ['warning', 'caution'], ['danger', 'fail'], ['busy', 'busy']])('marked: draws a md StatusMark for %s')`: `.status-mark[data-result=<result>][data-size="md"]` present and no `svg[data-icon="check-circle"]`-style tone glyph; `it('marked: a muted strip keeps its info glyph')` (Review focus 3); `it('unmarked strips keep their tone glyph')`.

- [ ] **Step 6: Run, expect FAIL; implement**

`StatusStrip.svelte` imports `StripTone` and `markForTone` from `$lib/ui/status-mark`, prop `marked = false`, `const mark = $derived(marked ? markForTone(tone) : null)`, and `{#if mark}<StatusMark result={mark} size="md" />{:else}<Glyph name={GLYPH[tone]} class="h-4 w-4" />{/if}`.

- [ ] **Step 7: Run, expect PASS; failing tests for the call sites**

- `StoragePathItem.test.ts`: the Exists chip holds `.status-mark[data-result="pass"]` for an existing folder and `fail` for a missing one, no bare `svg[data-icon="check"]` outside a `.status-mark`; the same for Writable.
- `ServiceItem.test.ts`: a detail with `ok: true` holds `.status-mark[data-result="pass"]`, `ok: false` holds `fail`.
- `DriveCard.test.ts` (full card): the 4K label holds `.status-mark[data-result="caution"]` and no `svg[data-icon="info"]`.
- `DriveCardEssentials.test.ts`: the Ready strip holds `.status-mark[data-result="pass"][data-size="md"]`; the not-connected strip `caution`; the error strip `fail`; the ripping strip `busy`.
- `DriveDiagnosticsPanel` tests: a healthy row's OK span holds `.status-mark[data-result="pass"]` followed by the text `OK`.

- [ ] **Step 8: Run, expect FAIL; change the call sites**

- `StoragePathItem.svelte`: `<StatusMark result={markResult(folder.exists)} />` and `<StatusMark result={markResult(folder.writable)} />` in place of the glyphs; chips keep `chip-success` / `chip-danger`.
- `ServiceItem.svelte`: `<StatusMark result={markResult(d.ok)} />`.
- `DriveCardFull.svelte`: `<StatusMark result="caution" />` in place of the info glyph; delete `:global(.drive-card-uhd-info)`.
- `DriveCardEssentials.svelte`: `marked` on all five `StatusStrip`s.
- `DriveDiagnosticsPanel.svelte`: `<span class="ml-auto inline-flex items-center gap-1.5 settings-page-diag-ok"><StatusMark result="pass" />OK</span>`.

- [ ] **Step 9: Run the suites and coverage, then commit**

Run: `npx vitest run src/lib/ui src/lib/components/shared src/lib/components/drives src/lib/components/settings`
Expected: PASS.
Run: `npx vitest run --coverage --coverage.include='src/lib/ui/status-mark.ts' --coverage.include='src/lib/components/shared/StatusMark.svelte' --coverage.include='src/lib/components/shared/StatusStrip.svelte'`
Expected: 100% lines and branches on the three.

```bash
git add services/ui-neu/frontend/src/lib/ui services/ui-neu/frontend/src/lib/components/shared services/ui-neu/frontend/src/lib/components/drives services/ui-neu/frontend/src/lib/components/settings
git commit -m "ui: StatusMark, a marked colour dot on result chips and the drive card's status strip"
```

---

### Task 6: One Alert component, every notice on it, and a lint that keeps it so

**Files:**
- Create: `src/lib/ui/alert.ts`, `src/lib/components/shared/Alert.svelte`, `eslint-rules/no-inline-alert.js`
- Modify: `src/lib/styles/components/alert.css`, `src/lib/styles/__tests__/blocks-registry.ts`, `static/style-guide.html`, `docs/developers/ui/ui-neu-style-guide.md` (alert row), `docs/developers/ui/ui-neu-theming.md` (alert row), `eslint-rules/index.js`, `eslint-rules/rules.test.js`, `eslint.config.js`, and every file the survey lists (see Step 7)
- Test: `src/lib/ui/__tests__/alert.test.ts`, `src/lib/components/shared/__tests__/Alert.test.ts`, and the existing tests of each migrated component

**Interfaces:**
- Produces:
  ```ts
  // ui/alert.ts
  export type AlertTone = 'info' | 'warning' | 'danger' | 'success';
  export const ALERT_ICON: Record<AlertTone, IconName>; // info: info, warning: warning, danger: stop-octagon, success: check-circle
  // Alert.svelte props (extends Omit<HTMLAttributes<HTMLDivElement>, 'title'>, the rest spread onto the root)
  tone?: AlertTone (default 'info'); title?: string; icon?: IconName (overrides the tone icon); size?: 'md' | 'lg' (lg adds alert-lg); class?: string; children?: Snippet
  ```
  Root: `<div class="alert alert-{tone} [alert-lg] {class}" {...rest}><Glyph name={icon ?? ALERT_ICON[tone]} class="alert-icon" /><div class="alert-content">{#if title}<p class="alert-title">{title}</p>{/if}{@render children?.()}</div></div>`.

- [ ] **Step 1: Failing tests for the module and the component**

`alert.test.ts`: `ALERT_ICON` equals the map above.
`Alert.test.ts`:
- `it.each` over the four tones: root has `alert` and `alert-<tone>`; holds `svg[data-icon=<icon>]` with class `alert-icon`.
- default tone is `info`; `icon="pause-circle"` overrides; `size="lg"` adds `alert-lg`; `class="mb-3"` lands on the root; `role="alert"` and `data-testid="x"` land on the root (Review focus 5, with no title and no children: the root still holds the icon and an empty `.alert-content`).
- `title="Failed"` renders `p.alert-title` before the children; without `title` no `.alert-title`.

- [ ] **Step 2: Run, expect FAIL; implement `ui/alert.ts` and `Alert.svelte`**

- [ ] **Step 3: The block CSS and its registry**

`alert.css`: `.alert, .alert-info` gain `display: flex; align-items: flex-start; gap: 0.5rem;`; add `.alert-icon { flex: none; width: 1.25rem; height: 1.25rem; }` (the title line box is 1.25rem, so the icon centres on the first line with no offset) and `.alert-content { min-width: 0; flex: 1; }`; extend the header comment's Elements line. `blocks-registry.ts`: add `.alert-icon`, `.alert-content` to `alert`. Add both names to the alert row in `docs/developers/ui/ui-neu-style-guide.md` (block vocabulary table), to the alert row in `docs/developers/ui/ui-neu-theming.md` (also drop the `[data-status="warning"]` hook note there, which Step 7 removes from the Files page), and to the alert `spec-name` span in `static/style-guide.html`.

Run: `npx vitest run src/lib/styles src/lib/ui src/lib/components/shared/__tests__/Alert.test.ts`
Expected: PASS (the drift test accepts the two new names).

- [ ] **Step 4: Commit the component**

```bash
git add services/ui-neu/frontend/src/lib/ui services/ui-neu/frontend/src/lib/components/shared/Alert.svelte services/ui-neu/frontend/src/lib/components/shared/__tests__/Alert.test.ts services/ui-neu/frontend/src/lib/styles services/ui-neu/frontend/static/style-guide.html docs/developers/ui
git commit -m "ui: Alert, a notice with the icon of its tone"
```

- [ ] **Step 5: Migrate shared, dashboard and the dashboard route (one commit)**

Rules for every site: the root element becomes `<Alert tone=... class="<the margin or hook classes it had>" ...rest>`; `alert-lg` becomes `size="lg"`; a `<p class="alert-title">` becomes the `title` prop when it is plain text, and stays inside the children when it carries markup; `alert-body` paragraphs stay inside the children; a hand-placed glyph in a title (`<Glyph name="info" />`, the System health `check-circle` / `x-circle`) is removed because the Alert draws the tone icon; a dynamic tone is `tone={x.type === 'success' ? 'success' : 'danger'}`; `in:`/`out:` transitions move to a wrapping `div` (a component cannot take a transition directive); `role`, `data-testid` and `aria-*` pass through unchanged.

Files: `shared/FeedbackAlert.svelte`, `shared/SystemHealthGrouped.svelte` (the problem notice thereby draws `stop-octagon`), `shared/SystemHealthList.svelte`, `shared/GpusCard.svelte`, `shared/ChangePasswordForm.svelte`, `dashboard/TranscodeCard.svelte`, `dashboard/DiscReviewWidget.svelte` (2), `src/routes/+page.svelte` (the pause banner: `<Alert tone="warning" icon="pause-circle" title={pauseBanner.title} class="dashboard-pause-banner"><p class="alert-body">{pauseBanner.body}</p></Alert>`, delete `.dashboard-pause-dot`; and the backend-unreachable notice).

For each file: first change its test to assert `svg[data-icon=<tone icon>]` inside the `.alert` (and for the pause banner `pause-circle`, no `.dashboard-pause-dot`), watch it fail, migrate, watch it pass. Then:

Run: `npx vitest run src/lib/components/shared src/lib/components/dashboard src/routes`
Expected: PASS.

```bash
git commit -am "ui: shared, dashboard and the pause banner notices through Alert"
```

- [ ] **Step 6: Migrate jobs, episodes, match, sessions and handbrake (one commit)**

Files: `jobs/MatchWhy.svelte`, `jobs/IdentitySuggestionBanner.svelte`, `jobs/VersionSetChoice.svelte`, `jobs/JobTracksTable.svelte`, `jobs/TrackStageRow.svelte`, `jobs/TitlesPendingNote.svelte`, `jobs/ParkedSessionNotes.svelte`, `episodes/EpisodeMatchPanel.svelte`, `episodes/EpisodeStateAlert.svelte` (5), `match/TitleSearchPanel.svelte`, `sessions/RipPresetForm.svelte`, `sessions/SessionsArea.svelte`, `sessions/SessionBuilder.svelte`, `handbrake/PresetSidebar.svelte` (3), `handbrake/PresetBlock.svelte`, `src/routes/jobs/[id]/+page.svelte` (4; the two info notes drop their inline `<Glyph name="info" />`).

Same test-first rhythm per file. Run: `npx vitest run src/lib/components/jobs src/lib/components/episodes src/lib/components/match src/lib/components/sessions src/lib/components/handbrake src/routes`
Expected: PASS.

```bash
git commit -am "ui: job, episode, session and preset notices through Alert"
```

- [ ] **Step 7: Migrate settings, drives, notifications, setup, transcode, layout, music and the remaining routes (one commit)**

Files: `settings/TranscodeConcurrency.svelte`, `settings/DriveDiagnosticsPanel.svelte` (2: the udev notice and the Issues Found / All OK bar, tones warning and success), `settings/DrivesSettings.svelte`, `settings/SchemaConfigForm.svelte` (2), `settings/ThemesSettings.svelte`, `settings/SystemSettings.svelte`, `drives/DriveLifecycleLists.svelte`, `drives/iso-picker/IsoLibrarySetup.svelte`, `drives/IsoPicker.svelte` (3), `notifications/NotificationsTab.svelte`, `notifications/ChannelQuickAdd.svelte`, `notifications/BashTestPanel.svelte` (3), `notifications/ChannelEditor.svelte` (2), `setup/SetupShell.svelte`, `setup/steps/NotificationsStep.svelte`, `setup/SetupConfigFields.svelte`, `setup/steps/DrivesStep.svelte`, `transcode/TranscoderUnavailable.svelte`, `transcode/TranscodeJobCard.svelte` (3), `layout/LiveUpdatesBanner.svelte`, `music/music-search/MusicReleaseDetail.svelte`, `src/routes/notifications/+page.svelte`, `src/routes/help/[...slug]/+page.svelte`, `src/routes/transcoder/+page.svelte` (3), `src/routes/setup/[step]/+page.svelte`, `src/routes/files/+page.svelte` (4; the `files-page-warning-banner` becomes `tone="warning"` and loses `data-status`), `src/routes/login/+page.svelte`.

Run: `npx vitest run`
Expected: PASS, and `grep -rn 'class="[^"]*\balert\b' src --include='*.svelte' | grep -v Alert.svelte` prints nothing.

```bash
git commit -am "ui: settings, drives, notifications, setup, transcode and page notices through Alert"
```

- [ ] **Step 8: The lint rule, test first**

`eslint-rules/rules.test.js`: the plugin test lists `no-inline-alert`; `hasAlertClass('alert alert-danger mb-3')` true, `hasAlertClass('alert-title')` false, `hasAlertClass('docs-alert')` false, `hasAlertClass('')` false; a Svelte `RuleTester` run: valid `<Alert tone="danger">x</Alert>` in `a.svelte`, valid `<div class="alert">` in `Alert.svelte` (option `allow: ['Alert.svelte']`), valid `<p class="alert-body">`; invalid `<p class="alert alert-danger">x</p>` and `<div class="alert {tone}">` with messageId `inlineAlert`.

Run: `npm run test:lint-rules`
Expected: FAIL (rule missing).

- [ ] **Step 9: Implement and wire the rule**

`eslint-rules/no-inline-alert.js`: export `hasAlertClass(text: string): boolean` (`/(^|\s)alert(\s|$)/`), reuse `isAllowed` from `./no-inline-svg.js`; `create` visits `SvelteAttribute` nodes whose `key.name === 'class'`, joins the `SvelteLiteral` parts of `value`, and reports `inlineAlert` ("Notices are drawn by Alert: use <Alert tone=\"...\">.") on a match. Register it in `index.js`; in `eslint.config.js` add `'arm/no-inline-alert': ['error', { allow: ['Alert.svelte'] }]` to the block that holds `arm/no-inline-svg` (update that block's comment).

Run: `npm run test:lint-rules && npm run lint`
Expected: both PASS.

```bash
git add services/ui-neu/frontend/eslint-rules services/ui-neu/frontend/eslint.config.js
git commit -m "ui: lint bans a hand-written alert class outside Alert"
```

---

### Task 7: A job action spins its loader while it runs

**Files:**
- Modify: `src/lib/components/jobs/JobActions.svelte`
- Test: `src/lib/components/jobs/__tests__/JobActions.branches.test.ts` (the busy-label table near line 93) and `JobActions.test.ts`

- [ ] **Step 1: Failing tests**

In the busy table: Re-identify's busy text is `Re-identifying...`; while an action runs, its button holds `svg[data-icon="loader"]` with `spin`, and the idle buttons keep theirs (`refresh`, `rip`, `ban`, `minus-circle`, `trash`), all with classes `h-4.5 w-4.5`.

- [ ] **Step 2: Run, expect FAIL; implement**

A table `ACTION_ICON: Record<'reidentify' | 'rip-again' | 'abandon' | 'cancel-transcode' | 'delete', IconName>` and `function actionIcon(key): IconName { return loading === key ? 'loader' : ACTION_ICON[key]; }`; every button draws `<Glyph name={actionIcon('<key>')} class="h-4.5 w-4.5" />`; Re-identify's busy text becomes `Re-identifying...`. (The spec draws two buttons; the ruling applies the same pattern to all five on the row so one row does not mix two behaviours.)

- [ ] **Step 3: Run the JobActions suites and coverage, then commit**

Run: `npx vitest run src/lib/components/jobs/__tests__/JobActions.test.ts src/lib/components/jobs/__tests__/JobActions.branches.test.ts src/lib/components/jobs/__tests__/JobActions.cancel-transcode.test.ts --coverage --coverage.include='src/lib/components/jobs/JobActions.svelte'`
Expected: PASS, 100%.

```bash
git add services/ui-neu/frontend/src/lib/components/jobs
git commit -m "ui: a job action draws the spinning loader while it runs"
```

---

### Task 8: Documentation, memory and the final gates

**Files:**
- Modify: `docs/developers/ui/ui-neu-style-guide.md` (Iconography, block vocabulary rows for `alert` and `badge`), `docs/developers/ui/ui-neu-theming.md` (alert row), `.claude/memory/feedback_standard_ui_patterns.md`

- [ ] **Step 1: Style guide**

In Iconography: add the placement table (26/20/18/16/14/12 with their homes, from the spec's rules); say that status surfaces take their icon from `statusIcon()` and the review bar from `reviewStatus()`; that a notice is `Alert` (tone icon, `icon` override for the pause banner) and the lint bans a hand-written `alert` class; that a result chip's dot is `StatusMark` (pass/fail/caution/busy, 14px, 16px as `size="md"`, the mark thickened by a same-colour stroke) and `StatusStrip marked` uses it; update the "filled" sentence to the Global constraints list. In the block vocabulary table: the `alert` row gains `alert-icon`, `alert-content`; the `badge` row drops the stale `-hero-spin` element. Run the humanizer over the new prose.

- [ ] **Step 2: Memory**

`.claude/memory/feedback_standard_ui_patterns.md`: the "Existing standards" line adds `Alert`, `StatusMark`, `StatusStrip`, `StatusBadge`.

- [ ] **Step 3: Gates**

Run from `services/ui-neu/frontend/`: `npm run format && npm run lint && npm run lint:styles && npm run test:lint-rules && npm run check && npx vitest run`
Expected: every command exits 0; vitest reports no failures.

Run: `grep -rn "disc-review-widget-status-dot\|dashboard-pause-dot\|bulk-actions-spinner\|drive-card-uhd-info\|badge-hero-spin" src docs ../../../docs/developers/ui`
Expected: nothing.

- [ ] **Step 4: Commit**

```bash
git add docs/developers/ui .claude/memory services/ui-neu/frontend
git commit -m "docs(ui): icon placements, Alert, StatusMark and the status icon maps"
```

## Self-review notes

- Spec coverage: badge map (3), small pills (3: track chip), review bar (4), notices and pause banner (6), chips and marks (5), drives page (2b, 5), diagnostics (2b, 5, 6), job editor (1, 2a, 7), dashboard placements (2a: BulkActionsMenu; the job card already draws `disc` at 14px; Run system check is already 16px), "no icon" list (2b removes the two glyphs the design dropped), checks (3's coverage test, 4's eight icons, 6's lint, 8's grep).
- The `title` prop of `Alert` shadows the HTML tooltip attribute; the Props type omits it from `HTMLAttributes` on purpose. No notice in the tree sets a tooltip.
