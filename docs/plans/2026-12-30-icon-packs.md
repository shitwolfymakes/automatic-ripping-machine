# Icon packs for ui-neu: implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Every icon in the ui-neu frontend is drawn by `Glyph` from one list of our own names, resolved through a scheme pack, our own pack and a Material Symbols default pack, and `lucide-svelte` and the static disc SVGs are gone.

**Architecture:** `Glyph.svelte` stops reading one path table and instead asks `resolveIcon(name, schemePack, filled)` for a drawing (inner SVG markup) plus the pack's draw style (view box, fill or stroke), and writes both onto its one `<svg>`. Packs are data modules under `src/lib/ui/icons/`: a generated Material Symbols table (76 names plus the 12 fallbacks for our own names), our hand-drawn pack of 12, and a registry a colour scheme can pick from through a new `iconPack` field. The 38 one-off icons become `<Glyph>` call sites, area by area, and a new ESLint rule bans `<svg` outside `Glyph.svelte` and `BrandMark.svelte`.

**Tech Stack:** SvelteKit / Svelte 5 runes, TypeScript, Vitest + Testing Library (jsdom), ESLint flat config with the repo's own `arm` rules, `@material-symbols/svg-400` 0.51.0 as a devDependency read by a generator script, Node 26 (runs `.ts` scripts directly), `uv run --with fonttools` for the one-off letter-to-path conversion.

**Spec:** [docs/plans/2026-12-30-icon-system-handoff.md](2026-12-30-icon-system-handoff.md) (copy of the Claude Doc "ARM v3 icon system: handoff for Claude Code"). Read it first; the tables there are the data this plan installs.

**Branch:** `feat/icon-packs`, cut from `all-prs-11-dev` at 1b1fb2c00. The PR targets `main` or a PR on the stack (owner's call at PR time). All paths below are relative to `services/ui-neu/frontend/` unless they start with `docs/` or `services/`.

## Global constraints

- CLAUDE.md development guidelines apply to every task: single responsibility, cognitive complexity 15 or less (ESLint `sonarjs/cognitive-complexity` runs in `npm run lint`), 100% line and branch coverage of every touched symbol (`npx vitest run --coverage --coverage.include='src/lib/<file>'`), kebab-case module files, PascalCase components, tests in `__tests__/` beside the code, fixtures in `__fixtures__/`.
- No em dashes or unicode symbols in UI copy or comments in touched code (ESLint `arm/no-banned-copy-chars`).
- Comments describe the code as it is now; no "was", "used to", "DONE" notes.
- Default pack: `@material-symbols/svg-400` **0.51.0**, Apache-2.0, `outlined/<symbol>.svg` for outline and `outlined/<symbol>-fill.svg` for filled. Material draws filled shapes on view box `0 -960 960 960`.
- Our own pack and every stroke icon: view box `0 0 24 24`, `fill="none"`, `stroke="currentColor"`, stroke width **1.5**, `stroke-linecap="square"`, `stroke-linejoin="miter"`.
- Outline is the default. Filled is used in exactly four places: the inline warning triangle beside text (EpisodesFact "Episodes placed, a guess", DriveDiagnosticsPanel warning rows), `play`/`pause` in CountdownTimer, `error-circle` in TranscodeCard.
- Only `loader` animates, and it stops under `prefers-reduced-motion`.
- A pack never sets a colour; icons take `currentColor` and a size class from the caller (`h-4 w-4` when none is given).
- Lettered disc icons (`disc-cd`, `disc-dvd`, `disc-bd`, `disc-uhd`, `disc-data`) are for 24px and up; below that, `disc` beside a text label.
- Names: kebab-case, meaning in ARM, never a pack's own name. Existing Glyph names stay; `disc-3` becomes `disc`.
- Commit messages: imperative subject, body as needed, end with `Co-Authored-By: Claude Fable 5.1 <noreply@anthropic.com>`. No session links.
- Never run a bare `docker compose down`; this plan needs no stack at all (`npm run check`, `npx vitest run`, `npm run lint`, `npm run format`, `npm run test:lint-rules` are all zero-infra).

## Review focus

Inputs the spec implies but no table lists. Each has a pinned test in the owning task.

1. A caller passes `filled` for a name whose winning pack has no filled drawing: the outline of **that** pack is used, not the filled drawing of a later pack (Task 2, `resolve-icon.test.ts`).
2. A scheme names a pack id that is not registered: the app renders exactly as with no scheme pack (Task 6, `icon-packs.test.ts` and `Glyph.scheme-pack.test.ts`).
3. `DiscTypeIcon` gets a disc type it does not know (`laserdisc`, `null`, `undefined`): the standalone icon is `disc-unknown` and the decorative one is `disc` (Task 4f, `DiscTypeIcon.test.ts`).
4. `Glyph` is given a class with a width but no height, or a `w-` only: no default `h-4 w-4` is added, as today (Task 1, `Glyph.test.ts`).
5. The generated Material table drifts from the mapping or the package (someone edits the mapping without regenerating): a unit test rebuilds the table from `node_modules` and compares it to the committed file (Task 2, `material-paths.gen.test.ts`).

## Not in this plan

- "Marks on colour dots" (black, thickened `check`/`x`/`alert-mark` on 14 to 16px status dots): no status dot in the code carries a glyph today (`status-dot` spans are empty), so there is no call site. Add a `thick` prop when one appears.
- `rip`, `optical-drive`, `disc-image`, `gpu-card` and `queue` placements beyond those the spec's migration table and spinner rule force (`transcode` in the nav, `rip`/`transcode` on the hero status badge, `disc-image` on the ISO source chip). The drawings ship in the pack; the Drives page, GPU chips and Queued status keep their current icons.
- The open questions in the spec (pack upload, 16px simplifications, weight 500 at 12px, merging `arrow-left-short`).

---

### Task 1: Pack-aware Glyph with the current paths as a pack

**Files:**
- Create: `src/lib/ui/icons/icon-pack.ts`
- Create: `src/lib/ui/icons/legacy-pack.ts`
- Modify: `src/lib/components/shared/Glyph.svelte`
- Test: `src/lib/ui/icons/__tests__/icon-pack.test.ts`, `src/lib/ui/icons/__tests__/legacy-pack.test.ts`, `src/lib/components/shared/__tests__/Glyph.test.ts`

**Interfaces:**
- Produces:
  ```ts
  // icon-pack.ts
  export interface StrokeStyle { width: number; linecap: 'butt' | 'round' | 'square'; linejoin: 'miter' | 'round' | 'bevel' }
  export interface DrawStyle { viewBox: string; fill: 'none' | 'currentColor'; stroke?: StrokeStyle }
  /** Inner SVG markup for one icon: the outline, and a filled form when the pack draws one. */
  export interface IconDrawing { outline: string; filled?: string }
  export interface IconPack<Name extends string = string> { id: string; style: DrawStyle; icons: Partial<Record<Name, IconDrawing>> }
  export function pathMarkup(d: string): string   // `<path d="${d}"/>`
  // legacy-pack.ts (deleted in Task 3)
  export const LEGACY_PACK: IconPack<GlyphName>   // style: viewBox '0 0 24 24', fill 'none', stroke { width: 2, linecap: 'round', linejoin: 'round' }; icons from GLYPH_PATHS via pathMarkup
  ```
- `Glyph` props: `name: GlyphName; class?: string; label?: string; filled?: boolean`. The `<svg>` carries `data-icon={name}`, the pack's `viewBox`, `fill`, and when the pack strokes: `stroke="currentColor"`, `stroke-width`, `stroke-linecap`, `stroke-linejoin`. Inner markup via `{@html}`. `role="img" aria-label={label}` when `label` is set, else `aria-hidden="true"`. Size class rule unchanged: `h-4 w-4` only when `class` has no `h-` or `w-` token.

- [ ] **Step 1: Write the failing tests**

`icon-pack.test.ts`: `pathMarkup('M5 13l4 4L19 7')` is `<path d="M5 13l4 4L19 7"/>`.

`legacy-pack.test.ts`: `LEGACY_PACK.style` deep-equals `{ viewBox: '0 0 24 24', fill: 'none', stroke: { width: 2, linecap: 'round', linejoin: 'round' } }`; `Object.keys(LEGACY_PACK.icons)` equals `Object.keys(GLYPH_PATHS)`; `LEGACY_PACK.icons.check?.outline` is `<path d="M5 13l4 4L19 7"/>` and has no `filled`.

`Glyph.test.ts` (rewrite the existing file; keep its cases, move the stroke assertions to the `<svg>`):
- renders `svg path[d="M5 13l4 4L19 7"]` for `check`;
- `svg` has `data-icon="check"`, `viewBox="0 0 24 24"`, `fill="none"`, `stroke="currentColor"`, `stroke-width="2"`, `stroke-linecap="round"`, `stroke-linejoin="round"`;
- default classes `h-4 w-4 shrink-0`; custom class appended; `class: 'h-3 w-3'` drops `h-4`; `class: 'w-6'` alone drops the default too (review focus 4);
- `aria-hidden="true"` and no `role` without a label; `role="img"` + `aria-label` and no `aria-hidden` with one;
- `filled: true` on a legacy icon renders the same path as outline (no filled drawing exists).

- [ ] **Step 2: Run the tests to verify they fail**

Run: `cd services/ui-neu/frontend && npx vitest run src/lib/ui/icons src/lib/components/shared/__tests__/Glyph.test.ts`
Expected: FAIL (modules missing; `data-icon` and svg stroke attributes absent).

- [ ] **Step 3: Implement `icon-pack.ts`, `legacy-pack.ts`, and the new `Glyph.svelte`**

`Glyph.svelte` derives `const drawing = $derived(LEGACY_PACK.icons[name])` and `const markup = $derived(filled && drawing?.filled ? drawing.filled : (drawing?.outline ?? ''))`; one `<svg>` with `role={label ? 'img' : undefined}`, `aria-label={label}`, `aria-hidden={label ? undefined : 'true'}`, `stroke={style.stroke ? 'currentColor' : undefined}` and the three stroke attributes from `style.stroke`. Svelte omits `undefined` attributes.

- [ ] **Step 4: Run the tests and the whole suite**

Run: `npx vitest run` then `npm run check && npm run lint && npm run format:check`
Expected: all pass. Two existing tests read `GLYPH_PATHS` to assert a path (`src/lib/components/drives/__tests__/DriveCard.test.ts:109`, `src/lib/components/music/__tests__/MusicSearch.branches.test.ts:171`); they still pass because the path is unchanged. Leave them for Task 3.

- [ ] **Step 5: Coverage of touched symbols**

Run: `npx vitest run --coverage --coverage.include='src/lib/ui/icons/*.ts' --coverage.include='src/lib/components/shared/Glyph.svelte'`
Expected: 100% lines and branches on the three files.

- [ ] **Step 6: Commit**

```bash
git add services/ui-neu/frontend/src/lib/ui/icons services/ui-neu/frontend/src/lib/components/shared/Glyph.svelte services/ui-neu/frontend/src/lib/components/shared/__tests__/Glyph.test.ts
git commit -m "ui: Glyph draws from an icon pack"
```

---

### Task 2: The name list, the Material Symbols default pack and our own pack

**Files:**
- Create: `src/lib/ui/icons/icon-names.ts`, `src/lib/ui/icons/material-names.json`, `scripts/gen-material-pack.ts`, `src/lib/ui/icons/material-paths.gen.ts` (generated), `src/lib/ui/icons/material-pack.ts`, `scripts/gen-disc-letters.py`, `src/lib/ui/icons/disc-letters.gen.ts` (generated), `src/lib/ui/icons/arm-pack.ts`, `src/lib/ui/icons/resolve-icon.ts`
- Modify: `package.json` (devDependency `@material-symbols/svg-400": "0.51.0"`, exact; script `"gen:icons": "node scripts/gen-material-pack.ts"`), `package-lock.json`, `.gitattributes` if the repo marks generated files (check; the openapi snapshot is the precedent)
- Test: `src/lib/ui/icons/__tests__/icon-names.test.ts`, `material-paths.gen.test.ts`, `material-pack.test.ts`, `arm-pack.test.ts`, `resolve-icon.test.ts`

**Interfaces:**
- Produces:
  ```ts
  // icon-names.ts
  export const ICON_NAMES = [ /* the 76 names of the spec's "Names served by the default pack" table + the 12 of "Our own pack", sorted */ ] as const;
  export type IconName = (typeof ICON_NAMES)[number];
  // material-names.json: { "<our name>": { "symbol": "<material symbol>", "filled": true } } for all 88 names.
  //   filled: true only for error-circle, pause, play, warning. The 12 own names map to their spec fallbacks:
  //   rip/disc-cd/disc-dvd/disc-bd/disc-uhd/disc-data/disc-unknown -> album, optical-drive -> hard_drive,
  //   disc-image -> folder_zip, gpu-card -> memory_alt, transcode -> swap_horiz, queue -> queue_play_next.
  // scripts/gen-material-pack.ts (imports material-names.json with `with { type: 'json' }`)
  export type MaterialPaths = Record<string, { outline: string; filled?: string }>;
  export function buildMaterialPaths(readSvg: (file: string) => string, mapping: Record<string, { symbol: string; filled?: boolean }>): MaterialPaths
  //   readSvg gets 'outlined/<symbol>.svg' or 'outlined/<symbol>-fill.svg'; the `d` attribute is the value.
  export function renderModule(paths: MaterialPaths, version: string): string
  //   the full text of material-paths.gen.ts (tabs, single quotes, sorted keys, trailing newline).
  //   main(): reads node_modules/@material-symbols/svg-400 (+ its package.json version) and writes the file;
  //   runs when `process.argv[1]` resolves to this file (fileURLToPath(import.meta.url)).
  // material-paths.gen.ts
  export const MATERIAL_SYMBOLS_VERSION: string;
  export const MATERIAL_PATHS: Record<IconName, { outline: string; filled?: string }>;   // path `d` strings
  // material-pack.ts
  export const MATERIAL_PACK: IconPack<IconName> & { icons: Record<IconName, IconDrawing> };   // complete: every name
  // disc-letters.gen.ts
  export type DiscLetters = 'CD' | 'DVD' | 'BD' | 'UHD' | 'DATA' | '?';
  export const DISC_LETTER_PATHS: Record<DiscLetters, string>;
  // arm-pack.ts
  export const ARM_PACK: IconPack<IconName>;   // exactly the 12 own names
  // resolve-icon.ts
  export interface ResolvedIcon { markup: string; style: DrawStyle }
  export function resolveIcon(name: IconName, schemePack: IconPack<IconName> | undefined, filled?: boolean): ResolvedIcon
  ```
- Resolution order: `schemePack`, then `ARM_PACK`, then `MATERIAL_PACK`; first pack that has the name wins; within it `filled && drawing.filled ? filled : outline`.

- [ ] **Step 1: Write the failing tests**

`icon-names.test.ts`: `ICON_NAMES` has 88 entries, is sorted, has no duplicates, every entry matches `/^[a-z0-9]+(-[a-z0-9]+)*$/`, contains `disc` and not `disc-3`; `Object.keys(materialNames).sort()` equals `[...ICON_NAMES]` (import the JSON).

`material-paths.gen.test.ts`: `buildMaterialPaths(readSvgFromNodeModules, mapping)` deep-equals `MATERIAL_PATHS` and the package's `package.json` version equals `MATERIAL_SYMBOLS_VERSION` (review focus 5); `MATERIAL_SYMBOLS_VERSION` is `'0.51.0'`; `MATERIAL_PATHS.check.outline` starts with `M378-246`; `MATERIAL_PATHS.warning.filled` is defined and `MATERIAL_PATHS.check.filled` is undefined. Also unit-test `buildMaterialPaths` with a two-entry fake `readSvg` (one `filled`, one not) and `renderModule` on that result (output contains `export const MATERIAL_PATHS`, the version string, and a `filled:` line for only one entry).

`material-pack.test.ts`: style is `{ viewBox: '0 -960 960 960', fill: 'currentColor' }` with no `stroke`; `Object.keys(MATERIAL_PACK.icons).sort()` equals `[...ICON_NAMES]`; `icons.check.outline` is `<path d="M378-246..."/>` (use `pathMarkup(MATERIAL_PATHS.check.outline)`); `icons.warning.filled` equals `pathMarkup(MATERIAL_PATHS.warning.filled!)`.

`arm-pack.test.ts`: style is the own-pack style (view box `0 0 24 24`, fill none, stroke 1.5 square miter); `Object.keys(ARM_PACK.icons).sort()` equals the 12 own names sorted; every drawing's `outline` is non-empty and contains no `<svg` and no `<text`; `icons['disc-cd'].outline` contains `DISC_LETTER_PATHS.CD`; `icons['disc-unknown'].outline` contains `stroke-dasharray="2.2 2.2"`.

`resolve-icon.test.ts`, with a fixture pack inline in the test (Material-style, overriding `check` with `<path d="M1 1"/>` and `x` with outline `<path d="M2 2"/>` and no filled):
- `resolveIcon('check', undefined)` is `{ markup: MATERIAL_PACK.icons.check.outline, style: MATERIAL_PACK.style }`;
- `resolveIcon('rip', undefined)` comes from `ARM_PACK` (markup and style);
- `resolveIcon('check', fixture)` is the fixture's markup and style;
- `resolveIcon('x', fixture, true)` is the fixture's **outline** (review focus 1);
- `resolveIcon('warning', undefined, true)` is `MATERIAL_PACK.icons.warning.filled`;
- `resolveIcon('bell', fixture)` falls through to Material.

- [ ] **Step 2: Run them to verify they fail**

Run: `npx vitest run src/lib/ui/icons`
Expected: FAIL (modules missing).

- [ ] **Step 3: Install the package and write the mapping and the generator**

```bash
cd services/ui-neu/frontend && npm install --save-dev --save-exact @material-symbols/svg-400@0.51.0
```
`material-names.json` from the spec's two tables (pack name column; `filled: true` where the Variant column says filled). `scripts/gen-material-pack.ts` extracts the `d` attribute with `/\sd="([^"]+)"/` from each SVG (the package files hold one `<path>`), writes a header comment naming the script, the package, its version and the Apache-2.0 licence, then `import type { IconName } from './icon-names';`, the version constant, and the table sorted by name. Add `src/lib/ui/icons/*.gen.ts` to `.prettierignore` (create the file if the frontend has none) so the generator's output is canonical and `npm run format` never rewrites it; ESLint still runs on it. Run `npm run gen:icons`.

- [ ] **Step 4: Convert the disc letters to paths**

`scripts/gen-disc-letters.py` (fontTools `TTFont`, `getGlyphSet()`, `SVGPathPen`): for each `(letters, font_size)` in `CD 7.4`, `DVD 6.6`, `BD 7.4`, `UHD 6.6`, `DATA 5.6`, `? 7.4`, lay the string out with the font's advance widths, scale by `font_size / unitsPerEm`, flip y, centre on x=12 (text-anchor middle), baseline y=22.6, round coordinates to 2 decimals, and write `disc-letters.gen.ts` with a header naming the script, the font file and the sizes. Font: `/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf` (metric-compatible with the board's Arial bold); take the path as the script's one argument so another machine can pass its own copy.

```bash
cd services/ui-neu/frontend && uv run --with fonttools python scripts/gen-disc-letters.py /usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf
```

The script has no unit test: it is a one-off generator like `scripts/codegen.sh`, run by hand and recorded in the generated file's header. Keep it under 60 lines and ruff-clean (pre-commit runs ruff on it).

- [ ] **Step 5: Write `material-pack.ts`, `arm-pack.ts`, `resolve-icon.ts`**

`arm-pack.ts` holds the twelve drawings from the spec's "Our own pack" code block as markup strings, with the lettered discs built by one helper `letteredDisc(letters: DiscLetters): string` = the two circles plus `<path d="${DISC_LETTER_PATHS[letters]}" fill="currentColor" stroke="none"/>`, and `disc-unknown` the dashed rim plus the `?` path. Keep the per-element overrides the board has (`stroke-linecap="butt"` on the rip arc, `stroke-linejoin="round"` on the drive body, `stroke-width="1"` on the gpu-card tabs, `fill="currentColor"` on the transcode play triangle).

- [ ] **Step 6: Run the tests, then the whole suite and lint**

Run: `npx vitest run && npm run check && npm run lint && npm run format:check`
Expected: all pass. `npm run lint` must accept the generated `.ts` files (kebab-case names; `.gen.ts` is fine).

- [ ] **Step 7: Coverage**

Run: `npx vitest run --coverage --coverage.include='src/lib/ui/icons/*.ts' --coverage.include='scripts/gen-material-pack.ts'`
Expected: 100% on every listed file. The generator's `main()` and its argv guard are marked `/* v8 ignore next */` with a comment saying they are the CLI entry, exercised by `npm run gen:icons`; `buildMaterialPaths` and `renderModule` are covered by the tests.

- [ ] **Step 8: Commit**

```bash
git add services/ui-neu/frontend/package.json services/ui-neu/frontend/package-lock.json services/ui-neu/frontend/scripts services/ui-neu/frontend/src/lib/ui/icons
git commit -m "ui: icon name list, Material Symbols default pack and our own pack"
```

---

### Task 3: Switch Glyph to the pack chain, rename disc-3, and make loader the only spinner

**Files:**
- Modify: `src/lib/components/shared/Glyph.svelte`, `src/lib/styles/utilities.css` (`.spin` gains a `prefers-reduced-motion: reduce` block that sets `animation: none`), `src/lib/components/shared/StatusBadge.svelte`, `src/lib/styles/components/badge.css` (drop `.badge-hero-spin` and its keyframes), `src/lib/styles/__tests__/blocks-registry.ts` (drop `.badge-hero-spin`), `src/lib/components/shared/StatusStrip.svelte`, `src/lib/components/files/FilesToolbar.svelte` (refresh line only), `src/lib/components/shared/SystemHealthGrouped.svelte`, `src/lib/components/settings/DriveDiagnosticsPanel.svelte` (run icon + drop `settings-page-spin`), `src/lib/components/drives/IsoSourceChip.svelte`, every other `disc-3` call site (9 in total: `grep -rn "disc-3" src`), `src/lib/setup/steps.ts`, `src/lib/components/jobs/JobTabs.svelte`, `src/lib/components/files/FileIcon.svelte` (import only, the svg stays until Task 4b), `src/lib/layout/nav.ts` (import only; the `icon` field changes in Task 4a), `eslint.config.js` (drop the `arm/no-inline-glyph` rule line), `eslint-rules/index.js`, `eslint-rules/rules.test.js` (drop the no-inline-glyph suites), tests that read `GLYPH_PATHS`
- Delete: `src/lib/ui/glyph-names.ts`, `src/lib/ui/icons/legacy-pack.ts`, `eslint-rules/no-inline-glyph.js`
- Test: `Glyph.test.ts`, `StatusBadge` tests (find with `grep -rl StatusBadge src --include=*.test.ts`), `StatusStrip` tests, `src/lib/components/drives/__tests__/DriveCard.test.ts`, `src/lib/components/music/__tests__/MusicSearch.branches.test.ts`

**Interfaces:**
- Consumes: `resolveIcon`, `IconName` (Task 2).
- Produces: `Glyph` props `name: IconName; class?: string; label?: string; filled?: boolean`. The `<svg>` has class `spin` when `name === 'loader'`. Every importer of `GlyphName` uses `IconName` from `$lib/ui/icons/icon-names`.
- Call-site renames: `disc-3` becomes `disc-image` where the icon marks an ISO file (IsoSourceChip's non-folder branch, IsoPicker file rows and any other ISO-source place) and `disc` everywhere else.
- StatusBadge hero: `HERO_ICON: Partial<Record<string, IconName>> = { created: 'loader', preparing: 'loader', ripping: 'rip', transcoding: 'transcode' }`; the hero badge renders `<Glyph name={HERO_ICON[status]} class="h-4.5 w-4.5" />` when the status is in the map (replaces the `WORKING` set, `spinning` and `badge-hero-spin`).
- Busy refresh buttons render `name={loading ? 'loader' : 'refresh'}` and pass no `spin` class. StatusStrip's `busy` tone already maps to `loader`; drop its conditional `spin` class.
- DriveDiagnosticsPanel's warning rows (`settings-page-diag-warn-icon`) render `<Glyph name="warning" filled ... />`: one of the spec's four filled places.

- [ ] **Step 1: Update the tests first**

`Glyph.test.ts`: `check` renders `svg[data-icon="check"]` with `viewBox="0 -960 960 960"`, `fill="currentColor"`, no `stroke` attribute, and a `path` whose `d` equals `MATERIAL_PATHS.check.outline`; `rip` renders view box `0 0 24 24`, `stroke-width="1.5"`, `stroke-linecap="square"`, `stroke-linejoin="miter"`; `warning` with `filled` renders `MATERIAL_PATHS.warning.filled`; `loader` has class `spin` and `check` does not.
`DriveCard.test.ts:109` asserts `pill.querySelector('svg[data-icon="circle"]')` instead of the path. `MusicSearch.branches.test.ts:171` asserts `svg.getAttribute('data-icon')` equals the glyph name. StatusBadge tests: hero `ripping` shows `svg[data-icon="rip"]`, `transcoding` shows `transcode`, `created` shows `loader` with class `spin`, `success` shows no svg. StatusStrip: busy tone renders `svg[data-icon="loader"].spin`; ok tone has no `.spin`. DriveDiagnosticsPanel: a warning row renders `svg[data-icon="warning"] path[d="${MATERIAL_PATHS.warning.filled}"]`. A `blocks-registry` test lists the CSS blocks: remove `.badge-hero-spin` from it.

- [ ] **Step 2: Run the touched test files to verify they fail**

Run: `npx vitest run src/lib/components/shared src/lib/components/drives/__tests__/DriveCard.test.ts src/lib/components/music/__tests__/MusicSearch.branches.test.ts src/lib/styles`
Expected: FAIL on the new assertions.

- [ ] **Step 3: Implement**

`Glyph.svelte` imports `resolveIcon` and `type IconName`, derives `const icon = $derived(resolveIcon(name, undefined, filled))` and `const spinClass = $derived(name === 'loader' ? 'spin' : '')`. Delete `glyph-names.ts`, `legacy-pack.ts`, `no-inline-glyph.js`; fix every import (`grep -rn "glyph-names\|GlyphName\|GLYPH_PATHS" src eslint-rules eslint.config.js`). `nav.ts` and `FileIcon.svelte` keep their inline path strings for now: replace `GLYPH_PATHS.folder` with the literal folder path `'M3 7a2 2 0 012-2h4l2 2h8a2 2 0 012 2v8a2 2 0 01-2 2H5a2 2 0 01-2-2V7z'` in both (Task 4 removes them). `rules.test.js`: the plugin now exposes only `no-banned-copy-chars`.

- [ ] **Step 4: Run everything**

Run: `npx vitest run && npm run check && npm run lint && npm run format:check && npm run test:lint-rules`
Expected: all pass. `grep -rn "disc-3\|badge-hero-spin\|settings-page-spin\|GlyphName" src eslint-rules` prints nothing.

- [ ] **Step 5: Look at the app**

Run: `cd services/ui-neu/frontend && npm run dev` and open the dashboard, Files, a job page, Settings > Drives and the first-run setup at `/setup` (the ARM_DEV_BACKEND note in `vite.config.ts` says how to point at live data; without a backend the shell still renders). Every existing Glyph now draws Material Symbols: confirm the nav, buttons and badges still align (the view box change does not alter the box size) and nothing but a `loader` moves. Fix sizing regressions in this task, not later.

- [ ] **Step 6: Coverage**

Run: `npx vitest run --coverage --coverage.include='src/lib/components/shared/Glyph.svelte' --coverage.include='src/lib/components/shared/StatusBadge.svelte' --coverage.include='src/lib/components/shared/StatusStrip.svelte' --coverage.include='src/lib/components/shared/SystemHealthGrouped.svelte' --coverage.include='src/lib/components/settings/DriveDiagnosticsPanel.svelte' --coverage.include='src/lib/components/drives/IsoSourceChip.svelte'`
Expected: 100% on each.

- [ ] **Step 7: Commit**

```bash
git add -A services/ui-neu/frontend
git commit -m "ui: Glyph resolves names through the pack chain; loader is the only spinner"
```

---

### Task 4a: Migrate the sidebar and header icons

**Files:**
- Modify: `src/lib/layout/nav.ts` (`icon: IconName`; values `home`, `bell`, `logs`, `folder`, `transcode`, `gear`, `question-circle`), `src/lib/components/layout/NavList.svelte`, `src/lib/components/layout/HeaderActions.svelte`, `src/routes/+layout.svelte`
- Test: `src/lib/layout/__tests__/nav.test.ts` (exists; extend), `src/lib/components/layout/__tests__/NavList.test.ts` (create if missing), HeaderActions tests (`grep -rl HeaderActions src --include=*.test.ts`)

**Interfaces:**
- `NavItem.icon: IconName`. `NavList` renders `<Glyph name={item.icon} class="h-5 w-5" />` (the `.nav-item svg` rule in `nav.css` is 1.25rem; the explicit class keeps Glyph's default `h-4 w-4` off). HeaderActions: `<Glyph name="sliders" />` in the FlyoutItem icon snippet, `<Glyph name="log-out" class="h-5 w-5" />` on Sign out. `+layout.svelte`: `<Glyph name="menu" class="h-6 w-6" />`.

- [ ] **Step 1: Tests**: `nav.test.ts` asserts `NAV_ITEMS.map(i => i.icon)` equals `['home','bell','logs','folder','transcode','gear','question-circle']`; `NavList` renders `svg[data-icon="home"]` for the Dashboard item and the notification badge still shows; HeaderActions renders `svg[data-icon="log-out"]` inside the Sign out button when signed in and `svg[data-icon="sliders"]` in the open settings flyout.
- [ ] **Step 2: Run them**: FAIL (icons are path strings / no `data-icon`).
- [ ] **Step 3: Implement** the four files.
- [ ] **Step 4: Verify**: `npx vitest run && npm run check && npm run lint && npm run format:check`; `grep -c "<svg" src/lib/components/layout/*.svelte src/routes/+layout.svelte` prints 0 for each.
- [ ] **Step 5: Coverage** on the four files, 100%.
- [ ] **Step 6: Commit**: `git commit -m "ui: sidebar and header icons through Glyph"`

---

### Task 4b: Migrate the Files page icons

**Files:**
- Modify: `src/lib/components/files/FileIcon.svelte`, `FileRow.svelte` (rename button), `FilesToolbar.svelte` (move, clean-up), `FileMoveDialog.svelte`, `OrphanFoldersModal.svelte`, `src/lib/styles/utilities.css` (remove `.spinner-track` / `.spinner-fill` if no caller remains; MusicResultCard uses its own classes until Task 4e)
- Test: `src/lib/components/files/__tests__/FileIcon.test.ts` (rewrite), FileRow / FilesToolbar / FileMoveDialog / OrphanFoldersModal tests (extend the existing files)

**Interfaces:**
- `FileIcon` keeps `category?: string` and renders `<Glyph name={icon.name} class="h-5 w-5 {icon.color}" />` with `ICONS: Record<string, { name: IconName; color: string }>` = directory `folder`, video `file-video`, audio `file-audio`, image `file-image`, text `file-text`, archive `file-archive`, other `file`. The colour rules become `:global(.file-icon-*)` with the usual one-line comment (the class lands on Glyph's svg).
- FileRow rename: `<Glyph name="pencil" />`. FilesToolbar: `<Glyph name="move" />` and `<Glyph name="clean-up" class="h-5 w-5" />`. Both spinners: `<Glyph name="loader" class="mr-2 h-5 w-5" />`.

- [ ] **Step 1: Tests**: `FileIcon.test.ts` `it.each` maps category to `data-icon` and colour class (`['video','file-video','file-icon-video']`, ..., `['something_else','file','file-icon-other']`); FileRow test finds `svg[data-icon="pencil"]` in the Rename button; FilesToolbar test finds `move` with a selection and `clean-up` for an admin; FileMoveDialog and OrphanFoldersModal loading states render `svg[data-icon="loader"].spin`.
- [ ] **Step 2: Run them**: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Verify**: suite, check, lint, format; `grep -c "<svg" src/lib/components/files/*.svelte` is 0 everywhere.
- [ ] **Step 5: Coverage** on the five components, 100%.
- [ ] **Step 6: Commit**: `git commit -m "ui: Files page icons through Glyph"`

---

### Task 4c: Migrate the dashboard icons and the poster placeholder

**Files:**
- Modify: `src/lib/components/dashboard/CountdownTimer.svelte`, `TranscodeCard.svelte`, `EmptyDashboardPanel.svelte`, `src/lib/components/shared/PosterImage.svelte`, `src/lib/match/poster.ts`
- Delete: `static/img/poster-placeholder.svg`
- Test: CountdownTimer, TranscodeCard, EmptyDashboardPanel, PosterImage tests (extend), `src/lib/match/__tests__/poster.test.ts` and `poster.job-poster.test.ts` (update)

**Interfaces:**
- CountdownTimer: `<Glyph name="play" class="h-3.5 w-3.5" filled />` when paused, `<Glyph name="pause" class="h-3.5 w-3.5" filled />` otherwise.
- TranscodeCard: both error marks become `<Glyph name="error-circle" filled />` (sizes `h-4 w-4` and `h-3.5 w-3.5 shrink-0` as today).
- EmptyDashboardPanel: `<Glyph name="disc" class="empty-dashboard-icon mx-auto" />`; its sizing rule becomes `:global(.empty-dashboard-icon)` with a comment. PosterImage fallback: `<Glyph name="disc" class="h-2/5 w-2/5" />`.
- `poster.ts`: `POSTER_PLACEHOLDER` and the `!url` branch of `posterSrc` go; `posterSrc(url: string): string`. PosterImage only calls it in the non-fallback branch, where `url` is truthy: pass `url ?? ''` or narrow with a `$derived`. The placeholder SVG was only reachable through that branch, so it is deleted.

- [ ] **Step 1: Tests**: CountdownTimer paused renders `svg[data-icon="play"]` and running renders `pause`; TranscodeCard with `last_error` renders two `svg[data-icon="error-circle"]` when expanded and one when collapsed (follow the component's existing test setup); EmptyDashboardPanel renders `svg[data-icon="disc"].empty-dashboard-icon`; PosterImage with `url: null` renders `svg[data-icon="disc"]` inside `[data-poster]`; `poster.test.ts` drops the placeholder cases and asserts `posterSrc` passes a URL through (keep whatever other behaviour the function has; read it first).
- [ ] **Step 2: Run them**: FAIL.
- [ ] **Step 3: Implement**, delete the SVG, and run `grep -rn "poster-placeholder\|POSTER_PLACEHOLDER" src static` to confirm nothing is left.
- [ ] **Step 4: Verify**: suite, check, lint, format; no `<svg` in the four components.
- [ ] **Step 5: Coverage** on the four components and `poster.ts`, 100%.
- [ ] **Step 6: Commit**: `git commit -m "ui: dashboard icons and poster fallback through Glyph"`

---

### Task 4d: Migrate the job table search buttons and the episodes warning

**Files:**
- Modify: `src/lib/components/jobs/SeriesTitlesTable.svelte`, `src/lib/components/jobs/TitleGroupTable.svelte`, `src/lib/components/jobs/facts/EpisodesFact.svelte`
- Test: their existing tests (extend)

**Interfaces:**
- EpisodesFact's `guess` state: `<Glyph name="warning" filled class="h-3 w-3 disc-review-widget-attention" />` immediately before the "Episodes placed, a guess" span (the spec's inline warning triangle beside text; the span's amber class colours the icon through `currentColor`, so no new CSS).

- [ ] **Step 1: Tests**: the search toggle button in each table contains `svg[data-icon="search"]`; EpisodesFact in the `guess` state renders `svg[data-icon="warning"]` whose path `d` is `MATERIAL_PATHS.warning.filled`, and the `matched` state renders no svg.
- [ ] **Step 2: Run**: FAIL.
- [ ] **Step 3: Implement**: `<Glyph name="search" class="h-3.5 w-3.5" />` in both tables; the warning in EpisodesFact. If `disc-review-widget-attention` is a scoped class in EpisodesFact, it needs the `:global(...)` form with the usual comment; if it comes from a shared block CSS file, use it as is.
- [ ] **Step 4: Verify** suite, check, lint, format; no `<svg` in `src/lib/components/jobs`.
- [ ] **Step 5: Coverage** on the three components, 100%.
- [ ] **Step 6: Commit**: `git commit -m "ui: job table search buttons and the episodes warning through Glyph"`

---

### Task 4e: Migrate notifications, the chip picker and the music spinner

**Files:**
- Modify: `src/lib/components/notifications/ChannelRow.svelte`, `src/lib/components/handbrake/ChipPicker.svelte`, `src/lib/components/music/music-search/MusicResultCard.svelte` (spinner and its `music-search-spinner*` styles)
- Test: ChannelRow, ChipPicker, MusicResultCard tests (extend)

**Interfaces:**
- ChannelRow: `<Glyph name="send" class="h-3.5 w-3.5" />` and `<Glyph name="pencil" class="h-3.5 w-3.5" />` (lucide `size={14}` is 3.5 Tailwind units); the `lucide-svelte` import goes.
- ChipPicker remove button: `<Glyph name="x" class="h-3 w-3" />` instead of the letter x; keep `aria-label`.
- MusicResultCard loading: `<Glyph name="loader" class="mr-1.5 h-3.5 w-3.5" />`; delete the spinner track/arc styles.

- [ ] **Step 1: Tests**: ChannelRow renders `svg[data-icon="send"]` in the Send test button and `pencil` in Edit; ChipPicker's remove button contains `svg[data-icon="x"]` and no text `x`; MusicResultCard's loading face renders `svg[data-icon="loader"]`.
- [ ] **Step 2: Run**: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Verify** suite, check, lint, format; `grep -rn "lucide" src` lists only `VideoTypeIcon.svelte` (Task 4f removes it).
- [ ] **Step 5: Coverage** on the three components, 100%.
- [ ] **Step 6: Commit**: `git commit -m "ui: notification, chip and music icons through Glyph"`

---

### Task 4f: Media type and disc type icons

**Files:**
- Modify: `src/lib/jobs/type.ts` (`VideoTypeConfig.icon: IconName`; values `type-movie`, `type-tv`, `type-music`, `type-data`, `disc`, `disc`), `src/lib/components/dashboard/JobRow.svelte` (renders `<Glyph name={typeConfig.icon} class="h-4 w-4 shrink-0 job-row-type-icon" />`), `src/lib/components/shared/DiscTypeIcon.svelte`
- Delete: `src/lib/components/shared/VideoTypeIcon.svelte`, `src/lib/components/shared/__tests__/VideoTypeIcon.test.ts`, `static/img/disc-dvd.svg`, `disc-bluray.svg`, `disc-bluray4k.svg`, `disc-music.svg`, `disc-data.svg`, `disc-unknown.svg`
- Test: `src/lib/jobs/__tests__/type.test.ts` (extend), JobRow tests, `src/lib/components/shared/__tests__/DiscTypeIcon.test.ts` (rewrite), `src/lib/components/dashboard/active-job-row/__tests__/ActiveJobRowDetails.test.ts:62`

**Interfaces:**
- `DiscTypeIcon` props unchanged: `disctype: string | null | undefined; size?: string` (default `'h-6 w-6'`); `decorative?: boolean`. Rendering:
  - `DISC_ICON: Record<string, { name: IconName; label: string }>` = dvd `disc-dvd` "DVD", bluray `disc-bd` "Blu-ray", bluray4k `disc-uhd` "4K UHD", music `disc-cd` "CD", data `disc-data` "Data"; anything else `disc-unknown` "Unknown".
  - `decorative` (the label is written beside it, at 12 to 16px today): `<Glyph name="disc" class="{size} inline-block" />` (aria-hidden by Glyph).
  - standalone: `<Glyph name={entry.name} class="{size} inline-block" label={entry.label} />`.

- [ ] **Step 1: Tests**: `type.test.ts` asserts `getVideoTypeConfig('movie').icon` is `type-movie`, `series` is `type-tv`, `music` `type-music`, `data` `type-data`, unknown video disc and plain fallback `disc`. JobRow renders `svg[data-icon="type-tv"]` for a series job. `DiscTypeIcon.test.ts`: `it.each` of `['dvd','disc-dvd','DVD']`, `['bluray','disc-bd','Blu-ray']`, `['bluray4k','disc-uhd','4K UHD']`, `['music','disc-cd','CD']`, `['data','disc-data','Data']`, `['laserdisc','disc-unknown','Unknown']` renders `svg[data-icon=...]` with `role="img"` and that `aria-label`; `null` renders `disc-unknown` (review focus 3); decorative `bluray` renders `svg[data-icon="disc"][aria-hidden="true"]` with no `aria-label`; default size classes `h-6 w-6`; custom size applied. `ActiveJobRowDetails.test.ts:62` asserts `cell.querySelector('svg[data-icon="disc"]')` is not null (the cell writes the label beside a decorative icon).
- [ ] **Step 2: Run**: FAIL.
- [ ] **Step 3: Implement**, delete the files, `grep -rn "img/disc-\|VideoTypeIcon\|lucide" src static` prints nothing.
- [ ] **Step 4: Verify** suite, check, lint, format.
- [ ] **Step 5: Coverage** on `type.ts`, `JobRow.svelte`, `DiscTypeIcon.svelte`, 100%.
- [ ] **Step 6: Commit**: `git commit -m "ui: media and disc type icons through Glyph; drop the disc SVGs"`

---

### Task 5: Remove lucide-svelte and ban inline SVG

**Files:**
- Modify: `package.json` / `package-lock.json` (`npm uninstall lucide-svelte`), `eslint.config.js`, `eslint-rules/index.js`, `eslint-rules/rules.test.js`, `src/lib/styles/utilities.css` (spinner classes, if still present)
- Create: `eslint-rules/no-inline-svg.js`

**Interfaces:**
- `no-inline-svg`: reports every `SvelteElement` named `svg`, message `Icons are drawn by Glyph: use <Glyph name="..." /> (BrandMark for a filled brand mark).` Option `{ allow: string[] }` of file basenames; the config passes `['Glyph.svelte', 'BrandMark.svelte']`. Exported helper `isAllowed(filename: string, allow: string[]): boolean`.
- `eslint.config.js`: delete `LUCIDE_WITH_GLYPH` and `lucideGlyphImports`; both `no-restricted-imports` blocks get `paths: [{ name: 'lucide-svelte', message: 'Icons are drawn by Glyph.' }]`; the `arm` block runs `'arm/no-inline-svg': ['error', { allow: ['Glyph.svelte', 'BrandMark.svelte'] }]` on `src/**/*.svelte`.

- [ ] **Step 1: Tests** in `rules.test.js`: plugin exposes `['no-banned-copy-chars', 'no-inline-svg']`; RuleTester valid: an `<svg>` in a file named `Glyph.svelte` (`filename` option), a `<Glyph name="x" />`; invalid: `<svg viewBox="0 0 24 24"></svg>` in `Foo.svelte` reports once; `isAllowed('/x/Glyph.svelte', ['Glyph.svelte'])` true, `isAllowed('/x/Foo.svelte', ...)` false.
- [ ] **Step 2: Run**: `npm run test:lint-rules`: FAIL.
- [ ] **Step 3: Implement**, `npm uninstall lucide-svelte`, drop dead spinner CSS.
- [ ] **Step 4: Verify**: `npm run test:lint-rules && npm run lint && npx vitest run && npm run check && npm run format:check`; `grep -rn "lucide" package.json src eslint.config.js` prints nothing; `grep -rln "<svg" src | grep -v "Glyph.svelte\|BrandMark.svelte"` prints nothing.
- [ ] **Step 5: Commit**: `git commit -m "ui: drop lucide-svelte; lint bans inline svg outside Glyph and BrandMark"`

---

### Task 6: A scheme names its icon pack

**Files:**
- Create: `src/lib/ui/icons/icon-packs.ts`, `src/lib/stores/icon-pack.ts`, `src/lib/ui/icons/__fixtures__/test-pack.ts`
- Modify: `src/lib/themes/builtin-schemes.ts` (`ColorScheme.iconPack?: string` with a doc comment: the id of a registered icon pack; unset or unknown means the default), `src/lib/api/themes.ts` (`ThemeMeta.iconPack?: string`), `src/lib/stores/color-scheme.ts` (`mergeThemes` copies `iconPack: t.iconPack`; `applyScheme` calls `schemeIconPack.set(lookupIconPack(scheme.iconPack))`), `src/lib/components/shared/Glyph.svelte` (`resolveIcon(name, $schemeIconPack, filled)`)
- Test: `src/lib/ui/icons/__tests__/icon-packs.test.ts`, `src/lib/stores/__tests__/icon-pack.test.ts`, `src/lib/stores/__tests__/color-scheme.test.ts` (extend), `src/lib/components/shared/__tests__/Glyph.scheme-pack.test.ts`

**Interfaces:**
```ts
// icon-packs.ts
/** Packs a scheme may name through ColorScheme.iconPack, by id. Our own pack and the Material default are always in the chain and are not listed here. */
export const ICON_PACKS: Readonly<Record<string, IconPack<IconName>>> = {};
export function lookupIconPack(id: string | undefined): IconPack<IconName> | undefined;   // ICON_PACKS[id] or undefined
// stores/icon-pack.ts
export const schemeIconPack = writable<IconPack<IconName> | undefined>(undefined);
// __fixtures__/test-pack.ts
export const TEST_PACK: IconPack<IconName>;   // id 'test', Material style, icons: check -> '<path d="M1 1"/>', x -> '<path d="M2 2"/>'
```
The user theme JSON passes through the backend unchanged (`theme_service.py` keeps every field), so a user scheme carries `iconPack` with no backend change.

- [ ] **Step 1: Tests**: `lookupIconPack(undefined)` and `lookupIconPack('nope')` are `undefined` (review focus 2). Store test: default value `undefined`. `color-scheme.test.ts`: after `applyScheme` of a scheme with `iconPack: 'nope'` the store holds `undefined`; `mergeThemes` output carries `iconPack` from an API theme (reach `mergeThemes` through `loadThemesFromApi` with a mocked `fetchThemes`, as the file's existing tests do). `Glyph.scheme-pack.test.ts`: with `schemeIconPack.set(TEST_PACK)`, `check` renders `path[d="M1 1"]` and `bell` renders `MATERIAL_PATHS.bell.outline`; with `schemeIconPack.set(undefined)` the `container.innerHTML` for `check` equals the innerHTML rendered with `schemeIconPack.set({ id: 'empty', style: MATERIAL_PACK.style, icons: {} })` ("a scheme with no pack renders exactly as the default").
- [ ] **Step 2: Run**: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Verify** suite, check, lint, format.
- [ ] **Step 5: Coverage** on `icon-packs.ts`, `stores/icon-pack.ts`, `color-scheme.ts`, `Glyph.svelte`, 100%.
- [ ] **Step 6: Commit**: `git commit -m "ui: a colour scheme can name an icon pack"`

---

### Task 7: Documentation, visual snapshots and final checks

**Files:**
- Modify: `static/style-guide.html` (Iconography paragraph), `docs/developers/ui/ui-neu-style-guide.md` (§ Iconography), `docs/developers/ui/ui-neu-theming.md` (a short "Icon pack" subsection under § 1: the `iconPack` field, the fallback chain, where packs are registered), `tests/visual/__screenshots__/**` (regenerated)

- [ ] **Step 1: Write the docs.** Style guide (HTML and Markdown) say: icons go through `Glyph` by a name from `ui/icons/icon-names.ts`; names describe meaning in ARM (prefix families `type-`, `file-`, `disc-`); a name resolves scheme pack, then our pack (`ui/icons/arm-pack.ts`), then Material Symbols (`ui/icons/material-pack.ts`, generated by `npm run gen:icons` from `material-names.json`); how to add a name (add it to `ICON_NAMES`, map it in `material-names.json`, run `npm run gen:icons`, draw it in `arm-pack.ts` only when Material has no fit); how to add a pack (a module exporting an `IconPack`, registered in `ICON_PACKS`); outline by default, `filled` in the four named places; only `loader` spins; the lint bans `<svg` outside `Glyph` and `BrandMark`. Theming doc: a scheme's `iconPack` names a registered pack id; unknown or unset means the default chain; user theme JSON may carry the field. Run the humanizer skill over the Markdown before committing (repo memory `feedback_humanizer_outward_text`).
- [ ] **Step 2: Regenerate the visual snapshots** if the Playwright suite runs on this machine: `npm run test:visual:update`, then `npm run test:visual`. If it needs a browser install, `npx playwright install chromium` first. If the suite cannot run here, say so in the PR body instead of guessing.
- [ ] **Step 3: Whole-tree checks**

Run from the repo root: `uv run pre-commit run --all-files` and from the frontend `npm run check && npx vitest run && npm run lint && npm run format:check && npm run test:lint-rules && npm run build`.
Expected: all pass. After `npm run build`, `grep -o "M378-246" build/_app/immutable/**/*.js | head -1` finds the check path once and `ls build/_app/immutable/chunks | xargs -I{} sh -c 'grep -c "0 -960 960 960" build/_app/immutable/chunks/{} || true' | sort -u` shows the view box only in the Glyph chunk (the bundle carries the table, not the package).

- [ ] **Step 4: Commit**: `git commit -m "docs(ui): icon names, packs and the scheme icon-pack field"`

- [ ] **Step 5: Hand back.** Report the branch, the commits, the acceptance checks from the spec with their result, and the two things the owner must look at by eye: the screens against the canvas boards ("Icons: Material Symbols", "Icons: our own set"), and the lettered discs' rendering (Liberation Sans Bold stood in for Arial).
