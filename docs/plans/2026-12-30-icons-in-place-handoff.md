<!-- Copied from the Claude Doc "ARM v3 icons in place: handoff for Claude Code", https://claude.ai/artifact/Ju72B4itCmCu2uqDu2wAPA (30 Dec 2026). The doc is the source; this copy travels with the plan. The tables are restored from the doc's rendering. -->

# ARM v3 icons in place: handoff for Claude Code

2026-12-30 · @Sam

## Goal and scope

Put the icons the designs show onto the components that exist today: status badges, the review status bar, notices, chips, drive cards, job actions and tabs. The icon pack is assumed to be in place; this is only about which icon goes where, at what size.

The icon pack implementation was not on any pushed branch when this was written, so nothing here was checked against it. Names are the ones in ARM v3 icon system: handoff for Claude Code. If a name differs in the implementation, the implementation wins.

File paths and current behaviour are from `integration/all-prs-11` at `517cefe2c` (30 Dec 2026), under `services/ui-neu/frontend/src/lib/components` unless shown otherwise.

In scope:

- Adding an icon where a designed component has one and the code has none.
- Changing an icon where the code's choice differs from the design.
- Removing an icon or dot the design replaced.

Out of scope:

- Colours, fills and borders of those components. The designs also change them (solid notice bars, bright status fills, bordered drive strips); that is a separate handoff, and every placement here works on the current styling.
- The 38 one-off migrations, which the first handoff covers.

The designs: ARM theme: Okabe-Ito. Board names are given per section.

## Rules for every placement

An icon sits before its text, takes the text colour, and is outline unless this doc says filled.

| Where | Icon size | Gap to text |
| --- | --- | --- |
| Job page status badge (hero) | 26px | 10px |
| Large status pill, notice bar, review status bar, drive card tile | 20px | 8px |
| Job action buttons | 18px | 8px |
| Section tabs, inline filled warning, System "Run system check" | 16px | 6 to 8px |
| Chips, small buttons, mark on a chip's colour dot | 14px | 5 to 6px |
| Track row status chip, tag on a dashboard card, select chevron | 12px | 5 to 6px |

- Colour. `currentColor` always. On a coloured fill the text is black, so the icon is black.
- Meaning never rests on the icon alone. Every placement here sits beside text, so the icon is `aria-hidden`. Icon-only buttons keep their `aria-label`.
- Motion. Only `loader` spins, and it stops under `prefers-reduced-motion`.
- Alignment. Centre the icon on the first line of text; in a two-line notice it aligns to the title line, not the block.

## Job status badge

Every status gets its own icon on the job page's large badge. Today `shared/StatusBadge.svelte` shows one icon only, a spinning `disc-3`, and only while work runs.

Board: "Job detail states", section Status badge. Component: `shared/StatusBadge.svelte` (`size="hero"`), wording from `src/lib/jobs/status-format.ts`.

| Status key | Badge wording | Icon | Notes |
| --- | --- | --- | --- |
| `created`, `preparing` | Identifying | `loader` | Spins. The only moving one |
| `awaiting_review` | Waiting for review | `clock` | |
| `identified` | Queued to rip | `clock` | |
| `ripping` | Ripping | `rip` | Static; replaces the spinning disc |
| `ripped` | Ripped, waiting for a session | `check-circle` | |
| `ripped_partial` | Ripped with failures | `warning` | Outline |
| `transcoding` | Transcoding | `transcode` | Static; replaces the spinning disc |
| `complete` | Complete | `check-circle` | |
| `transcode_failed` | Transcode failed | `x-circle` | |
| `transcode_cancelled` | Transcode cancelled | `ban` | |
| `failed` | Failed | `x-circle` | |
| `abandoned` | Abandoned | `ban` | |

Five statuses the code names were not drawn. Suggested, by the same families:

| Status key | Badge wording | Suggested icon |
| --- | --- | --- |
| `awaiting_user_id` | Waiting for an ID | `clock` |
| `ripped_awaiting_identify` | Ripped, waiting for an ID | `clock` |
| `waiting_identify` | (short label) | `clock` |
| `done` | (short label) | `check-circle` |
| `done_partial` | (short label) | `warning` |

What to change:

- Put the status-to-icon map beside `statusColor` in `status-format.ts`, so the badge, pills and any later surface share it. An unmapped status gets no icon.
- Remove the `WORKING` set and the `badge-hero-spin` class from the badge; spin only when the icon is `loader`.
- The small badge (`size="sm"`) stays text only, with one exception in the next list.

Smaller status pills that carry an icon in the designs:

- Track row rip status (board "Job detail states", Track rows): only Ripping has one, `rip` at 12px. Queued, Done, Failed and Cancelled are text only.
- Large status pill on the token sheet (20px icon): Ripping `rip`, Waiting `clock`, Failed `x-circle`, Abandoned `ban`. This is the same map as the hero badge at a smaller size.

## Review status bar

The pulsing blue dot at the left of the review panel's status bar becomes a 20px icon that names the state. Only the "Reading titles" icon moves.

Board: "Review status bar: heading icons". Component: `dashboard/disc-review/DiscReviewStatusBar.svelte`; the label comes from `reviewStatusLabel()` in `src/lib/jobs/review-card.ts`.

| Label | Flag that selects it | Icon |
| --- | --- | --- |
| Already ripped: Rip again or Discard | `previouslyRipped` | `refresh` |
| MakeMKV cannot read this disc | `titles === 'failed'` | `stop-octagon` |
| Confirm the title: use it or search | `suggestion` | `question-circle` |
| Reading titles with MakeMKV... | `titles === 'pending'` | `loader`, spinning |
| Ready: Review & Start | `reviewGate` | `play-circle` |
| Ripped: Apply Session | `postRip` | `check-circle` |
| Ripped: Needs Identity | `rippedNeedsIdentity` | `tag` |
| Awaiting Review | none of the above | `clock` |

What to change:

- `reviewStatusLabel()` returns a string, and the bar cannot tell the states apart from it. Return the icon name with the label (one function, same first-match order), and pass it to the bar as a prop.
- Delete `.disc-review-widget-status-dot` and its `pulse` keyframes.
- The countdown on the right of the bar is unchanged.

## Notices and the pause banner

Every notice gets a 20px outline icon for its tone, before the title. Today almost none have one: the `.alert` classes are written by hand in about 50 files (41 danger, 30 warning, 9 success, 9 info uses).

Boards: "Okabe-Ito scheme: tokens" (Tones), "Settings: System", "Transcoder", "Settings: Drives", "Dashboard".

| Tone | Class today | Icon |
| --- | --- | --- |
| Success | `alert-success` | `check-circle` |
| Warning | `alert-warning` | `warning` (outline) |
| Danger | `alert-danger` | `stop-octagon` |
| Info | `alert-info` | `info` |
| Hold for review | `alert-warning` + `.dashboard-pause-dot` | `pause-circle` |

What to change:

- Make one notice component. A shared `Alert` (tone, optional title, body slot, optional action link) that draws the icon, then move call sites onto it. Editing the icon into 50 files by hand will drift. `shared/FeedbackAlert.svelte` is the natural first caller.
- Dashboard pause banner (`src/routes/+page.svelte`, about line 112): replace `.dashboard-pause-dot` with `pause-circle`. `pauseBannerText()` has two variants, hold for review and ripping paused; only the first was drawn. Use `pause-circle` for both unless told otherwise.
- System summary (`shared/SystemHealthGrouped.svelte`): the problem notice uses `x-circle` today; the design uses `stop-octagon`. The all-clear notice already uses `check-circle`.
- Inline feedback beside buttons (for example `.job-actions-feedback`) is not a notice and gets no icon.

`shared/StatusStrip.svelte` is a different component, a one-line state of an async action, and already has its own icon per tone (`check-circle`, `loader`, `x-circle`, `warning`, `info`). It was not redrawn; leave it.

## Chips and marks on colour dots

A chip that reports a check result shows a small colour dot with a black mark on it, then neutral text. Today the same chips put a bare `check` or `x` glyph in the text colour.

Boards: "Settings: System" (Storage and Services), "Okabe-Ito scheme: tokens" (Pills, chips row).

| Result | Dot colour | Mark | Example |
| --- | --- | --- | --- |
| Pass | Success green | `check` | Exists, Writable, Docker socket |
| Fail | Error orange-red | `x` | Not writable, Missing |
| Caution | Waiting yellow | `alert-mark` | UHD not verified |
| Neutral fact | no dot | none | 412 GB free, Local disk, This server |

How the mark is built:

- A 14px round dot in the status colour (16px in the drive status strip), with the mark drawn at the dot's full size on top, in black.
- The mark is thickened so it holds at that size: the designs add a same-colour stroke of about 1px to the filled shape. If the pack implementation has a heavier weight available, use that instead.
- Make it one small component (`StatusMark`, taking a result) so the dot and the mark cannot be separated.

Call sites:

- `shared/StoragePathItem.svelte`: the Exists and Writable chips (`check` / `x` at `h-3 w-3` today).
- `shared/ServiceItem.svelte`: the per-dependency chips (`d.ok ? 'check' : 'x'`).
- `drives/drive-card/DriveCardFull.svelte`: the UHD chip, which uses a faint `info` glyph today (`.drive-card-uhd-info`).
- `settings/DriveDiagnosticsPanel.svelte`: the "OK" at the right of a healthy row.

## Drives page

The drive card swaps the hard-drive icon for our optical drive, and each state gets a marked dot in its status box.

Boards: "Settings: Drives, dark" and "light".

| Element | File | Today | Design |
| --- | --- | --- | --- |
| Card tile icon | `drives/drive-card/DriveCardEssentials.svelte` | `hard-drive`, `h-5 w-5` | `optical-drive`, 20px |
| Media chip ("Blu-ray inserted", "No disc") | `DriveCardEssentials.svelte` | `disc-3`, `h-3 w-3` | `disc`, 14px, only when a disc is in; "No disc" has no icon |
| Header status pill | `drives/drive-card/DriveCardHeader.svelte` | `circle`, `h-3 w-3`, before the text | No icon; the filled pill carries the state |
| Status box: Ready | `DriveCardFull.svelte` | varies | `check` mark on a green dot, 16px |
| Status box: Not connected | `DriveCardFull.svelte` | varies | `alert-mark` on a yellow dot, 16px |
| Status box: Error | `DriveCardFull.svelte` | varies | `x` mark on an orange-red dot, 16px |
| Status box: Ripping | `DriveCardFull.svelte` | varies | Blue dot with a small black centre dot, no glyph |
| UHD not verified chip | `DriveCardFull.svelte` | `info`, faint | `alert-mark` on a yellow dot, 14px |
| Settings buttons | `DriveCardFull.svelte` | `gear` | `gear`, unchanged |

Drive Diagnostics (`settings/DriveDiagnosticsPanel.svelte`):

| Element | Today | Design |
| --- | --- | --- |
| Run Check button | `refresh`, spins while busy | `refresh`, 14px. Keep the spin while busy: it is the one place besides `loader` where an icon turns, because the icon is the busy indicator |
| Summary notices (udev rule, "4 drives Issues Found") | plain `.alert` | `warning`, 20px, as in Notices |
| Per-drive warning line | `warning`, outline, `h-3 w-3` | `warning`, filled, 16px, yellow with a dark exclamation mark |
| Healthy row | text | `check` mark on a green dot, then "OK" |
| Panel heading | `shield-check` | unchanged |

## Job editor

Most of the job editor already has the right icons; the changes are a renamed disc, one tab, and a spinner while an action runs.

Boards: "Job editor: ripping (TV)", "Job detail states".

| Element | File | Today | Design |
| --- | --- | --- | --- |
| Re-identify | `jobs/JobActions.svelte` | `refresh` | `refresh`, 18px. Unchanged |
| Abandon | `JobActions.svelte` | `ban` | `ban`, 18px. Unchanged |
| Re-identify, Abandon while working | `JobActions.svelte` | Icon stays; only the text changes to "Identifying..." | `loader`, spinning, replaces the icon; text reads "Re-identifying..." / "Abandoning..." |
| Rip again | `JobActions.svelte` | `disc-3` | `rip` |
| Cancel transcode, Delete | `JobActions.svelte` | `minus-circle`, `trash` | Unchanged; not redrawn |
| Disc tab | `jobs/JobTabs.svelte` | `disc-3` | `disc`, 16px |
| Metadata tab | `JobTabs.svelte` | `braces` | `metadata`, 16px |
| Log tab | `JobTabs.svelte` | `terminal` | `terminal`, 16px. Unchanged |
| Title and Episodes tabs | `JobTabs.svelte` | `search`, `list-video` | Not drawn; keep |
| "Why this match" link | `jobs/MatchWhy.svelte` | check current | `chevron-right`, 12px, after the text |
| "Raw metadata" section toggle | `jobs/JobRawMetadata.svelte` | check current | `chevron-right`, 14px, before the heading; rotates when open |
| "Episodes placed, a guess" | review facts | check current | `warning`, filled, 16px, before the text |
| Log search field | `jobs/JobLogPanel.svelte` | check current | `search`, 14px, inside the field at the left |
| Track row status: Ripping | track rows | none | `rip`, 12px, in the chip |

Track row actions are labelled buttons, Cancel and Re-rip, with no icon. The prototype also carries a compact icon-only variant; if that ever ships, Cancel is `x`, Re-rip is `undo`, and the overflow menu is `more-horiz`, each in a 30px button with an `aria-label`.

Four rows say "check current": the design shows the icon, but the matching markup was not read for this doc.

## Dashboard and smaller placements

| Element | File | Today | Design |
| --- | --- | --- | --- |
| Disc type tag on a job card ("Blu-ray") | `dashboard/JobCard.svelte` | `DiscTypeIcon` image, `h-3.5 w-3.5` | `disc`, 12px, plain. The lettered disc icons are too small here |
| Media type on a job row | `dashboard/JobRow.svelte` → `shared/VideoTypeIcon.svelte` | Lucide icon, coloured by `--jt-icon` | `type-movie`, `type-tv`, `type-music`, `type-data`; keep the colour |
| Review panel fact: "Episodes placed, a guess" | `dashboard/disc-review/DiscReviewFacts.svelte` | check current | `warning`, filled, 16px |
| Status filter and Actions menu | `dashboard/AllJobsPanel.svelte`, `BulkActionsMenu.svelte` | `chevron-down` | `chevron-down`, 12px. Unchanged |
| Run system check | `shared/SystemHealthGrouped.svelte` | `refresh`, spins while loading | `refresh`, 16px. Keep the spin while loading |
| Theme toggle | `layout/HeaderActions.svelte` | `sun` / `moon` | Unchanged |
| Sidebar and header | `layout/NavList.svelte`, `HeaderActions.svelte` | Raw paths | Covered by the first handoff |

The lettered disc icons (`disc-dvd`, `disc-bd` and so on) have no confirmed placement yet; see Open questions.

## Where the designs show no icon

These were drawn without an icon on purpose; do not add one for consistency.

- Small status badges on dashboard cards and tables ("Ready: review", "Complete", "Abandoned", "Queued", "Done", "Failed", "Cancelled"). The one exception is the Ripping chip in track rows.
- Session tags (Movie, TV, Music, ISO, Data, Built-in, Custom) and the IMDb source pill.
- Result badges (OK, Problem, Warning, Info). `shared/ServiceItem.svelte` puts a glyph in this badge today (`b.glyph`); the design has text only.
- The header status pill on a drive card.
- Stage rail steps and status dots: plain colour, no glyph.
- Neutral fact chips (free space, disk type, "This server").
- Labelled Cancel and Re-rip buttons in track rows.

## Order of work and checks

Smallest and safest first; each step can land on its own.

- Renames with no visual decision: `disc-3` to `disc` in tabs, chips and buttons; `hard-drive` to `optical-drive` on the drive card; `braces` to `metadata` on the Metadata tab; Rip again to `rip`.
- Status map: add the status-to-icon map in `status-format.ts`, use it in `StatusBadge` (hero), then in the track row Ripping chip.
- Review status bar: return the icon with the label, replace the dot.
- Status marks: build the dot-with-mark component, use it in the System chips, the drive status box, the UHD chip and Drive Diagnostics.
- Notices: build the shared notice component with its tone icon, move `FeedbackAlert` and the dashboard pause banner first, then the rest area by area.
- Working state on job actions: swap the icon for `loader` while Re-identify or Abandon runs.

Checks:

- Every status in `statusColor()` either has an icon in the map or is listed as deliberately without one.
- On the job page badge, only Identifying moves.
- The review status bar shows a different icon for each of the eight labels, and no pulsing dot.
- No `.alert` in `src` is written by hand outside the shared notice component.
- Pass, fail and caution chips read correctly in greyscale: the mark differs, not only the dot colour.
- Nothing in "Where the designs show no icon" gained one.
- Existing tests that look for `disc-3`, the status dot or the pause dot are updated, not deleted.
- Light and dark both checked against the boards for each area.

## Open questions

- Five undrawn statuses. `awaiting_user_id`, `ripped_awaiting_identify`, `waiting_identify`, `done`, `done_partial` have suggested icons only. Confirm or change.
- Two clocks. Waiting for review and Queued to rip both use `clock`, and so would the waiting-for-ID statuses. They differ by colour and wording only.
- Lost motion. Ripping and Transcoding no longer spin on the job page badge. If a sign of activity is wanted there, it needs a new decision; the stage rail and progress line still move.
- Ripping paused banner. Only Hold for review was drawn. `pause-circle` is assumed for both.
- Result badges. The design's OK and Problem badges have no icon but `ServiceItem` has one today. Removing it is assumed.
- Lettered disc icons. `disc-dvd`, `disc-bd`, `disc-uhd`, `disc-cd` need 24px. The review panel's Disc row and the job page's Disc type fact are the likely homes, but the boards show them only at 16px, where the letters cannot be read.
- Metadata tab. The design uses `metadata` (lines); the app uses `braces`. Lines are assumed.
- 12px icons. The Ripping chip and the card's disc tag are faint at the pack's weight. Raise to 14px or use a heavier weight.

## Rulings taken at planning (30 Dec 2026)

Resolved against the design boards (canvas "ARM theme: Okabe-Ito", https://claude.ai/artifact/KimRz9DaGtTTZeC7v3YDmV) and the merged icon-pack implementation, before the plan was written:

- The five undrawn statuses take the suggested icons. `pause-circle` serves both pause banner variants. The result badge in `ServiceItem` loses its glyph. The Metadata tab uses `metadata`.
- The Ripping track chip and the job card's disc tag draw at 14px; chevrons stay at 12px.
- The drive card's status box is the `StatusStrip` in `DriveCardEssentials.svelte` (not `DriveCardFull.svelte`). The boards draw it with the 16px marked dot, so the strip gains an opt-in marked presentation that only the drive card turns on; the strip's other callers keep their tone icons.
- The mark, as the boards build it: a round span in the status colour (14px in chips, 16px in the strip), the Material glyph at the dot's full size, filled black, with a same-colour stroke of 50 units on the 960 grid and round joins. Ripping is a plain blue dot with a small black centre and no glyph.
- Compact icon-only track actions stay a prototype; labelled Cancel and Re-rip ship without icons.
- Already done by the icon-pack work and not repeated here: `disc-3` is gone, the hero badge draws `loader`/`rip`/`transcode` with only the loader spinning, the Disc tab and the job card's disc tag draw `disc`, the job row media types draw `type-*`.
