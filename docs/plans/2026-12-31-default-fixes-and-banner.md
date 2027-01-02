# Default fixes and the job page banner: implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:executing-plans. Steps use checkbox syntax.

**Goal:** The nine Default-scheme changes of the 31 December handoff: tinted status pills, edged tone badges and media tags, a visible toggle track, readable stage rail tiles, a decision banner in place of the job page's hero badge, soft-fill buttons with a success variant, every banner on one shape, and space-based disk warnings.

**Architecture:** New tokens in `tokens.css` first (every scheme inherits; Okabe-Ito pins its own), then one commit per visual change in the block CSS and the components that own the look. A `banner` block and `<Banner>` component carry the decision banner's shape; `review-card.ts` gains a `reviewBanner()` model that both the job page and the dashboard review panel render through `ReviewBanner.svelte`. The token contrast test gains the new text-on-fill pairs.

**Tech Stack:** Svelte 5, Vitest + Testing Library, Tailwind 4 `@theme`.

**Spec:** `docs/plans/2026-12-31-default-fixes-and-banner-design.md`

## Global constraints

- TDD: every step's test is written and seen failing before its code.
- Kebab-case modules; tests in `__tests__/`; 100% line and branch coverage of touched symbols; cognitive complexity 15 or less.
- Okabe-Ito's static sheet `static/themes/okabe-ito.css` and the entry's `css` string in `builtin-schemes.ts` stay byte-identical.
- `style-guide-drift.test.ts`: every new token name in `docs/developers/ui/ui-neu-style-guide.md` or `static/style-guide.html`; every new rgb literal in the html swatches.
- `tone-fill-text.test.ts`: a block that sets a status or deep-status fill pairs its text with the matching on-colour.
- No em dashes in UI copy or docs. Comments describe the code as it is now.
- One commit per change 1 to 5, then 6, 7, 8 (two commits: review states, page-level), 9; docs in the commit of the change they describe. Commit bodies end `Co-Authored-By: Claude Fable 5.1 <noreply@anthropic.com>`.

## Review focus

- A status badge whose `data-status` is `unknown` or missing keeps the neutral look (no dot, no tint).
- The Ready banner with the countdown paused or held reads "Ready" and the timer's own label, never "Ripping starts in Paused".
- A previously ripped job whose earlier rip was deleted (no `previous_rip`) still shows the banner with the deleted-job wording and no link.
- A `.btn-success` that is disabled takes the hatched look, indistinguishable from a disabled `.btn`.
- A storage row with `free_gb` null paints the plain disk colour.

## Tasks

### Task 1: tokens and the contrast pairs
**Files:** `tokens.css`, `tokens.test.ts`, `contrast-audit.ts`, `token-contrast.test.ts` (pairs), `__fixtures__/contrast-known-failures.ts`, `builtin-schemes.ts` + `static/themes/okabe-ito.css` (Okabe entry), `builtin-schemes.test.ts`, `static/style-guide.html`, `docs/developers/ui/ui-neu-theming.md` 2.1.

- [ ] RED `tokens.test.ts`: `@theme` declares `--color-status-<name>-text` for scanning/ripping/transcoding/finishing/waiting/success/error with the light values (`rgb(21, 94, 117)`, `rgb(29, 78, 216)`, `rgb(109, 40, 217)`, `rgb(146, 64, 14)`, `rgb(133, 77, 14)`, `rgb(22, 101, 52)`, `rgb(185, 28, 28)`) and `.dark` the dark ones (`rgb(103, 232, 249)`, `rgb(147, 197, 253)`, `rgb(196, 181, 253)`, `rgb(252, 211, 77)`, `rgb(253, 224, 71)`, `rgb(134, 239, 172)`, `rgb(252, 165, 165)`); `--color-on-status-<name>`: scanning/finishing/waiting/success `rgb(17, 24, 39)`, ripping/transcoding/error `var(--color-on-status-deep)`; `--color-accent-3-text: rgb(76, 29, 149)` / dark `rgb(221, 214, 254)`; `--color-accent-4-text: rgb(22, 78, 99)` / dark `rgb(207, 250, 254)`; `--color-on-tag-tv: var(--color-accent-3-text)` and `--color-on-tag-video: var(--color-accent-4-text)` in both blocks; `--color-toggle-off: rgb(107, 114, 128)`; `--color-status-waiting: rgb(250, 204, 21)` in both; button tokens `--color-btn-fill: color-mix(in srgb, var(--color-primary) 12%, transparent)` (dark 20%), `-fill-hover` 20% (dark 30%), `-label: var(--color-primary-text)` (dark `rgb(191, 219, 254)`), `-ghost-fill: color-mix(in srgb, var(--color-text) 9%, transparent)` (dark 14%), `-ghost-fill-hover` 16% (dark 24%), `-pressed-fill` primary 30% (dark 42%), `-pressed-label: rgb(30, 64, 175)` (dark `rgb(191, 219, 254)`), `-warning-fill` warning 18%, `-danger-fill` danger 16%, `-success: rgb(0, 136, 51)` (dark `var(--color-success)`), `-success-hover: rgb(0, 109, 41)` (dark `color-mix(in srgb, black 12%, var(--color-success))`), `--color-on-btn-success: var(--color-on-primary)` (dark `rgb(17, 24, 39)`). Add every name to `COLOR_ROLES`.
- [ ] RED `token-contrast` pairs: `fillPairs()` adds `['on-status-<s>', 'status-<s>']` for scanning/finishing/waiting/success, `['on-status-<s>', 'status-deep-<d>']` for ripping→active, transcoding→processing, error→error, `['accent-3-text','tag-tv']`, `['accent-4-text','tag-video']`, `['btn-label','btn-fill']`, `['btn-pressed-label','btn-pressed-fill']`, `['text','btn-ghost-fill']`, `['on-warning-soft','btn-warning-fill']`, `['on-danger-soft','btn-danger-fill']`, `['on-btn-success','btn-success']`; text roles add `status-<s>-text` on the surfaces (the pill tint is 14% of the status, so the surface is the floor). Expected: `blue` fails until the tokens exist; run, then record the other schemes' lists with the regen helper and assert they only grew by the new pairs.
- [ ] GREEN: `tokens.css` values; Okabe entry (`builtin-schemes.ts` + the sheet, byte-identical): `--color-status-<s>-text: var(--color-text)` ×7, `--color-on-status-<s>: rgb(0, 0, 0)` ×7, `--color-accent-3-text`/`-4-text: var(--color-text)`, `--color-btn-success: var(--color-success)`, `--color-on-btn-success: rgb(0, 0, 0)`; `builtin-schemes.test.ts` token list. `static/style-guide.html` swatches for every rgb literal; theming doc 2.1 rows.
- [ ] Run: `npx vitest run src/lib/styles src/lib/themes` → PASS. Commit "ui: tokens for the Default fixes and the decision banner".

### Task 2: status pills (change 1)
**Files:** `badge.css`, `badge-css.test.ts` (new or existing badge test), `okabe-ito.css` + entry (its pill rules), `builtin-schemes.test.ts`, style guide Status scale.
- [ ] RED: each `.badge-status[data-status=X]` rule sets `--pill-status: var(--color-status-X)` and `color: var(--color-status-X-text)`; the shared coloured rule reads `background: color-mix(in srgb, var(--pill-status) var(--badge-status-tint), transparent)`, `box-shadow: none`, and a `::before` dot `0.4375rem` square, `border-radius: 9999px`, `background: var(--pill-status)`, `margin-inline-end: 0.3125rem`; unknown keeps the neutral rule and no `::before`. The tint percentage is the non-colour token `--badge-status-tint` (`14%` in `tokens.css` `:root`, `22%` in `.dark`), added to the OTHER list; block CSS has no `.dark` rules.
- [ ] GREEN; Okabe sheet: `[data-scheme="okabe-ito"] .badge-status[data-status]` sets `--badge-status-tint: 16%` light, `22%` dark via `.dark[data-scheme=...]`, `color: var(--color-text)`; mirror in the entry.
- [ ] Commit "ui: small status pills are tinted with a dot".

### Task 3: tone badges (change 2)
- [ ] RED `badge-css.test`: `.badge-<tone>` reads `background: var(--color-<tone>-soft); color: var(--color-on-<tone>-soft); box-shadow: inset 0 0 0 1px color-mix(in srgb, var(--color-on-<tone>-soft) 35%, transparent)`. Okabe sheet's tone badge rules (if any) keep Okabe as today; check `builtin-schemes.test`.
- [ ] GREEN; style guide Tones section; `tone-fill-text` still green. Commit "ui: tone badges take the soft fill and an edge".

### Task 4: media type tags (change 3)
- [ ] RED `MediaPill.test`: every `[data-media]` rule has `box-shadow: inset 0 0 0 1px color-mix(in srgb, currentColor 40%, transparent)`; `type.test`: tv `badgeText` is `var(--color-on-tag-tv)` (unchanged) and the token now reads accent-3-text (Task 1); `MusicResultCard` source test: `[data-kind='type']` reads `color: var(--color-accent-3-text)` and the edge; the five `--jt-bg` consumers (JobRow, JobCard, ActiveJobRow, ActiveJobRowDetails, LogJobRow) get the same edge: extract the pill rule? They are five scoped copies of one look. Ruling: add `.media-tag` block? Out of scope; add the edge line to each and note the consolidation in issue #1032.
- [ ] GREEN. Commit "ui: media type tags carry an edge and readable Series and Video text".

### Task 5: toggle (change 4)
- [ ] RED `toggle-css.test`: `.toggle { background: var(--color-toggle-off) }`, no `--color-text-faint`. GREEN. Commit "ui: the toggle's off track reads --color-toggle-off".

### Task 6: stage rail labels (change 5)
- [ ] RED `StageRail.test` (source): md tiles: done `background: var(--color-status-success); color: var(--color-on-status-success)`; active per stage: identifying `status-scanning`/`on-status-scanning`, waiting `status-waiting`/`on-status-waiting`, ripping `status-deep-active`/`on-status-ripping`, transcoding `status-deep-processing`/`on-status-transcoding`, complete finishing `status-finishing`/`on-status-finishing`; failed `status-deep-error`/`on-status-error`; attention (waiting) solid `status-waiting` with `on-status-waiting` (no 35% wash); pending `background: color-mix(in srgb, var(--color-text) 7%, transparent); color: var(--color-text-muted)`. The `HUE` map becomes a per-stage fill/text map. Okabe keeps bright fills and black text through its tokens (no sheet change).
- [ ] GREEN; `tone-fill-text` pairing for `on-status-<name>` (extend its allowed text tokens). Commit "ui: stage rail tiles take solid fills with per-fill text".

### Task 7: the banner block (change 6, part 1)
**Files:** create `src/lib/styles/components/banner.css`, `src/lib/components/shared/Banner.svelte`, tests `banner-css.test.ts`, `Banner.test.ts`; `blocks-registry.ts`; `src/app.css` import; style guide Block vocabulary row + `static/style-guide.html` specimen.
- [ ] RED `Banner.test`: renders `.banner.banner-warning` with `role="region"` and `aria-labelledby` pointing at the headline when `role="region"`; the icon `Glyph` with `data-icon` and `h-6 w-6`, `filled` when asked; headline text; children in `.banner-detail`; `actions` snippet in `.banner-actions`; `aside` after the headline; no `.banner-detail` without children; `class` forwarded; `role`/`aria-live` forwarded.
- [ ] RED `banner-css.test`: `.banner { display: flex; min-height: 4.25rem; border-radius: var(--radius-md); box-shadow: inset 0 0 0 2px var(--banner-edge); background: color-mix(in srgb, var(--color-text) 5%, var(--color-surface)) }`; `.banner-block { flex: 0 0 3rem; background: var(--banner-edge); color: var(--banner-icon) }`; `.banner-headline` 0.9375rem/1.3125rem weight 700 `var(--color-text)`; `.banner-detail` 0.8125rem/1.1875rem `var(--color-text-secondary)`; `.banner-actions { gap: 0.75rem; padding: 0 1.125rem 0 1.5rem }`; tones: warning `--banner-edge: var(--color-status-waiting); --banner-icon: var(--color-on-status-waiting)`, info `var(--color-primary)`/`var(--color-on-primary)`, danger `var(--color-status-deep-error)`/`var(--color-on-status-deep)`; the 639px rule wraps actions under the text.
- [ ] GREEN; registry entry `banner: ['.banner', '.banner-block', '.banner-body', '.banner-headline', '.banner-detail', '.banner-actions', '.banner-warning', '.banner-info', '.banner-danger']`. Commit "ui: a banner block and component for decisions and page notices".

### Task 8: the job page decision banner (change 6, part 2)
**Files:** `review-card.ts` (`reviewBanner`, `cancelWording`), `review-card.test.ts`; create `components/dashboard/disc-review/ReviewBanner.svelte`, `ReviewBannerActions.svelte`, `PreviouslyRippedDetail.svelte` (the "Ripped as [link] on [date]..." line, from `PreviouslyRippedNotice`), tests; `src/routes/jobs/[id]/+page.svelte`, `page.test.ts`, `job-detail-page-sections.test.ts`; `JobHeaderActions.svelte` (+test); `JobActions.svelte` (+test; abandon hidden while the banner shows); `JobTitleBar.svelte` (+test; no badge); `StatusBadge.svelte` (+test; no hero), `badge.css` (`.badge-hero` rules deleted), `badge-hero-css.test.ts` deleted; `progress.ts` + test ("Needs your decision"); `now-panel.ts` + test (no Now cell, "Waiting on you", "Rip again or abandon"); `DiscReviewWidget.test.ts`, `DiscReviewActions.test.ts` (Abandon); style guide Status scale and Iconography (hero rows go).

**Interfaces:**
```ts
export type ReviewBannerAction = 'start' | 'abandon' | 'use-match' | 'search' | 'apply-session';
export interface ReviewBannerSpec { tone: 'warning' | 'info' | 'danger'; icon: IconName; filled: boolean; headline: string; detail: string | null; actions: ReviewBannerAction[] }
export function reviewBanner(flags: ReviewFlags): ReviewBannerSpec  // first-match order as reviewStatus
```
`ReviewBanner.svelte` props: `spec`, `onstart?`, `onabandon?`, `onusematch?`, `onsearch?`, `onapplysession?`, `startButtons?: Snippet` (the caller's `<ReviewStartButtons>`), `aside?: Snippet`, children (detail override). `ReviewBannerActions.svelte` renders, in order, `startButtons` for `'start'`, `Use this title` (`.btn btn-primary`) for `'use-match'`, `Search` / `Search instead` for `'search'`, `Apply session` (`.btn btn-primary`) for `'apply-session'`, and `Abandon` (`.btn btn-warning`, ban icon) for `'abandon'`.

- [ ] RED `review-card.test`: `reviewBanner({previouslyRipped: true, ...})` → `{ tone: 'warning', icon: 'pause-circle', filled: true, headline: 'Already ripped. Rip it again, or abandon?', detail: null, actions: ['start', 'abandon'] }`; every other flag set → the current `reviewStatus` label as headline, tone info, `actions: []` (Task 10 fills them in). `cancelWording` returns `Abandon` (and `Abandon & Eject`) where it said Discard; no test string contains "Discard".
- [ ] RED `progress.test`: `previous` case readout detail is `'Needs your decision'`, label `Waiting on you`. `now-panel.test`: for the previous case `nowItems` has `Current step: Waiting on you`, no `Now` item, `Next: Rip again or abandon`.
- [ ] RED `page.test` (job page): a previously ripped job renders `region` named `Already ripped. Rip it again, or abandon?` with the link to `/jobs/job_7`, `Rip again` and `Abandon` inside it, and no `Rip again`/`Abandon` button outside it; no `.disc-review-widget-status-bar` while the banner shows; `queryByText(/Discard|Ripped before/)` null; focus order link → Rip again → Abandon (`getAllByRole` order inside the region). A ripping job: no region, `Abandon` in the heading. `JobTitleBar.test`: no `.badge`; `StatusBadge.test`: no hero cases.
- [ ] GREEN, smallest code: `JobHeaderActions` takes `decisionShown` and passes `hideAbandon` to `JobActions` and skips `ReviewStartButtons` when set; the page renders `<ReviewBanner>` in place of the bar + notice when `spec.actions.length > 0` (only the previous case for now) else the bar as today.
- [ ] Commit "ui: the job page shows a decision banner instead of the hero badge".

### Task 9: buttons (change 7)
**Files:** `button.css`, `button-css.test.ts`, five success copies (`ReviewStartButtons`, `MusicMappingConfirm`, `MusicReleaseDetail`, `TrackTitleSearch`, `DiscReviewActions`) + their tests, three destructive icon buttons (`FileRow`, `OrphanFoldersModal`, `ThemesSettings`) + tests, `scoped-disabled-guard`/`disabled-opacity` still green, Okabe sheet `.btn-success:not(:disabled)` rule mirrored in the entry (bright success, black), style guide Block vocabulary + Interaction states + `static/style-guide.html` specimen.
- [ ] RED `button-css.test`: `.btn { background: var(--color-btn-fill); color: var(--color-btn-label); border: 0 }` (no `border:` with a colour anywhere in the file); `.btn:hover` fill-hover; `.btn-primary` has no `border-radius`; `.btn-success { background: var(--color-btn-success); color: var(--color-on-btn-success) }` hover `-success-hover`; `.btn-warning` `btn-warning-fill` / `on-warning-soft`, hover `color-mix(in srgb, var(--color-warning) 30%, transparent)`; `.btn-danger` `btn-danger-fill` / `on-danger-soft`, hover 28%; `.btn-ghost` ghost fill / `--color-text`; `.btn-icon { padding: 0.375rem; border-radius: var(--radius-md) } .btn-icon svg { width: 1rem; height: 1rem }`; `[aria-pressed='true'] { background: var(--color-btn-pressed-fill); color: var(--color-btn-pressed-label); box-shadow: inset 0 0 0 2px var(--color-primary-text); font-weight: 600 }` and a `::before` mask tick; `.btn-icon.btn-danger:hover { background: color-mix(in srgb, var(--color-danger) 28%, transparent); color: var(--color-on-danger-soft) }`; disabled selectors keep `:not([data-busy='true'])`.
- [ ] RED component tests: each success copy renders `class="btn btn-success ..."` and its `<style>` has no `--color-success` fill rule; the three icon buttons carry `btn-danger`.
- [ ] GREEN; `.chevron` and `.btn-sm` untouched. Commit "ui: buttons take soft fills, one radius and a success variant".

### Task 10: review banners for every state (change 8, part 1)
**Files:** `review-card.ts` + test (`reviewBanner` full table; `reviewStatus` deleted once no caller), `ReviewBanner`/`ReviewBannerActions` (+tests), `DiscReviewWidget.svelte` (+test), `DiscReviewActions.svelte` (+test; Apply session, Start and Cancel leave the row when the banner offers them), `IdentitySuggestionBanner.svelte` (+test; renders through `<Banner>`, shortlist table as children), `DiscReviewStatusBar.svelte` deleted with its test (`card-inset.test.ts` updated), `PreviouslyRippedNotice.svelte` deleted (detail component from Task 8 replaces it), job page, style guide maps paragraph (`reviewBanner` replaces `reviewStatus`).
- [ ] RED `review-card.test` table: titlesFailed → danger, `stop-octagon`, "MakeMKV cannot read this disc", "Clean the disc and re-identify, or abandon the job.", `['start','abandon']`; hasSuggestion → info, `search`, "ARM found a match. Use it, or search?", detail null (caller composes "[title] ([year]), from [provider]"), `['use-match','search']`; titlesReading → info, `loader`, "Reading titles with MakeMKV", `[]`; canStart → info, `play-circle`, "Ready. Ripping starts in", "Review the titles now, or let it start on its own.", `['start']`; isPostRip → info, `check-circle`, "Ripped. Choose a session to transcode with", null, `['apply-session']`; needsIdentity → warning, `question-circle`, "Ripped, but not identified", "Search for the title so the files can be named and filed.", `['search']`; default → info, `clock`, "Awaiting review", `[]`. `reviewCountdown` unchanged.
- [ ] RED `DiscReviewWidget.test`: each state renders the banner headline; the held match's `Use this title`/`Search instead` sit in the banner; the shortlist keeps its table; `Start rip` is in the banner for the countdown state and not in the actions row; `Cancel` stays in the row except when the banner offers `Abandon`.
- [ ] GREEN. Commit "ui: the review panel and job page state their status in a banner".

### Task 11: page-level banners (change 8, part 2)
**Files:** `src/routes/+page.svelte` (pause banner → `<Banner tone="warning" icon="pause-circle" filled headline="Ripping Paused">` body + the Change setting link in `actions`; backend unreachable → danger, `cloud-off`, "Cannot reach the backend", error text) + `dashboard-sections.test.ts`; `LiveUpdatesBanner.svelte` (warning, `sync-problem`, `role="status"`) + test; `TranscoderOfflineBanner.svelte` (danger, `cloud-off`, "Transcoder offline", subtitle; the dot goes) + test + `transcoder-page-sections.test`; `files/+page.svelte` (warning, `warning`, "Modify files at your own risk", rest of sentence; info, `lock`, "Read-only folder", readonlyNotice) + `files-page.test`; `PresetSidebar.svelte` (danger, `error-circle`, message, Retry `.btn` in actions) + test. Icons: `material-names.json` adds `cloud-off: cloud_off` and `sync-problem: sync_problem`; `icon-names.ts`; `npm run gen:icons`.
- [ ] RED each site test; GREEN; `alert-css`/`Alert.test` unchanged. Commit "ui: page banners take the banner shape".

### Task 12: usage bars (change 9)
**Files:** `resource-bars.ts` + test, `SidebarStats.svelte`, `BottomStatsBar.svelte` + tests.
- [ ] RED `resource-bars.test`: `usageBarColor(84.9) === 'usage'`? Keep the kind return: `usageBarColor(pct, kind: 'cpu' | 'mem')` → `'danger'` at ≥95, `'warning'` at ≥85, else kind; `storageBarColor(freeGb: number | null)` → `'danger'` under 50, `'warning'` under 250, else `'disk'`; null → `'disk'`. `barColor` gone.
- [ ] GREEN; both panels call the new functions (`storageBarColor(s.free_gb)`). Commit "ui: usage bars warn at 85 and 95 percent, disks by free space".

### Task 13: docs, gates, probes, report
- [ ] Style guide: Tones, Status scale (pills, rail, no hero), Tags (edges, accent text), Block vocabulary (banner row, btn row with -success), Interaction states (pressed tick, icon button 28px), Iconography (26px row goes; banner icon 24px `h-6 w-6` row; `reviewBanner` map). Theming doc 2.1 rows for every new token. Handoff doc note.
- [ ] Gates: `npx vitest run`, `npm run check`, `npm run lint`, `npm run lint:styles`, `uv run pre-commit run --all-files`.
- [ ] Coverage of touched files: `npx vitest run --coverage --coverage.include=...` for `review-card.ts`, `progress.ts`, `now-panel.ts`, `resource-bars.ts`, the new components.
- [ ] Probes (dev stack, both modes): contrast of every pill, tile, badge, button label and banner text; the previously ripped job page; a ripping job page; Okabe-Ito unchanged.
- [ ] Report: other schemes' button label failures from the audit (`KNOWN_FAILURES` growth), the 25 `.btn-ghost` sites, the branch note.
