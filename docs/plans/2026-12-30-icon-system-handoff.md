<!-- Copied from the Claude Doc "ARM v3 icon system: handoff for Claude Code", https://claude.ai/artifact/8tbERnHg1vBvE7YBziYzYX (30 Dec 2026). The doc is the source; this copy travels with the plan. Empty inline code spans in the source rendered as `Glyph`, `disc-3`, `disc`, `NavList.svelte`, `arrow-left-short` and `optical-drive` where the sentence needs them. -->

# ARM v3 icon system: handoff for Claude Code

2026-12-30 · @Sam

## Goal and scope

Every icon in the ARM v3 frontend is drawn through one component, by one of our own names, from a pack a theme can replace. Today 38 icons bypass the shared Glyph component and none can be swapped by a theme.

The work is in services/ui-neu/frontend. The counts and file names below are from commit 39ff3e90 (19 Dec 2026); check them against the current branch before starting.

In scope:

- A name list the app uses everywhere, with a default pack (Google Material Symbols, outlined, weight 400) and our own small pack for what it lacks.
- Moving the 38 one-off icons onto that list and removing lucide-svelte.
- Letting a theme name an icon pack, with fallback to the default.

Out of scope:

- Colours, contrast and the status palette. Those are a separate handoff.
- Brand marks: the ARM logo PNGs, the favicon and the GitHub mark stay as they are.
- Redrawing our own icons. Their current drawings are in this doc; several are still sketches (see Open questions).

The designs are on the theme canvas, boards “Icons: Material Symbols” and “Icons: our own set”: ARM theme: Okabe-Ito.

## How it works

The app asks for an icon by our name only; a pack turns that name into a drawing. Glyph.svelte already works this way with one fixed table (src/lib/ui/glyph-names.ts), so this extends it instead of replacing it.

A name resolves in this order, first hit wins:

- The active scheme’s pack, if the scheme names one.
- Our own pack (rip, transcode, optical-drive, the disc types and so on).
- The default pack, Material Symbols.

A scheme’s pack may cover three names or all of them. Anything it leaves out falls through, so a partial pack never produces a missing icon.

What a pack is:

- A map from our names to drawings, plus one declaration of how it draws: view box, and fill or stroke with its stroke width, line cap and line join.
- Material Symbols draws filled shapes on a 0 -960 960 960 view box. Our pack and the current Glyph paths draw strokes on 0 0 24 24. The component reads the declaration; callers never know which kind they got.
- An optional filled drawing per name. If a pack has none for a name, the outline is used.

Where a scheme names its pack is an open question (see the last section). Schemes today are CSS files in static/themes plus src/lib/themes/builtin-schemes.ts and apply-scheme.ts, with user schemes in src/lib/stores/user-themes.svelte.ts. The pack choice has to work for both built-in and user schemes.

Colour and size stay with the caller, as now: icons take currentColor and a size class. A pack never sets a colour, so swapping packs cannot change contrast.

## Naming rules

Names describe what the icon means in ARM, in kebab-case, and never repeat a pack’s own name for it.

- Keep the names `Glyph` already has. gear, bell, x, question-circle, loader, check-circle and the rest stay, so existing call sites do not change.
- Same meaning, one name. Sidebar Notifications uses bell. Rename on the Files page and Edit channel both use pencil. The empty-state disc uses disc.
- Same drawing, different meaning, two names. logs and file-text both point at the pack’s description. type-movie and file-video both point at movie. A later pack can then draw them differently.
- Prefixes group a family. type- for media types (movie, tv, music, data), file- for file kinds, disc- for disc formats.
- `disc-3` becomes `disc`. It is the one existing name that changes, because the number is Lucide’s.

## Rendering rules

Outline is the default everywhere; filled is used in four named places only.

| Case | Rule |
| Default | Outline, currentColor, size from the caller (h-4 w-4 when none is given, as Glyph does now) |
| Filled: inline warning | The small yellow warning triangle beside text (“Episodes placed, a guess”, Drive Diagnostics rows) is filled, with a dark exclamation mark |
| Filled: countdown | play and pause in CountdownTimer are filled |
| Filled: transcode error | error-circle in TranscodeCard is filled |
| Marks on colour dots | check, x and the exclamation mark on 14 to 16px status dots are drawn black and thickened (the designs add a 1px same-colour stroke to the filled shape) so they hold at that size |
| Spinner | loader rotates; nothing else does. The Ripping and Transcoding status pills show the static rip and transcode icons |
| Our own pack | 24 grid, 1.5px stroke, square caps, mitre joins, no fill |

Two size limits from the designs:

- The lettered disc icons (disc-cd, disc-dvd, disc-bd, disc-uhd, disc-data) are for 24px and up. Below that, use disc beside a text label.
- At 12px the pack’s weight 400 is noticeably fainter than the old 2px strokes. Affected places: the Ripping chip in track rows and the Blu-ray tag on dashboard cards.

## Names served by the default pack

76 of our names resolve to Material Symbols (@material-symbols/svg-400 0.51.0, Apache 2.0; outline is outlined/<name>.svg, filled is outlined/<name>-fill.svg). Every pack name below was checked to exist in that package.

Ten rows are marked “no” under On the boards: they are names Glyph has today that the design boards never drew, so their pack name is a suggestion that nobody has looked at in place.

| Our name | Pack name | Variant | In Glyph today | On the boards |
| album | album | outline | no | yes |
| alert-mark | priority_high | outline | no | yes |
| arrow-left | arrow_back | outline | yes | no |
| arrow-left-short | arrow_back | outline | yes | no |
| arrow-right | arrow_forward | outline | yes | yes |
| ban | block | outline | yes | yes |
| bell | notifications | outline | yes | yes |
| braces | data_object | outline | yes | no |
| check | check | outline | yes | yes |
| check-circle | check_circle | outline | yes | yes |
| chevron-down | keyboard_arrow_down | outline | yes | yes |
| chevron-right | chevron_right | outline | yes | yes |
| chevron-up | keyboard_arrow_up | outline | yes | no |
| circle | circle | outline | yes | no |
| clean-up | cleaning_services | outline | no | yes |
| clock | schedule | outline | yes | yes |
| copy | content_copy | outline | yes | no |
| cpu | memory | outline | yes | yes |
| disc | album | outline | yes, as disc-3 | yes |
| download | download | outline | yes | yes |
| eject | eject | outline | no | yes |
| error-circle | error | filled | no | yes |
| external-link | open_in_new | outline | yes | yes |
| eye | visibility | outline | yes | no |
| eye-off | visibility_off | outline | yes | no |
| file | draft | outline | no | yes |
| file-archive | folder_zip | outline | no | yes |
| file-audio | music_note | outline | no | yes |
| file-image | image | outline | no | yes |
| file-text | description | outline | no | yes |
| file-video | movie | outline | no | yes |
| film | theaters | outline | no | yes |
| folder | folder | outline | yes | yes |
| folder-plus | create_new_folder | outline | yes | yes |
| gear | settings | outline | yes | yes |
| hard-drive | hard_drive | outline | yes | yes |
| home | home | outline | no | yes |
| identify | fingerprint | outline | no | yes |
| info | info | outline | yes | yes |
| key | key | outline | yes | no |
| list-video | video_library | outline | yes | no |
| loader | progress_activity | outline | yes | yes |
| lock | lock | outline | yes | yes |
| log-out | logout | outline | no | yes |
| logs | description | outline | no | yes |
| menu | menu | outline | no | yes |
| metadata | notes | outline | no | yes |
| minus-circle | do_not_disturb_on | outline | yes | yes |
| moon | dark_mode | outline | yes | yes |
| more-horiz | more_horiz | outline | no | yes |
| move | swap_vert | outline | no | yes |
| pause | pause | filled | no | yes |
| pause-circle | pause_circle | outline | no | yes |
| pencil | edit | outline | no | yes |
| play | play_arrow | outline, filled | no | yes |
| play-circle | play_circle | outline | no | yes |
| question-circle | help | outline | yes | yes |
| refresh | refresh | outline | yes | yes |
| search | search | outline | yes | yes |
| send | send | outline | no | yes |
| shield-check | verified_user | outline | yes | yes |
| sliders | tune | outline | no | yes |
| star | star | outline | yes | yes |
| stop-octagon | dangerous | outline | no | yes |
| sun | light_mode | outline | yes | yes |
| tag | sell | outline | no | yes |
| terminal | terminal | outline | yes | yes |
| trash | delete | outline | yes | yes |
| type-data | database | outline | no | yes |
| type-movie | movie | outline | no | yes |
| type-music | music_note | outline | no | yes |
| type-tv | tv | outline | no | yes |
| undo | undo | outline | yes | yes |
| warning | warning | outline, filled | yes | yes |
| x | close | outline | yes | yes |
| x-circle | cancel | outline | yes | yes |

## One-off icons to migrate

38 icons are drawn outside Glyph today; each row is one call site to change to <Glyph name="..."> (or its successor). Paths are under src/lib/components unless shown otherwise.

| Today | Where | Our name | Resolves to | Variant |
| Dashboard | src/lib/layout/nav.ts (raw path string) | home | home | outline |
| Notifications | src/lib/layout/nav.ts | bell | notifications | outline |
| Logs | src/lib/layout/nav.ts | logs | description | outline |
| Transcoder | src/lib/layout/nav.ts | transcode | ours | outline |
| Settings | src/lib/layout/nav.ts | gear | settings | outline |
| Help | src/lib/layout/nav.ts | question-circle | help | outline |
| Settings menu (sliders) | layout/HeaderActions.svelte | sliders | tune | outline |
| Log out | layout/HeaderActions.svelte | log-out | logout | outline |
| Menu (mobile) | src/routes/+layout.svelte | menu | menu | outline |
| Video file | files/FileIcon.svelte | file-video | movie | outline |
| Audio file | files/FileIcon.svelte | file-audio | music_note | outline |
| Image file | files/FileIcon.svelte | file-image | image | outline |
| Text file | files/FileIcon.svelte | file-text | description | outline |
| Archive file | files/FileIcon.svelte | file-archive | folder_zip | outline |
| Other file | files/FileIcon.svelte | file | draft | outline |
| Rename | files/FileRow.svelte | pencil | edit | outline |
| Move | files/FilesToolbar.svelte | move | swap_vert | outline |
| Clean up transcoder jobs | files/FilesToolbar.svelte (reuses the video file drawing) | clean-up | cleaning_services | outline |
| Loading spinner | files/FileMoveDialog.svelte, files/OrphanFoldersModal.svelte, music/music-search/MusicResultCard.svelte (three copies) | loader | progress_activity | outline |
| Play | dashboard/CountdownTimer.svelte | play | play_arrow | filled |
| Pause | dashboard/CountdownTimer.svelte | pause | pause | filled |
| Transcode error | dashboard/TranscodeCard.svelte (twice) | error-circle | error | filled |
| Search | jobs/SeriesTitlesTable.svelte, jobs/TitleGroupTable.svelte | search | search | outline |
| Empty-state disc | dashboard/EmptyDashboardPanel.svelte, shared/PosterImage.svelte, static/img/poster-placeholder.svg | disc | album | outline |
| Remove chip | handbrake/ChipPicker.svelte (a literal letter “x”) | x | close | outline |
| Movie | shared/VideoTypeIcon.svelte (Lucide Clapperboard) | type-movie | movie | outline |
| TV | shared/VideoTypeIcon.svelte (Lucide Tv) | type-tv | tv | outline |
| Music | shared/VideoTypeIcon.svelte (Lucide Music) | type-music | music_note | outline |
| Data | shared/VideoTypeIcon.svelte (Lucide Database) | type-data | database | outline |
| Disc | shared/VideoTypeIcon.svelte (Lucide Disc3) | disc | album | outline |
| Send test | notifications/ChannelRow.svelte (Lucide Send) | send | send | outline |
| Edit channel | notifications/ChannelRow.svelte (Lucide Pencil) | pencil | edit | outline |
| DVD | shared/DiscTypeIcon.svelte → static/img/disc-dvd.svg | disc-dvd | ours | outline |
| Blu-ray | shared/DiscTypeIcon.svelte → static/img/disc-bluray.svg | disc-bd | ours | outline |
| UHD Blu-ray | shared/DiscTypeIcon.svelte → static/img/disc-bluray4k.svg | disc-uhd | ours | outline |
| CD | shared/DiscTypeIcon.svelte → static/img/disc-music.svg | disc-cd | ours | outline |
| Data disc | shared/DiscTypeIcon.svelte → static/img/disc-data.svg | disc-data | ours | outline |
| Unknown disc | shared/DiscTypeIcon.svelte → static/img/disc-unknown.svg | disc-unknown | ours | outline |

Three things to know before touching these:

- The disc images cannot follow a scheme. They are <img> files with blue hex values baked in. Moving them into the component is what makes them themeable. DiscTypeIcon has tests that assert the image paths (shared/__tests__/DiscTypeIcon.test.ts, and one in dashboard/active-job-row/__tests__); they will need rewriting.
- `NavList.svelte` takes a path string. nav.ts stores each item’s icon as raw path data and NavList.svelte draws it. Change the field to one of our names.
- Media type icons carry a colour. VideoTypeIcon is coloured by --jt-icon from src/lib/jobs/type.ts. Keep that; only the drawing changes.

## Our own pack

Twelve names are ours because Material Symbols has no drawing for them or only a misleading one. The fallback is what a scheme gets if our pack is ever removed; it is not used otherwise.

| Our name | Fallback in pack | Used for | State of the drawing |
| rip | album | Ripping status pills, rail step | Approved |
| optical-drive | hard_drive | Drive cards on the Drives page | Latest revision not yet confirmed |
| disc-image | folder_zip | ISO sessions and files | Revised to use the CD disc, as asked |
| gpu-card | memory_alt | Encoder and GPU chips | Hand-edited on the board; taken from there |
| transcode | swap_horiz | Transcoding status, sidebar Transcoder | Sketch; breaks down at 16px |
| queue | queue_play_next | Queued status | Sketch |
| disc-cd | album | Music discs | Sketch; 24px and up |
| disc-dvd | album | DVD | Sketch; 24px and up |
| disc-bd | album | Blu-ray | Sketch; 24px and up |
| disc-uhd | album | UHD Blu-ray, UHD-capable drive mark | Sketch; 24px and up |
| disc-data | album | Data discs | New; “DATA” is at the limit of legibility at 24px |
| disc-unknown | album | A disc ARM could not classify | New; the dashed rim turns to speckle at 16px |

All twelve share one wrapper. The inner markup for each follows; it was copied from the board on 30 Dec 2026, so re-read the board if it has been edited since.

```
<!-- wrapper for every icon in our pack -->
<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5"
     stroke-linecap="square" stroke-linejoin="miter" aria-hidden="true">…</svg>

<!-- rip -->
<path d="M17.72 10.9A7.5 7.5 0 1 0 10.9 17.72"/><circle cx="10.25" cy="10.25" r="2"/><path d="M10.25 5.75a4.5 4.5 0 0 1 4.5 4.5" stroke-linecap="butt"/><path d="M17.25 13.25V20.5"/><path d="M13.9 17.6l3.35 3.5 3.35-3.5"/>

<!-- optical-drive -->
<g transform="translate(0 1.5)"><path d="M7 3h10l3.75 4.5H3.25Z" stroke-linejoin="round"/><path d="M3.25 7.5v5h2.9M20.75 7.5v5h-2.9" stroke-linejoin="round"/><path d="M6 10.25h12"/><path d="M8.54 10.25A6 4.1 0 1 0 15.46 10.25"/><ellipse cx="12" cy="13.9" rx="1.5" ry="1"/></g>

<!-- disc-image -->
<path d="M6 2.75h8l5 5V20a1.25 1.25 0 0 1-1.25 1.25H6A1.25 1.25 0 0 1 4.75 20V4A1.25 1.25 0 0 1 6 2.75Z"/><path d="M13.75 3v5h5"/><circle cx="11.9" cy="14.6" r="4.25"/><circle cx="11.9" cy="14.6" r="1.2"/>

<!-- gpu-card -->
<path d="M1 2.75h1.75"/><path d="M2.75 2.75V21.5"/><path d="M2.75 6.75H22A1.25 1.25 0 0 1 23.25 8v8.5A1.25 1.25 0 0 1 22 17.75H2.75"/><circle cx="8.75" cy="12.25" r="3.25"/><circle cx="17.25" cy="12.25" r="3.25"/><path d="M5.5 17.75v2.5H10v-2.5" stroke-width="1"/><path d="M11.75 17.75v2.5h5.5v-2.5" stroke-width="1"/>

<!-- transcode -->
<rect x="7" y="8" width="10" height="8" rx="1.25"/><path d="M10.75 10.25v3.5l3-1.75Z" fill="currentColor"/><path d="M3.75 9.5A8.6 8.6 0 0 1 18.5 5"/><path d="M18.75 1.75V5.25h-3.5"/><path d="M20.25 14.5A8.6 8.6 0 0 1 5.5 19"/><path d="M5.25 22.25V18.75h3.5"/>

<!-- queue -->
<rect x="3.75" y="12.5" width="16.5" height="8" rx="1.25"/><path d="M6 9.25h12"/><path d="M8.25 6h7.5"/>

<!-- disc-cd, disc-dvd, disc-bd, disc-uhd, disc-data: same disc, different label and font-size -->
<!-- CD 7.4 · DVD 6.6 · BD 7.4 · UHD 6.6 · DATA 5.6 -->
<circle cx="12" cy="8.5" r="7"/><circle cx="12" cy="8.5" r="2"/><text x="12" y="22.6" text-anchor="middle" font-family="Arial, Helvetica, sans-serif" font-size="7.4" font-weight="800" fill="currentColor" stroke="none">CD</text>

<!-- disc-unknown -->
<circle cx="12" cy="8.5" r="7" stroke-dasharray="2.2 2.2" stroke-linecap="butt"/><circle cx="12" cy="8.5" r="2"/><text x="12" y="22.6" text-anchor="middle" font-family="Arial, Helvetica, sans-serif" font-size="7.4" font-weight="800" fill="currentColor" stroke="none">?</text>
```

The lettered discs use live <text>, which depends on the viewer’s fonts. Convert the letters to paths before shipping so they render the same everywhere.

## Order of work

Each step leaves the app working, so they can land as separate changes.

- Make the component pack-aware. Extend Glyph.svelte to take a pack’s draw declaration (view box, fill or stroke) and an optional filled prop. Keep the current paths as a pack so nothing changes visually yet.
- Add the default pack. Bring in the 76 Material Symbols drawings as data keyed by our names. Import only those, not the whole package. Add our own pack of twelve.
- Switch the lookup order to scheme pack, our pack, default pack. At this point every existing Glyph call site changes appearance at once; check the screens against the canvas.
- Migrate the one-offs from the table above, one area at a time: sidebar and header, Files page, dashboard, jobs tables, notifications, then disc types. Rename disc-3 to disc.
- Remove what is left over. Drop lucide-svelte from package.json, delete static/img/disc-*.svg and the three hand-rolled spinners, and rewrite the DiscTypeIcon tests.
- Let a scheme name a pack. Add the setting, the fallback, and one small test pack that overrides two or three names to prove the path.
- Document it in static/style-guide.html: the name list, how to add a name, how to add a pack.

## Acceptance checks

- No <svg in src outside Glyph.svelte and BrandMark.svelte.
- No import from lucide-svelte, and it is gone from package.json.
- No static/img/disc-*.svg; disc types take the text colour in light and dark.
- The name type lists every name in this doc, and a name with no drawing in any pack fails the type check or a unit test, not at runtime.
- A test pack that overrides two names changes those two icons and no others.
- A scheme with no pack renders exactly as the default.
- Only loader animates, and it stops under prefers-reduced-motion.
- Icons that carry meaning on their own keep an accessible label (the label prop); decorative ones stay aria-hidden.
- The built bundle contains only the drawings in the name list, not the full Material Symbols set.

## Open questions

None of these block steps 1 to 5.

- Where does a scheme name its pack? A CSS custom property in the scheme file, a field in builtin-schemes.ts, or a field on the stored user scheme. This decides whether user-made schemes can pick a pack.
- Can a user upload a pack, or only choose from built-in ones? Uploaded SVG would need sanitising before it is rendered.
- Small sizes. transcode, gpu-card, optical-drive and disc-unknown lose detail at 16px. Either draw a simpler 16px form for each or set a minimum size.
- 12px icons. Weight 400 is faint at 12px. Options: raise those two places to 14px, or ship weight 500 for small sizes.
- `arrow-left-short`. It maps to the same pack drawing as arrow-left. Merge the two names or keep both.
- Ten names never drawn on the boards (copy, key, eye, eye-off, braces, list-video, circle, chevron-up, arrow-left, arrow-left-short). Their pack names are suggestions.
- Disc lettering. Plain letters under a disc, not the format logos. Confirm that is the final direction before the letters are converted to paths.
- `optical-drive`. The latest revision (flatter disc, slot drive) has not been confirmed.



