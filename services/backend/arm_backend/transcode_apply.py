"""Apply-time fan-out helpers: resolve output paths + detect collisions.

`compute_outputs` is a pure function: given a `Job`, its `Track` rows, the
`Session`, and (optional) `TranscodePreset`, it returns the list of resolved
output paths — one per track that should produce a transcode task. Empty
tokens raise `TemplateValidationError` so callers can surface a 422 instead
of writing `Iron Man () - .mkv` to disk.

`find_collisions` is the I/O step: queries the live `transcode_tasks` table
for any matching `output_path` in queued/in_progress/done state, then stats
each candidate path under `MEDIA_ROOT` to surface filesystem-only hits
(pre-v3 content the user copied in by hand). `collision_cause.explain_duplicates`
then says why tracks of one apply share a path.
"""

import re
from collections.abc import Callable, Collection, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any, Literal, NamedTuple

from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from arm_backend import job_events
from arm_backend.config_row import load_config_or_none
from arm_backend.disc_dedupe import jobs_of_the_same_disc
from arm_backend.genre_choice import EVERY_GENRE, GenreChoice, chosen_genres
from arm_backend.output_category import disc_titles, output_category
from arm_backend.path_sanitize import sanitize_path_component
from arm_backend.path_template import (
    NEVER_OPTIONAL,
    TemplateValidationError,
    check_inside_media_root,
    expand_template,
    optional_tokens,
    referenced_tokens,
    required_tokens,
)
from arm_backend.identify.place.episode_runtime import SOURCE_PREFIX as EPISODE_MATCH_PREFIX
from arm_backend.identify.resolve.ids import current_ids
from arm_backend.metadata.providers.registry import music_tag_ids
from arm_backend.session_routing import routing_media_type
from arm_backend.slugify import slugify
from arm_backend.log_safely import log_safely
from arm_backend.task_cancel import cancel_requested
from arm_backend.version_naming import edition_name, filed_version_names, plex_edition
from arm_backend.ws.topics import TRANSCODE_EVENTS_TOPIC
from arm_common import (
    Gpu,
    Job,
    MediaType,
    Session,
    Track,
    TrackKind,
    TrackRole,
    TranscodePreset,
)
from arm_common.encoders import EncoderSpec, get_encoder, gpu_could_serve, gpu_is_eligible
from arm_common.enums import (
    EXTRA_ROLES,
    POST_RIP_JOB_STATUSES,
    DiscType,
    SessionApplicationStatus,
    TranscodeTaskStatus,
    TranscodeTool,
)
from arm_common.models import SessionApplication, TranscodeTask
from arm_common.path_containment import safe_join
from arm_common.schemas import CollisionInfo, CollisionJob, GenreVote, MusicTags
from arm_common.schemas.job_metadata import JobMetadata

if TYPE_CHECKING:
    from arm_backend.ws.hub import WSHub

LIVE_STATES: tuple[TranscodeTaskStatus, ...] = (
    TranscodeTaskStatus.QUEUED,
    TranscodeTaskStatus.IN_PROGRESS,
    TranscodeTaskStatus.DONE,
)


class ResolvedTask(NamedTuple):
    track_id: str
    output_path: str


class OutputNaming(NamedTuple):
    """The inputs `compute_outputs` named a job's outputs from."""

    job: Job
    tracks: list[Track]
    session: Session
    transcode_preset: TranscodePreset | None
    stereo_3d: Collection[str] = ()


def _format_duration_human(seconds: int | None) -> str:
    if seconds is None or seconds <= 0:
        return ""
    hours, rem = divmod(seconds, 3600)
    minutes = rem // 60
    return f"{hours:02d}h{minutes:02d}m"


def _music_meta(metadata: dict[str, object]) -> dict[str, Any]:
    """The job's typed `music` section, or {} when absent or malformed."""
    raw_music = metadata.get("music")
    return raw_music if isinstance(raw_music, dict) else {}


def _music_tracks(music_meta: dict[str, Any]) -> list[Any]:
    """The music track listing from the typed `music` section, or [] when absent."""
    tracks_meta = music_meta.get("tracks")
    return tracks_meta if isinstance(tracks_meta, list) else []


def _music_track_entry(music_meta: dict[str, Any], index: int) -> dict[str, Any]:
    """The listing entry for the 1-based track index, or {} when there is none."""
    tracks_meta = _music_tracks(music_meta)
    if 0 <= index - 1 < len(tracks_meta):
        entry = tracks_meta[index - 1]
        if isinstance(entry, dict):
            return entry
    return {}


def _music_track_title(music_meta: dict[str, Any], index: int) -> str:
    """Return the best-effort music title for the 1-based track index, or ''."""
    raw_title = _music_track_entry(music_meta, index).get("title")
    return raw_title if isinstance(raw_title, str) else ""


def _str_or_none(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def _int_or_none(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _genre_votes(section: dict[str, Any]) -> list[GenreVote]:
    """The genres a metadata section lists under `genres`, in order; an entry
    that isn't a named genre is skipped. [] for none."""
    genres = section.get("genres")
    votes: list[GenreVote] = []
    for raw in genres if isinstance(genres, list) else []:
        try:
            vote = GenreVote.model_validate(raw)
        except ValidationError:
            continue
        if vote.name:
            votes.append(vote)
    return votes


def _track_genres(music_meta: dict[str, Any], entry: dict[str, Any]) -> list[GenreVote]:
    """A track's genres, most votes first: its listing entry's (its recording's
    votes and the album's, counted together), else the release's for an entry
    stored without any."""
    return _genre_votes(entry) or _genre_votes(music_meta)


def music_tags_for(job: Job, track: Track, genres: GenreChoice = EVERY_GENRE) -> MusicTags | None:
    """The tags `track`'s encoded file carries, or None for a job that is not music.

    Read from the same stored identity the output filename uses, and resolved
    the same way: the 1-based track index into the music track listing.
    Unknown fields stay None so the transcoder leaves them out of the file.
    `genres` picks which of the track's genres the genre tag holds.
    """
    if routing_media_type(job) != MediaType.MUSIC:
        return None
    metadata: dict[str, object] = job.metadata_json or {}
    music_meta = _music_meta(metadata)
    entry = _music_track_entry(music_meta, track.index)
    track_total = len(_music_tracks(music_meta))
    # The release's artist: the stored listing has no per-track artist.
    artist = _str_or_none(music_meta.get("artist"))
    return MusicTags(
        artist=artist,
        album_artist=artist,
        album=_str_or_none(music_meta.get("album")),
        title=_str_or_none(entry.get("title")),
        year=job.year,
        genre=chosen_genres(_track_genres(music_meta, entry), genres) or None,
        disc_number=job.disc_number if job.disc_number is not None else _int_or_none(entry.get("disc_number")),
        track_number=track.index,
        track_total=track_total or None,
    ).model_copy(update=music_tag_ids(current_ids(job)))


UNKNOWN_ARTIST = "Unknown Artist"
UNKNOWN_ALBUM = "Unknown Album"


def _music_field(metadata: dict[str, object], key: str) -> str:
    """The job's music `artist` or `album` from the typed `music` section,
    sanitised for a path segment ('' when blank)."""
    return sanitize_path_component(str(_music_meta(metadata).get(key) or ""))


def _music_tokens(metadata: dict[str, object], track: Track) -> dict[str, str]:
    """The {artist}, {album} and {track_title} tokens. An audio track names
    anything blank with a default (Unknown Artist, Unknown Album, Track NN
    padded like {track}): a CD identified with what is known, or not found
    at all, still renders the music templates' required tokens."""
    tokens = {
        "artist": _music_field(metadata, "artist"),
        "album": _music_field(metadata, "album"),
        "track_title": sanitize_path_component(_music_track_title(_music_meta(metadata), track.index)),
    }
    if track.kind == TrackKind.AUDIO_TRACK:
        defaults = {"artist": UNKNOWN_ARTIST, "album": UNKNOWN_ALBUM, "track_title": f"Track {track.index:02d}"}
        tokens = {key: value or defaults[key] for key, value in tokens.items()}
    return tokens


def uses_default_music_identity(job: Job) -> bool:
    """Is this a CD whose album folder is named with a default (a blank
    artist or album)? Several such CDs would share one folder, so apply
    numbers it (see claim_default_album_dir)."""
    metadata: dict[str, object] = job.metadata_json or {}
    return job.disc_type == DiscType.CD and not (_music_field(metadata, "artist") and _music_field(metadata, "album"))


def _effective_identity(job: Job, track: Track) -> tuple[str, int | None, int | None]:
    """Return the track's effective (title, year, season), falling back to the job's."""
    # Per-track identity overrides job-level (null = inherit). Multi-title discs
    # set these; a movie's single track leaves them null and inherits job identity.
    # A track with its own title is its own identity: its year is its own too
    # (none when unset), never the disc's.
    eff_title = track.title or job.title or ""
    eff_year = track.year if track.title else job.year
    eff_season = track.season if track.season is not None else job.season
    return eff_title, eff_year, eff_season


def _episode_label(track: Track) -> str:
    """Return the zero-padded episode label, with an end range when the title spans episodes."""
    if track.episode_number is None:
        return ""
    if track.episode_number_end is not None and track.episode_number_end > track.episode_number:
        # Multi-episode title: S01E01-E02 (the Plex / Jellyfin form).
        return f"{track.episode_number:02d}-E{track.episode_number_end:02d}"
    return f"{track.episode_number:02d}"


def _track_number(track: Track) -> int:
    """The track's number in a file name: video titles count from 1, other kinds keep their index."""
    return track.index + 1 if track.kind == TrackKind.VIDEO_TITLE else track.index


def _track_label(track: Track, number: int) -> str:
    """`Track NN` for a track with no title of its own, empty for a track that names itself."""
    return "" if track.title else f"Track {number:02d}"


def _extra_title(track: Track, track_number: int) -> str:
    """An extra's own title (the disc's or the operator's); a title-less one is named by its number."""
    return sanitize_path_component(track.episode_name or "") or f"Track {track_number:02d}"


def _build_track_ctx(
    job: Job,
    track: Track,
    transcode_preset: TranscodePreset | None,
    edition: str = "",
) -> dict[str, str]:
    """Build the per-track template context using real (not synthetic) job/track data. `edition` is the track's
    name within its version set (see `version_names`), empty when the set keeps one version."""
    metadata: dict[str, object] = job.metadata_json or {}
    track_number = _track_number(track)

    eff_title, eff_year, eff_season = _effective_identity(job, track)
    episode = _episode_label(track)
    # A version set's name or, for a track kept alone, its own edition.
    edition = edition or edition_name(track.edition or "")

    # Human-readable metadata fields land inside path segments; sanitise
    # so titles like "Crown / She Said" don't introduce a phantom path
    # level that ffmpeg fails to open. `track`, `transcode_slug`, and
    # `ext` are already constrained by upstream code (zero-padded int,
    # slugify(), enum).
    ctx: dict[str, str] = {
        "title": sanitize_path_component(eff_title),
        "year": str(eff_year) if eff_year is not None else "",
        "show": sanitize_path_component(job.title or ""),
        # Per-track season (set by a disc map or episode match) wins over the
        # job-level season. Ints are zero-padded to match the S{NN}D{NN}
        # convention (docs/developers/architecture/02 § TV).
        "season": f"{eff_season:02d}" if eff_season is not None else "",
        "disc": sanitize_path_component(f"{job.disc_number:02d}" if job.disc_number is not None else ""),
        "track": f"{track_number:02d}",
        "track_label": _track_label(track, track_number),
        "edition": edition,
        "plex_edition": plex_edition(edition),
        "extra_title": _extra_title(track, track_number),
        "episode": episode,
        "episode_title": sanitize_path_component(track.episode_name or ""),
        "duration_human": _format_duration_human(track.expected_duration_seconds or track.duration_seconds),
        **_music_tokens(metadata, track),
        "transcode_slug": slugify(transcode_preset.name) if transcode_preset is not None else "",
        "ext": transcode_preset.container.value if transcode_preset is not None else "",
    }
    return ctx


_EPISODE_TOKENS = frozenset({"episode", "episode_title"})
_WS_RUN = re.compile(r"\s+")
_DASH_RUN = re.compile(r"(?:\s*-\s*){2,}")
_DASH_BEFORE_EXT = re.compile(r"\s*-\s*(?=\.[A-Za-z0-9]+$)")
# "S01E" left behind by an empty {episode}: drop the E when no digit/letter follows.
_DANGLING_E = re.compile(r"(\bS\d+)E(?![A-Za-z0-9])")
_EXT = re.compile(r"\.[A-Za-z0-9]+$")


def _episode_tokens_required(job: Job, track: Track, session: Session) -> bool:
    """Episode tokens must resolve for episode titles (and for
    titles of unknown role on a TV disc); a bonus film or extra on a TV disc
    renders them empty instead of failing the whole apply.

    An unidentified job (`job.media_type is None`) can still be applied to a
    TV session (`auto_session.py` allows and documents this); for a
    role-None track, fall back to the session's media type so that case
    keeps today's strict behaviour instead of silently going lenient.
    """
    if track.role is not None:
        return track.role == TrackRole.EPISODE
    return (job.media_type or session.media_type) == MediaType.TV


def _tidy_segment(seg: str) -> str:
    seg = _DANGLING_E.sub(r"\1", seg)
    seg = _WS_RUN.sub(" ", seg)
    seg = _DASH_RUN.sub(" - ", seg)
    seg = _DASH_BEFORE_EXT.sub("", seg)
    return seg.strip(" -_")


def _render_with_empty_episode(template: str, ctx: dict[str, str]) -> list[str]:
    """Render a template whose episode tokens were allowed to resolve empty
    (a bonus title on a TV disc) segment by segment. Only the `/`-segments
    that referenced an empty episode token are tidied; the rest render
    byte-for-byte. A segment left empty only by dropped optional tokens
    (`{year?}`) collapses away, as it does in a whole-template render."""
    segments = []
    for seg_template in template.split("/"):
        seg = expand_template(seg_template, ctx, allow_empty=True)
        if any(not ctx.get(t) for t in referenced_tokens(seg_template) & _EPISODE_TOKENS):
            seg = _tidy_segment(seg)
        elif not seg and optional_tokens(seg_template):
            continue
        segments.append(seg)
    return segments


def _with_track_suffix(name: str, track: str) -> str:
    """`Show - S01.mkv` -> `Show - S01 - T02.mkv`: keeps a disc's bonus titles
    on distinct paths when the template has no `{track}`."""
    ext = m.group(0) if (m := _EXT.search(name)) else ""
    stem = name[: len(name) - len(ext)]
    return f"{stem} - T{track}{ext}" if stem else f"T{track}{ext}"


def _track_kinds_for_media(media_type: MediaType) -> set[TrackKind]:
    if media_type in (MediaType.MOVIE, MediaType.TV):
        return {TrackKind.VIDEO_TITLE}
    if media_type == MediaType.MUSIC:
        return {TrackKind.AUDIO_TRACK}
    if media_type in (MediaType.DATA, MediaType.ISO):
        return {TrackKind.DATA_DUMP, TrackKind.DISC_BACKUP, TrackKind.VIDEO_TITLE}
    return set()  # pragma: no cover — MediaType is exhaustively handled above


def _check_required_tokens(job: Job, track: Track, session: Session, ctx: dict[str, str], required: set[str]) -> bool:
    """Raise when a required token resolved empty; return True when only episode
    tokens did and this track may leave them empty."""
    allowed_empty = False
    for token in sorted(required):
        if not ctx.get(token):
            if token in _EPISODE_TOKENS and not _episode_tokens_required(job, track, session):
                allowed_empty = True
                continue
            hint = "" if token in NEVER_OPTIONAL else f"; mark it optional as {{{token}?}} to allow that"
            raise TemplateValidationError(
                f"track index={track.index}: token {{{token}}} resolved empty against the job's metadata{hint}"
            )
    return allowed_empty


def _render_with_empty_episode_path(template: str, ctx: dict[str, str], referenced: set[str], track_index: int) -> str:
    """Render the path segment by segment for a track whose episode tokens may stay empty."""
    segments = _render_with_empty_episode(template, ctx)
    if any(not seg for seg in segments):
        raise TemplateValidationError(
            f"track index={track_index}: an allowed-empty episode token left an empty path segment"
        )
    if "track" not in referenced:
        segments[-1] = _with_track_suffix(segments[-1], ctx["track"])
    path = "/".join(segments)
    # Each segment was checked before tidying, and tidying can still leave a `..`
    # segment (`..-{episode}` with no episode): check the joined path too.
    check_inside_media_root(path)
    return path


def _apply_custom_filename(path: str, custom_filename: str) -> str:
    """Replace the path's file stem with the sanitised custom filename, keeping its extension."""
    p = PurePosixPath(path)
    ext = p.suffix
    # Sanitize, then use the stem only (strip any extension the operator
    # typed) so we never produce "name.avi.mkv"; fall back to a safe stem
    # if the name sanitizes to empty (e.g. "..").
    sanitized = sanitize_path_component(custom_filename)
    stem = PurePosixPath(sanitized).stem or "untitled"
    name = f"{stem}{ext}" if ext else stem
    parent = str(p.parent)
    return name if parent == "." else f"{parent}/{name}"


def _is_matcher_leftover(track: Track) -> bool:
    """Whether the track's role was set by the episode matcher, which gives `extra` to every title it could not
    place. That says no listed episode fitted, not what the title is: it can be an episode the provider lists at
    another length or does not list."""
    return str((track.identity_provenance or {}).get("role") or "").startswith(EPISODE_MATCH_PREFIX)


def _is_extra(session: Session, track: Track, category: TrackRole) -> bool:
    """Whether the track is named by one of the session's extras templates. A session with none (music, data, ISO)
    names every track with its main template, and so does a title the episode matcher left over: it stays in its
    season folder under its disc and track number, which differ on every disc of the season."""
    if session.extras_templates is None or _is_matcher_leftover(track):
        return False
    return category in EXTRA_ROLES


def _template_for(session: Session, track: Track, category: TrackRole) -> str:
    """The path template for `track`: the session's extras template for an extra of `category`, else the main one."""
    if not _is_extra(session, track, category):
        return session.output_path_template
    templates = session.extras_templates or {}
    if category.value not in templates:
        raise TemplateValidationError(f"session has no extras template for role {category.value}")
    return templates[category.value]


def _render_path(job: Job, track: Track, session: Session, category: TrackRole, ctx: dict[str, str]) -> str:
    """Expand the template for the track's category against `ctx`."""
    template = _template_for(session, track, category)
    if _check_required_tokens(job, track, session, ctx, required_tokens(template)):
        return _render_with_empty_episode_path(template, ctx, referenced_tokens(template), track.index)
    return expand_template(template, ctx)


def _routed_tracks(tracks: list[Track], session: Session) -> list[Track]:
    """The tracks whose kind `session` takes, by its media type."""
    relevant_kinds = _track_kinds_for_media(session.media_type)
    return [t for t in tracks if t.kind in relevant_kinds]


class NoOutputCounts(NamedTuple):
    """Why no track gave a session an output: how many are excluded, and how many it does not take."""

    excluded: int
    unrouted: int


def no_output_counts(tracks: list[Track], session: Session) -> NoOutputCounts:
    """Count the tracks `compute_outputs` passes over for `session`: excluded ones of a kind it takes, and the
    ones of a kind it does not take (excluded or not)."""
    routed = _routed_tracks(tracks, session)
    return NoOutputCounts(excluded=sum(1 for t in routed if t.excluded), unrouted=len(tracks) - len(routed))


def compute_outputs(
    job: Job,
    tracks: list[Track],
    session: Session,
    transcode_preset: TranscodePreset | None,
    stereo_3d: Collection[str],
) -> list[ResolvedTask]:
    """Resolve every track's output path. Empty token → `TemplateValidationError`. `stereo_3d` holds the
    `source_ref`s of the titles that play a 3D view (`title_map_service.job_stereo_3d_refs`), which name the
    3D and 2D versions of a film; a caller with no scan passes an empty set, never leaves it out."""
    candidates = [t for t in _routed_tracks(tracks, session) if not t.excluded]
    if not candidates:
        return []

    media_type = job.media_type or session.media_type
    # Every title of the job, as the job page's category has it: a ticked version finds an unticked kept title.
    disc = disc_titles(tracks)
    categories = {t.id: output_category(t, media_type, disc=disc) for t in tracks}
    extras = {t.id for t in tracks if _is_extra(session, t, categories[t.id])}
    editions = filed_version_names(tracks, extras, stereo_3d)
    rendered: list[_Rendered] = []
    for track in candidates:
        category = categories[track.id]
        ctx = _build_track_ctx(job, track, transcode_preset, editions.get(track.id, ""))
        rendered.append(_Rendered(track, category, ctx, _render_path(job, track, session, category, ctx)))

    resolved: list[ResolvedTask] = []
    for track, _, _, path in _told_apart(job, session, rendered):
        if track.custom_filename:
            path = _apply_custom_filename(path, track.custom_filename)
        resolved.append(ResolvedTask(track_id=track.id, output_path=path))
    return resolved


class _Rendered(NamedTuple):
    """A candidate track with its category, the context its template was expanded against, and the result."""

    track: Track
    category: TrackRole
    ctx: dict[str, str]
    path: str


def _told_apart(job: Job, session: Session, rendered: list[_Rendered]) -> list[_Rendered]:
    """Two extras of one job with the same title would share a path: tell them apart by number.

    The number goes on `extra_title` before the template is expanded again, so a suffix-style name still ends in
    its suffix. Each track's own context is reused, not rebuilt.
    """
    extra_paths = [r.path for r in rendered if _is_extra(session, r.track, r.category)]
    repeated = {path for path in extra_paths if extra_paths.count(path) > 1}
    out: list[_Rendered] = []
    for r in rendered:
        if r.path in repeated and _is_extra(session, r.track, r.category):
            r.ctx["extra_title"] += f" (Track {_track_number(r.track):02d})"
            r = r._replace(path=_render_path(job, r.track, session, r.category, r.ctx))
        out.append(r)
    return out


class _TaskHit(NamedTuple):
    """A live task holding an output path."""

    task_id: str
    application_id: str | None
    status: TranscodeTaskStatus


async def _live_task_hits(db: AsyncSession, paths: list[str]) -> dict[str, _TaskHit]:
    """Return the live task holding each of `paths` that one holds, keyed by path."""
    stmt = (
        select(TranscodeTask.id, TranscodeTask.output_path, TranscodeTask.session_application_id, TranscodeTask.status)
        .where(col(TranscodeTask.output_path).in_(paths))
        .where(col(TranscodeTask.status).in_(LIVE_STATES))
    )
    result = await db.execute(stmt)
    return {
        row.output_path: _TaskHit(row.id, row.session_application_id or None, row.status)
        for row in result.all()
        if row.output_path
    }


async def _job_ids_by_application(db: AsyncSession, application_ids: list[str]) -> dict[str, str]:
    """Map each session application id to its owning job id."""
    # Batch-resolve the owning job id for every colliding task in one extra
    # query (task -> session_application -> job_id), rather than one query
    # per collision.
    job_id_by_application: dict[str, str] = {}
    if application_ids:
        app_stmt = select(SessionApplication.id, SessionApplication.job_id).where(
            col(SessionApplication.id).in_(application_ids)
        )
        app_result = await db.execute(app_stmt)
        job_id_by_application = {row.id: row.job_id for row in app_result.all()}
    return job_id_by_application


_UNFINISHED_TASK_STATES = frozenset({TranscodeTaskStatus.QUEUED, TranscodeTaskStatus.IN_PROGRESS})


def describe_holder(
    other: Job, job_id: str, *, same_disc: bool, task_statuses: Collection[TranscodeTaskStatus]
) -> CollisionJob:
    """What the apply may do about `other`, a job holding colliding paths with tasks in `task_statuses`: an earlier
    rip of this disc when it shares the disc (`same_disc`) and was created first (smaller ULID); finished when it
    ripped and every one of those tasks is done; replaceable when both."""
    earlier = same_disc and other.id < job_id
    finished = other.status in POST_RIP_JOB_STATUSES and all(s == TranscodeTaskStatus.DONE for s in task_statuses)
    return CollisionJob(
        id=other.id,
        title=other.title,
        created_at=other.created_at,
        ripped_at=other.ripped_at,
        same_disc=same_disc,
        earlier_rip_of_this_disc=earlier,
        finished=finished,
        transcoding=any(s in _UNFINISHED_TASK_STATES for s in task_statuses),
        replaceable=earlier and finished,
    )


async def _holding_jobs(
    db: AsyncSession, job_id: str, holders: dict[str, str], hits: dict[str, _TaskHit]
) -> dict[str, CollisionJob]:
    """Describe each job other than `job_id` holding a path (`describe_holder`), keyed by job id. `holders` maps
    each held path to the job holding it."""
    other_ids = sorted({holder for holder in holders.values() if holder != job_id})
    if not other_ids:
        return {}
    jobs = (await db.execute(select(Job).where(col(Job.id).in_(other_ids)))).scalars().all()
    same_disc = await jobs_of_the_same_disc(db, job_id)
    return {
        other.id: describe_holder(
            other,
            job_id,
            same_disc=other.id in same_disc,
            task_statuses=[hits[path].status for path, holder in holders.items() if holder == other.id],
        )
        for other in jobs
    }


def _collisions_for_paths(
    track_ids_by_path: dict[str, list[str]],
    hits: dict[str, _TaskHit],
    holders: dict[str, str],
    holding_jobs: dict[str, CollisionJob],
    media_root: Path,
) -> list[CollisionInfo]:
    """Flag each distinct path held by a live task or already on disk."""
    collisions: list[CollisionInfo] = []
    for path, track_ids in track_ids_by_path.items():
        hit = hits.get(path)
        if hit is not None:
            existing_job_id = holders.get(path)
            collisions.append(
                CollisionInfo(
                    output_path=path,
                    existing_task_id=hit.task_id,
                    on_filesystem=stat_exists(media_root, path),
                    reason="existing_task",
                    existing_job_id=existing_job_id,
                    existing_job=holding_jobs.get(existing_job_id) if existing_job_id else None,
                    track_ids=track_ids,
                )
            )
        elif stat_exists(media_root, path):
            collisions.append(
                CollisionInfo(
                    output_path=path,
                    existing_task_id=None,
                    on_filesystem=True,
                    reason="on_disk",
                    track_ids=track_ids,
                )
            )
    return collisions


def _add_duplicate_collisions(track_ids_by_path: dict[str, list[str]], collisions: list[CollisionInfo]) -> None:
    """Append a collision for each path two or more tracks resolve to that is not already flagged."""
    flagged_paths = {c.output_path for c in collisions}
    for path, track_ids in track_ids_by_path.items():
        if len(track_ids) > 1 and path not in flagged_paths:
            collisions.append(
                CollisionInfo(
                    output_path=path,
                    existing_task_id=None,
                    on_filesystem=False,
                    reason="duplicate_in_request",
                    track_ids=track_ids,
                )
            )


async def find_collisions(
    db: AsyncSession,
    resolved: Sequence[ResolvedTask],
    media_root: Path,
    *,
    job_id: str,
) -> list[CollisionInfo]:
    """Return any `output_path` already claimed by a live task, sitting on disk, or resolved by two tracks of
    `resolved`, each with the tracks that resolve to it. `job_id` is the applying job: a path another job
    holds names that job (`existing_job`)."""
    if not resolved:
        return []

    track_ids_by_path: dict[str, list[str]] = {}
    for task in resolved:
        track_ids_by_path.setdefault(task.output_path, []).append(task.track_id)
    hits = await _live_task_hits(db, list(track_ids_by_path))
    job_id_by_application = await _job_ids_by_application(
        db, sorted({hit.application_id for hit in hits.values() if hit.application_id})
    )
    holders = {
        path: job_id_by_application[hit.application_id]
        for path, hit in hits.items()
        if hit.application_id in job_id_by_application
    }
    holding_jobs = await _holding_jobs(db, job_id, holders, hits)
    collisions = _collisions_for_paths(track_ids_by_path, hits, holders, holding_jobs, media_root)
    _add_duplicate_collisions(track_ids_by_path, collisions)
    return collisions


def outputs_with(naming: OutputNaming, edit: Callable[[Track], Mapping[str, object]]) -> list[ResolvedTask]:
    """`naming`'s outputs with `edit(track)`'s fields set on a transient copy of each track (a track whose edit is
    empty is read as it is): what a change would name the outputs, with nothing written to the tracks."""
    copies = [Track(**{**t.model_dump(), **fields}) if (fields := edit(t)) else t for t in naming.tracks]
    return compute_outputs(*naming._replace(tracks=copies))


def _shared_parent(resolved: list[ResolvedTask]) -> str | None:
    """The one folder every output sits in, or None (several folders, or the media root)."""
    parents = {str(PurePosixPath(r.output_path).parent) for r in resolved}
    if len(parents) != 1:
        return None
    parent = parents.pop()
    return None if parent == "." else parent


def _numbered_dir(folder: str, index: int) -> str:
    return folder if index == 0 else f"{folder} ({index})"


async def _held_by_another_job(db: AsyncSession, job_id: str, folder: str) -> bool:
    """Does a live task of another job write into the folder?"""
    stmt = (
        select(TranscodeTask.id, TranscodeTask.session_application_id)
        .where(col(TranscodeTask.output_path).startswith(f"{folder}/", autoescape=True))
        .where(col(TranscodeTask.status).in_(LIVE_STATES))
    )
    application_ids = [row.session_application_id for row in (await db.execute(stmt)).all()]
    owners = await _job_ids_by_application(db, sorted(set(application_ids)))
    return any(owners.get(application_id) != job_id for application_id in application_ids)


def _make_album_dir(media_root: Path, folder: str) -> bool:
    """Create the folder; False when it is already on disk. The mkdir is the
    claim: of two fan-outs racing for one name, only one creates it."""
    path = media_root / folder
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        path.mkdir()
    except FileExistsError:
        return False
    return True


def _album_dir_is_free(media_root: Path, folder: str) -> bool:
    """Is the folder absent from disk? What `_make_album_dir` would answer, without creating it."""
    return not (media_root / folder).exists()


async def _free_album_index(
    db: AsyncSession, job_id: str, folder: str, media_root: Path, take: Callable[[Path, str], bool]
) -> int:
    """The first index whose numbered folder no other job's live task writes into and `take` accepts:
    `_make_album_dir` claims it, `_album_dir_is_free` only looks."""
    index = 0
    while True:
        numbered = _numbered_dir(folder, index)
        if not await _held_by_another_job(db, job_id, numbered) and take(media_root, numbered):
            return index
        index += 1


def _stored_album_index(job: Job, folder: str) -> int | None:
    """The index the job already claimed for this album folder, or None."""
    return JobMetadata.model_validate(job.metadata_json or {}).default_album_indexes.get(folder)


def _in_numbered_dir(resolved: list[ResolvedTask], folder: str, index: int) -> list[ResolvedTask]:
    numbered = _numbered_dir(folder, index)
    return [r._replace(output_path=numbered + r.output_path[len(folder) :]) for r in resolved]


async def claim_default_album_dir(
    db: AsyncSession, job: Job, resolved: list[ResolvedTask], media_root: Path
) -> list[ResolvedTask]:
    """Number the album folder of a CD named with defaults (see
    uses_default_music_identity) so it never merges into another album:
    "Unknown Album", then "Unknown Album (1)", "(2)"... The folder is taken
    when it exists under the media root or another job's live task writes
    into it; a free one is claimed by creating it, so two CDs applied at
    once never pick the same one. The index is stored on the job per album
    folder (default_album_indexes) the first time, so later sessions and
    retries for that folder reuse it, and a folder renamed by an edit is
    numbered afresh. Outputs that span several folders are left as they are."""
    folder = _shared_parent(resolved)
    if folder is None:
        return resolved
    index = _stored_album_index(job, folder)
    if index is None:
        index = await _free_album_index(db, job.id, folder, media_root, _make_album_dir)
        indexes = JobMetadata.model_validate(job.metadata_json or {}).default_album_indexes
        job.metadata_json = {**(job.metadata_json or {}), "default_album_indexes": {**indexes, folder: index}}
    return _in_numbered_dir(resolved, folder, index)


async def preview_default_album_dir(
    db: AsyncSession, job: Job, resolved: list[ResolvedTask], media_root: Path
) -> list[ResolvedTask]:
    """The outputs `claim_default_album_dir` would give if it ran now, without claiming anything: no folder
    is created and no index is stored on the job."""
    folder = _shared_parent(resolved)
    if folder is None:
        return resolved
    index = _stored_album_index(job, folder)
    if index is None:
        index = await _free_album_index(db, job.id, folder, media_root, _album_dir_is_free)
    return _in_numbered_dir(resolved, folder, index)


def stat_exists(media_root: Path, relative: str) -> bool:
    """Does `relative` exist under `media_root`? A path that resolves outside the
    root (an outward symlink on the way) raises `TemplateValidationError`."""
    if not relative:
        return False
    try:
        full = safe_join(media_root, relative)
    except ValueError as exc:
        raise TemplateValidationError(f"output path must stay inside the media root: {exc}") from exc
    try:
        return full.exists()
    except OSError:
        return False


_TERMINAL_TASK_STATES: frozenset[TranscodeTaskStatus] = frozenset(
    {TranscodeTaskStatus.DONE, TranscodeTaskStatus.FAILED, TranscodeTaskStatus.CANCELLED}
)


def is_passthrough_preset(preset: TranscodePreset | None) -> bool:
    """No preset means passthrough by definition: the transcode worker maps a
    missing preset to TranscodeTool.NONE (arm_transcode/main.py), and the
    in-process executor mirrors that."""
    return preset is None or preset.tool == TranscodeTool.NONE


async def transcode_enabled_now(db: AsyncSession) -> bool:
    """May encode work happen right now? False when the deployment is not
    transcode-capable (a ripper-only box with a stale true column must still
    refuse encode applies, or tasks would queue unrunnable forever), else
    the runtime switch (Settings > Transcoding). NULL (a row predating
    migration 0037, before the seeder's backfill) reads as enabled so
    upgrades change nothing."""
    from arm_backend.config import effective_transcode_capable, settings  # noqa: PLC0415 - avoid module cycle

    if not effective_transcode_capable(settings):
        return False
    cfg = await load_config_or_none(db)
    return cfg is None or cfg.transcode_enabled is not False


async def encoder_available(db: AsyncSession, encoder_id: str) -> bool:
    """May an apply proceed with this preset's catalog encoder right now?

    An id no longer in the catalog (a stale row from a removed encoder) is
    treated as unavailable rather than raising, matching how the dispatcher's
    GPU claim degrades: `preset`/`cpu`/`any` never depend on hardware (an
    `any_<codec>` encoder falls back to the CPU at dispatch time when
    nothing eligible shows up, `TranscodeDispatcher._claim_gpu_for_task`),
    so those are never refused here. A vendor-pinned `gpu` encoder needs a
    device per `gpu_encoder_state`; dispatch would otherwise fail the task
    once it reached the front of the queue, so apply-time refuses it up
    front instead.
    """
    try:
        spec = get_encoder(encoder_id)
    except ValueError:
        return False
    if spec.kind != "gpu":
        return True
    all_gpus = (await db.execute(select(Gpu))).scalars().all()
    return gpu_encoder_state(spec, all_gpus) != "unavailable"


GpuEncoderState = Literal["verified", "awaiting_probe", "unavailable"]


def gpu_encoder_state(spec: EncoderSpec, gpus: Sequence[Gpu]) -> GpuEncoderState:
    """Can the inventory serve this `gpu` or `any` encoder on a GPU?

    `verified`: an enabled row whose probe verified the codec
    (`gpu_is_eligible`), of the encoder's vendor for a vendor-pinned one.
    `awaiting_probe`: none yet, but a never-probed row that could serve it
    (`gpu_could_serve`) has its probe reserved or running
    (`gpu_awaiting_probe`), so a task queues until the probe decides, exactly
    as the claim does. Shared by the apply gate and GET /api/encoders so the
    two never disagree.
    """
    from arm_backend.transcode_dispatcher import gpu_awaiting_probe  # noqa: PLC0415 - avoid module cycle

    codec = str(spec.codec)
    if any(gpu_is_eligible(g, codec) and (spec.kind == "any" or g.vendor == spec.vendor) for g in gpus):
        return "verified"
    if any(gpu_could_serve(g, spec) and gpu_awaiting_probe(g) for g in gpus):
        return "awaiting_probe"
    return "unavailable"


class AggregateOutcome(NamedTuple):
    """Result of `_aggregate_application`. `transitioned_to` is None when the
    application is still RUNNING (some tasks remain non-terminal); otherwise
    one of DONE / DONE_PARTIAL / FAILED / CANCELLED.
    """

    transitioned_to: SessionApplicationStatus | None
    # "session.completed" / "session.partial" / "session.failed" / "session.cancelled"
    event_type: str | None
    done: int = 0  # task counts once the application settled; 0 while it has not
    failed: int = 0
    cancelled: int = 0
    total: int = 0


# Settled by `aggregate_session_application` once every task finished; a
# re-queued failed or stopped task puts the application back in flight.
_REOPENABLE_APPLICATION_STATUSES: frozenset[SessionApplicationStatus] = frozenset(
    {
        SessionApplicationStatus.FAILED,
        SessionApplicationStatus.DONE_PARTIAL,
        SessionApplicationStatus.DONE,
        SessionApplicationStatus.CANCELLED,
    }
)


def reopen_session_application(application: SessionApplication) -> bool:
    """Put a settled application back to RUNNING (completed_at cleared) after
    one of its failed or stopped tasks was re-queued, so the job reads as transcoding
    again and the aggregate settles it afresh when the retry finishes.
    Returns whether it changed; an application still in flight is left as is.
    The caller commits."""
    if application.status not in _REOPENABLE_APPLICATION_STATUSES:
        return False
    application.status = SessionApplicationStatus.RUNNING
    application.completed_at = None
    return True


async def requeue_failed_task(db: AsyncSession, hub: WSHub | None, task: TranscodeTask) -> None:
    """Put a FAILED task back in the queue for the dispatcher's next tick, reopen its settled session
    application and announce `task.retried` on `hub` (when given). The caller commits.

    Attempts are kept (an audit trail); the run state the next claim sets again is cleared."""
    task.status = TranscodeTaskStatus.QUEUED
    task.progress_pct = 0
    task.last_error = None
    task.claimed_by = None
    task.claim_heartbeat_at = None
    task.started_at = None  # set again at the next claim; the UI's "Took" reads it
    # The application was settled when this task failed; reopen it so the job reads as transcoding again,
    # not "done" while the retry runs.
    application = (
        await db.execute(select(SessionApplication).where(col(SessionApplication.id) == task.session_application_id))
    ).scalar_one_or_none()
    if application is not None:
        reopen_session_application(application)
    if hub is not None:
        await hub.emit(
            topic=TRANSCODE_EVENTS_TOPIC,
            event_type="task.retried",
            payload={"task_id": task.id, "session_application_id": task.session_application_id},
            job_id=application.job_id if application is not None else None,
            track_id=task.source_track_id,
            session=db,
        )


async def aggregate_session_application(
    db: AsyncSession,
    application: SessionApplication,
) -> AggregateOutcome:
    """Recompute the session application's status from its tasks.

    Called from the transcoder router on every task complete/fail. Mutates
    `application` in place when transitioning to a terminal state and stamps
    `completed_at`. Caller is responsible for committing.

    A task `cancel_running` is cancelling now (`task_cancel.cancel_requested`) counts as neither done nor
    failed: its end is the cancel's, and the cancel's delete settles the application when only such tasks
    are left.
    """
    rows = (
        (await db.execute(select(TranscodeTask).where(col(TranscodeTask.session_application_id) == application.id)))
        .scalars()
        .all()
    )
    statuses = [r.status for r in rows if not cancel_requested(r.id)]
    if not statuses:
        # No tasks fanned out (waiting_identify path), or only cancelled ones: keep status untouched.
        return AggregateOutcome(transitioned_to=None, event_type=None)

    if any(s not in _TERMINAL_TASK_STATES for s in statuses):
        return AggregateOutcome(transitioned_to=None, event_type=None)

    done_count = statuses.count(TranscodeTaskStatus.DONE)
    failed_count = statuses.count(TranscodeTaskStatus.FAILED)
    # A stopped task was the user's choice, not a failure: it neither fails
    # nor makes partial an application whose other tasks all finished.
    if failed_count == 0 and done_count > 0:
        target = SessionApplicationStatus.DONE
        event = "session.completed"
    elif failed_count == 0:
        target = SessionApplicationStatus.CANCELLED
        event = "session.cancelled"
    elif done_count == 0:
        target = SessionApplicationStatus.FAILED
        event = "session.failed"
    else:
        target = SessionApplicationStatus.DONE_PARTIAL
        event = "session.partial"

    if application.status == target:
        # Idempotent re-run after a retry — don't re-emit.
        return AggregateOutcome(transitioned_to=None, event_type=None)

    application.status = target
    application.completed_at = datetime.now(UTC)
    return AggregateOutcome(
        transitioned_to=target,
        event_type=event,
        done=done_count,
        failed=failed_count,
        cancelled=statuses.count(TranscodeTaskStatus.CANCELLED),
        total=len(statuses),
    )


async def emit_session_outcome(
    hub: "WSHub", db: AsyncSession, application: SessionApplication, event_type: str
) -> None:
    """Announce a session application's `session.*` event on `transcode.events`."""
    await hub.emit(
        topic=TRANSCODE_EVENTS_TOPIC,
        event_type=event_type,
        payload={
            "session_application_id": application.id,
            "session_id": application.session_id,
            "job_id": application.job_id,
            "status": application.status.value,
        },
        job_id=application.job_id,
        session=db,
    )


async def emit_task_failed(hub: "WSHub", db: AsyncSession, task: TranscodeTask) -> None:
    """Announce a task's `task.failed` event on `transcode.events`."""
    application = (
        await db.execute(select(SessionApplication).where(col(SessionApplication.id) == task.session_application_id))
    ).scalar_one()
    await hub.emit(
        topic=TRANSCODE_EVENTS_TOPIC,
        event_type="task.failed",
        payload={
            "task_id": task.id,
            "session_application_id": task.session_application_id,
            "last_error": task.last_error,
        },
        job_id=application.job_id,
        track_id=task.source_track_id,
        session=db,
    )


async def settle_session_application(
    db: AsyncSession, hub: "WSHub", application: SessionApplication
) -> AggregateOutcome:
    """Recompute the application's status from its tasks and announce a terminal
    transition. The caller commits, logs its task's own milestone, then passes the
    outcome to `log_session_settled` and `remove_raw_when_session_settled`."""
    outcome = await aggregate_session_application(db, application)
    if outcome.event_type is not None:
        await emit_session_outcome(hub, db, application, outcome.event_type)
    return outcome


async def log_session_settled(db: AsyncSession, application: SessionApplication, outcome: AggregateOutcome) -> None:
    """Log `session.completed` for a committed terminal transition; nothing when the
    application did not settle. A failure in the logging is logged, never raised."""
    if outcome.event_type is not None:
        await log_safely("session.completed", _log_session_settled(db, application, outcome))


async def _log_session_settled(db: AsyncSession, application: SessionApplication, outcome: AggregateOutcome) -> None:
    """Log `session.completed` with the settled application's task counts."""
    job = (await db.execute(select(Job).where(col(Job.id) == application.job_id))).scalar_one_or_none()
    if job is None:
        return
    job_events.log_session_completed(
        job,
        outcome.done,
        outcome.failed,
        outcome.total,
        cancelled=outcome.cancelled,
        session_application_id=application.id,
    )
