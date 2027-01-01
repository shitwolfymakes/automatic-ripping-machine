"""Applying an operator's manual job and track edits (PATCH /api/jobs/{id}). Identity fields become `manual` claims
and the job is settled through the orchestrator; a change to the job's own identity (its disc position or kind)
places it again."""

from fastapi import HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from arm_backend.identify.orchestrator import IdentifyOrchestrator
from arm_backend.identify.resolve.claims import (
    record_manual_job,
    record_manual_track,
    revert_manual_track,
    withdraw_source_ticks,
)
from arm_backend.identify.resolve.fields import IDENTITY_JOB_FIELDS
from arm_backend.identify.resolve.operator import identity_snapshot
from arm_backend.identify.resolve.precedence import MANUAL
from arm_backend.identify.stored import forget_placements_of_other_kinds
from arm_backend.rip_item_cancel import skip_unticked_mid_rip
from arm_backend.stored_scan import stored_scan
from arm_backend.title_map_service import recompute_version_ticks, rippable_refs, unrippable_refs
from arm_backend.version_policy import (
    adopt_session_versions,
    pin_operator_versions,
    policy_applies,
    recompute_ticks,
)
from arm_backend.ws import WSHub
from arm_common import Job, RipMethod, TitleClass, TrackStatus
from arm_common.enums import PRE_RIP_JOB_STATUSES
from arm_common.models import Track
from arm_common.schemas import JobUpdateRequest, TrackEditRequest
from arm_common.schemas.identity import TRACK_CLAIM_FIELDS
from arm_common.schemas.job_metadata import with_flags
from arm_common.title_classes import promote

# Identity attributes on TrackEditRequest / JobUpdateRequest: an edit to one of these becomes a `manual` claim (with
# provenance) instead of a direct write, so it goes through the same resolver as every other source. Everything
# else is a plain `setattr`. Derived from the claim-field maps so the resolver, the recorders and this module cannot
# drift apart: the job set is the identity fields the request can carry (disc position and kind; the season is set
# through /resolve).
_IDENTITY_TRACK_ATTRS = frozenset(TRACK_CLAIM_FIELDS.values())
_IDENTITY_JOB_ATTRS = frozenset(IDENTITY_JOB_FIELDS).intersection(JobUpdateRequest.model_fields)


def _apply_job_fields(job: Job, req: JobUpdateRequest) -> bool:
    job_fields = req.model_dump(exclude_unset=True, exclude={"tracks", "rip_method"})
    job_identity = {k: v for k, v in job_fields.items() if k in _IDENTITY_JOB_ATTRS}
    for key, value in job_fields.items():
        if key not in _IDENTITY_JOB_ATTRS:
            setattr(job, key, value)
    if "media_type" in job_identity:
        forget_placements_of_other_kinds(job, job_identity["media_type"])
    return record_manual_job(job, job_identity) if job_identity else False


def _apply_rip_method(job: Job, method: RipMethod | None) -> None:
    """Set the method this disc rips with, whatever the settings say; None follows the settings again. 409 once the
    rip has started, and for a disc that is not a DVD/Blu-ray."""
    if job.rip_method is None or job.rip_invocation is not None or job.status not in PRE_RIP_JOB_STATUSES:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"job {job.id} is not a video disc that has yet to start; its rip method cannot change",
        )
    if method is not None:
        job.rip_method = method
    job.metadata_json = with_flags(job.metadata_json, rip_method_overridden=method is not None)


# A track dropped from its rip, whose title has no file to transcode.
_UNRIPPED = frozenset({TrackStatus.SKIPPED, TrackStatus.CANCELLED})


def _refuse_unripped_tick(track: Track, edit: TrackEditRequest) -> None:
    """422 when the edit ticks a SKIPPED or CANCELLED track: it was not ripped, so there is no file to transcode.
    Unticking is always allowed."""
    if track.status in _UNRIPPED and edit.excluded is False:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="this title was not ripped; rip the disc again to get it",
        )


def _apply_track_edit(job: Job, track: Track, edit: TrackEditRequest) -> bool:
    identity_touched = False
    data = edit.model_dump(exclude_unset=True, exclude={"track_id", "revert_fields", "make_kept"})
    identity = {k: v for k, v in data.items() if k in _IDENTITY_TRACK_ATTRS}
    for key, value in data.items():
        if key not in _IDENTITY_TRACK_ATTRS:
            setattr(track, key, value)
    if identity and record_manual_track(job, track, identity):
        identity_touched = True
    if edit.revert_fields:
        revert_manual_track(job, track.source_ref, edit.revert_fields)
        identity_touched = True
    return identity_touched


def _refuse_unrippable_tick(track: Track, edit: TrackEditRequest, unrippable: frozenset[str]) -> None:
    """422 for a tick on a playlist MakeMKV does not list: there is no title number to rip it as."""
    if edit.excluded is False and track.source_ref in unrippable:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"MakeMKV won't rip playlist {track.source_ref}; it cannot be included",
        )


_MAKE_KEPT_CLASSES = frozenset({TitleClass.DECOY, TitleClass.DUPLICATE})


def _refuse_make_kept(track: Track, edit: TrackEditRequest, unrippable: frozenset[str]) -> None:
    """422 for "use as the film" on a title that is not a decoy or a copy, or that MakeMKV does not list."""
    if not edit.make_kept:
        return
    if track.title_class not in _MAKE_KEPT_CLASSES:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Only a decoy or a copy can be made the kept title.",
        )
    if track.source_ref in unrippable:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="MakeMKV does not list this title, so it cannot be the kept title.",
        )


def _refuse_two_picks(picked: list[Track]) -> None:
    """422 for a request that makes two different titles the kept title of one group."""
    owners: dict[str | None, str] = {}
    for track in picked:
        if owners.setdefault(track.title_class_ref, track.id) != track.id:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="Pick one kept title per group."
            )


def _record_pick(picked: Track, group: list[Track]) -> None:
    """Record `picked` as the operator's kept title of its group in the tracks' provenance, replacing an
    earlier pick of the group."""
    for track in group:
        provenance = {k: v for k, v in (track.identity_provenance or {}).items() if k != "title_class"}
        track.identity_provenance = provenance or None
    picked.identity_provenance = {**(picked.identity_provenance or {}), "title_class": MANUAL}


def _swap_group(db: AsyncSession, job: Job, picked: Track, rows: list[Track]) -> None:
    """Swap the group's classes so `picked` is its kept title (`promote`), and drop the operator's own ticks
    on the two titles that swapped, and any tick a metadata source proposed for the old film, so the rip
    preset's version rule ticks the new film and only it."""
    old = picked.title_class_ref
    verdicts = {t.source_ref: (t.title_class, t.title_class_ref) for t in rows if t.title_class is not None}
    for track in rows:
        if track.source_ref in (old, picked.source_ref):
            revert_manual_track(job, track.source_ref, ["excluded"])
    withdraw_source_ticks(job, [t.source_ref for t in rows if t.source_ref == old])
    for ref, found in promote(verdicts, picked.source_ref).items():
        by_ref = next(t for t in rows if t.source_ref == ref)
        by_ref.title_class, by_ref.title_class_ref = found
        db.add(by_ref)


async def _apply_make_kept(db: AsyncSession, job: Job, picked: Track, rows: list[Track]) -> set[str]:
    """Make `picked` the kept title of its group: the pick recorded, the group's classes swapped, and the
    preset's ticks recomputed with the pick in place. 409 on a job the policy no longer applies to. Returns
    the ids of every track whose row changed."""
    if not policy_applies(job):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"job {job.id} is not a video disc that has yet to start; its kept title cannot change",
        )
    old = picked.title_class_ref
    group = [t for t in rows if t.source_ref == old or t.title_class_ref == old]
    _record_pick(picked, group)
    _swap_group(db, job, picked, rows)
    changed = {t.id for t in group}
    scan = stored_scan(job)
    if scan is not None:
        changed |= await recompute_ticks(db, job, rows, scan, rippable=rippable_refs(scan))
    return changed


async def _apply_version_toggle(db: AsyncSession, job: Job, previous: bool | None) -> bool:
    """The card's "one version / every version" switch changed the job's policy: the operator's ticks on
    every member of a version set are dropped (nothing outside a set is touched), a missed disc's
    every-title choice ends, and the preset's ticks are recomputed.
    A restated value changes nothing; 409 for a change on a job the policy does not apply to.
    Returns whether a claim changed."""
    if job.tick_one_version == previous:
        return False
    if not policy_applies(job):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"job {job.id} is not a video disc that has yet to start; it has no version policy to change",
        )
    await pin_operator_versions(db, job)
    return await recompute_version_ticks(db, job, withdraw=True)


async def _apply_track_edits(
    db: AsyncSession, job: Job, edits: list[TrackEditRequest]
) -> tuple[list[str], bool, list[Track]]:
    """Apply the edits; returns the edited track ids, whether an identity field changed, and the tracks unticked."""
    identity_touched = False
    edited_track_ids: list[str] = []
    scan = stored_scan(job)
    unrippable = unrippable_refs(scan) if scan is not None else frozenset()
    unticked: list[Track] = []
    rows = list((await db.execute(select(Track).where(col(Track.job_id) == job.id))).scalars().all())
    by_id = {t.id: t for t in rows}
    # Duplicate track_ids in req.tracks → last-wins (idempotent setattr);
    # track.updated is emitted once per track (de-duplicated below).
    # Callers needn't deduplicate.
    for edit in edits:
        track = by_id.get(edit.track_id)
        if track is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"unknown track_id {edit.track_id} for job {job.id}",
            )
        _refuse_unripped_tick(track, edit)
        _refuse_unrippable_tick(track, edit, unrippable)
        _refuse_make_kept(track, edit, unrippable)
        if _apply_track_edit(job, track, edit):
            identity_touched = True
        db.add(track)
        edited_track_ids.append(track.id)
        if edit.excluded is True:
            unticked.append(track)
    picked = list({e.track_id: by_id[e.track_id] for e in edits if e.make_kept}.values())
    _refuse_two_picks(picked)
    for track in picked:
        edited_track_ids.extend(await _apply_make_kept(db, job, track, rows))
        identity_touched = True
    return edited_track_ids, identity_touched, unticked


async def _emit_track_updates(db: AsyncSession, hub: WSHub, job_id: str, edited_track_ids: list[str]) -> None:
    """One `track.updated` per edited track, de-duplicated in request order (an edit that set no identity field)."""
    for tid in dict.fromkeys(edited_track_ids):
        await hub.emit(
            topic="ripper.events",
            event_type="track.updated",
            payload={"track_id": tid, "job_id": job_id},
            job_id=job_id,
            track_id=tid,
            session=db,
        )


async def _readopt_versions(db: AsyncSession, job: Job, orchestrator: IdentifyOrchestrator) -> None:
    """The job's new kind can route another session, with another versions default: the preset's ticks are recorded
    again (the operator's own stay) and settled onto the tracks."""
    if await adopt_session_versions(db, job) and await recompute_version_ticks(db, job, withdraw=False):
        await orchestrator.settle(db, job, "manual_edit")


async def _settle_track_edits(
    db: AsyncSession,
    job: Job,
    orchestrator: IdentifyOrchestrator,
    hub: WSHub,
    edited_track_ids: list[str],
    claimed: bool,
) -> None:
    """Edits that leave the job's own identity alone: settled when a claim changed (announcing the edited tracks
    with the settle's own), else just announced. Not placed again."""
    if claimed:
        await orchestrator.settle(db, job, "manual_edit", touched=edited_track_ids)
        return
    await db.flush()
    await _emit_track_updates(db, hub, job.id, edited_track_ids)


async def apply_manual_edits(
    db: AsyncSession,
    job: Job,
    req: JobUpdateRequest,
    *,
    orchestrator: IdentifyOrchestrator,
    hub: WSHub,
) -> None:
    """Apply the PATCH and commit. An edit of the job's disc position or kind settles it (`replace`), placing it
    again when its identity changed; track and version edits settle it in place. A new kind re-adopts the session's
    versions default unless the same PATCH sets the version policy itself."""
    before = identity_snapshot(job)
    readopt = "media_type" in req.model_fields_set and "tick_one_version" not in req.model_fields_set
    previous_policy = job.tick_one_version
    job_claimed = _apply_job_fields(job, req)
    if "rip_method" in req.model_fields_set:
        _apply_rip_method(job, req.rip_method)
    db.add(job)
    ticks_claimed = False
    if "tick_one_version" in req.model_fields_set:
        ticks_claimed = await _apply_version_toggle(db, job, previous_policy)
    edited_track_ids: list[str] = []
    tracks_claimed = False
    unticked: list[Track] = []
    if req.tracks is not None:
        edited_track_ids, tracks_claimed, unticked = await _apply_track_edits(db, job, req.tracks)

    async def before_commit() -> None:
        if readopt:
            await _readopt_versions(db, job, orchestrator)
        await skip_unticked_mid_rip(db, hub, job, unticked)

    if job_claimed:
        await orchestrator.replace(
            db,
            job,
            trigger="operator_disc",
            touched=edited_track_ids,
            before_commit=before_commit,
            place_when=lambda: identity_snapshot(job) != before,
        )
    else:
        await _settle_track_edits(db, job, orchestrator, hub, edited_track_ids, ticks_claimed or tracks_claimed)
        await skip_unticked_mid_rip(db, hub, job, unticked)
        await db.commit()
    await db.refresh(job)
