# Okabe-Ito Colour Scheme Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add "Okabe-Ito" as a built-in colour scheme (light and dark) with black text on every coloured fill, solid notices and neutral bordered boxes, without changing how any other scheme looks.

**Architecture:** Three new token roles with defaults that reproduce today (`--color-on-status`, `--color-on-tone`, the five `--color-tag-*` / `--color-on-tag-*` pairs) and the consumers rewired to read them; two component-local blocks publish data attributes so a scheme can reshape them; then one entry in `builtin-schemes.ts` carrying every colour as tokens (with `-dark` twins where a role differs by mode) and one `static/themes/okabe-ito.css` carrying only shape rules, mirrored in the entry's `css` string.

**Tech Stack:** SvelteKit 5, Tailwind 4 (`@layer components` blocks), Vitest + Testing Library (jsdom), svelte-check, ESLint, Prettier, the repo style lint (`npm run lint:styles`).

**Spec:** `docs/plans/2026-12-30-okabe-ito-handoff.md` (the doc copy plus the rulings taken at planning; the rulings section resolves every open question the plan relies on).

## Global Constraints

- Every new token gets a default in `src/lib/styles/tokens.css` that reproduces today's look; the only Default-scheme changes are the ones the spec's rulings name (status dot waiting yellow, MediaPill TV tint 30%, MediaPill Data amber).
- Token names used anywhere must appear in `docs/developers/ui/ui-neu-style-guide.md` or `static/style-guide.html` (`style-guide-drift.test.ts`); every rgb-literal token default needs a swatch in the html.
- Scheme CSS targets only block classes, published data attributes and real elements; never a component-local class; no new `!important`; every rule carries a comment saying why it is shape, not colour (theming doc sections 3.1 to 3.4).
- Colour values in `builtin-schemes.ts` are `rgb(r, g, b)` strings like the other entries. Hex appears only in comments.
- No em dashes or other non-ASCII in UI copy, comments or docs; kebab-case module names; tests in `__tests__/`; 100% line and branch coverage of touched symbols; cognitive complexity 15 or less.
- A `:global(` line in a Svelte style needs a comment line starting `/*` directly before it.
- Commit subjects are imperative; bodies end with `Co-Authored-By: Claude Fable 5.1 <noreply@anthropic.com>`.
- Gates before each commit: `npm run format` (rewrites), `npm run lint`, `npm run lint:styles`, `npm run check`, the touched suites; the full `npx vitest run src` at the end of each task.

## Review Focus

1. Switching from Okabe-Ito back to Default leaves none of the new tokens inline on `<html>` (Task 6 test: after `okabe-ito` then `blue`, `--color-on-status` and `--color-tag-movie` read `''`).
2. Okabe-Ito in dark mode writes black `--color-on-tone` and the bright tone values, in light white and the dark shades (Task 6 test on the `-dark` twins through `applyScheme`).
3. The status dot and status badge agree on waiting in every scheme (Task 2 css test on `status-dot.css`).
4. MediaPill's Data pill in dark mode has no leftover black wash once it reads the tag tokens (Task 3 test: no `.dark` rule in the component source).
5. No component pairs a solid tone fill with `--color-on-primary` again (Task 4 repo scan test).

---

### Task 1: New token roles with defaults that reproduce today

**Files:**
- Modify: `services/ui-neu/frontend/src/lib/styles/tokens.css`
- Modify: `services/ui-neu/frontend/src/lib/styles/__tests__/tokens.test.ts`
- Modify: `docs/developers/ui/ui-neu-style-guide.md` (Tones and Status scale sections)
- Modify: `docs/developers/ui/ui-neu-theming.md` (section 2.1 table)

**Interfaces:**
- Produces: `--color-on-status` (default `var(--color-on-primary)`), `--color-on-tone` (default `var(--color-on-primary)`), `--color-tag-movie` (`var(--color-info-soft)`), `--color-on-tag-movie` (`var(--color-on-info-soft)`), `--color-tag-tv` (`color-mix(in srgb, var(--color-accent-3) 30%, transparent)`), `--color-on-tag-tv` (`var(--color-accent-3)`), `--color-tag-music` (`var(--color-success-soft)`), `--color-on-tag-music` (`var(--color-on-success-soft)`), `--color-tag-iso` (`var(--color-warning-soft)`), `--color-on-tag-iso` (`var(--color-on-warning-soft)`), `--color-tag-data` (`var(--color-warning-soft)`), `--color-on-tag-data` (`var(--color-on-warning-soft)`). All in `@theme`, none repeated under `.dark` (they derive from roles that flip).

- [ ] **Step 1: Write the failing test**

In `tokens.test.ts`, add to `COLOR_ROLES`: `'on-status'`, `'on-tone'`, `'tag-movie'`, `'on-tag-movie'`, `'tag-tv'`, `'on-tag-tv'`, `'tag-music'`, `'on-tag-music'`, `'tag-iso'`, `'on-tag-iso'`, `'tag-data'`, `'on-tag-data'`. Add one test:

```ts
it('defaults the new fill-text and tag roles to the roles they replace, so no other scheme changes', () => {
	const theme = css.slice(css.indexOf('@theme'), css.indexOf('}', css.indexOf('@theme')));
	expect(theme).toContain('--color-on-status: var(--color-on-primary);');
	expect(theme).toContain('--color-on-tone: var(--color-on-primary);');
	expect(theme).toContain('--color-tag-movie: var(--color-info-soft);');
	expect(theme).toContain('--color-on-tag-movie: var(--color-on-info-soft);');
	expect(theme).toContain('--color-tag-tv: color-mix(in srgb, var(--color-accent-3) 30%, transparent);');
	expect(theme).toContain('--color-on-tag-tv: var(--color-accent-3);');
	expect(theme).toContain('--color-tag-music: var(--color-success-soft);');
	expect(theme).toContain('--color-on-tag-music: var(--color-on-success-soft);');
	expect(theme).toContain('--color-tag-iso: var(--color-warning-soft);');
	expect(theme).toContain('--color-on-tag-iso: var(--color-on-warning-soft);');
	expect(theme).toContain('--color-tag-data: var(--color-warning-soft);');
	expect(theme).toContain('--color-on-tag-data: var(--color-on-warning-soft);');
});
```

- [ ] **Step 2: Run to verify it fails**

Run: `cd services/ui-neu/frontend && npx vitest run src/lib/styles/__tests__/tokens.test.ts src/lib/styles/__tests__/style-guide-drift.test.ts`
Expected: tokens.test fails on `on-status` (declares every colour role) and the new test; drift passes (nothing new yet).

- [ ] **Step 3: Add the tokens**

In `tokens.css` `@theme`: after `--color-on-primary`, add `--color-on-tone` with a comment "text on a solid tone fill (btn, pill); a scheme whose tone fills are bright sets it dark". After the status scale, add `--color-on-status` with a comment "text on a status fill (badge-status, badge-hero)". After the accents, a `/* session and media tags: fill and text per type */` group with the ten tag tokens in the order above.

- [ ] **Step 4: Document the names**

`ui-neu-style-guide.md`: in "Tones" add a sentence naming `--color-on-tone` (text on a solid tone fill, defaults to `--color-on-primary`); in "Status scale" name `--color-on-status`; add a "Tags" paragraph naming `--color-tag-{movie,tv,music,iso,data}` and `--color-on-tag-{movie,tv,music,iso,data}` as the session and job type pill colours, defaulting to the tone and accent pairings they replace. `ui-neu-theming.md` 2.1: three rows (`--color-on-tone`, `--color-on-status`, the tag family) with "Light default / Dark default" = `on-primary` / same and the tone-soft pairings.

- [ ] **Step 5: Run tests and the docs gate**

Run: `cd services/ui-neu/frontend && npx vitest run src/lib/styles/__tests__/tokens.test.ts src/lib/styles/__tests__/style-guide-drift.test.ts`
Expected: both files pass.

- [ ] **Step 6: Commit**

```bash
git add services/ui-neu/frontend/src/lib/styles/tokens.css services/ui-neu/frontend/src/lib/styles/__tests__/tokens.test.ts docs/developers/ui/ui-neu-style-guide.md docs/developers/ui/ui-neu-theming.md
git commit -m "ui: on-status, on-tone and tag colour roles"
```

---

### Task 2: Status fills read `--color-on-status`; waiting dots read the status scale

**Files:**
- Modify: `services/ui-neu/frontend/src/lib/styles/components/badge.css`
- Modify: `services/ui-neu/frontend/src/lib/styles/components/status-dot.css`
- Modify: `services/ui-neu/frontend/src/lib/components/shared/StatusMark.svelte`
- Modify: `services/ui-neu/frontend/src/lib/styles/__tests__/badge-hero-css.test.ts`
- Create: `services/ui-neu/frontend/src/lib/styles/__tests__/status-dot-css.test.ts`
- Modify: `services/ui-neu/frontend/src/lib/components/shared/__tests__/StatusMark.test.ts`

**Interfaces:**
- Consumes: `--color-on-status` from Task 1.

- [ ] **Step 1: Write the failing tests**

`badge-hero-css.test.ts`, new test:
```ts
it('status fills print --color-on-status, the role a scheme sets dark when its fills are bright', () => {
	expect(rule(badge, '.badge-status')).toMatch(/color: var\(--color-on-status\);/);
	expect(rule(badge, '.badge-hero')).toMatch(/color: var\(--color-on-status\);/);
	expect(badge).not.toMatch(/\.badge-status \{[^}]*--color-on-primary/);
});
```
`status-dot-css.test.ts` (reads `../components/status-dot.css`):
```ts
it('warn, warning and waiting dots take --color-status-waiting, the badge colour for the same states', () => {
	const at = css.indexOf("[data-status='warn']");
	expect(css.slice(at).split('}')[0]).toMatch(/background: var\(--color-status-waiting\);/);
	expect(css).not.toContain('var(--color-warning)');
});
```
`StatusMark.test.ts`: a test reading the component source (`readFileSync(resolve(__dirname, '../StatusMark.svelte'))`) asserting the `[data-result='caution']` rule contains `var(--color-status-waiting)` and the file does not contain `var(--color-warning)`.

- [ ] **Step 2: Run to verify they fail**

Run: `cd services/ui-neu/frontend && npx vitest run src/lib/styles/__tests__/badge-hero-css.test.ts src/lib/styles/__tests__/status-dot-css.test.ts src/lib/components/shared/__tests__/StatusMark.test.ts`
Expected: three failures (on-primary still printed; `--color-warning` still used twice).

- [ ] **Step 3: Rewire**

`badge.css`: `.badge-status { color: var(--color-on-status); ... }`; `.badge-hero` gains `color: var(--color-on-status);` (it inherited white from `.badge-status` before; the `unknown` variant's own `color` still wins). Update the header comment: tone badges print `--color-on-primary`, status badges `--color-on-status`. `status-dot.css`: the warn/warning/waiting rule takes `var(--color-status-waiting)`; shorten the comment above it to say the dots use the status scale throughout. `StatusMark.svelte`: caution takes `var(--color-status-waiting)`; the comment now matches.

- [ ] **Step 4: Run tests**

Run: `cd services/ui-neu/frontend && npx vitest run src/lib/styles src/lib/components/shared/__tests__/StatusMark.test.ts src/lib/components/jobs`
Expected: all pass.

- [ ] **Step 5: Commit**

```bash
git add services/ui-neu/frontend/src/lib/styles/components/badge.css services/ui-neu/frontend/src/lib/styles/components/status-dot.css services/ui-neu/frontend/src/lib/components/shared/StatusMark.svelte services/ui-neu/frontend/src/lib/styles/__tests__/badge-hero-css.test.ts services/ui-neu/frontend/src/lib/styles/__tests__/status-dot-css.test.ts services/ui-neu/frontend/src/lib/components/shared/__tests__/StatusMark.test.ts
git commit -m "ui: status badges print on-status; waiting dots use the status scale"
```

---

### Task 3: Job type pills and media pills read the tag tokens

**Files:**
- Modify: `services/ui-neu/frontend/src/lib/jobs/type.ts`
- Modify: `services/ui-neu/frontend/src/lib/components/shared/MediaPill.svelte`
- Modify: `services/ui-neu/frontend/src/lib/jobs/__tests__/type.test.ts`
- Create: `services/ui-neu/frontend/src/lib/components/shared/__tests__/MediaPill.test.ts`

**Interfaces:**
- Consumes: the tag tokens from Task 1.
- Produces: `VideoTypeConfig.badgeBg` / `badgeText` are `var(--color-tag-<x>)` / `var(--color-on-tag-<x>)` for movie, series (tv), music, data; placeholder, accent and icon colours are unchanged. `MediaPill` draws `[data-media='<x>']` from the same tokens for movie, tv, music, iso, data.

- [ ] **Step 1: Write the failing tests**

`type.test.ts`:
```ts
it.each([
	['movie', 'movie'],
	['series', 'tv'],
	['music', 'music'],
	['data', 'data']
])('%s badge colours are the %s tag tokens', (type, tag) => {
	const config = getVideoTypeConfig(type);
	expect(config.badgeBg).toBe(`var(--color-tag-${tag})`);
	expect(config.badgeText).toBe(`var(--color-on-tag-${tag})`);
});
```
`MediaPill.test.ts`: render each of movie/tv/music/iso/data, assert `data-media` and the text (`humanizeMediaType`), the `label` override; and a source-read test asserting each `[data-media='<x>']` rule has `background: var(--color-tag-<x>)` and `color: var(--color-on-tag-<x>)`, and the file contains no `.dark` rule and no `--color-backdrop`.

- [ ] **Step 2: Run to verify they fail**

Run: `cd services/ui-neu/frontend && npx vitest run src/lib/jobs/__tests__/type.test.ts src/lib/components/shared/__tests__/MediaPill.test.ts`
Expected: the new cases fail; the render tests pass.

- [ ] **Step 3: Rewire**

`type.ts`: badgeBg/badgeText per the Interfaces block; rewrite the header comment (the pills read the tag tokens; placeholder and accent colours still map onto tones and accents). `MediaPill.svelte`: five rules on the tag tokens, the data pill's `transparent` and its `.dark` wash removed along with their comments; the script comment says the pill reads the tag tokens.

- [ ] **Step 4: Run tests**

Run: `cd services/ui-neu/frontend && npx vitest run src/lib/jobs src/lib/components/shared src/lib/components/dashboard src/lib/components/sessions`
Expected: all pass (ActiveJobRowDetails compares against `typeConfig.badgeBg`, so it follows).

- [ ] **Step 5: Commit**

```bash
git add services/ui-neu/frontend/src/lib/jobs/type.ts services/ui-neu/frontend/src/lib/components/shared/MediaPill.svelte services/ui-neu/frontend/src/lib/jobs/__tests__/type.test.ts services/ui-neu/frontend/src/lib/components/shared/__tests__/MediaPill.test.ts
git commit -m "ui: type and media pills read the tag colour roles"
```

---

### Task 4: Text on a solid tone fill reads `--color-on-tone`

**Files:**
- Create: `services/ui-neu/frontend/src/lib/styles/__tests__/tone-fill-text.test.ts`
- Modify (one rule each unless noted): `src/lib/components/dashboard/disc-review/DiscReviewActions.svelte`, `src/lib/components/match/TrackTitleSearch.svelte`, `src/lib/components/jobs/ReviewStartButtons.svelte`, `src/lib/components/files/FilesToolbar.svelte`, `src/lib/components/files/OrphanFoldersModal.svelte`, `src/lib/components/music/music-search/MusicMappingConfirm.svelte`, `src/lib/components/music/music-search/MusicReleaseDetail.svelte` (two rules), `src/lib/components/transcode/TranscodeJobCard.svelte`, `src/routes/login/+page.svelte`

**Interfaces:**
- Consumes: `--color-on-tone` from Task 1.

- [ ] **Step 1: Write the failing test**

`tone-fill-text.test.ts`: walk `src` (readdirSync recursive, `.svelte` and `.css`, skipping `__tests__`), split each `<style>`/file into `{ ... }` rule blocks, and collect blocks containing `background: var(--color-(danger|warning|success|info))` together with `color: var(--color-on-primary)`. Assert the list is `[]` with a message naming the files. Export nothing; the walk is a local function (complexity under 15: one function reads, one splits, one judges).

- [ ] **Step 2: Run to verify it fails**

Run: `cd services/ui-neu/frontend && npx vitest run src/lib/styles/__tests__/tone-fill-text.test.ts`
Expected: FAIL naming the nine files above.

- [ ] **Step 3: Migrate**

In each listed rule, `color: var(--color-on-primary)` becomes `color: var(--color-on-tone)`. Hover rules that only restate the background are untouched.

- [ ] **Step 4: Run tests**

Run: `cd services/ui-neu/frontend && npx vitest run src/lib/styles/__tests__/tone-fill-text.test.ts src/lib/components/dashboard src/lib/components/match src/lib/components/jobs src/lib/components/files src/lib/components/music src/lib/components/transcode src/routes`
Expected: all pass.

- [ ] **Step 5: Commit**

```bash
git add -A services/ui-neu/frontend/src
git commit -m "ui: text on a solid tone fill reads on-tone"
```

---

### Task 5: StatusStrip and StageRail publish scheme hooks

**Files:**
- Modify: `services/ui-neu/frontend/src/lib/components/shared/StatusStrip.svelte`
- Modify: `services/ui-neu/frontend/src/lib/components/jobs/StageRail.svelte`
- Modify: `services/ui-neu/frontend/src/lib/components/shared/__tests__/StatusStrip.test.ts`
- Modify: `services/ui-neu/frontend/src/lib/components/jobs/__tests__/StageRail.test.ts`
- Modify: `docs/developers/ui/ui-neu-theming.md` (section 3 list)

**Interfaces:**
- Produces: `StatusStrip` root carries `data-status-strip` always and `data-marked` only when `marked`; `StageRail` root carries `data-stage-rail`; each `.stage-rail-bar` carries `data-rail-bar`. Task 7's CSS keys off these.

- [ ] **Step 1: Write the failing tests**

`StatusStrip.test.ts`:
```ts
it('publishes data-status-strip for schemes, and data-marked only when marked', () => {
	const plain = renderComponent(StatusStrip, { props: { tone: 'ok', title: 'Ready' } });
	expect(plain.container.querySelector('[data-status-strip]')).toHaveAttribute('data-tone', 'ok');
	expect(plain.container.querySelector('[data-marked]')).toBeNull();
	cleanup();
	const marked = renderComponent(StatusStrip, { props: { tone: 'ok', title: 'Ready', marked: true } });
	expect(marked.container.querySelector('[data-status-strip][data-marked]')).not.toBeNull();
});
```
`StageRail.test.ts`:
```ts
it('publishes data-stage-rail and data-rail-bar for schemes', () => {
	const { container } = render(StageRail, { props: { job: ripping } });  // use the file's existing job fixture name
	expect(container.querySelector('.stage-rail')).toHaveAttribute('data-stage-rail');
	expect(container.querySelectorAll('[data-rail-bar]')).toHaveLength(5);
});
```

- [ ] **Step 2: Run to verify they fail**

Run: `cd services/ui-neu/frontend && npx vitest run src/lib/components/shared/__tests__/StatusStrip.test.ts src/lib/components/jobs/__tests__/StageRail.test.ts`
Expected: two failures (attributes absent).

- [ ] **Step 3: Add the attributes and document them**

`StatusStrip.svelte` root: `data-status-strip data-marked={marked || undefined}` (Svelte drops an `undefined` attribute). `StageRail.svelte`: `data-stage-rail` on the root div, `data-rail-bar` on the bar span. Theming doc section 3: add `[data-status-strip]` / `[data-marked]` (the drive card's state box, `StatusStrip`; `data-tone` names its state) and `[data-stage-rail]` / `[data-rail-bar]` (the job stage rail and its bars; `data-size` and `data-state` are on the rail and its steps) to the published attribute list.

- [ ] **Step 4: Run tests**

Run: `cd services/ui-neu/frontend && npx vitest run src/lib/components/shared src/lib/components/jobs src/lib/components/drives src/lib/components/dashboard`
Expected: all pass.

- [ ] **Step 5: Commit**

```bash
git add services/ui-neu/frontend/src/lib/components/shared/StatusStrip.svelte services/ui-neu/frontend/src/lib/components/jobs/StageRail.svelte services/ui-neu/frontend/src/lib/components/shared/__tests__/StatusStrip.test.ts services/ui-neu/frontend/src/lib/components/jobs/__tests__/StageRail.test.ts docs/developers/ui/ui-neu-theming.md
git commit -m "ui: StatusStrip and StageRail publish scheme hooks"
```

---

### Task 6: The Okabe-Ito scheme entry

**Files:**
- Modify: `services/ui-neu/frontend/src/lib/themes/builtin-schemes.ts`
- Modify: `services/ui-neu/frontend/src/lib/themes/__tests__/builtin-schemes.test.ts`
- Modify: `services/ui-neu/frontend/src/lib/stores/__tests__/color-scheme.test.ts`

**Interfaces:**
- Produces: `COLOR_SCHEMES` entry `{ id: 'okabe-ito', label: 'Okabe-Ito', swatch: '#0072B2', description: 'The Okabe-Ito colour-blind-safe palette, black text on every fill', tokens, css }` appended after `'winamp-97'`; `css` is `''` until Task 7 fills it. Token map (light value, then `-dark` twin where the mode differs):

```
--color-primary rgb(0, 114, 178); --color-primary-hover rgb(0, 90, 141); --color-on-primary rgb(255, 255, 255)
--color-primary-text rgb(3, 100, 157) / -dark rgb(86, 180, 233)
--color-page rgb(238, 242, 246) / -dark rgb(13, 17, 23)
--color-surface rgb(250, 252, 253) / -dark rgb(23, 29, 38)
--color-surface-raised rgb(254, 254, 254) / -dark rgb(37, 43, 51)
--color-text rgb(17, 24, 39) / -dark rgb(243, 244, 246)
--color-text-secondary rgb(55, 65, 81) / -dark rgb(209, 213, 219)
--color-text-muted rgb(75, 85, 99) / -dark rgb(156, 163, 175)
--color-text-faint rgb(156, 163, 175) / -dark rgb(107, 114, 128)
--color-status-scanning rgb(86, 180, 233); -ripping rgb(0, 148, 231); -transcoding rgb(245, 145, 200); -finishing rgb(255, 176, 0); -waiting rgb(240, 228, 66); -success rgb(0, 205, 149); -error rgb(255, 113, 0)
--color-on-status rgb(0, 0, 0)
--color-status-deep-identifying rgb(86, 180, 233); -waiting rgb(240, 228, 66); -active rgb(0, 148, 231); -processing rgb(245, 145, 200); -success rgb(0, 205, 149); -error rgb(255, 113, 0)
--color-accent-1 rgb(255, 176, 0); -2 rgb(0, 148, 231); -3 rgb(245, 145, 200); -4 rgb(86, 180, 233)
--color-success rgb(0, 122, 89) / -dark rgb(0, 205, 149); --color-success-soft rgb(0, 205, 149); --color-on-success-soft rgb(0, 0, 0)
--color-warning rgb(111, 106, 31) / -dark rgb(240, 228, 66); --color-warning-soft rgb(240, 228, 66); --color-on-warning-soft rgb(0, 0, 0)
--color-danger rgb(176, 78, 0) / -dark rgb(255, 113, 0); --color-danger-soft rgb(255, 113, 0); --color-on-danger-soft rgb(0, 0, 0)
--color-info rgb(3, 100, 157) / -dark rgb(86, 180, 233); --color-info-soft rgb(86, 180, 233); --color-on-info-soft rgb(0, 0, 0)
--color-on-tone rgb(255, 255, 255) / -dark rgb(0, 0, 0)
--color-tag-movie rgb(0, 148, 231); -tv rgb(245, 145, 200); -music rgb(0, 205, 149); -iso rgb(240, 228, 66); -data rgb(255, 176, 0)
--color-on-tag-movie, -tv, -music, -iso, -data rgb(0, 0, 0)
--radius 0.5rem
```

- [ ] **Step 1: Write the failing tests**

`builtin-schemes.test.ts`, new `describe('okabe-ito')`:
```ts
const okabe = COLOR_SCHEMES.find((s) => s.id === 'okabe-ito')!;
it('is a both-modes scheme with the Okabe blue swatch', () => {
	expect(okabe.label).toBe('Okabe-Ito');
	expect(okabe.mode).toBeUndefined();
	expect(okabe.swatch).toBe('#0072B2');
});
it.each([
	['scanning', 'rgb(86, 180, 233)'], ['ripping', 'rgb(0, 148, 231)'], ['transcoding', 'rgb(245, 145, 200)'],
	['finishing', 'rgb(255, 176, 0)'], ['waiting', 'rgb(240, 228, 66)'], ['success', 'rgb(0, 205, 149)'], ['error', 'rgb(255, 113, 0)']
])('status %s is %s with black text, in both modes', (status, rgb) => {
	expect(okabe.tokens[`--color-status-${status}`]).toBe(rgb);
	expect(okabe.tokens[`--color-status-${status}-dark`]).toBeUndefined();
	expect(okabe.tokens['--color-on-status']).toBe('rgb(0, 0, 0)');
});
it('the deep shades equal their bright twins so the large badge matches the small ones', () => {
	for (const [deep, status] of [['identifying', 'scanning'], ['waiting', 'waiting'], ['active', 'ripping'], ['processing', 'transcoding'], ['success', 'success'], ['error', 'error']]) {
		expect(okabe.tokens[`--color-status-deep-${deep}`]).toBe(okabe.tokens[`--color-status-${status}`]);
	}
});
it.each(['success', 'warning', 'danger', 'info'])('%s is a dark text shade in light, the bright fill in dark, and a solid soft fill with black text', (tone) => {
	expect(okabe.tokens[`--color-${tone}-dark`]).toBe(okabe.tokens[`--color-${tone}-soft`]);
	expect(okabe.tokens[`--color-${tone}`]).not.toBe(okabe.tokens[`--color-${tone}-soft`]);
	expect(okabe.tokens[`--color-on-${tone}-soft`]).toBe('rgb(0, 0, 0)');
});
it('text on a tone fill is white in light and black in dark; text on every tag is black', () => {
	expect(okabe.tokens['--color-on-tone']).toBe('rgb(255, 255, 255)');
	expect(okabe.tokens['--color-on-tone-dark']).toBe('rgb(0, 0, 0)');
	for (const tag of ['movie', 'tv', 'music', 'iso', 'data']) expect(okabe.tokens[`--color-on-tag-${tag}`]).toBe('rgb(0, 0, 0)');
	expect(okabe.tokens['--color-tag-movie']).toBe(okabe.tokens['--color-status-ripping']);
});
it('every -dark twin has a base role and every value is an rgb() or rem literal', () => {
	for (const [name, value] of Object.entries(okabe.tokens)) {
		if (name.endsWith('-dark')) expect(okabe.tokens[name.slice(0, -5)], name).toBeDefined();
		expect(value, name).toMatch(/^(rgb\(\d+, \d+, \d+\)|\d*\.?\d+rem)$/);
	}
});
```
`color-scheme.test.ts`, in the `applyScheme effective-mode tokens` describe:
```ts
it('Okabe-Ito writes black on-tone and the bright tones in dark, white on-tone and the dark shades in light', () => {
	localStorage.setItem('theme', 'dark');
	reapply('okabe-ito');
	const style = document.documentElement.style;
	expect(style.getPropertyValue('--color-on-tone').trim()).toBe('rgb(0, 0, 0)');
	expect(style.getPropertyValue('--color-success').trim()).toBe('rgb(0, 205, 149)');
	localStorage.setItem('theme', 'light');
	reapply('okabe-ito');
	expect(style.getPropertyValue('--color-on-tone').trim()).toBe('rgb(255, 255, 255)');
	expect(style.getPropertyValue('--color-success').trim()).toBe('rgb(0, 122, 89)');
});
it('leaving Okabe-Ito clears its tokens from <html>', () => {
	reapply('okabe-ito');
	reapply('blue');
	expect(document.documentElement.style.getPropertyValue('--color-on-status')).toBe('');
	expect(document.documentElement.style.getPropertyValue('--color-tag-movie')).toBe('');
});
```

- [ ] **Step 2: Run to verify they fail**

Run: `cd services/ui-neu/frontend && npx vitest run src/lib/themes src/lib/stores/__tests__/color-scheme.test.ts`
Expected: the okabe-ito describe fails on `undefined` (no entry); the two store tests fail.

- [ ] **Step 3: Add the entry**

Append the entry to `COLOR_SCHEMES` with the tokens in the Interfaces order, one comment per group (surfaces, text, primary, status, deep, accents, tones, on-tone, tags) and the hex of each Okabe colour in a trailing comment on its line. `css: ''` for now.

- [ ] **Step 4: Run tests**

Run: `cd services/ui-neu/frontend && npx vitest run src/lib/themes src/lib/stores src/lib/components/settings`
Expected: all pass (ThemesSettings lists every builtin entry; `color-scheme.load.test` counts `COLOR_SCHEMES.length`).

- [ ] **Step 5: Commit**

```bash
git add services/ui-neu/frontend/src/lib/themes/builtin-schemes.ts services/ui-neu/frontend/src/lib/themes/__tests__/builtin-schemes.test.ts services/ui-neu/frontend/src/lib/stores/__tests__/color-scheme.test.ts
git commit -m "ui: the Okabe-Ito colour scheme's tokens"
```

---

### Task 7: The scheme's shape rules

**Files:**
- Create: `services/ui-neu/frontend/static/themes/okabe-ito.css`
- Modify: `services/ui-neu/frontend/src/lib/themes/builtin-schemes.ts` (the entry's `css`)
- Create: `services/ui-neu/frontend/src/lib/themes/__tests__/okabe-ito-css.test.ts`

**Interfaces:**
- Consumes: the hooks from Task 5, the tokens from Task 6, the block classes `.alert*`, `.badge-*`, `.badge-imdb`, `.chip-*`, `.btn-danger`, `.btn-warning`, `.status-dot`, `.stat-*`.

- [ ] **Step 1: Write the failing test**

`okabe-ito-css.test.ts` reads `static/themes/okabe-ito.css` (`resolve(__dirname, '../../../../static/themes/okabe-ito.css')`) and the entry:
```ts
it('ships the same CSS in the static file and the entry', () => expect(okabe.css).toBe(css));
it('writes no !important and targets no component-local class', () => {
	expect(css).not.toContain('!important');
	expect(css).not.toMatch(/\.(drive-card|stage-rail|status-strip|disc-review|job-card)-/);
});
it.each([
	['[data-scheme="okabe-ito"] .alert a', 'color: rgb(0, 0, 0)'],
	['[data-scheme="okabe-ito"] .alert-warning', 'border-color: var(--color-warning-soft)'],
	['[data-scheme="okabe-ito"] .badge-danger', 'background: var(--color-danger-soft)'],
	['[data-scheme="okabe-ito"] .badge-imdb', 'background: var(--color-warning-soft)'],
	['[data-scheme="okabe-ito"] .chip-danger', 'background: var(--color-surface-raised)'],
	['[data-scheme="okabe-ito"] .btn-danger', 'border: 1.5px solid var(--color-danger-soft)'],
	['[data-scheme="okabe-ito"] .btn-danger:hover', 'color: rgb(0, 0, 0)'],
	['[data-scheme="okabe-ito"] .status-dot', 'width: 0.625rem'],
	['[data-scheme="okabe-ito"] .stat-danger .stat-value::before', 'background: var(--color-danger-soft)'],
	['[data-scheme="okabe-ito"][data-scheme] [data-status-strip][data-marked]', 'border: 1.5px solid'],
	['[data-scheme="okabe-ito"][data-scheme] [data-status-strip][data-marked][data-tone="warning"]', 'border-color: var(--color-status-waiting)'],
	[':root[data-scheme="okabe-ito"]:not(.dark) [data-status-strip][data-marked][data-tone="warning"]', 'box-shadow: 0 0 0 1px rgb(17, 24, 39)'],
	['[data-scheme="okabe-ito"][data-scheme] [data-stage-rail][data-size="sm"] [data-state="active"] [data-rail-bar]', 'height: 0.625rem'],
	['[data-scheme="okabe-ito"][data-scheme] [data-stage-rail][data-size="sm"] [data-rail-bar] > span', 'animation: none']
])('%s carries %s', (selector, declaration) => {
	const at = css.indexOf(selector);
	expect(at, selector).toBeGreaterThan(-1);
	expect(css.slice(css.indexOf('{', at), css.indexOf('}', at))).toContain(declaration);
});
```
Selectors that share a rule (the four tone badges, the four tone chips, both tone buttons, the four stat tones) are written one per line in a comma list; the test finds the first.

- [ ] **Step 2: Run to verify it fails**

Run: `cd services/ui-neu/frontend && npx vitest run src/lib/themes/__tests__/okabe-ito-css.test.ts`
Expected: FAIL (file missing).

- [ ] **Step 3: Write the sheet**

`static/themes/okabe-ito.css`, each group under a comment saying what shape changes and why colour alone did not do it:
1. Notices: `.alert, .alert-info` border-color `var(--color-info-soft)`; `.alert-warning`, `.alert-danger`, `.alert-success` border-color their `-soft`; `.alert a { color: rgb(0, 0, 0); font-weight: 600; text-decoration: underline; }`.
2. Tone badges: `.badge-danger`, `-warning`, `-success`, `-info` take `background: var(--color-<tone>-soft); color: var(--color-on-<tone>-soft);` (comment: badge.css prints white on the tone colour, a dark text shade in this scheme's light mode); `.badge-imdb { background: var(--color-warning-soft); }`.
3. Tone chips: `.chip-danger`, `-warning`, `-success`, `-info` take `background: var(--color-surface-raised); color: var(--color-text); border: 1px solid rgb(209, 213, 219);` and `:root[data-scheme="okabe-ito"].dark .chip-<tone>` border-color `rgb(75, 85, 99)`.
4. Tone buttons: `.btn-danger`, `.btn-warning` take `background: var(--color-surface-raised); color: var(--color-text); border: 1.5px solid var(--color-<tone>-soft);`; `:hover` and `[aria-pressed="true"]` take `background: var(--color-<tone>-soft); color: rgb(0, 0, 0);`.
5. Status dot: `.status-dot { width: 0.625rem; height: 0.625rem; }`.
6. Stat tiles: `.stat-danger .stat-value`, `-warning`, `-success`, `-info` take `color: var(--color-text); display: flex; align-items: center; gap: 0.5rem;` and each `::before { content: ''; width: 0.25rem; height: 1.25rem; border-radius: 2px; background: var(--color-<tone>-soft); }`.
7. Drive status box: `[data-scheme="okabe-ito"][data-scheme] [data-status-strip][data-marked] { background: var(--color-surface-raised); color: var(--color-text); border: 1.5px solid var(--color-border-strong); }` then `[data-tone="ok"]` border-color `var(--color-status-success)`, `busy` `var(--color-status-ripping)`, `warning` `var(--color-status-waiting)`, `danger` `var(--color-status-error)`; `:root[data-scheme="okabe-ito"]:not(.dark) [data-status-strip][data-marked][data-tone="warning"] { box-shadow: 0 0 0 1px rgb(17, 24, 39); }` (comment: yellow on white is 1.29:1).
8. Stage rail (dashboard size): `[data-scheme="okabe-ito"][data-scheme] [data-stage-rail][data-size="sm"] [data-rail-bar] { height: 0.25rem; border-radius: 2px; }`, the active step's bar `{ height: 0.625rem; background: var(--hue); }`, `[data-rail-bar] > span { animation: none; width: 100%; background: var(--hue); }`.

Then set the entry's `css` to the file's exact text (a template literal is not allowed by the entry style; use a single-quoted string with `\n`, as the other entries do; the test compares to the file so the two cannot drift).

- [ ] **Step 4: Run tests and the gates**

Run: `cd services/ui-neu/frontend && npx prettier --check static/themes/okabe-ito.css; npx vitest run src/lib/themes`
Expected: formatted; all pass.

- [ ] **Step 5: Commit**

```bash
git add services/ui-neu/frontend/static/themes/okabe-ito.css services/ui-neu/frontend/src/lib/themes/builtin-schemes.ts services/ui-neu/frontend/src/lib/themes/__tests__/okabe-ito-css.test.ts
git commit -m "ui: the Okabe-Ito scheme's shape rules"
```

---

### Task 8: The style guide knows the new roles and the Alert markup

**Files:**
- Modify: `services/ui-neu/frontend/static/style-guide.html`
- Modify: `docs/developers/ui/ui-neu-theming.md` (section 2.3 or 3.2: one paragraph on the scheme's pattern)

- [ ] **Step 1: Run the drift test to see what is missing**

Run: `cd services/ui-neu/frontend && npx vitest run src/lib/styles/__tests__/style-guide-drift.test.ts`
Expected: passes already (Task 1 documented the names in the md), so this task has no RED gate; the check is the html rendering.

- [ ] **Step 2: Update the html**

In the token swatches, add rows for `--color-on-status`, `--color-on-tone` (an `Aa` chip on a status and a tone fill) and the ten tag tokens (five chips, each labelled by both names). Rewrite the alert demo (lines 314 to 317) to the Alert component's structure: an svg placeholder span with class `alert-icon`, then `alert-content` with `alert-title` and body; the copy at line 381 says errors are `<Alert tone="danger">` (`size="lg"` for a page banner) and that `alert alert-danger` by hand is rejected by the `arm/no-inline-alert` lint. Add one line under the schemes paragraph: Okabe-Ito is the first scheme whose tone and status fills carry black text, through `--color-on-status`, `--color-on-tone` and the `-soft` pairs.

- [ ] **Step 3: Theming doc paragraph**

Section 3.2 gains a short example: a scheme that wants black text on its fills sets `--color-on-status`, `--color-on-tone` and the `--color-on-<tone>-soft` roles, and writes rules only for shape (the Okabe-Ito sheet's bordered drive box and 10px rail bar).

- [ ] **Step 4: Run the gates**

Run: `cd services/ui-neu/frontend && npx vitest run src/lib/styles/__tests__/style-guide-drift.test.ts && npx prettier --check static/style-guide.html`
Expected: passes.

- [ ] **Step 5: Commit**

```bash
git add services/ui-neu/frontend/static/style-guide.html docs/developers/ui/ui-neu-theming.md
git commit -m "docs(ui): the style guide shows the Okabe-Ito roles and the Alert markup"
```

---

### Task 9: Walk the boards

**Files:** none planned; fixes found here are their own commits with their own tests.

- [ ] **Step 1: Rebuild and start the stack**

Run: `bash devtools/setup-dev.sh up` (from the repo root).
Expected: "stack is up".

- [ ] **Step 2: Screenshot in Okabe-Ito, light and dark**

With the Playwright tools: log in at `https://localhost:8081`, select Okabe-Ito in Settings > Themes, and capture the dashboard, a job page, Settings > Drives, Settings > System, Settings > Sessions and the Transcoder page in light, then toggle dark and repeat. Save under the scratchpad.

- [ ] **Step 3: Compare against the boards and the spec's checks**

Check: no white text on a status, tone or tag fill; every notice is a solid bar; the hero badge and the small badges share a colour per status; dot and badge agree on waiting; drive boxes are bordered; the dashboard rail's active bar is the thick one; switching dark changes only surfaces and text. Select Default again and confirm the dashboard looks as before (compare with a screenshot taken before Task 1 if one exists; otherwise with `all-prs-11-dev` served by the stack at Step 1 of this plan).

- [ ] **Step 4: Fix and ledger**

Each defect: a failing test where one can express it, a fix, a commit. Anything that is a design call goes to the ledger as a ruling.

## Not in this plan

- Lettered disc icons, hero badge motion and the greyscale check (icons-in-place carry-overs).
- A "Change setting" link in the Hold for review banner (wording).
- Tone-text-as-mark redesign of the 63 tone text sites (the spec's alternative to the dark shades).
- A quieter info notice; redesigned soft tags; the job page's tile rail shape.
