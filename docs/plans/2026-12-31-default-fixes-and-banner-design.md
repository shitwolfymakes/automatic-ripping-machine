# Default fixes and the job page banner: design record

Date: 31 December 2026. Branch `feat/ui-styling-update` (PR #1033 on the fork,
base `integration/all-prs-11`).

The decisions are Sam's, in "ARM v3 Default fixes and job page banner:
handoff for Claude Code" (https://claude.ai/artifact/J2up2iunRizs3ZH3bR9GaJ)
and on the "ARM theme: Okabe-Ito explorations" canvas (the boards
`BannerStepper`, `BannerReview`, `ButtonOptions`, `BadgeSet`, `UsageBars`).
This file records what they mean for the code, and the rulings taken where
the handoff left a choice.

## Intent

The Default scheme's small coloured pieces still read as the Okabe-Ito walk
left them: white text on bright status fills, tone badges with no edge in
light mode, a toggle track that disappears, and a hero status badge that
repeats what the stage rail already says. The job page states its waiting
reason in three places. These nine changes finish the Default pass, give the
job page one place for a decision, and put every banner in the app on one
shape.

## The nine changes

| # | Change | Where |
|---|---|---|
| 1 | Small status pills become tinted: status at 14% (light) / 22% (dark), a 7px dot in the status colour, text in `--color-status-<name>-text`. Okabe-Ito: 16%/22%, body text. | `badge.css`, `tokens.css`, Okabe entry |
| 2 | Tone badges take the soft fill, the on-soft text and a 1px inset edge at 35% of the text. | `badge.css` |
| 3 | Series and Video tags read `--color-accent-3-text` / `--color-accent-4-text`; every media tag gets a 1px inset edge at 40% of `currentColor`. | `tokens.css`, `type.ts`, `MediaPill.svelte`, `MusicResultCard.svelte` |
| 4 | The toggle's off track reads `--color-toggle-off` (gray-500 in both modes). | `toggle.css`, `tokens.css` |
| 5 | Stage rail md tiles: solid status fills with `--color-on-status-<name>` text; Ripping, Transcoding and Failed take the deep shade with white; Not started is text at 7% with muted text. `--color-status-waiting` becomes rgb(250, 204, 21). | `StageRail.svelte`, `tokens.css` |
| 6 | The hero badge leaves the job page. A decision banner under the heading when the job needs one. Abandon and Discard become one action, Abandon. | `JobTitleBar`, `badge.css`, `Banner`, `review-card.ts`, `progress.ts`, `now-panel.ts` |
| 7 | Buttons: soft fills, no borders, one radius, a `.btn-success` variant, a 28px icon button, a pressed state with a tick. | `button.css`, `tokens.css`, five success copies |
| 8 | Every banner (15) takes the decision banner's shape through one shared component. | `Banner.svelte`, `banner.css`, the 15 sites |
| 9 | Usage bars: CPU and memory warn at 85% and turn danger at 95%; disks warn under 250 GB free and turn danger under 50 GB. | `resource-bars.ts`, the two stat panels |

## Goals, non-goals

Goals: every label in the changed pieces meets 4.5:1 in both Default modes;
no white text sits on `status-scanning`, `-finishing`, `-waiting`,
`-success`, `warning` or `success`; Okabe-Ito's tone badges and rail look as
they do today; the job page states its waiting reason once, in the banner;
the words "Discard" and "Ripped before" leave the job page; the token
contrast test holds the new pairs.

Non-goals: the ~120 inline `.alert` boxes in forms; button colours in the
other built-in schemes (reported, not fixed); which `.btn-ghost` uses should
become `.btn-link` (reported); the skip link.

## Approaches considered

**Banner.** (a) Extend `<Alert>` with a `size="banner"` branch. Rejected: the
alert is a quiet box with the icon in the tone; the banner is a leading
block, a 2px edge and an action row, and `Alert` would carry two layouts.
(b) A new `banner` block and `<Banner>` component, with `Alert` untouched.
Chosen: one block per shape, and the alert keeps its ~120 inline uses.

**Mode-dependent button fills.** (a) Percent custom properties
(`--btn-tint: 12%` in `:root`, `20%` in `.dark`) mixed in `button.css`.
Rejected: the contrast resolver reads colour tokens, not percentages, so the
button labels would stay unaudited. (b) Colour tokens for each fill and
label (`--color-btn-fill`, `--color-btn-label`, ...). Chosen: the audit
checks them, and a scheme can retune a button without touching the block.

**Review banner actions.** (a) Each caller (job page, dashboard widget)
renders its own buttons into the banner's action slot. (b) One
`ReviewBannerActions` component that takes the banner's action ids and the
callbacks the caller has. Chosen: (b), so both surfaces offer the same
buttons for the same state; `ReviewStartButtons` keeps the start gating and
is rendered inside it.

## Rulings taken while building

1. **Discard becomes Abandon on the dashboard too.** `cancelWording` returns
   "Abandon" where it returned "Discard", and the confirm dialog's title
   follows. The handoff says "called Abandon everywhere".
2. **Five success copies, not four.** `DiscReviewActions.svelte` has a fifth
   (`.disc-review-widget-success-btn`) and moves onto `.btn-success` too.
3. **Okabe-Ito values for the new tokens.** `--color-status-<name>-text`
   reads `--color-text`; `--color-on-status-<name>` is black;
   `--color-accent-3-text` and `-4-text` read `--color-text` (its tags use
   body text); `--color-toggle-off` keeps the Default value; the button
   tokens keep the Default values except `--color-btn-success` and
   `--color-on-btn-success`, which read Okabe's `--color-success` and black.
   Okabe's own `--color-status-waiting` stays.
4. **Button tokens.** `--color-btn-fill`, `-fill-hover`, `-label`,
   `-ghost-fill`, `-ghost-fill-hover`, `-pressed-fill`, `-pressed-label`,
   `-warning-fill`, `-danger-fill`, `-success`, `-success-hover` and
   `--color-on-btn-success`. The handoff suggested `--color-btn-success`; the
   rest follow the same pattern so the audit can read every label.
5. **The pressed tick is CSS.** `[aria-pressed='true']::before` draws a
   check through a `mask-image` data URL in `currentColor`; a Svelte icon
   cannot be put in a block rule.
6. **The MakeMKV banner's actions.** The dashboard has no Re-identify
   action, so the banner offers the existing recovery buttons (Retry title
   read, Rip as data disc, ISO dump, from `ReviewStartButtons`) and Abandon;
   Re-identify stays in the job page heading. The handoff asked for
   Re-identify in the banner; this keeps the two surfaces identical.
7. **The Ready banner's headline.** "Ready. Ripping starts in" followed by
   the countdown while it runs; "Ready" with the timer's Paused or held
   label otherwise.
8. **Banner regions.** A decision banner is `role="region"` labelled by its
   headline. The page-level banners keep the role and live region they have
   (`status` for live updates, none for the pause banner, and so on).
9. **Destructive icon buttons** carry `btn-danger` alongside `btn-icon`
   (three sites) so the block rule paints their hover; their scoped hover
   rules go.
10. **Usage bars** split into `usageBarColor(pct)` for CPU and memory and
    `storageBarColor(freeGb)` for disks; the old `barColor(pct, kind)` goes.

## Checks

Every label in the changed pieces at or above 4.5:1 in light and dark
(the token contrast test plus a browser probe); no white text on the bright
status fills or on warning or success; Okabe-Ito tone badges and rail
unchanged, its pills tinted with body text; a previously ripped job shows
the banner with Rip again and Abandon in it and neither in the heading; a
ripping job shows no banner and Abandon in the heading; "Discard" and
"Ripped before" absent from the job page; keyboard order inside the banner
is the link to the earlier rip, Rip again, Abandon.
