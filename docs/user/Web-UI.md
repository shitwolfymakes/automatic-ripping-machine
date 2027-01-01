# Web UI

The v3 UI is a SvelteKit (Svelte 5) single-page app served over HTTPS by nginx at
**`https://<host>:8081`**. It talks to the backend over REST and a WebSocket, so
job progress and drive state update live without refreshing.

> The v2 Flask UI and its screenshots no longer apply — v3 is a different
> application. This page describes the pages and what they do; the exact layout
> evolves through the alpha, so treat names as a map, not a pixel reference.

## Logging in

- **`/login`** — sign in. The seeded account is `admin` / `admin` on a fresh
  install.
- **`/change-password`** — you're sent here automatically on first login and
  cannot use the rest of the app until you set a new password (the backend
  returns 403 on every other endpoint until you do).

## Dashboard

**`/`** is the landing page after login: your drives, in-flight rips and
transcodes, and the job list (card or table view, filterable by status and
type), updated live over the WebSocket. Each drive card shows its state (idle,
reading, ripping, tray open), toggles the drive between **Auto** and **Manual**
rip mode, and has a **Start rip** button for a disc already in the tray (how you
rip when auto-rip is off, optionally pinning a session for that disc).

## Jobs

**`/jobs/:id`** is one job in detail: the disc that was identified, its tracks,
per-track rip progress, and any transcode sessions applied to it. From here you
can act on a job (e.g. resolve an unidentified disc, or abandon it).

The page is split into tabs. **Disc** lists the titles, grouped as on the
dashboard's review card while the disc is at review (the kept titles, the
families of other versions and left-out playlists under them, and what is not
content), with the card's controls: **Start rip**, the session, **Retry
titles** and the auto-start countdown. **Title** holds the title search (the
album search on a CD). **Episodes**, on TV jobs, matches the titles to
episodes, as described below. **Metadata** shows the disc fingerprints and the
raw metadata, and **Log** streams the job's log. Title and Episodes show only
while the job can still be resolved: they go once the job is locked and come
back at Ripped.

A session that is applied but held shows a note saying why and what releases
it: transcoding is off or no GPU can run its encoder (with a link to the
setting), its output already exists (with the paths, and **Overwrite** or
**Replace the earlier rip's output** where that is safe), no track gives it an
output, its output path can't be filled, it doesn't match the job's media type,
one of its presets was deleted, or it files a disc backup and the job was
ripped as titles. A session applied before the rip waits for the rip to
finish and has no note. Every note has a **Withdraw** button, and a session
that is only waiting has one on the job page; it drops the session from the
job, and applying it again undoes that.

The job header has a **Movie | TV** switch. A disc of same-length episodes is
treated as TV automatically; flip the switch if ARM guessed wrong. Switching to
Movie asks first when any track already has a hand-set episode. The title
search offers the same Movie/TV toggle (it defaults to TV for episodic discs),
and applying a result stores the show's TMDb, IMDb and TVDB ids so episodes can
be matched.

Before a DVD or Blu-ray rips, the **Rip** line says whether ARM will rip the
**Full disc** or only the **Single titles** you ticked, and why. With the
**Auto** rip method, ARM adds up the sizes of the ticked titles and compares
them with every title MakeMKV would write: from the threshold in Settings,
Ripping, upwards it rips the full disc in one pass, and below it only the
ticked titles. Changing a tick, the rip method or the threshold updates a disc
that is still waiting. **Change** sets the method for that one disc, and
**Use the settings** undoes it. When MakeMKV lists a title that has no row
on the page, ARM rips single titles whatever the method, and the line says so:
a full-disc pass would write that title too and shift the files of the titles
after it. While MakeMKV is still reading a Blu-ray's titles there is no Rip
line yet, and an unticked row does not say whether it will rip.

The **Episodes** tab's header names the source that
placed the episodes (TheDiscDB, TMDb, TVmaze or TVDB), whether that placement
was applied or is only a guess, and how many tracks are placed. An
**Automatic** line reads the settings that did the placing: TheDiscDB's
standing (on and looked up before online sources, ranked after one of them,
not in the TV shows list, or off), whether confident matches are applied, the
TV shows ranking and the runtime tolerance, with a link to Settings. An
**Output** line shows the session and folder the tracks are named into.

Each row shows the track's placement, its output name, and a mark only where
it differs from the header's source: **you** for a value set by hand,
**guess** with the score, **skip?** when the source would leave the track out,
another source's name, or "same episode as" another track. Click a placement to
pick a season and episode; the pick saves at once. Click an output name to
type the track's own; Enter or leaving the field saves it, Esc restores it,
and an emptied name goes back to the automatic one. A row you changed shows
**Revert**, which drops what was set by hand.

Under the header, one button per source that can place episodes (TheDiscDB,
TMDb, TVmaze, TVDB) shows its rank in your TV shows list and its result for
this disc ("6 of 7, guess 0.50", "6 of 6 exact", "No entry for this disc",
"No match", "Not run", "Lookup failed", or "Not set up" when it is switched
off or has no key). Click one to preview it: each row shows its placement
now, what that source proposes, and its output name after the apply, and a
bar says how many tracks change and that nothing is saved yet. For TMDb,
TVmaze and TVDB an Options row sets the season, disc and tolerance, and
**Preview again** re-runs the preview with them. **Pin and apply <Source>**
places the tracks from that source and pins it for this job, over the source
applied now and your settings order; **Discard** drops the preview. A pinned
source reads "pinned for this job" in the header, and **Unpin** goes back to
the settings order. **Fill the rest** places the tracks you have not set by
hand from the source you picked. Guests see the tab read-only.

Each row also shows what the rip did, or will do, with its title. Before
Start, an unticked title reads **skipped at Start** (per-title and auto
methods) or **rips, not transcoded** (whole disc), and its Output name cell
reads "Not transcoded". While the disc rips, the title being read shows its
percent. Afterwards a title that was never ripped (unticked at Start, or
cancelled) reads **not ripped** with "No file", and its Include box is locked,
as on the tracks table: rip the disc again to get it. A title MakeMKV did not
list reads the same once the rip starts, and no rip gets that one. A title shorter than the
minimum length the rip used reads **not ripped: under m:ss**; a title whose rip
failed reads **rip failed** and keeps its name, since a later rip writes it.
Placement stays editable in every state.

Each video title's row shows its **category**: the main feature, an episode,
or a kind of extra (trailer, featurette, deleted scene, behind the scenes,
interview, short, or other). ARM takes it from TheDiscDB or, with no role, from
the title's length. An admin can pick one from the row's select; **Auto** hands
the choice back. The category decides which of the session's output paths names
the file (see Output path tokens). CD tracks, data dumps and disc images have no
category.

An admin can name a title by hand from its row. The **title editor** has a
**Match** mode, which searches the provider Settings chose for the title's type
(type a name, a year or an IMDb id and press Search, then open a result), and a
**Manual** mode, which starts from what the track has now. Both open the same
fields: title, year, Movie or Series, a poster URL, an **Edition** name for a
version of the film and, on a series track, the episode number and name. Apply
saves them on the track as your own values, which outrank what the disc or a
provider said; the episode fields are sent only when you changed them. On a
series track with no title of its own, leave the title blank to save the
episode alone: the track keeps the show's title and year. **Clear
Override** hands the title back to the job's. The row's **Edition** field edits
the same name in place: **Edited** marks a name you set, the revert arrow
returns to the disc's name and the cross clears it.

The **Filename** cell shows the name the output file will get. Click it to type
your own; **Save** marks the file custom, so it stops following the session's
output path, and **Use generated name** hands the name back to the automatic
sources. Guests see the name only.

When a disc holds the film more than once (another angle, a 2D/3D twin, a copy
without chapters, a longer cut), the review card folds those titles into one
**Which version of the film to keep** panel. Pick a view and an angle, one of
the other versions, or **All versions**, which ticks every title of the set in
one save. **Keep more than one** turns the choice into checkboxes and offers an
**Edition name** for each kept version; the name becomes the `{edition?}` token
in the file name. The **Versions** row above the panel says whether the job
keeps one version per film or every version, and whether that came from the
session, is ARM's default, or was changed for this job.

When MakeMKV cannot read a disc's titles, the review card says so in its
status bar, Start is replaced, and the backend's reason (a timed-out scan, an
unknown volume key, an expired MakeMKV build) is shown with what you can do
about it. **Retry title read** asks MakeMKV to scan the disc again. At the
review gate two whole-disc copies are offered as well: **Rip as data disc**
copies the disc's files the way a data disc rips, and **ISO dump** writes one
ISO image. Both take what the drive returns, so an encrypted disc stays
encrypted. **Eject** ends the job and opens the tray. The three rip actions
are admin-only, and while one runs the others wait.

When a media type's **Apply confident matches** switch is off (Settings ›
Identification › Trust), a match ARM found waits for you instead of being
applied. The review card on the dashboard and the job page show **ARM found a
match** with the title, year and source. **Use this title** applies it: the
rip starts, or the review countdown starts when discs are held for review,
and a paused ripper keeps it held.
**Search instead** opens the title search. The disc is held with no countdown
until you do one or the other; **Start rip** without confirming rips a
placeholder you name afterwards.

When several titles fit the disc closely and none stands out, the card lists
them with their year, kind and how well each fits, best first; **Use this** on a
row identifies the disc with it. With **Pick the best close match** on for that
kind (Settings › Identification › Trust), ARM applies the top row itself when it
clearly leads the rest, and only a near tie reaches you. An audio CD whose track
layout fits several releases shows them the same way.

**`/logs`** and **`/logs/:job_id`** show the structured logs; **`/files`**,
**`/notifications`** and **`/transcoder`** cover the file browser, the
notification history and the transcode queue.

## Settings

**`/settings`** is the Settings page, split into tabs:

- **API Keys**, **Identification** and **Ripping**: how discs are identified, the API
  keys, and rip behaviour. Every field is documented in
  [Configuration § Identification and Keys](Configuring-ARM#identification-and-keys)
  and [§ Rip / transcode behaviour](Configuring-ARM#rip--transcode-behaviour).
- **Sessions**: **sessions** are named bundles of transcode work you apply to a
  job (a drive can have a default session so finished rips transcode
  automatically), plus the **rip presets** (how titles are pulled off the disc:
  which MakeMKV behaviour, or a full-disc ISO dump) and **transcode presets**
  (the HandBrake/abcde profiles, e.g. *H.265 1080p*, *music → FLAC*). Built-in
  presets are seeded on first boot, so you can ignore all of this until you want
  to customize output. A movie or TV session's editor also has an **Extras**
  section: one output path per kind of extra, each on the **Folders** preset
  (its own folder in the film's or the show's folder), the **Suffix** preset
  (Plex's file-name ending such as `-trailer`; for a film, only in a folder that
  holds one film) or **Custom**, where `{extra_title}` is the extra's title. A
  show's extras go at show level, since a disc's extras often have no season;
  a Custom TV template that uses `{season}` should write it as `{season?}`. A
  title that episode matching could not place is not treated as an extra: it
  stays in the season folder under its disc and track number. The
  presets follow the transcode preset: a session without one has no
  `{transcode_slug}` and ends each path in `.mkv`.
- **Drives**: the optical drives ARM knows about. Enroll a drive here to give
  it an `arm-ripper-<serial>-<id>` container.
- **Transcoding**, **Notifications**, **Interface**, **Themes**, **Users** and
  **System**.

### Output path tokens

A session's output path is a template such as
`{title} ({year?})/{title} ({year?}) - Track {track} - {transcode_slug}.{ext}`.
Each `{token}` is filled from the job; the token chips under the field list the
ones allowed for the session's media type.

A token written with a trailing `?`, like `{year?}`, is **optional**. When the
job has no value for it, ARM drops the token together with brackets that wrap
only it and the space before it, so `Title ({year?})` becomes `Title`. A plain
`{year}` is required: applying the session to a job without a year fails and
asks you to add one. `{ext}` and `{transcode_slug}` can't be optional because
they always have a value.

The built-in sessions use `{year?}`. A session you cloned from a built-in
before this change keeps `{year}`; edit its output path to add the `?`.

Two movie tokens name the versions of a film. `{edition?}` is the track's
edition (Director's Cut) and, when the job keeps two or more versions of the
film, a name that tells them apart: the cut, 3D or 2D, Angle 2, so a disc that
keeps a 3D feature and its 2D twin gets "Director's Cut 3D" and "Director's
Cut". An edition typed on either title of a 2D/3D pair names both. A version
filed as an extra is named apart from the film, so a film kept once beside it
takes no name. `{plex_edition?}` is the same name in the form Plex reads,
`{edition-Director's Cut}`. The built-in movie sessions put it in the file name
only, `{title} ({year?})/{title} ({year?}) {plex_edition?} ({track_label?}) -
{transcode_slug}.{ext}`, so every version and the extras share the film's
folder. A session you cloned before this change keeps its old template; films
already written into `Title (Year) [Edition]` folders are not moved.

A movie session also has one output path per kind of extra: trailers,
featurettes, deleted scenes, behind the scenes, interviews, shorts and other.
A title TheDiscDB or you marked as an extra goes to that kind's folder, named
by its title (`{extra_title}`). A title with no role that is shorter than 45
minutes is treated as an extra and goes to `Other/Track NN`, unless it is the
longest title on the disc or another cut of the film. A session that rips
every title (an archive session) therefore files a disc's short bonus titles
under `Other` instead of beside the film.

## Diagnostics

**Settings → System** includes a read-only diagnostics section (service status
and log levels), useful when filing a bug. For deeper digging,
`armctl compose logs <service>` on the host is still the authoritative source
(set `ARM_LOG_LEVEL=debug` first).
