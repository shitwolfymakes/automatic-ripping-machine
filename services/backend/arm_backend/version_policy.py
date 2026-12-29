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
from typing import TypedDict

from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from arm_backend.identify.resolve.claims import preferred_titles, record_preset_selection, revert_manual_track
from arm_backend.identify.resolve.precedence import MANUAL
from arm_backend.rip_preset_resolution import RipPresetUnavailable, load_routed_session, resolve_rip_preset_for_job
from arm_backend.track_selection import preset_ticks, title_classes
from arm_backend.transcode_apply import is_passthrough_preset
from arm_backend.version_naming import track_version_sets
from arm_common import DiscType, Job, Session, SessionApplication, SessionApplicationStatus, TranscodePreset
from arm_common.enums import PRE_RIP_JOB_STATUSES, VIDEO_DISC_TYPES
from arm_common.models import Track
from arm_common.schemas import ScanResult
from arm_common.schemas.job_metadata import flag_is_set
from arm_common.title_classes import TitleClass, promote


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
    oldest when several are parked, the drain's order)."""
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


async def effective_session(db: AsyncSession, job: Job) -> Session | None:
    """The session that will process the job, for the transcode signal: the parked one, else the job's
    routed one, else none. Preview, ticks and rip-start all read it here."""
    return await parked_session(db, job) or await load_routed_session(db, job)


class SelectionPolicy(TypedDict):
    """The keyword arguments of `select_tracks` and `preset_ticks` that carry the policy."""

    tick_one_version: bool
    prefer_stereo_3d: bool | None


async def adopt_session_versions(db: AsyncSession, job: Job) -> bool:
    """Take the job's policy from the session it will use (its `effective_session`; true with none), for a
    video job before Start whose policy the operator has not set. Returns whether the value changed; the
    caller recomputes the ticks and resolves."""
    if not policy_applies(job) or versions_overridden(job):
        return False
    sess = await effective_session(db, job)
    value = True if sess is None else sess.tick_one_version
    if job.tick_one_version == value:
        return False
    job.tick_one_version = value
    return True


async def selection_policy(db: AsyncSession, job: Job) -> SelectionPolicy:
    """The job's policy for track selection. The 2D/3D rule needs the session only on a Blu-ray (only
    there does the classifier pair a title with its twin); it reads the job's `effective_session`."""
    prefer = None
    if job.disc_type == DiscType.BLURAY:
        prefer = await prefers_stereo_3d(db, await effective_session(db, job))
    return {"tick_one_version": ticks_one_version(job), "prefer_stereo_3d": prefer}


def version_set_refs(tracks: Sequence[Track]) -> frozenset[str]:
    """The `source_ref`s of every member of every version set of the job's tracks (the pick, its
    alternates; all editions and their alternates are one set), derived from the classifier columns."""
    return frozenset(t.source_ref for members in track_version_sets(tracks) for t in members)


def withdraw_manual_ticks(job: Job, tracks: Sequence[Track]) -> None:
    """Drop the operator's tick claims on every member of a version set, so the policy decides them again."""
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
    """Re-record the preset's ticks of a Blu-ray job's tracks under its policy, with the title map
    (`rippable`, None before it arrives) and the transcode signal as they are now, and refresh the tracks'
    classifier columns (the 2D/3D pick can move them). The transcode signal is the job's `effective_session`.
    Returns the ids of the tracks whose columns changed; the caller
    resolves, which applies the claims."""
    if scan.disc_type != DiscType.BLURAY:
        return set()
    try:
        preset = await resolve_rip_preset_for_job(db, job)
    except RipPresetUnavailable:
        return set()
    policy = await selection_policy(db, job)
    preferred = preferred_titles(job)
    ticks = preset_ticks(scan, preset, preferred=preferred, rippable=rippable, **policy)
    if ticks is None:
        return set()
    columns = title_classes(scan, preferred=preferred, prefer_stereo_3d=policy["prefer_stereo_3d"])
    ticks, columns = _with_operator_picks(tracks, ticks, columns)
    record_preset_selection(job, {t.source_ref: t.source_ref in ticks for t in tracks}, now=datetime.now(timezone.utc))
    return _refresh_classes(tracks, columns)


def _with_operator_picks(
    tracks: Sequence[Track],
    ticks: frozenset[str],
    columns: dict[str, tuple[TitleClass | None, str | None]],
) -> tuple[frozenset[str], dict[str, tuple[TitleClass | None, str | None]]]:
    """The classifier's verdicts and the preset's ticks with the operator's "use as the film" picks applied:
    each picked title takes its keeper's class and tick, and the keeper becomes its decoy."""
    for track in tracks:
        if (track.identity_provenance or {}).get("title_class") != MANUAL:
            continue
        found = columns.get(track.source_ref)
        if found is None or found[0] is None or found[1] is None:
            continue
        keeper = found[1]
        verdicts = {ref: (cls, of) for ref, (cls, of) in columns.items() if cls is not None}
        promoted = promote(verdicts, track.source_ref)
        if promoted[track.source_ref] == verdicts[track.source_ref]:
            continue
        columns = {**columns, **promoted}
        if keeper in ticks:
            ticks = (ticks - {keeper}) | {track.source_ref}
    return ticks, columns


def _refresh_classes(tracks: Sequence[Track], columns: dict[str, tuple[TitleClass | None, str | None]]) -> set[str]:
    changed: set[str] = set()
    for track in tracks:
        found = columns.get(track.source_ref)
        if found is not None and found != (track.title_class, track.title_class_ref):
            track.title_class, track.title_class_ref = found
            changed.add(track.id)
    return changed
