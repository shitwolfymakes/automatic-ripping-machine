"""The "one version of the film" policy of a video job: what starts ticked when a disc holds the same
film more than once (angles, 3D and 2D, a copy without chapters).

The policy is `Job.tick_one_version`, taken from the job's session (`Session.tick_one_version`, true with no
session) at identify and again whenever the session changes before Start, unless the operator set it on the
card (the `versions_overridden` flag). The ticks
it yields are never written to a track: they are the rip preset's lowest-tier `selected` claims, so an
operator's own tick (a `manual` claim) wins and the resolver turns the claims into `Track.excluded`.
`recompute_ticks` re-records those claims; the callers resolve afterwards.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime, timezone
from functools import partial
from types import EllipsisType
from typing import TypedDict

from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from arm_backend.identify.resolve.claims import preferred_titles, record_preset_selection, revert_manual_track
from arm_backend.identify.resolve.precedence import MANUAL
from arm_backend.rip_preset_resolution import RipPresetUnavailable, load_routed_session, resolve_rip_preset_for_job
from arm_backend.track_selection import select_tracks_for_review, select_tracks_on_miss
from arm_backend.transcode_apply import is_passthrough_preset
from arm_backend.version_naming import track_version_sets
from arm_common import DiscType, Job, Session, SessionApplication, SessionApplicationStatus, TranscodePreset
from arm_common.enums import PRE_RIP_JOB_STATUSES, VIDEO_DISC_TYPES, MissTitlesKept, TrackKind
from arm_common.models import Track
from arm_common.schemas import ScanResult
from arm_common.schemas.job_metadata import flag_is_set, with_flags, without_flags
from arm_common.title_classes import ALTERNATE_CLASSES, TitleClass


def ticks_one_version(job: Job) -> bool:
    """The job's policy; a job that never snapshotted one (not a video disc) takes the default."""
    return job.tick_one_version is not False


def versions_overridden(job: Job) -> bool:
    """Whether the operator set this job's policy on the review card; a change of session leaves it alone."""
    return flag_is_set(job.metadata_json, "versions_overridden")


def policy_applies(job: Job) -> bool:
    """A video job whose rip has not started: the only jobs whose ticks the policy decides."""
    return job.disc_type in VIDEO_DISC_TYPES and job.status in PRE_RIP_JOB_STATUSES


async def prefers_stereo_3d(db: AsyncSession, sess: Session | None) -> bool:
    """Which dimension of a 2D/3D twin pair is the pick. The session's transcode preset decides:
    an encode drops the 3D view, so it takes 2D (the cheaper read, the same output); a passthrough
    session, or no session, archives the disc and keeps the 3D. `is_passthrough_preset` is the one
    definition of passthrough (no preset, or `TranscodeTool.NONE`)."""
    preset = None
    if sess is not None and sess.transcode_preset_id is not None:
        preset = (
            await db.execute(select(TranscodePreset).where(col(TranscodePreset.id) == sess.transcode_preset_id))
        ).scalar_one_or_none()
    return is_passthrough_preset(preset)


async def parked_session(db: AsyncSession, job: Job) -> Session | None:
    """The session parked on the job before its rip: the application the rip-complete drain fans out (the
    oldest when several are parked, the drain's order). A heuristic: the drain fans out every parked
    application, and the routed auto-apply can still run after them, so with several parked sessions of
    different kinds the first one stands in for the lot."""
    application = (
        (
            await db.execute(
                select(SessionApplication)
                .where(col(SessionApplication.job_id) == job.id)
                .where(col(SessionApplication.status) == SessionApplicationStatus.WAITING_IDENTIFY)
                .order_by(col(SessionApplication.created_at).asc())
            )
        )
        .scalars()
        .first()
    )
    if application is None:
        return None
    return (await db.execute(select(Session).where(col(Session.id) == application.session_id))).scalar_one_or_none()


async def effective_session(
    db: AsyncSession, job: Job, *, routed: Session | None | EllipsisType = ...
) -> Session | None:
    """The session that will process the job, for the transcode signal: the parked one, else the job's
    routed one, else none. Preview, ticks and rip-start all read it here. A caller that already resolved the
    routed session passes it as `routed` (None when the job has none), so it is loaded once per request."""
    parked = await parked_session(db, job)
    if parked is not None:
        return parked
    return await load_routed_session(db, job) if routed is ... else routed


class SelectionPolicy(TypedDict):
    """The keyword arguments of `select_tracks` and `preset_ticks` that carry the policy."""

    tick_one_version: bool
    prefer_stereo_3d: bool | None


def session_versions_default(sess: Session | None) -> bool:
    """The versions default a job takes from its session: one version per film with no session."""
    return True if sess is None else sess.tick_one_version


async def adopt_session_versions(db: AsyncSession, job: Job) -> bool:
    """Take the job's policy from the session it will use (its `effective_session`; true with none), for a
    video job before Start whose policy the operator has not set. Returns whether the value changed; the
    caller recomputes the ticks and resolves."""
    if not policy_applies(job) or versions_overridden(job):
        return False
    value = session_versions_default(await effective_session(db, job))
    if job.tick_one_version == value:
        return False
    job.tick_one_version = value
    return True


async def pin_operator_versions(db: AsyncSession, job: Job) -> None:
    """The operator chose the job's policy on the card: it stops following the session while it differs from
    the session's default, and follows it again once the operator picks that default back."""
    if job.tick_one_version != session_versions_default(await effective_session(db, job)):
        job.metadata_json = with_flags(job.metadata_json, versions_overridden=True)
    else:
        job.metadata_json = without_flags(job.metadata_json, "versions_overridden")


async def selection_policy(db: AsyncSession, job: Job) -> SelectionPolicy:
    """The job's policy for track selection. The 2D/3D rule needs the session only on a Blu-ray (only
    there does the classifier pair a title with its twin); it reads the job's `effective_session`."""
    prefer = None
    if job.disc_type == DiscType.BLURAY:
        prefer = await prefers_stereo_3d(db, await effective_session(db, job))
    return {"tick_one_version": ticks_one_version(job), "prefer_stereo_3d": prefer}


def version_set_refs(tracks: Sequence[Track]) -> frozenset[str]:
    """The `source_ref`s of every member of every version set with an alternate (the pick and its angles,
    views and copies; all editions and their alternates are one set), derived from the classifier columns.
    Editions with no alternates are no set's members: the policy does not decide them."""
    return frozenset(
        t.source_ref
        for members in track_version_sets(tracks)
        if any(t.title_class in ALTERNATE_CLASSES for t in members)
        for t in members
    )


def withdraw_manual_ticks(job: Job, tracks: Sequence[Track]) -> None:
    """Drop the operator's tick claims on every member of a version set the policy decides, so it decides them
    again; a tick outside those sets stands."""
    for ref in version_set_refs(tracks):
        revert_manual_track(job, ref, ["excluded"])


async def recompute_ticks(
    db: AsyncSession,
    job: Job,
    tracks: Sequence[Track],
    scan: ScanResult,
    *,
    rippable: frozenset[str] | None,
) -> set[str]:
    """Re-record the ticks a Blu-ray job's tracks start with under its policy (the preset's rule, or every
    film on a missed disc stored that way: `keeps_every_title`), with the title map (`rippable`, None before
    it arrives) and the transcode signal as they are now, and refresh the tracks' classifier columns (the
    2D/3D pick can move them). The transcode signal is the job's `effective_session`. Returns the ids of the
    tracks whose columns changed; the caller resolves, which applies the claims."""
    if scan.disc_type != DiscType.BLURAY:
        return set()
    try:
        preset = await resolve_rip_preset_for_job(db, job)
    except RipPresetUnavailable:
        return set()
    policy = await selection_policy(db, job)
    # One classification, with the operator's picks promoted first so the rule ticks the title they chose: the
    # review rows carry both the starting ticks (`excluded`) and the columns.
    # A missed disc stored with every film kept is ticked as the miss ticked it, not by the preset's rule.
    select = (
        partial(select_tracks_on_miss, titles_kept=MissTitlesKept.ALL)
        if keeps_every_title(job)
        else select_tracks_for_review
    )
    review = select(
        "",
        scan,
        preset,
        preferred=preferred_titles(job),
        rippable=rippable,
        picks=operator_picks(tracks, rippable),
        **policy,
    )
    if any(t.kind != TrackKind.VIDEO_TITLE for t in review):
        return set()  # the preset takes the disc whole: no per-title tick to record
    # A track the review does not list (one keyed by title number, from before playlists keyed them) keeps
    # the claim it has: the recompute has no verdict on it.
    listed = {t.source_ref for t in review}.intersection(t.source_ref for t in tracks)
    ticks = {t.source_ref for t in review if not t.excluded}
    record_preset_selection(job, {ref: ref in ticks for ref in listed}, now=datetime.now(timezone.utc))
    return _refresh_classes(tracks, {t.source_ref: (t.title_class, t.title_class_ref) for t in review})


def operator_picks(tracks: Sequence[Track], rippable: frozenset[str] | None) -> frozenset[str]:
    """The refs of the tracks the operator made the kept title of their group (`title_class` claimed manual),
    less any MakeMKV does not list: a pick made before the title map that MakeMKV then leaves out has no title
    number to rip, so the classifier's own keeper stands."""
    return frozenset(
        t.source_ref
        for t in tracks
        if (t.identity_provenance or {}).get("title_class") == MANUAL and (rippable is None or t.source_ref in rippable)
    )


def keeps_every_title(job: Job) -> bool:
    """A missed disc stored with every film kept (`MissTitlesKept.ALL`): its ticks are every film-level title
    under the job's policy, whatever the rip preset's rule would keep."""
    return flag_is_set(job.metadata_json, "keeps_every_title")


def _refresh_classes(tracks: Sequence[Track], columns: dict[str, tuple[TitleClass | None, str | None]]) -> set[str]:
    changed: set[str] = set()
    for track in tracks:
        found = columns.get(track.source_ref)
        if found is not None and found != (track.title_class, track.title_class_ref):
            track.title_class, track.title_class_ref = found
            changed.add(track.id)
    return changed
