# ui-neu Style Guide

The reference for styling the SvelteKit frontend (`services/ui-neu/frontend`).
It covers where every visual decision belongs, the token set, the block
vocabulary, and the rules the style lint enforces in CI. Theme authors should
read this first, then [ui-neu-theming.md](./ui-neu-theming.md) for the
scheme-authoring contract.

A rendered, interactive version of this guide - live token swatches and
working block specimens - is served by every deployment at
[`/style-guide.html`](../../../services/ui-neu/frontend/static/style-guide.html).

The one-sentence version: **tokens are the only raw values, blocks are the
shared looks, components scope what is genuinely local, and markup carries
layout only.**

## 1. Architecture

Styling lives in four places, in order of preference:

| layer | where | what belongs there |
|---|---|---|
| tokens | `src/lib/styles/tokens.css` | every colour, radius, shadow and motion value; nothing else may hold a literal |
| blocks | `src/lib/styles/components/*.css` | a look shared by 2+ components (a button, a panel, a badge) |
| layout helpers / utilities | `src/lib/styles/{layout,utilities}.css` | arrangement (`stack`, `cluster`, `grid-2`) and a handful of behaviours (`tabular`, `spin`, `sr-only` companions) |
| component-scoped `<style>` | the `.svelte` file | what only that component needs: its grid template, a one-off metric, a delta on top of a block |

Inline markup classes are for **layout only** (flex/grid/gap/spacing/sizing;
section 8 has the exact list). Colour, type, borders, radius, shadows and
effects never appear inline.

### Cascade order (load-bearing, memorise it)

Tailwind's `utilities` layer > our `components` layer, and **Svelte scoped
styles compile unlayered, so they beat both** regardless of specificity.
Consequences:

- A scoped rule overrides a block with no `!important`, ever. `!important`
  is banned outright.
- To override a block *per instance*, set a custom property in the template
  (`style:--jt-accent={...}`) and read it in a scoped rule
  (`.job-card { border-left-color: var(--jt-accent) }`). This is the JobCard
  precedent; use it instead of specificity games.
- A scheme's `tokens` map is written as **inline style on `<html>`** and
  beats every stylesheet. A theme sheet cannot out-cascade its own token map.
- `table`, `table-row`, `table-cell` are also Tailwind display utilities;
  responsive-prefixed forms (`lg:table-cell`) are banned because the
  utilities layer silently beats the table block. Rules that must outrank a
  Tailwind utility go in `@layer utilities` (see `responsive-table`).

## 2. Tokens

Everything below lives in `tokens.css`. Primitives (`--color-p-*`) are
private to that file; reference the semantic roles only. Every colour role
flips in `.dark {}` — never write a `.dark` override in a component; use the
token and it flips for free.

### Surfaces and borders

| token | light | dark | use |
|---|---|---|---|
| `--color-page` | blue-tinted `rgb(232,240,255)` | `rgb(13,16,28)` | the body ground |
| `--color-surface` | `rgb(241,247,255)` | `rgb(22,28,45)` | panels, cards |
| `--color-surface-raised` | white | `rgb(30,37,58)` | flyouts, popovers, anything floating |
| `--color-backdrop` | black/50% | black/60% | modal and slide-over scrims |
| `--color-border` | primary @ 18% | primary @ 22% | the default hairline |
| `--color-border-strong` | primary @ 30% | primary @ 38% | floating panels, emphasised dividers, button borders |
| `--color-border-field` | primary @ 78% over raised | link colour @ 63% over raised | the boundary of a text field, select or text area (3:1) |

### Text (exactly four roles)

`--color-text` (gray-900/100), `--color-text-secondary` (700/300),
`--color-text-muted` (600/400), `--color-text-faint` (`rgb(102,109,123)` /
`rgb(138,145,158)`). Every step is 4.5:1 or better on the page, the surface
and the raised surface in both modes; the two faint values are the lightest
greys that are. If a fifth shade feels needed, the answer is one of these
four.

### Primary family

`--color-primary`, `--color-primary-hover`, `--color-on-primary` (text on a
primary fill), `--color-primary-text` (primary-coloured text on a plain
surface: blue-700 light / blue-400 dark), and the tint ladder
`--color-primary-tint-1/2/3` (5/10/20% mixes) for hover washes, selected
rows, and tinted fills. Tints are mixes of `--color-primary`, so they
re-tint automatically under every scheme.

### Tones (danger / warning / success / info)

Each tone is four tokens: `--color-<tone>` (the solid fill, also bars,
toggles and borders), `--color-<tone>-soft` (the tinted background),
`--color-on-<tone>-soft` (text on that background) and `--color-<tone>-text`
(tone-coloured text on a plain surface). A `color:` rule never reads the
fill: the fill is tuned for the text that sits on it, and a scheme whose
fills are bright gives the text token a dark light-mode shade
(`fill-as-text.test.ts` holds the line). Text on a solid tone fill (a
success button, a tone bar) reads that tone's own
`--color-on-<tone>` (`tone-fill-text.test.ts` pairs them): in Default,
danger and info carry white and warning and success carry black, because
white is 2.0:1 on amber-500 and 3.3:1 on green-600; in dark mode every
400 fill takes black. The four default to `--color-on-tone`, so a scheme
whose tone fills are all bright sets that one token dark. Info aliases the
primary family; `--color-info-text` is `--color-primary-text`.

Dark solids are the Tailwind -400 row (danger `rgb(248,113,113)`, success
`rgb(74,222,128)`, warning `rgb(251,191,36)`).

A tone badge (`badge-danger`, `-warning`, `-success`, `-info`) is the soft
fill under the on-soft text with a 1px inset edge of that text at 35%, so
the pale fill keeps a boundary on a light card. Okabe-Ito paints them
solid (its sheet), as every mark there is.

The twenty literal names: `--color-danger`, `--color-danger-soft`,
`--color-on-danger-soft`, `--color-danger-text`, `--color-on-danger`;
`--color-warning`, `--color-warning-soft`, `--color-on-warning-soft`,
`--color-warning-text`, `--color-on-warning`; `--color-success`,
`--color-success-soft`, `--color-on-success-soft`, `--color-success-text`,
`--color-on-success`; `--color-info`, `--color-info-soft`,
`--color-on-info-soft`, `--color-info-text`, `--color-on-info`.

### Status scale (the job/drive state machine)

`--color-status-{ripping,transcoding,finishing,waiting,scanning,success,error}`
(waiting is yellow-400, `rgb(250, 204, 21)`). Deep shades for solid fills
under white text: `--color-status-deep-{identifying,waiting,active,processing,success,error}`.
Text on a bright status fill (the drive strip, the dashboard rail) is
`--color-on-status`, black by default: the seven fills are bright, and black
is 4.9:1 or better on every one where white is 1.9 to 4.2. Text on a deep
shade is `--color-on-status-deep`, white by default; a scheme whose deep
shades are its bright fills (Okabe-Ito) sets it black. Each status also has
two text roles of its own. `--color-status-<name>-text` is the small status
pill's text (`badge-status`), laid on the status colour at
`--badge-status-tint` (14% light, 22% dark) over the surface: the hue's 800
shade in light, its 300 in dark, so the pill reads at 4.5:1 on every surface.
`--color-on-status-<name>` is the text on the job page rail's solid tile for
that status: `rgb(17, 24, 39)` on the four bright fills (`-scanning`,
`-finishing`, `-waiting`, `-success`), and `--color-on-status-deep` on the
three whose tile takes the deep shade (`--color-on-status-ripping` on
`status-deep-active`, `--color-on-status-transcoding` on
`status-deep-processing`, `--color-on-status-error` on `status-deep-error`).
These colour **state indicators**: dots, progress fills, status badges.
Schemes are free to redefine them wholesale (winamp maps them all onto its
LED palette), so never use them for ordinary text; the header counts read
secondary text for that reason.

### Tags (session and job type pills)

`--color-tag-{movie,tv,music,iso,data,video}` fill a type pill and
`--color-on-tag-{movie,tv,music,iso,data,video}` colour its text (`MediaPill`, the
job type pill from `jobs/type.ts`). The defaults are the tone and accent
pairings the pills had before: movie on info-soft, tv on a 30% accent-3 mix,
music on success-soft, iso and data on warning-soft, video (an unclassified
video disc) on a 30% accent-4 mix. The text on the two accent tints is the
accent's text role, `--color-accent-3-text` for tv and `--color-accent-4-text`
for video: violet-900 / violet-200 and cyan-900 / cyan-200, measured on the
tint, not the surface (the accents themselves are 2.8:1 and 1.7:1 there).
Every media type tag (Movie, Series, Music, Data, Video, Disc) carries a 1px
inset edge of its own text at 40%, `box-shadow: inset 0 0 0 1px
color-mix(in srgb, currentColor 40%, transparent)`, so a pale tag keeps a
boundary on a light card. A scheme that gives its media types their own
colours sets these twelve.

### Accents, frame, and the rest

- `--color-accent-1..4` (amber/blue/violet/cyan): fixed identity colours for
  disc-type icons and glyph tiles. They are fills, never text
  (`fill-as-text.test.ts`).
- `--color-frame-accent` / `--color-on-frame-accent`: the section-frame bar
  (per-instance override via `--frame-accent`).
- The log terminal (LogView and the raw metadata tree) reads its own roles,
  mode-aware: `--color-terminal-bg` / `--color-terminal-ink` (the raised
  surface and the body text in light mode; in dark mode
  `--color-terminal-base` tinted 8% by primary, under `rgb(226, 228, 233)`),
  `--color-terminal-dim` (timestamps, counters, empty states, the JSON
  punctuation), `--color-terminal-placeholder` (the filter placeholder and
  field icons), `--color-terminal-field` (the search field),
  `--color-terminal-warning` / `--color-terminal-danger` /
  `--color-terminal-success` / `--color-terminal-link` (the lines'
  tones, the JSON key, string and number, the live mark and the title bar
  links: the tone text roles in light, the tone mixed towards the ink in
  dark), `--color-terminal-selected` / `--color-on-terminal-selected` (a
  chosen filter chip) and `--color-terminal-tag-{backend,ripper,transcode}` /
  `--color-on-terminal-tag-{backend,ripper,transcode}` (the source chips).
  No text in the panel sits below the dim role; opacity mixes stay for
  fills, rules and borders only. The log viewer itself tags each line's
  level in a fixed column (DEBUG, INFO, WARN, ERROR, CRIT) in the line's
  tone, opens the log and every change of day with a dated divider, folds
  adjacent repeats (same source, level and message) into the first line
  with a count pill ("x9", a button) and the last repeat's time, and
  labels its filter groups Source and Level.
- Radius scale on the `--radius` (8px) base: `--radius-sm` 2px,
  `--radius-md` 6px, `--radius-lg` 8px, `--radius-xl` 12px,
  `--radius-2xl` 16px. There is deliberately no 4px step.
- `--shadow-1/2`, `--motion-fast` / `--motion-base` + `--ease`,
  `--control-h` (36px) / `--control-h-sm` (28px),
  `--eyebrow-size` (11px) / `--eyebrow-tracking` (0.12em),
  `--font-display`, `--font-mono`, `--animate-indeterminate`.

### The type scale

Nine sizes are in deliberate use; pick from this table rather than
inventing a tenth. Line heights pair as unitless calc ratios (section 9).

| size | ratio | used for |
|---|---|---|
| 0.625rem (10px) | -- | `badge-sm` uppercase tags |
| 11px | -- | the eyebrow (`--eyebrow-size`, 0.12em tracking): panel titles, table headers, stat labels |
| 0.72rem | 1.6 | `code-block` |
| 0.75rem (12px) | `calc(1 / 0.75)` | the small role: meta rows, hints, badges, chips, `field-help/-error` |
| 0.875rem (14px) | `calc(1.25 / 0.875)` | the body role: controls, buttons, nav, cell text, `field-label` |
| 1rem | -- | `glyph-lg` marks |
| 1.125rem (18px) | -- | `modal-title` |
| 1.5rem (24px) | `calc(2 / 1.5)` | `page-title`, `stat-value` |

Two roles carry almost everything: 12px small and 14px body. A new size is
a design decision, not a convenience.

### Token rules

1. No literal colours (`rgb()`, `hsl()`, hex, named — `white` included)
   outside `tokens.css` and theme sheets. `color-mix()` **against a token**
   is fine.
2. The set is closed. A missing exact match is a **named collapse onto the
   nearest role**, recorded in the PR — not a new token.
3. Radius, shadow and motion values come from tokens too, not just colours.

## 3. Naming

BEM-lite, kebab-case:

- **block**: `card`, `panel`, `btn`, `table`
- **element**: `block-element` — `card-header`, `panel-title`, `toggle-thumb`
- **modifier**: `block-modifier` — `btn-primary`, `alert-lg`, `tabs-pills`;
  tone modifiers are the bare tone name (`chip-danger`, never
  `chip-tone-danger`)
- every part of a block starts with the block's name; family members align
  (`table`, `table-header`, `table-row`, `table-cell`)
- **state is never a class.** Use `aria-*` (`[aria-selected="true"]`,
  `[aria-pressed]`, `[aria-checked]`, `[aria-expanded]`, `[aria-invalid]`),
  `data-*` (`[data-active]`, `[data-status]`, `[data-selected]`,
  `[data-busy]`, `[data-indeterminate]`), or pseudo-classes (`:disabled`,
  `:hover`, `:focus-visible`)
- component-scoped classes are prefixed with the component's own name
  (`session-builder-*`, `job-card-*`) and are **private**: themes and other
  components never reference them

## 4. Block vocabulary

One file per block in `src/lib/styles/components/`; each file's header
comment is the block's contract (name, elements, modifiers, state). Summary:

| block | elements | modifiers | state |
|---|---|---|---|
| `alert` | alert-icon, alert-content, alert-title, alert-body | -info (default), -warning, -danger, -success, -lg | |
| `badge` | | -status, -danger, -warning, -success, -info, -sm, -imdb | [data-status] |
| `banner` | banner-block, banner-body, banner-headline, banner-detail, banner-actions | -warning, -info, -danger | role="region" is labelled by the headline; always through `<Banner tone="..." icon="..." headline="...">` |
| `btn` | .chevron child | -primary, -success, -danger, -warning, -ghost, -link, -icon, -sm | :disabled, [aria-pressed] (pressed fill, 2px inset ring, a tick), [data-busy], [aria-expanded] |
| `card` | -header, -title, -body, -footer, -accent | -status | [data-status], [data-selected] |
| `chip` | | -danger, -warning, -success, -info, -sm | [aria-pressed], [data-selected] |
| `code-block` | | -scroll, -terminal (the log terminal's panel: light in light mode, the dark well in dark; sets `--code-key/-string/-number/-punct` from the terminal link, success, warning and dim roles) | |
| `docs-prose` | docs-alert, docs-table-scroll | | |
| `field` | -label, -help, -error, -control | -row | [aria-invalid], :disabled, :focus-visible |
| `flyout` | -item, -divider | | [data-placement] |
| `glyph` | | -sm, -md, -lg; -danger, -warning, -success, -info | [data-glyph] |
| `list-panel` | -header, -title, -count, -body | | |
| `list-row` | -lead, -main, -meta, -actions | -compact | [data-active], [data-disabled], [aria-expanded] |
| `modal` | -backdrop, -panel, -title, -body, -actions | -wide | |
| `nav` | -item, -badge, -logo | | [data-active] |
| `panel` | -title, -hint, -actions, -body, -section | -compact | [aria-expanded] on a button title |
| `progress` | -track, -fill (+ keep the `data-progress-*` attrs: theme hooks) | -sm | [data-indeterminate], [data-status], [data-bar] (the usage bars: `usageBarColor` warns from 85 percent and is danger from 95; `storageBarColor` reads free space, warning under 250 GB, danger under 50) |
| `section-frame` | -bar-top, -bar-bottom, -sidebar, -body | | per-instance `--frame-accent` |
| `skeleton` | | -text, -block, -card | |
| `slide-over` | -panel, -header | | |
| `stat` | -label, -value | -danger, -warning, -success, -info, -muted | |
| `status-dot` | | | [data-status] |
| `table` | -header, -row, -cell, -sort | -compact, -right, -cell-wrap, responsive-table | |
| `tabs` | -tab, -tab-icon; tab-frame (the card around a folder strip and its panel), tab-panel (the area under the strip) | -pills, -folder | [aria-selected] |
| `text` helpers | eyebrow, mono, kbd | | |
| `toast` | -title, -body | -info, -danger, -warning, -success | |
| `toggle` | -thumb | -sm, -lg | [aria-checked], :disabled; the off track is `--color-toggle-off` |
| `fact-columns` | -poster, -poster-empty, -groups, -group, -row, -empty | | [data-disc-type] |
| `now-panel` | -item, -label, -value, -note | | [data-tone] |
| `tooltip` | anchor: has-tooltip (with the `whenCutOff` action for text that may be cut off) | -above | :hover, :focus-within, [data-tooltip-off] |

Notes with teeth:

- `tooltip` repeats text the anchor already holds, so it carries
  `aria-hidden="true"` and no `aria-describedby`. It sits flush against the
  anchor and takes the pointer (hoverable), Escape hides it (`whenCutOff` in
  `lib/ui/when-cut-off.ts`). Hidden, it is `display: none`, so it never
  gives a scrolling table something to scroll to. `whenCutOff` adds the
  tooltip only while the anchor's `.truncate` text (a block box) is cut off;
  pass the text as its parameter so a new title is measured again.

- `.mono` is **size-neutral** (family + tabular-nums only); size comes from
  context.
- `field-control` is the **full-size** form control (`--control-h` floor,
  0.5rem vertical padding, tinted fill). A compact filter-bar control keeps
  the class and restates its own metrics in a scoped rule — the SessionsHub
  precedent. The tinted fill is correct for most call sites; a genuinely
  white original overrides to `--color-surface-raised` in scope.
- `progress-track` clips (`overflow: hidden`) to keep a rounded fill inside
  a rounded track; a theme whose decoration hangs outside opts out in its
  own sheet.
- A block earns its place by recurring across components. A look used once
  is a scoped style; promote it only when the second consumer appears.

## 5. Interaction, elevation, icons and structure

### Interaction states

- **Focus**: one global ring for everything - `:focus-visible { outline:
  2px solid var(--color-primary); outline-offset: 2px }` in `base.css`.
  Never remove it, never add a second style.
- **Hover** climbs the tint ladder: transparent -> `tint-1` (rows, ghost
  buttons) -> `tint-2` (selected/active). Filled controls darken to
  `--color-primary-hover`.
- **Buttons** are soft fills with no border, on their own tokens so a
  scheme can retune them and the contrast test can read every label:
  `--color-btn-fill` / `--color-btn-fill-hover` under `--color-btn-label`
  (the default button: primary at 12% light, 20% dark, under the link
  colour), `--color-btn-ghost-fill` / `--color-btn-ghost-fill-hover` under
  body text (ghost and icon buttons: text at 9% light, 14% dark),
  `--color-btn-pressed-fill` under `--color-btn-pressed-label` (a pressed
  control: primary at 30% light, 42% dark), `--color-btn-warning-fill` and
  `--color-btn-danger-fill` under the tone's on-soft text (warning at 18%,
  danger at 14%), and `--color-btn-success` / `--color-btn-success-hover`
  under `--color-on-btn-success` (a solid green, `rgb(0, 136, 51)` with white
  in light; the success green with near-black in dark).
- **Disabled** is a quiet box: `--color-disabled-fill` (text at 5% over the
  raised surface), a muted label, no border and no colour of its own, and a
  12px hatched band at the leading edge (`--disabled-band`) with the label
  starting 22px in. Never `opacity` (`disabled-opacity.test.ts` holds the
  line): a label at 40% opacity read 1.9:1. A control with no room for the
  band (icon and link buttons, chips, toggles, menu items, disabled rows,
  native checkboxes) takes the quiet fill and the muted label alone. The
  block owns the look; a component never restates it. A scoped rule that
  paints a `.btn` or `.toggle` (fill, text, border, padding, filter, shadow)
  would outrank the block's disabled look, scoped styles being unlayered,
  so it carries `:not(:disabled)` (`:not([aria-disabled='true'])` on a
  link) and steps aside; `scoped-disabled-guard.test.ts` scans for it.
- **Busy** is `[data-busy="true"]` on the control, not a spinner class. Busy
  is not disabled: the control keeps its colours and takes `cursor: progress`;
  the spinner marks it.
- **Small shapes** (status dots, progress fills, rail steps) carry a 1px
  `box-shadow` in `--shape-edge`, the text colour at 50%, which lifts a
  bright fill to 3:1 on a light card. Dark mode sets it `transparent`.
  `box-shadow`, never `border`: a border would shrink a 4px bar to 2px. A
  dot or rail bar takes it outside (`0 0 0 1px`); a progress fill takes it
  `inset`, so the clipping track keeps it and an empty fill draws nothing.
  The 4px `progress-sm` meter has none: inset would leave 2px of colour,
  and its numeric label sits beside it.
- **Reduced motion**: `base.css` zeroes `--motion-*` and caps every
  animation/transition under `prefers-reduced-motion`. Components need no
  handling of their own - but any keyframe animation a component adds must
  ride the motion tokens or a named keyframe, so the cap catches it.

### Elevation and stacking

Two shadows and two z tiers, frozen:

| tier | shadow | z-index | who |
|---|---|---|---|
| resting surface | `--shadow-1` | auto | `card`, `panel`, `stat` |
| floating | `--shadow-2` | 40 | `flyout` |
| overlay | `--shadow-2` | 50 | `modal`, `slide-over` (scrim included) |

No other `z-index` values exist; do not introduce one. A stacking problem
is solved by DOM order or a portal, not a bigger number.

### Iconography

Every icon is `<Glyph name="..." />`. The names live in
`ui/icons/icon-names.ts` and describe what the icon means in ARM, never a
pack's own symbol: `rip`, `disc-image`, `gear`, and the families `type-`
(`type-movie`, `type-tv`, `type-music`, `type-data`), `file-` (`file-video`,
`file-archive`, ...) and `disc-` (`disc-cd`, `disc-dvd`, `disc-bd`,
`disc-uhd`, `disc-data`, `disc-unknown`). The lint bans `<svg` in any
component other than `Glyph` and `BrandMark`, and bans `lucide-svelte`.

A name resolves through a chain of packs, and the call site never knows
which one drew it:

1. the pack the active colour scheme names (see the theming contract),
2. our own pack, `ui/icons/arm-pack.ts`: the twelve ARM-specific drawings
   (`rip`, `optical-drive`, `disc-image`, `gpu-card`, `transcode`, `queue`
   and the six lettered discs), strokes of width 1.5 on a 24-unit grid,
3. Google's Material Symbols (outlined, weight 400), `ui/icons/material-pack.ts`.
   Its path table `material-paths.gen.ts` is generated by `npm run gen:icons`
   from `material-names.json`, which maps each of our names to a symbol; a
   test rebuilds the table from the package and fails when the two drift.

To add an icon: add the name to `ICON_NAMES`, map it to a symbol in
`material-names.json`, run `npm run gen:icons`. Draw it in `arm-pack.ts`
only when no Material symbol fits. To add a pack: a module exporting an
`IconPack` (a draw style plus a partial map of names to inner-SVG markup),
registered by id in `ui/icons/icon-packs.ts`; it may cover any subset of the
names, and the chain fills the rest.

Outline is the default. `filled` is passed for the inline warning triangle
beside text (EpisodesFact, DriveDiagnosticsPanel), play and pause in
CountdownTimer, the error circle in TranscodeCard, the pause banner's
pause-circle and the marks `StatusMark` draws. Only `loader` moves; `Glyph` adds `spin` to it, and
`prefers-reduced-motion` stops it. The one other icon that turns is Run
Check's `refresh`, which the code swaps to `loader` while the check runs.
Icons colour via `currentColor`, never a fill token of their own, and take
their size from the caller (`h-4 w-4` when no `h-` or `w-` class is passed).

Sizes follow where the icon sits. The table is the design boards' rule, as
Tailwind classes:

| Size | Classes | Where |
|---|---|---|
| 24px | `h-6 w-6` | a banner's leading block |
| 20px | `h-5 w-5` | notices, the drive card's tile |
| 18px | `h-4.5 w-4.5` | job action buttons |
| 16px | `h-4 w-4` | section tabs, the inline filled warning, Run system check |
| 14px | `h-3.5 w-3.5` | chips, small buttons, the Ripping track chip, a card's disc tag |
| 12px | `h-3 w-3` | chevrons |

An icon beside text is decorative: `Glyph` with no `label` is
`aria-hidden`. Where the boards show no icon (small status badges, session
tags, result badges, the drive header's pill, stage rail steps, neutral
chips, labelled track buttons), none is drawn.

Three maps decide which icon a state gets, so no call site picks its own:

- `statusIcon(status)` in `jobs/status-format.ts` gives a job status its
  icon (`loader`, `clock`, `rip`, `check-circle`, `warning`, `transcode`,
  `x-circle`, `ban`) or `undefined` for a status with none. The Ripping
  track chip reads it.
- `reviewStatus(flags)` in `jobs/review-card.ts` gives the dashboard review
  card's status bar its label and icon together (`refresh`, `stop-octagon`,
  `question-circle`, `loader`, `play-circle`, `check-circle`, `tag`,
  `clock`), in first-match order. The card's buttons stay in its action row.
- `reviewBanner(flags)`, in the same file and order, gives the job page's
  review banner its tone, icon, wording and buttons together
  (`pause-circle`, `stop-octagon`, `search`, `loader`, `play-circle`,
  `check-circle`, `question-circle`, `clock`); `suggestionBanner(shortlist)`
  is the held match's.
- `markForTone(tone)` in `ui/status-mark.ts` turns a status strip's tone into
  a mark (`pass`, `caution`, `fail`, `busy`) or `null` for muted.

A notice is `<Alert tone="...">`: it draws the tone's 20px outline icon
(`info`, `warning`, `stop-octagon`, `check-circle`) before an optional
`title` and the body. The info notice (the default) is a quiet box in every
scheme: raised surface, a 1px `--color-info` border, body text, only the
icon in the tone. Warning, danger and success are tinted boxes (`-soft` fill,
`on-<tone>-soft` text), and a scheme may make those solid. A notice that
heads a page or a card is a `<Banner tone="..." icon="..." headline="...">`
instead: a 24px icon in a tone block, the headline beside it, the detail
under it and its buttons in a row at the trailing edge. The page-level
banners and their icons: the dashboard's pause banner (`pause-circle`,
filled, with the Change setting link when ripping holds for review), the
backend and the transcoder unreachable (`cloud-off`), live updates
unavailable (`sync-problem`), the files page's own-risk warning (`warning`)
and read-only folder (`lock`), and a preset save that failed
(`error-circle`, with Retry). The review banner's icons come from
`reviewBanner`, above. The lint rule `arm/no-inline-alert` bans a
hand-written `alert` class anywhere but `Alert.svelte`, as
`arm/no-inline-svg` does for `<svg`.

A result chip's dot is `<StatusMark result="pass|fail|caution|busy" />`: a
14px round dot in the status colour with the mark drawn on top in black,
the Material glyph filled and thickened by a same-colour stroke; `busy` is
the plain blue dot with a dark centre. `size="md"` is the 16px form the drive
card's `StatusStrip` uses when it is passed `marked`; the strip's muted tone
has no mark and keeps its `info` glyph. The lettered discs are for 24px and up; below that, use `disc`
beside a text label. `.btn[aria-expanded="true"] .chevron` turns 90deg,
which suits `chevron-right`; a `chevron-down` in a `.btn` overrides it to
180deg. A scoped rule targeting a `Glyph` instance needs `:global(` (Svelte
scoping cannot see into it), which the lint allows only with an explanatory
comment on or before the line.

### Responsive structure

Three breakpoints are in deliberate use; do not add a fourth casually:

| width | what changes |
|---|---|
| 640px | `grid-2`/`grid-3` collapse to one column |
| 1024px (`lg:`) | the sidebar replaces the drawer; `responsive-table` stacks rows into label/value cards - give every cell `data-label="Column"` for its stacked caption |
| 1536px (`2xl:`) | the sidebar stats panel appears |

Wide content (tables, code) scrolls inside its own `overflow-x-auto`
container; the page body never scrolls sideways.

### Page states and microcopy

- **Loading** is `skeleton` shapes in the layout the data will fill -
  never a lone spinner on an empty page.
- **Empty** is a sentence in `--color-text-muted` saying what will appear
  and how to cause it ("No unenrolled drives. Plug one in and it appears
  here on the next scan.").
- **Errors** are an `alert alert-danger` saying what failed and what to do
  (`alert-lg` where it stands in for a block that failed to load); a service
  that cannot be reached is a danger `Banner` headed by what is unreachable
  ("Cannot reach the backend"); field-level errors are `field-error` plus
  `[aria-invalid="true"]` on the control.
- **Copy**: sentence case everywhere (themes uppercase for themselves);
  controls say what they do ("Scan for drives"); three dots `...` not the
  ellipsis character; no em-dashes, no unicode-as-UI, no emojis.

## 6. Layout helpers

`stack` (column flex, 1rem gap; `-sm` 0.5rem, `-lg` 1.5rem), `cluster`
(wrapping row, 0.5rem gap), `grid-2`/`grid-3` (collapse below 640px),
`page`, `page-header`, `page-title`, `split` (main + 20rem side column).
These are the one exception to role naming: they say what they arrange.

Beware two flexbox facts that bit repeatedly: a `stack` is a column flexbox,
so children **stretch full width** regardless of `display` (shrink one with
`align-self: flex-start`), and **flex gaps do not collapse** the way block
margins do — a child's `margin-bottom` adds to the gap instead of merging
into it.

## 7. Dynamic values

`style="..."` string attributes, `style={...}` bindings and the value-less
`style:prop` shorthand are banned. Dynamic styling flows through
custom properties: `style:--progress="{pct}%"`, `style:--jt-bg={...}`,
`style:--frame-accent={...}`, `style:--skeleton-width` — the block or scoped
rule reads the var.
The only non-custom-property `style:` allowlist is Flyout positioning
(`top/left/right/bottom/max-height`).

Theme hooks are `data-*` attributes, not classes: `data-progress-track`,
`data-progress-fill`, `data-sidebar-stats`, `data-poster`,
`data-indeterminate`, `data-logo`, plus the state attributes. Keep them on
the elements even where the block class is present — schemes key off them.

## 8. Inline utilities: the allowed families

The style lint (`devtools/ui-neu-style-lint.mjs`, run in CI) is the
authority. Allowed in markup:

- spacing: `m*/p*-<n|px|auto>`, `gap*/space-*`
- display: `flex/inline-flex/grid/inline-grid/contents/block/inline/inline-block/hidden`
- flex/grid arrangement: `flex-row/col/wrap/nowrap/1/auto/none`, `grow/shrink`,
  `items-*/justify-*/self-*/place-*`, `col-span-*/row-span-*/order-*`,
  `grid-cols-<n>/grid-rows-<n>` (digits only)
- sizing: `w-full/h-full/min-w-0/min-h-0/max-w-*/w-auto/h-auto`, and the fixed
  steps already used for icons and avatars: `w-<n>/h-<n>/size-<n>`
  (`h-3.5 w-3.5`), fractions (`w-2/5`), `w-screen/h-screen`,
  `min-/max-w-0|full|screen`
- image and box fit: `object-cover/contain/center/fill`, `aspect-square/video`,
  `line-clamp-<n>`, `basis-full/auto/<n>/<m>`, `flex-shrink(-0)`, `flex-grow(-0)`
- text behaviour: `truncate/whitespace-*/break-*/overflow-*`
- `sr-only`; positioning: `relative/absolute/fixed/sticky/static`,
  `inset-*/top-*/right-*/bottom-*/left-*` (a number or `px`, `-top-1` allowed)
- responsive prefixes `sm:/md:/lg:/xl:` on any of the above

Banned: every colour/type/border/radius/shadow/effect family, `dark:`,
`hover:`/`focus:` variants, arbitrary values (`w-[13px]`), `style=`
attributes, `class:` directives, `:global(` without a same-line or preceding
comment (put it on the line before: Prettier moves a trailing comment onto
the rule's closing brace), literal colours inside `<style>`, and responsive
table display utilities. The lint scans class attributes, class-expression strings, and
script literals. Target: **0 violations** (from 7,439 pre-cleanup).

## 9. Component-scoped styles

Scoped `<style>` is the right home for a component's own grid, a metric
delta on a block, or a look with exactly one consumer. Rules:

1. Never copy a block's declarations — use the block class and add deltas.
2. Original metrics win over a block default. When a migrated element's
   original padding/line-height/size differs from the block, restate the
   original in scope (and say so in a comment).
3. Line heights are **unitless ratios** written as `calc()` —
   `calc(1.25 / 0.875)` for text-sm, `calc(1 / 0.75)` for text-xs — never
   fixed lengths (they pin the line box when a theme resizes type) and never
   rounded decimals (`1.4286` computes to 19.9996px and the sub-pixel miss
   shifts dense pages).
4. No literal colours, no `!important`, no `dark:` — tokens flip on their own.

## 10. Theming (summary)

Themes target the block vocabulary, semantic tokens, real elements, and the
published `data-*` hooks — never component-scoped classes. A scheme's
`tokens` map lands as inline style on `<html>` (mode-resolved, cleared on
scheme switch); its stylesheet carries structural/decorative rules, and is
the one place literal scheme colours are legal. A theme rule that matches
nothing is a bug: delete it unless the markup exists under a new name. Full
contract: [ui-neu-theming.md](./ui-neu-theming.md).

## 11. Building a new component

Work through this decision tree for every visual element in the new
component, in order:

1. **A block already looks like this** -> use the block class, done.
2. **A block almost looks like this** -> block class + a scoped delta
   restating only what differs (with a comment naming the reason).
3. **Blocks compose into this** -> combine them with the layout helpers
   (`panel` + `stack` + `field` covers most forms).
4. **Nothing fits and only this component wants it** -> a scoped style,
   prefixed with the component's name.
5. **Nothing fits and a second component will want it** -> a new block
   (section 12).

### Component file anatomy

```svelte
<script lang="ts">
	// imports, then a typed Props interface, then $props()/$state()/$derived
	interface Props { job: Job; compact?: boolean }
	let { job, compact = false }: Props = $props();
</script>

<!-- markup: block classes + allowed layout utilities only;
     state as aria-*/data-*; dynamic values as style:--x -->
<div class="card" data-status={job.status} style:--jt-accent={accentVar}>
	<div class="card-header">
		<h3 class="card-title">{job.title}</h3>
		<span class="badge badge-status" data-status={job.status}>{label}</span>
	</div>
	<div class="card-body stack stack-sm">
		<div class="mt-0.5 flex items-center gap-2 job-card-meta">...</div>
	</div>
</div>

<style>
	/* scoped styles LAST in the file; every class prefixed job-card-*.
	   Overrides carry a comment naming the original value and why. */
	.job-card-meta { font-size: 0.75rem; line-height: calc(1 / 0.75); color: var(--color-text-muted); }
</style>
```

Conventions the codebase holds to:

- One component per file under `src/lib/components/` (route-private pieces
  live beside their `+page.svelte`); the colocated test is
  `ComponentName.test.ts` or `__tests__/ComponentName.svelte.test.ts`.
- `<style>` is the last section of the file. No `<style global>`.
- Interactive state is reflected in the attribute that styles it: the code
  sets `aria-pressed`/`data-selected`, the CSS keys off it - never a
  parallel `active` class.
- If a theme should be able to reach an element (a meter, a poster, a
  shimmer), give it the published `data-*` hook and keep it even where a
  block class is present.
- New copy follows the repo rules: no em-dashes, no unicode-as-UI, no
  emojis - comments included.

### Definition of done

```
cd services/ui-neu/frontend && npx vitest run && npm run check   # green
cd services/ui-neu/frontend && npm run lint && npm run format:check   # 0 problems, formatted
node devtools/ui-neu-style-lint.mjs --files <your files>          # 0
```

## 12. Growing the vocabulary

### Adding an element or modifier to an existing block

1. Add the rule to the block's file, inside its `@layer components` block,
   tokens only. Tone modifiers are bare tone names (`chip-danger`).
2. Extend the file's **header comment** - it is the block's contract.
3. Add the class to the block's list in
   `src/lib/styles/__tests__/blocks.test.ts` (`BLOCKS` registry).
4. Update the vocabulary tables here and in `ui-neu-theming.md`.

### Adding a new block

A block earns its place when the same look appears in a second component.
Promote the existing scoped style rather than writing a parallel one:

1. Create `src/lib/styles/components/<block>.css`:

```css
/* <block>: one line saying what it is.
   Elements: <block>-part, ...
   Modifiers: <block>-variant, ...
   State: [aria-...], [data-...], :disabled. */
@layer components {
	.<block> { /* tokens only; line-heights as calc ratios */ }
}
```

2. `@import` it from `src/app.css` (the index - keep it sorted with its
   neighbours).
3. Register it in `blocks.test.ts` `BLOCKS` with every class it declares -
   the test enforces the header comment, the class list, and the
   no-raw-colours rule from then on.
4. Convert the original consumers to the block class and delete their
   scoped duplicates.
5. Document it: the table in this guide and the block contract table in
   `ui-neu-theming.md` (themes may target it from that moment on - name
   its state hooks deliberately).
6. Run the full gates, and check every screen the converted consumers
   appear on.

### Adding a token

Almost never. The set is closed by design: a colour with no exact role
collapses onto the nearest one and the difference is recorded. A genuinely
new **role** (not a shade - a role, like `--color-frame-accent` was) needs
all of: a second consumer, a light and a dark value, a name following the
existing families, the `.dark {}` twin, an entry in `tokens.test.ts`, a
passing pair in the token contrast floor (`token-contrast.test.ts`, see
`ui-neu-theming.md` 2.4) when it carries text or sits under text, and an
amendment note in the spec section of this guide's tables.

### Adding a theme hook

When a component owns a themeable surface that block classes cannot
express, publish a `data-*` attribute (the `data-poster` pattern): add it
to the markup, list it in `ui-neu-theming.md`'s published-hooks list, and
keep it stable - schemes depend on it from the first release it ships in.

## 13. Enforcement

- `npm run lint:styles` — the whole-frontend scan, wired into the ui-neu CI
  lint job with its own test suite (`devtools/ui-neu-style-lint.test.mjs`).
- `npm run lint` / `npm run format:check`: ESLint and Prettier, run by the
  `lint-ui-neu` CI job and the `eslint-ui-neu` / `prettier-ui-neu` pre-commit
  hooks.
- `blocks.test.ts` / `tokens.test.ts` — the vocabulary and token contracts
  (every block file layered, headered, literal-free; the legacy aliases
  stay gone).
- `token-contrast.test.ts` — the contrast floor on token values: Default
  and Okabe-Ito pass outright, every other scheme matches its recorded list
  of failures (`ui-neu-theming.md` 2.4).
- `fill-as-text.test.ts`, `tone-fill-text.test.ts`, `disabled-opacity.test.ts`,
  `scoped-disabled-guard.test.ts` — the whole-source scans: no text in a
  fill token, every tone fill under its own on-colour, no faded disabled
  state, every scoped button rule stepping aside when disabled.
