<!-- Copied from the Claude Doc "ARM v3 Okabe-Ito colours: handoff for Claude Code", https://claude.ai/artifact/9YpN4FW9BpHNrHPbvbQkFr (30 Dec 2026). The doc is the source; this copy travels with the plan. The tables are restored from the doc's rendering; curly quotes are straightened. -->

> Revision 12 of the doc (31 Dec 2026) split tone fills from tone text after the owner's screenshots of the first build. This copy is revision 10 with the superseded tone rulings marked; the split and the rules it added are in docs/plans/2026-12-31-okabe-ito-tone-split-design.md, which supersedes the tone rulings below.

# ARM v3 Okabe-Ito colours: handoff for Claude Code
2026-12-30 - @Sam
## Goal and scope
Add "Okabe-Ito" as a new built-in colour scheme for ARM v3, in light and dark, with the component styling its bright fills need: black text on every coloured fill, solid notices, and neutral boxes with a coloured border where a solid fill was too loud.
The palette is the Okabe-Ito colour-blind-safe set, with five of the seven status colours brightened so black text reads on all of them in both modes. Primary stays the original Okabe-Ito blue with white text.
Values are from the token sheet as it stood on 30 Dec 2026 (board "Okabe-Ito scheme: tokens" in [ARM theme: Okabe-Ito](https://claude.ai/artifact/KimRz9DaGtTTZeC7v3YDmV)). The sheet is edited by hand; if it and this doc disagree, the sheet wins. Code references are from `integration/all-prs-11` at `517cefe2c`, under `services/ui-neu/frontend`.
In scope:
- The scheme's tokens for both modes.
- New tokens the scheme needs that the app does not have yet.
- Component rules that must change for the scheme to look as drawn.
Out of scope:
- Icons, which have their own two handoffs ([icon system](https://claude.ai/artifact/8tbERnHg1vBvE7YBziYzYX), [icons in place](https://claude.ai/artifact/Ju72B4itCmCu2uqDu2wAPA)).
- Changing the Default scheme or any of the other built-in schemes. They must look the same before and after.
- Layout, spacing and wording.
## How it ships
A scheme is one entry in `src/lib/themes/builtin-schemes.ts` plus an optional CSS file, and that is enough for most of this. Three things the designs need have no token today, so the scheme cannot express them until the tokens exist.
How schemes work now:
- Tokens. The entry's `tokens` map is written onto `:root` by `src/lib/themes/apply-scheme.ts`. A role that differs by mode carries a `-dark` twin (`--color-page` and `--color-page-dark`). `--color-primary` is the same in both modes.
- CSS. Rules scoped to `[data-scheme="<id>"]`, shipped as `static/themes/<id>.css` and mirrored in the entry's `css` string.
- Defaults. `src/lib/styles/tokens.css` holds every role's default and its `.dark` value. A scheme overrides only what it names.
What is missing:
| Need | Today | Add |
|---|---|---|
| Black text on status fills | `.badge-status` and `.badge-hero` use `--color-on-primary` (white) | `--color-on-status`, default `var(--color-on-primary)`; Okabe-Ito sets it to `#000000` |
| Bright fills on the large job badge | `.badge-hero` uses a separate darker set, `--color-status-deep-*` | Okabe-Ito sets each `--color-status-deep-*` to the same value as its bright status colour |
| Session and media tag colours | `src/lib/jobs/type.ts` borrows `--color-info-soft`, `--color-success-soft`, `--color-warning-soft`, `--color-accent-3`, `--color-accent-4` | Five tag tokens, `--color-tag-movie`, `-tv`, `-music`, `-iso`, `-data`, plus `--color-on-tag`; defaults reproduce today's values |

Two rules for all of it:
- Every new token gets a default in `tokens.css` that reproduces today's look, so the other schemes do not change. `src/lib/styles/__tests__/tokens.test.ts` checks that each role is declared and flips under `.dark`; extend it.
- Prefer tokens over scheme CSS. Use `[data-scheme="okabe-ito"]` rules only where a component's shape changes (the bordered drive box, the stage rail bar), and say so in a comment.
Scheme entry: id `okabe-ito`, label "Okabe-Ito", swatch `#0072B2`, no `mode` lock (it supports both), `--radius: 0.5rem`.
## Surfaces, text and primary
Neutral grey surfaces with a faint blue cast, and one blue for everything interactive.
| Token | Light | Dark |
|---|---|---|
| `--color-page` | `rgb(238, 242, 246)` | `rgb(13, 17, 23)` |
| `--color-surface` | `rgb(250, 252, 253)` | `rgb(23, 29, 38)` |
| `--color-surface-raised` | `rgb(254, 254, 254)` | `rgb(37, 43, 51)` |
| `--color-text` | `rgb(17, 24, 39)` | `rgb(243, 244, 246)` |
| `--color-text-secondary` | `rgb(55, 65, 81)` | `rgb(209, 213, 219)` |
| `--color-text-muted` | `rgb(75, 85, 99)` | `rgb(156, 163, 175)` |
| `--color-text-faint` | `rgb(156, 163, 175)` | `rgb(107, 114, 128)` |

(The two text rows above are superseded, 31 December 2026: the scheme inherits
the Default ladder, whose faint step is `rgb(102, 109, 123)` / `rgb(138, 145, 158)`.
See `2026-12-31-contrast-defaults-design.md`.)
| `--color-border` | primary at 18% | primary at 22% |
| `--color-primary` | `rgb(0, 114, 178)` (`#0072B2`) | same |
| `--color-primary-hover` | `rgb(0, 90, 141)` | same |
| `--color-on-primary` | `rgb(255, 255, 255)` | same |
| `--color-primary-text` (links) | `rgb(3, 100, 157)` | `rgb(86, 180, 233)` |

Notes:
- Muted text is darker than the default in light mode (`rgb(75, 85, 99)`, not gray-500), which takes it to 7.34 on the surface. `tokens.css` sets muted from the grey ramp, so the scheme has to override the role itself.
- Raised is set outright. The default derives it from the surface with `color-mix`; the scheme's values differ slightly from that mix, so name them.
- Borders already come from `color-mix` on primary at these percentages; no override needed.
- Primary is used for buttons, links, the focus ring, toggles and checkboxes when on, the selected tab, the Cards/Table switch and the selected Sessions filter chip. It is not a status colour.
## Status colours
Seven fills, the same in light and dark, with black text (`#000000`) on every one.
| Token | Value | Okabe-Ito name | Statuses that use it | Black text on it |
|---|---|---|---|---|
| `--color-status-scanning` | `#56B4E9` | sky (original) | Identifying, Info | 9.10 |
| `--color-status-ripping` | `#0094E7` | blue, brightened | Queued to rip, Ripping | 6.39 |
| `--color-status-transcoding` | `#F591C8` | purple, brightened | Transcoding | 9.77 |
| `--color-status-finishing` | `#FFB000` | orange, brightened | Finishing | 11.46 |
| `--color-status-waiting` | `#F0E442` | yellow (original) | Waiting for review or ID, Ripped with failures, Hold | 15.88 |
| `--color-status-success` | `#00CD95` | green, brightened | Ripped, Complete, Done | 10.17 |
| `--color-status-error` | `#FF7100` | vermilion, brightened | Failed, Transcode failed, Problem | 7.61 |

The scheme also sets:
- `--color-on-status: #000000` (new token, above).
- Each `--color-status-deep-*` to its bright twin, so the job page's large badge matches the small ones: `deep-identifying` sky, `deep-waiting` yellow, `deep-active` blue, `deep-processing` purple, `deep-success` green, `deep-error` vermilion.
- `--color-accent-1` to `-4` to orange, blue, purple and sky, so anything still reading the accents stays inside the palette.
Neutral states have no fill: Abandoned, Cancelled, Queued (track) and Transcode cancelled are a raised-surface pill with a 1px border, grey text. Abandoned takes the stronger border (`rgb(75, 85, 99)` light, `rgb(156, 163, 175)` dark); the others the standard one.
Component rules to change, all in `src/lib/styles/components`:
- `badge.css`: `.badge-status` and `.badge-hero` take `color: var(--color-on-status)`. The `unknown` variant keeps its neutral colours.
- `status-dot.css`: `warn`, `warning` and `waiting` use `--color-warning` today while the badge uses `--color-status-waiting`. Point the dot at `--color-status-waiting` so dot and badge agree.
- Anything that prints text on a `--color-status-*` fill with `--color-on-primary` needs the same swap; search for the pairing.
## Tones, tags, badges and chips
### Tones
The four tones reuse four status colours as solid fills with black text. The tone tokens also serve as text and border colours across the app, and the bright values fail as text on a light surface, so fill and text have to be set apart.
| Tone | Fill (`--color-<tone>-soft`) | Text on fill (`--color-on-<tone>-soft`) | Tone as text or border, dark (`--color-<tone>`) | Tone as text, light (`--color-<tone>`) |
|---|---|---|---|---|
| Success | `#00CD95` | `#000000` | `#00CD95` | `#007A59` proposed |
| Warning | `#F0E442` | `#000000` | `#F0E442` | `#6F6A1F` proposed |
| Danger | `#FF7100` | `#000000` | `#FF7100` | `#B04E00` proposed |
| Info | `#56B4E9` | `#000000` | `#56B4E9` | `rgb(3, 100, 157)`, the link colour |

- Setting the -soft pair to a solid fill and black is what makes notices solid. `alert.css` already reads those two tokens, so no rule changes for the fill.
- The three "proposed" values are not on the token sheet. They are the bright colours darkened until they reach 4.5:1 on both the light page and the light surface (5.19, 5.20 and 5.43 on the surface). `--color-danger`, `--color-success` and `--color-warning` are used as a text colour in about 63 places (field errors, `btn-danger` text, stat numbers), where the bright values would read 2.68, 2.01 and 1.29. See Open questions.
- Info is `var(--color-primary)` by default. The scheme must set `--color-info`, `--color-info-soft` and `--color-on-info-soft` itself.
### Session and media tags
Square, uppercase, 2px radius, weight 600. Values are the same in both modes unless shown.
| Tag | Fill | Text | Border |
|---|---|---|---|
| Movie | `#0094E7` | `#000000` | none |
| TV | `#F591C8` | `#000000` | none |
| Music | `#00CD95` | `#000000` | none |
| ISO | `#F0E442` | `#000000` | none |
| Data | `#FFB000` | `#000000` | none |
| Built-in | transparent | `rgb(55, 65, 81)` light, `rgb(209, 213, 219)` dark | 1px, `rgb(75, 85, 99)` light, `rgb(156, 163, 175)` dark |
| Custom | transparent | link colour | 1px, link colour |

`src/lib/jobs/type.ts` supplies `badgeBg` and `badgeText` per type from tone and accent tokens. Point them at the new `--color-tag-*` and `--color-on-tag` tokens.
### Badges and chips
| Element | Fill | Text | Shape |
|---|---|---|---|
| Result badge: OK, Problem, Warning, Info | green, vermilion, yellow, sky | `#000000` | pill, weight 600 |
| Label badge, large ("Already ripped") | `#56B4E9` | `#000000` | square, weight 800 |
| Label badge, small ("Single titles") | `#0094E7` | `#000000` | 2px radius, weight 700 |
| Edit marker ("Changed by you") | `#F0E442` | `#000000` | 2px radius |
| IMDb source pill | `#F0E442` | `#000000` | round, weight 700. Deliberately its own style; do not fold it into the tag set |
| Type switch, selected | `#0094E7` | `#000000` | segment |
| Chip | raised surface | body text | pill, 1px border `rgb(209, 213, 219)` light, `rgb(75, 85, 99)` dark |
| Soft tags (Video, Blu-ray, Ripper, Backend) | tint of sky, primary or grey | secondary text | 2 to 4px radius. Weakest contrast in the set: 4.76 light, 5.87 dark |

Rules to change:
- `badge.css`: `.badge-danger`, `-warning`, `-success` and `-info` print `--color-on-primary` (white) on the tone colour. Give them the tone's fill (`-soft`) and `--color-on-<tone>-soft`, so they follow the notice colours.
- `chip.css`: `.chip-danger`, `-warning`, `-success` and `-info` are tinted chips today. In this scheme a chip is always neutral and the result is carried by a dot with a mark (see the icons-in-place handoff). Under `[data-scheme="okabe-ito"]` the tone modifiers set no fill or text colour.
## Component changes
Six components change shape or treatment in this scheme, beyond taking new token values.
| Component | Today | In this scheme | Where |
|---|---|---|---|
| Notice | Soft tint, 1px tinted border, tinted text | Solid bar in the tone colour, no border, black text and icon, 6px radius, 8px by 12px padding | `styles/components/alert.css` |
| Hold for review banner | Warning tint with a pulsing dot | Solid yellow bar, black text, pause icon, "Change setting" link in black, weight 600 | `src/routes/+page.svelte`, `.dashboard-pause-banner` |
| Drive status box | Soft tinted strip | Raised-surface box with a 1.5px border in the state colour and a marked dot; text in body colour | `components/drives/drive-card/DriveCardFull.svelte` |
| Tone buttons (Abandon, Cancel, Delete, Re-rip variants) | Tinted border at 30%, tone-coloured text | Raised surface, body text, 1.5px border in the tone's fill colour | `styles/components/button.css` (`.btn-danger`, `.btn-warning`) |
| Stage rail | Steps of equal height | Current step is a plain 10px bar in its status colour; other steps 4px; no border, no animation | `components/jobs/StageRail.svelte` |
| Status dot | Small dot | Plain 10px dot, no border or ring | `styles/components/status-dot.css` |

Detail the table cannot hold:
- Notice links. Links inside a solid notice are black, weight 600, underlined. The scheme's link blue fails on every tone fill.
- Notice border. Set the border colour to the fill, not `transparent`, so the box keeps its size.
- Drive box border colours. Ready green, Ripping blue, Not connected yellow, Error vermilion. In light mode the yellow box also gets a thin dark outer line, `box-shadow: 0 0 0 1px rgb(17, 24, 39)`, because yellow on white is 1.29:1. Only the yellow box has it.
- Drive card header pills stay filled. The state pill in the card header keeps the solid status fill with black text; only the box below it went neutral.
- Tone button hover and pressed states were not drawn. Suggested: fill with the tone colour and switch the text to black.
- Stat tiles. Coloured numbers become body-colour numbers with a short bar of the status colour beside them (`styles/components/stat.css` colours the number with `--color-danger` today).
- No offset shadows. An earlier design round had hard offset shadows on buttons and pills; they were dropped. The app never had them, so there is nothing to remove, only nothing to add.
The Transcoder and System pages and Drive Diagnostics still show solid notices on the boards. That is the current decision for notices; the neutral bordered box is for drive status only.
## Contrast
All text passes 4.5:1 in both modes. The known failures are all the same kind: a bright fill seen as a shape against a light background, where the 3:1 target for non-text is missed.
Targets are WCAG 2.1: 4.5:1 for text, 3:1 for the edge of a shape that carries meaning.
| Colour | Black text on it | Shape on light surface | Shape on dark surface |
|---|---|---|---|
| Sky `#56B4E9` | 9.10 | 2.24, fails | 7.34 |
| Blue `#0094E7` | 6.39 | 3.19 | 5.15 |
| Purple `#F591C8` | 9.77 | 2.09, fails | 7.88 |
| Orange `#FFB000` | 11.46 | 1.78, fails | 9.24 |
| Yellow `#F0E442` | 15.88 | 1.29, fails | 12.81 |
| Green `#00CD95` | 10.17 | 2.01, fails | 8.20 |
| Vermilion `#FF7100` | 7.61 | 2.68, fails | 6.14 |

Other text pairs: white on primary 5.19; link on light surface 6.16, on dark 7.34; muted text 7.34 light, 6.67 dark; primary as a shape on surface 5.04 light, 3.27 dark.
What the light-mode failures touch, and why each is accepted or not:
- Filled pills, tags and notices. The fill's edge is weak, but the black text inside carries the meaning at 6.39 or better. Accepted.
- Stage rail bars and status dots. Colour is the only signal and the shape is small. Six of seven miss 3:1 on a light card. Not resolved; see Open questions.
- Drive box borders and tone button borders. A 1.5px line in a bright colour. The label inside carries the state, and the yellow box has its dark outer line. Accepted for drives; the same reasoning is assumed for buttons.
Colour-blind separation was checked in simulation for the full set. The closest pair under red-green deficiency is TV purple against Music green; orange against vermilion and orange against yellow are the next closest. All remain distinguishable, but none of them should be the only difference between two things side by side, which is why every coloured element also carries text or a mark.
Do not use white text on the status blue. It reads 3.29:1.
## Order of work and checks
The first two steps change nothing a user can see, which makes them safe to land while the icon work is in flight.
- Add the missing tokens with defaults that reproduce today: `--color-on-status`, the five `--color-tag-*` and `--color-on-tag`. Extend `tokens.test.ts`.
- Rewire the consumers to read them: `badge.css` (status, hero and tone badges), `status-dot.css`, `src/lib/jobs/type.ts`. Confirm the Default scheme is pixel-identical before and after.
- Add the scheme entry in `builtin-schemes.ts` with the surface, text, primary, status, deep-status, accent, tone and tag tokens from this doc.
- Add static/themes/okabe-ito.css for the shape changes: notice links and border, drive status box, tone buttons, stage rail, status dot, neutral chips, stat tiles. Mirror it in the entry's `css` string as the other schemes do.
- Walk the boards in light and dark: tokens, dashboard, job editor, job states, Sessions, Concurrency, System, Transcoder, Drives.
- Update static/style-guide.html; `style-guide-drift.test.ts` will fail until it matches.
This overlaps the icons-in-place work in three files: `badge.css`, the dashboard pause banner and `DriveCardFull.svelte`. Land the icon changes there first, or do both in one change.
Checks:
- With any other scheme selected, no screen differs from before.
- In Okabe-Ito, no white text sits on a status, tone or tag fill.
- Every notice in the app is a solid bar; none still shows a tint.
- Field errors, `btn-danger` labels and other tone-coloured text read at 4.5:1 or better on the light page and the light surface.
- The job page's large badge and the small badges use the same colour for the same status.
- Status dot and status badge agree for waiting and warning.
- Switching light to dark changes surfaces and text only; the seven status fills do not move.
- A mode-locked scheme selected before Okabe-Ito does not leave it stuck in dark.
## Open questions
The first one blocks step 3; the rest can be decided while work is under way.
- Tone colours as text in light mode. The three proposed dark shades (`#007A59`, `#6F6A1F`, `#B04E00`) were worked out for this doc and are not on the token sheet. The alternative is to stop using tone colours for text at all and print body-colour text with a coloured mark, as the chips and stat tiles already do; that is more work across about 63 places.
- White text on the light Status scale's Ripping swatch. The token sheet's light-mode status scale shows Ripping with white text, while every other use of that blue, light and dark, has black. Black is assumed here; white would be 3.29:1.
- (Settled 31 December 2026: the 1px `--shape-edge` on bars, dots and rail steps, light mode only; see `2026-12-31-contrast-defaults-design.md`.) Rail bars and dots in light mode. Six of seven status colours miss 3:1 as a small shape on a light card. Options not yet chosen: a thin dark edge on bars and dots in light mode only, darker light-mode values for small shapes, or accept it because the step label sits beside every bar.
- Two blues. Ripping and Movie use `#0094E7`; buttons and links use `#0072B2`. A Ripping pill next to a primary button reads as two different blues. Intended, or should one move?
- Dark background. The sheet uses `rgb(13, 17, 23)` and `rgb(23, 29, 38)`. The dark background options board has other candidates and no decision is recorded.
- Twelve states, seven colours. Several statuses share a colour (both waiting states and Ripped with failures are yellow; Ripped and Complete are green). They differ by wording and, after the icon work, by icon.
- Info notices. A solid sky bar is as loud as a warning. A quieter info treatment was raised and not decided.
- Sessions type filter chips use primary when selected, not the media colours. Left as is.
- Soft tags (Video, Blu-ray, Ripper, Backend) are still tints and are the weakest contrast in the set. Not redesigned.
- Tone button hover was not drawn.

## Rulings taken at planning (30 Dec 2026)

Resolved against the token sheet (board "Okabe-Ito scheme: tokens", canvas https://claude.ai/artifact/KimRz9DaGtTTZeC7v3YDmV) and the code on `all-prs-11-dev` after the icons-in-place merge (`21c98d55a`), before the plan was written. The sheet and the doc agree on every value; the sheet's one white-text Ripping swatch is the open question the doc names.

- Tone colours as text in light mode: the three proposed dark shades (`#007A59`, `#6F6A1F`, `#B04E00`) and the link blue `rgb(3, 100, 157)` are the light values of `--color-<tone>-text`; in dark the text tokens are the bright fills. The fills themselves (`--color-success`, `--color-warning`, `--color-danger`, `--color-info`) stay bright in both modes (superseded ruling: the first build darkened the fills, which turned every tone bar and toggle olive; see the tone split design).
- (Superseded by the tone split, 31 Dec 2026.) A tone token is also a solid fill in about fifteen component-local rules (Start rip, Apply session, the files toolbar's delete, meters and checklist dots), with `--color-on-primary` (white) as the text. White fails on the bright dark-mode fills (2.0:1 on green) and black fails on the dark light-mode shades (4.0:1 on `#007A59`), so text on a tone fill needs its own role: `--color-on-tone`, default `var(--color-on-primary)`; Okabe-Ito sets it white in light and black in dark. Those rules move from `--color-on-primary` to `--color-on-tone`, and a repo test keeps the pairing out. `--color-on-status` stays black in both modes, because the seven status fills do not move between modes.
- Black text on the Ripping swatch, as everywhere else that blue is used.
- Rail bars and status dots in light mode keep the bright values without an edge; the step label sits beside every bar and every dot has text beside it.
- Two blues stay: Ripping and Movie `#0094E7`, primary `#0072B2`.
- Dark background: the sheet's `rgb(13, 17, 23)` page and `rgb(23, 29, 38)` surface.
- Info notices are solid sky, as drawn.
- Tone button hover and pressed: fill with the tone colour, black text, as the doc suggests.
- Tag tokens: five fills `--color-tag-{movie,tv,music,iso,data}` and five text roles `--color-on-tag-{movie,tv,music,iso,data}` rather than one `--color-on-tag`: a single text role cannot reproduce today's five different text colours. Defaults reproduce `src/lib/jobs/type.ts` (movie info-soft, tv accent-3 at 30%, music success-soft, data warning-soft) and `MediaPill.svelte`'s iso (warning-soft). `MediaPill` moves onto the same tokens, so in the Default scheme its TV pill's tint goes from 15% to 30% and its Data pill takes the amber tint the job Data pill already has; these are the only Default-scheme changes besides the status dot.
- (Superseded by the tone split, 31 Dec 2026.) Tone badges (`.badge-danger`, `-warning`, `-success`, `-info`) and the IMDb pill keep their Default look; the doc's change to badge.css would recolour every scheme, so the `-soft` fill and `on-<tone>-soft` text land as `[data-scheme="okabe-ito"]` rules instead. The IMDb pill takes `--color-warning-soft` (yellow) there, because the scheme's light `--color-warning` is a dark olive.

## Rulings taken at review (30 Dec 2026)

- The `-soft` tokens stay tints and `on-<tone>-soft` stays the tone's text colour, in Okabe-Ito as in every scheme. The doc's "set the -soft pair to a solid fill and black" broke about 25 components that use the pair unpaired: a `-soft` tint under tone text or body text, and `on-<tone>-soft` as text on a plain surface (the change-password hints, drive diagnostics, file-row hovers, the poster placeholder). The solid notices, tone badges, tone buttons and stat bars read the status tokens of the same colour instead (`--color-status-scanning`, `-waiting`, `-error`, `-success`, the one set that is bright in both modes) with `--color-on-status` as ink, in the scheme sheet. Buttons inside a notice print black too. The tints are the bright colour at 20% over each mode's surface.
- The job page's done and failed tiles print `--color-on-status`, not `--color-on-primary`, since they sit on the success and error fills.
- The status dot's warn, warning and waiting states move to `--color-status-waiting` in every scheme, as the doc asks (Default's dot goes from amber `rgb(245, 158, 11)` to yellow `rgb(234, 179, 8)`). `StatusMark`'s caution dot follows, closing the icons-in-place review's open point.
- Drive status box and stage rail are component-local, so each publishes a data attribute for schemes: `data-status-strip` (plus `data-marked` when marked) on `StatusStrip`, `data-stage-rail` on `StageRail` and `data-rail-bar` on its bars. The theming doc's section 3 lists them. The rail change applies to the dashboard's small rail; the job page's tile rail (`size="md"`) is not redrawn on the boards and keeps its shape.
- The Hold for review banner has no "Change setting" link in the app today; wording and links are out of scope, so none is added. Links inside notices are styled black and underlined for when one appears.
- Chips with a tone modifier become neutral (raised surface, body text, 1px border) under the scheme, as the table draws them; the doc's "set no fill or text colour" would leave them on the base chip's primary tint.
- `static/style-guide.html`'s alert section is rewritten to the Alert component's markup while the guide is updated for the new tokens.
