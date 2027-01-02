# Contrast defaults: design record

Date: 31 December 2026. Branch `feat/contrast-defaults`, off `all-prs-11-dev`.

The determinations are Sam's, in "ARM v3 contrast defaults: determinations on
items 4 to 6" (https://claude.ai/artifact/PNpDufTu8w81FnXvJfjqvK). This file
records what they mean for the code, and the rulings taken where the doc's
own rules reached further than its tables.

## Intent

The theme work has a side goal: every scheme, and the Default scheme above
all, gets more readable. The Okabe-Ito walk left one class of text failure
(faint text at 2.4:1 light, 3.5:1 dark), several non-text failures (bright
small shapes, 1.5:1 field borders) and unreadable disabled controls at 40%
opacity. All of them are Default values that every scheme inherits, so the fix
is a set of new defaults in `tokens.css` and the shared block CSS, plus a
unit test that keeps them true.

## The determinations

| Item | Determination | Where |
|---|---|---|
| 1. Text ladder | Light: muted gray-600, faint `rgb(102, 109, 123)`. Dark: faint `rgb(138, 145, 158)`, muted stays gray-400. | `tokens.css` |
| 2. Tone text | Light: success green-800, warning amber-800, danger red-700. Dark: the 400 fills. | `tokens.css` |
| 3. Video pill text | cyan light, cyan-400 dark (see ruling 2 for the shade) | `tokens.css` |
| 4. Small shapes | A 1px edge, text colour at 50%, on rail steps, status dots and progress fills. Light mode only. `box-shadow`, never `border`. | `--shape-edge` (the colour) |
| 5. Disabled controls | Quiet fill (text at 5% over raised), muted label, 12px hatched band at the leading edge, label at 22px. No opacity, no border, no colour of its own. Busy stays distinct. | `--color-disabled-fill`, `--disabled-band` |
| 6. Field borders | Their own role: primary at 78% over raised in light, the link colour at 63% in dark. Decorative borders keep theirs. | `--color-border-field` |
| 7. Contrast test | Token values only. Default and Okabe-Ito pass outright. Other built-in schemes start on a recorded list of failures that may only shrink. Every background a role can sit on. | `token-contrast.test.ts` |

## Goals, non-goals

Goals: the four text roles, the tone text and the tag text pass 4.5:1 on
page, surface and raised in Default; field borders pass 3:1; disabled labels
pass 4.5:1 on their fill; small shapes reach 3:1 in light mode through their
edge; the suite fails before a browser walk would.

Non-goals: colours a scheme sets in its CSS file (LCARS's header run, the
sidebar sheets); schemes uploaded by users; focus rings, hover and pressed
states, use of colour alone, and the non-colour WCAG criteria. These stay on
the list from the walk.

## Rulings taken while building

1. **Default's badges print white on fills that fail.** The doc's test
   includes "the text colour on each status, tone and tag fill", and Default
   must pass. Measured on Default: white on the seven status fills is 1.9 to
   4.2:1; white on the warning and success fills is 2.0 and 3.3:1; in dark
   mode white on the 400 tone fills is 2.0 to 2.8:1. Black passes on every
   one of them (4.96 or better). So Default follows Okabe-Ito: `--color-on-status`
   is black, and text on a tone fill reads a per-tone token
   (`--color-on-danger`, `-warning`, `-success`, `-info`) that defaults to
   `--color-on-tone`; Default sets warning and success black in both modes
   and danger black in dark (white on red-600 is 4.84 in light). The hero
   badge sits on the deep shades, which were tuned for white, so it reads a
   new `--color-on-status-deep` (white; Okabe-Ito sets it black because its
   deep shades are its bright fills). The neutral status badge (abandoned,
   cancelled, unknown) was a grey fill under on-status; no grey passes with
   one text colour in both modes, so it is outlined like the hero's neutral
   state. Cost if wrong: Default's small status badges read black on their
   colour instead of white; one token value each to revert.
2. **Tag text is measured on the tag tint, not the surface.** The doc's
   cyan-700 figure (4.97) is on the surface; on the 30% cyan tint it is 3.7.
   cyan-800 light / cyan-400 dark pass on the tint over all three surfaces.
   The TV tag had the same flaw unmeasured (violet-500 text on a violet tint
   is 2.8:1 in both modes): violet-800 light / violet-300 dark. Cost if
   wrong: two tag pills a shade darker.
3. **Busy keeps its colours.** `[data-busy="true"]` loses the 40% opacity
   and takes `cursor: progress`; the spinner marks it. The one busy button in
   the app is also disabled while busy, so the hatched disabled look is
   scoped to `:disabled:not([data-busy="true"])` and a busy button looks like
   itself, inert.
4. **Okabe-Ito's tone buttons yield to the global disabled look** by taking
   `:not(:disabled)` on their rules; the sheet's own disabled rule goes. The
   sheet is unlayered, so without this its tone fill would outrank the layered
   disabled rule.
5. **No room for a band**: icon buttons, link buttons, chips, segmented mode
   buttons, toggles, menu items, disabled rows and native checkboxes take the
   quiet fill and muted text with no band (a link button takes no fill). The
   doc gave this rule for toggles and checkboxes; it is extended to every
   control under about 28px wide or without a box of its own.
6. **Field border reach**: the role is read by inputs, selects and text areas
   under `.field` and `.field-control`, by the three custom 1rem checkbox
   boxes (Files table, file row, orphan folders) and by the notification
   service dropdown's select-like trigger. Cards, buttons, chips and dividers
   keep `--color-border-strong`. Okabe-Ito inherits the mix (its primary at
   78% measures within 0.05 of the doc's 77% figure).
7. **The progress fill's edge is inset; the track keeps its clip.** An
   outer edge needs the track unclipped, which let the stacked bar's square
   segments past its rounded corners and drew a 1px sliver for an empty
   fill. Inset, the edge survives the clip and a zero-width fill draws
   nothing; the fill loses 1px of colour at each side. `--shape-edge` is
   the edge colour, and each consumer writes its own `box-shadow` around it.
8. **"Say why" is a follow-up.** 94 disabled controls in 53 components carry
   no `title`, `aria-describedby` or `aria-label`. Each reason is product
   copy, not a default, so this change ships the look and leaves the copy to
   its own pass. The inventory is below.
9. **Known failures are exact.** The list records, per scheme and mode, the
   failing pairs. The test fails on a pair that is listed and passes as well
   as on one that fails and is not listed.
10. **Scoped button rules step aside when disabled** (from the review).
   Svelte scoped styles are unlayered and beat the blocks whatever the
   specificity, so a component that paints its own button (the green Start,
   the red bulk delete, the header auto-start pill) kept painting it
   disabled. Ruling 4's `:not(:disabled)` becomes the rule for every scoped
   rule that paints a `.btn` or `.toggle`; 53 rules in 22 components took
   it, and `scoped-disabled-guard.test.ts` scans for the next one. The
   alternative, an unlayered disabled sheet, would have broken the guide's
   cascade rule that a scoped style always wins without `!important`.
11. **The hero badge names both classes.** `.badge-status:is([data-status])`
   is (0,2,0) and set the hero's text to `--color-on-status`; the hero's
   colour rule is now `.badge-status.badge-hero`.
12. **Okabe-Ito's soft on-colours darkened** to pass on the tints:
   `--color-on-success-soft` `rgb(0, 120, 87)`, `--color-on-danger-soft`
   `rgb(167, 74, 0)`. The login page's guest button reads
   `--color-on-warning` like every other warning fill.
13. **The 4px meters carry no edge.** After ruling 7 the inset edge left the
   `progress-sm` meters (bottom bar, sidebar stats) 2px of colour inside a
   dark outline, and the warning amber read as a dark sliver. A meter that
   small sits beside its numeric label, so `.progress-sm .progress-fill`
   sets `box-shadow: none`; the 10px bars keep the inset edge.

## Disabled controls without a reason (for the follow-up)

PresetBlock 8, ImportPanel 5, FilenameEditor 4, RipPresetForm 4,
SessionBuilder 4, SetupFooter 3, DriveCardHeader 3, EpisodeMatchPanel 3,
SourceSwitcher 3, ParkedSessionNotes 3, ApplySessionCollisions 3,
JobPagination 2, TrackTitleSearch 2, DriveLifecycleRow 2, EncoderBlockCard 2,
TitleFamilyLine 2, IdentitySuggestionBanner 2, JobInfoForm 2, FilesToolbar 2,
EditorFormFooter 2, and one each in 33 more files (94 in all).
