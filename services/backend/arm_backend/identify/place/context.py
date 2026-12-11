"""The snapshot a placement run works from: the job's disc facts read back from its stored scan, and the
`PlacementContext` (its placeable tracks, season, sibling discs and the operator's pins)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime
from types import MappingProxyType

from sqlalchemy.ext.asyncio import AsyncSession

from arm_common import Config, Job, Track, TrackKind, TrackRole

from arm_backend.identify.facts.model import DiscFacts, TextSource
from arm_backend.identify.facts.read import read_disc_facts
from arm_backend.identify.facts.source_name import stored_source_name
from arm_backend.identify.place import episode_runtime
from arm_backend.identify.place.model import PlacementContext, PlacementTrack
from arm_backend.identify.resolve.claims import PLACEMENT_PIN, claims_of
from arm_backend.identify.resolve.precedence import MANUAL
from arm_backend.identify.place.siblings import episode_range, sibling_rows, siblings_by_season
from arm_backend.identity.episodes.source import EpisodeSource
from arm_backend.identify.resolve.ids import current_ids
from arm_backend.identify.settings import hint_sources_setting
from arm_backend.title_map_service import stored_scan

# Tracks a placer may place; a data dump or disc backup names no title.
_PLACEABLE_KINDS = frozenset({TrackKind.VIDEO_TITLE, TrackKind.AUDIO_TRACK})

# The disc text each `disc_hint_sources` setting value enables.
_TEXT_BY_HINT_SETTING: Mapping[str, TextSource] = MappingProxyType(
    {"bd_title": "bd_title", "iso_name": "iso_name", "label": "volume_label"}
)


def enabled_texts(cfg: Config) -> frozenset[TextSource]:
    """The disc texts the operator's `disc_hint_sources` setting lets identification read (`hint_sources_setting`)."""
    return frozenset(_TEXT_BY_HINT_SETTING[v] for v in hint_sources_setting(cfg))


def job_facts(job: Job, cfg: Config, *, now: datetime) -> DiscFacts | None:
    """The disc facts read back from the job's stored scan; None when the job has no scan."""
    scan = stored_scan(job)
    if scan is None:
        return None
    return read_disc_facts(scan, source_name=stored_source_name(job), enabled_texts=enabled_texts(cfg), now=now)


def _seconds(track: Track) -> int | None:
    return track.duration_seconds or track.expected_duration_seconds or None


def _placed_by_operator(track: Track) -> bool:
    """The operator set this episode number by hand, in a season."""
    return (
        track.role == TrackRole.EPISODE
        and track.season is not None
        and track.episode_number is not None
        and (track.identity_provenance or {}).get("episode_number") == MANUAL
    )


def _role_source(track: Track) -> str | None:
    """The claim source that set the track's role; None when none did or the operator did."""
    source = (track.identity_provenance or {}).get("role")
    return None if source in (None, MANUAL) else source


def track_views(tracks: Sequence[Track], facts: DiscFacts) -> tuple[PlacementTrack, ...]:
    """The placeable tracks in title order, each with its first clip from the scan title of the same ref."""
    clips = {title.ref: title.first_clip for title in facts.structure.titles}
    return tuple(
        PlacementTrack(
            ref=track.source_ref,
            index=track.index,
            seconds=_seconds(track),
            role=track.role,
            placed_by_operator=_placed_by_operator(track),
            excluded=track.excluded,
            first_clip=clips.get(track.source_ref),
            role_source=_role_source(track),
        )
        for track in sorted(tracks, key=lambda t: t.index)
        if track.kind in _PLACEABLE_KINDS
    )


def operator_placed(tracks: Sequence[Track]) -> dict[int, frozenset[int]]:
    """Season -> the episode numbers (a range expanded) the operator placed by hand."""
    held: dict[int, set[int]] = {}
    for track in tracks:
        if _placed_by_operator(track) and track.season is not None and track.episode_number is not None:
            held.setdefault(track.season, set()).update(episode_range(track.episode_number, track.episode_number_end))
    return {season: frozenset(numbers) for season, numbers in held.items()}


def known_season(job: Job) -> int | None:
    """The season to place against without scanning: the job's, unless an episode-runtime scan set it. A season
    picked by scanning stays a scan, so a re-run keeps proposing it from the same inputs."""
    source = (job.identity_provenance or {}).get("season") or ""
    return None if source.startswith(episode_runtime.SOURCE_PREFIX) else job.season


def _pinned_source(job: Job) -> str | None:
    """The claim source id of the operator's pinned episode placement, when it names an episode-runtime provider."""
    pin = claims_of(job).pin.get(PLACEMENT_PIN)
    return pin if pin is not None and episode_runtime.provider_of(pin) is not None else None


def _stored_tolerance(job: Job, pinned_source: str | None) -> int | None:
    """The match tolerance the pinned source's stored claims were made with; None when there is none or it is not
    a whole number of seconds."""
    stored = claims_of(job).sources.get(pinned_source) if pinned_source is not None else None
    tolerance = stored.inputs.get("tolerance") if stored is not None else None
    return tolerance if isinstance(tolerance, int) and not isinstance(tolerance, bool) else None


async def build_context(
    session: AsyncSession,
    job: Job,
    tracks: Sequence[Track],
    cfg: Config,
    *,
    facts: DiscFacts,
    providers: Mapping[str, EpisodeSource],
) -> PlacementContext:
    """The context the job's placers run on. Reads the sibling discs through `session`; writes nothing."""
    pinned_source = _pinned_source(job)
    return PlacementContext(
        cfg=cfg,
        job_id=job.id,
        tracks=track_views(tracks, facts),
        season=known_season(job),
        disc_number=job.disc_number,
        disc_total=job.disc_total,
        show_ids=current_ids(job),
        siblings=siblings_by_season(await sibling_rows(session, job)),
        operator_placed=operator_placed(tracks),
        pinned=episode_runtime.provider_of(pinned_source) if pinned_source is not None else None,
        only_source=None,
        episode_providers=providers,
        tolerance_override=_stored_tolerance(job, pinned_source),
        media_type=job.media_type,
    )
