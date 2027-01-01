"""Builds the job list and detail views, with their progress summaries and the batched lookups behind them."""

from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from arm_common import (
    DiscFingerprint,
    Job,
    JobStatus,
    ParkedReason,
    RipPreset,
    Session,
    SessionApplication,
    SessionApplicationStatus,
    Track,
    TrackStage,
    TrackStatus,
    TranscodeTaskStatus,
)
from arm_common.enums import (
    EXTRA_ROLES,
    PRE_RIP_JOB_STATUSES,
    TERMINAL_JOB_STATUSES,
    UNRIPPED_TRACK_STATUSES,
    AutoApplyHold,
    KeptBy,
    MediaType,
    RipPresetReason,
    TitleClass,
    TranscodePresetReason,
)
from arm_common.models import TranscodeTask
from arm_common.path_containment import is_within
from arm_common.schemas import (
    AfterRipView,
    AutomaticDecisionView,
    DecisionWarning,
    DiscFingerprintView,
    JobDecisionView,
    JobDetailView,
    JobView,
    ParkedApplicationView,
    ParkedDetail,
    PreviousRipView,
    RipPlanView,
    RipPresetDecisionView,
    RipProgressSummary,
    SessionDecisionView,
    TitlesReadView,
    TrackStageView,
    TrackView,
    TranscodePresetDecisionView,
    TranscodeProgressSummary,
)
from arm_common.schemas.job_metadata import previously_ripped_job_id
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from arm_backend.auto_session import load_transcode_preset
from arm_backend.config import settings
from arm_backend.identify.resolve.claims import preferred_titles
from arm_backend.identify.resolve.ids import show_known
from arm_backend.identify.resolve.precedence import MANUAL
from arm_backend.job_failure import scan_failure_text
from arm_backend.job_transcode_tasks import apps_and_tasks_for
from arm_backend.output_category import DiscTitles, disc_titles, output_category
from arm_backend.rip_item_cancel import rip_cancellable
from arm_backend.rip_preset_resolution import (
    RipPresetUnavailable,
    load_rip_preset_row,
    load_session_row,
    min_length_override_from_session,
    resolve_min_length_override,
    rip_preset_choice,
)
from arm_backend.rip_snapshot import plan_rip, rip_plan_view
from arm_backend.session_routing import (
    SessionDecision,
    auto_apply_held_back,
    decide_session,
    rip_waited_for_identity,
    routing_media_type,
)
from arm_backend.title_map_service import (
    decoy_picks,
    stereo_3d_refs,
    stored_scan,
    titles_read_view,
    unrippable_refs,
)
from arm_backend.track_selection import backup_needs_bluray
from arm_backend.transcode_apply import is_passthrough_preset
from arm_backend.version_naming import filed_version_names
from arm_backend.version_policy import parked_session


def _summarize_rip_progress(tracks: list[Track]) -> RipProgressSummary:
    """Aggregate `tracks` (one job's worth) into a `RipProgressSummary`.

    Progress covers every title the drive reads, excluded ones included:
    MakeMKV rips them too, so the counts and the current track follow the
    drive. The rip's outcome (`rip_outcome_counts`) counts kept tracks only.

    `current_track_index` is the 1-based ordinal among tracks sorted by
    `Track.index` of the row in `IN_PROGRESS`. The dispatcher transitions
    one track at a time, so at most one is `IN_PROGRESS` per job; if more
    than one ever appeared (e.g. mid-rewrite of the dispatcher) we'd pick
    the lowest-index one as a sane default. SKIPPED tracks (unticked before a
    per-title rip reached them, never read) and CANCELLED ones (dropped by the
    operator mid-rip) are no rip work: they are left out of the total and the ordinals.
    """
    sorted_tracks = sorted((t for t in tracks if t.status not in UNRIPPED_TRACK_STATUSES), key=lambda t: t.index)
    done = sum(1 for t in sorted_tracks if t.status == TrackStatus.DONE)
    failed = sum(1 for t in sorted_tracks if t.status == TrackStatus.FAILED)
    current_track_id: str | None = None
    current_track_index: int | None = None
    for ordinal, t in enumerate(sorted_tracks, start=1):
        if t.status == TrackStatus.IN_PROGRESS:
            current_track_id = t.id
            current_track_index = ordinal
            break
    return RipProgressSummary(
        tracks_total=len(sorted_tracks),
        tracks_done=done,
        tracks_failed=failed,
        current_track_id=current_track_id,
        current_track_index=current_track_index,
    )


# A session_application counts as "terminal" for the job-done rollup when its
# own status is terminal, OR it fanned out 0 tasks and isn't genuinely waiting
# to be identified (the rip-only / all-excluded 0-task QUEUED deadlock, absorbed
# here in the read layer).
_TERMINAL_SESSION_STATUSES: frozenset[SessionApplicationStatus] = frozenset(
    {
        SessionApplicationStatus.DONE,
        SessionApplicationStatus.DONE_PARTIAL,
        SessionApplicationStatus.FAILED,
        SessionApplicationStatus.CANCELLED,
    }
)


def _session_app_is_terminal(sa: SessionApplicationStatus, task_count: int) -> bool:
    if sa in _TERMINAL_SESSION_STATUSES:
        return True
    return task_count == 0 and sa != SessionApplicationStatus.WAITING_IDENTIFY


def _parked_application_view(sa: SessionApplication) -> ParkedApplicationView:
    detail = ParkedDetail.model_validate(sa.parked_detail or {})
    return ParkedApplicationView(
        id=sa.id, session_id=sa.session_id, reason=_known_reason(sa.parked_reason), **dict(detail)
    )


def _known_reason(reason: ParkedReason | str | None) -> ParkedReason | None:
    """`reason` as the enum, or None for one this backend does not know (a newer one stored it, before a rollback):
    the job must still list, and the session then shows as waiting with no note."""
    try:
        return ParkedReason(reason) if reason is not None else None
    except ValueError:
        return None


def _parked_applications(sas: list[SessionApplication]) -> list[ParkedApplicationView]:
    parked = [sa for sa in sas if sa.status == SessionApplicationStatus.WAITING_IDENTIFY]
    # created_at is server-defaulted, so it can be None on unflushed/fake rows;
    # ULID ids break ties and order those rows by creation too.
    parked.sort(key=lambda sa: (sa.created_at is None, sa.created_at or datetime.min.replace(tzinfo=UTC), sa.id))
    return [_parked_application_view(sa) for sa in parked]


def _parked_apps_are_settled(job: Job) -> bool:
    """Is a parked application with no tasks no longer in flight? True once
    the rip is over: rip-complete drained what it could on a ripped job, and
    a failed or abandoned job never drains. A RIPPED_AWAITING_IDENTIFY job's
    (or an unidentified RIPPED_PARTIAL one's) parked application is still
    waiting for resolve to drain it, but it is waiting on identity, not
    transcoding, so it is settled for the rollup too;
    `parked_applications` shows it as waiting."""
    return job.status in TERMINAL_JOB_STATUSES


def _left_out_of_rollup(
    sa: SessionApplication, tasks_by_app: dict[str, list[TranscodeTask]], parked_settled: bool
) -> bool:
    """Is this application one with no tasks that the job-level rollup skips:
    a cancelled one, or a parked one once `parked_settled`?"""
    if tasks_by_app.get(sa.id):
        return False
    if sa.status == SessionApplicationStatus.CANCELLED:
        return True
    return parked_settled and sa.status == SessionApplicationStatus.WAITING_IDENTIFY


def _summarize_transcode_progress(
    session_apps: list[SessionApplication],
    tasks: list[TranscodeTask],
    *,
    parked_settled: bool = False,
) -> TranscodeProgressSummary | None:
    """Roll a job's session_applications (+ their tasks) into one job-level
    transcode state. Returns None when no session has been applied.

    Aggregates ALL applications, not the latest: a job can hold a DONE app
    plus a newer QUEUED app (non-colliding outputs), and is "transcoding"
    until every application is terminal.

    `parked_settled` (see `_parked_apps_are_settled`): a WAITING_IDENTIFY
    application with no tasks is then not in flight, only parked (its reason
    is shown through `parked_applications`), so it is left out of the rollup;
    otherwise a ripped job would read "Transcoding 0/0" forever. A CANCELLED
    application with no tasks (a withdrawn parked one) never transcoded
    anything, so it is always left out; otherwise it would read "done 0/0".
    """
    tasks_by_app: dict[str, list[TranscodeTask]] = {}
    for t in tasks:
        tasks_by_app.setdefault(t.session_application_id, []).append(t)

    session_apps = [sa for sa in session_apps if not _left_out_of_rollup(sa, tasks_by_app, parked_settled)]
    if not session_apps:
        return None

    all_terminal = all(_session_app_is_terminal(sa.status, len(tasks_by_app.get(sa.id, []))) for sa in session_apps)

    tasks_total = len(tasks)
    tasks_done = sum(1 for t in tasks if t.status == TranscodeTaskStatus.DONE)
    tasks_failed = sum(1 for t in tasks if t.status == TranscodeTaskStatus.FAILED)
    tasks_cancelled = sum(1 for t in tasks if t.status == TranscodeTaskStatus.CANCELLED)
    tasks_cancellable = sum(
        1 for t in tasks if t.status in (TranscodeTaskStatus.QUEUED, TranscodeTaskStatus.IN_PROGRESS)
    )
    percent = (sum(t.progress_pct for t in tasks) / tasks_total) if tasks_total else 100.0

    state: Literal["transcoding", "done", "done_partial", "failed", "cancelled"]
    if not all_terminal:
        state = "transcoding"
    elif tasks_failed and tasks_done:
        state = "done_partial"
    elif tasks_failed and not tasks_done:
        state = "failed"
    elif tasks_cancelled and not tasks_done:
        # every task was stopped by a user: intentional, not a failure
        state = "cancelled"
    else:
        # all terminal, no failures (incl. the 0-task absorbed case); a
        # stopped task beside finished ones was dropped on purpose
        state = "done"

    return TranscodeProgressSummary(
        state=state,
        tasks_total=tasks_total,
        tasks_done=tasks_done,
        tasks_failed=tasks_failed,
        percent=round(percent, 1),
        tasks_cancellable=tasks_cancellable,
    )


async def _tracks_for_ripping(session: AsyncSession, jobs: list[Job]) -> dict[str, list[Track]]:
    """The tracks of the ripping jobs in the page, grouped by job id."""
    # One batched track lookup keyed on the ripping-job IDs feeds the
    # dashboard's "Track N of M" line without an N+1 fetch. Skipped
    # entirely when no job in the page is ripping (which is the common
    # case on the recent-jobs slice).
    ripping_ids = [j.id for j in jobs if j.status == JobStatus.RIPPING]
    tracks_by_job: dict[str, list[Track]] = {}
    if ripping_ids:
        track_rows = (
            (
                await session.execute(
                    select(Track)
                    .where(col(Track.job_id).in_(ripping_ids))
                    .order_by(col(Track.job_id), col(Track.index))
                )
            )
            .scalars()
            .all()
        )
        for tr in track_rows:
            tracks_by_job.setdefault(tr.job_id, []).append(tr)
    return tracks_by_job


def job_view(job: Job) -> JobView:
    """The JobView of `job`, with whether its show is known (`show_known`)."""
    view = JobView.model_validate(job)
    view.has_series = show_known(job)
    return view


async def job_list_views(session: AsyncSession, jobs: list[Job]) -> list[JobView]:
    """The JobView of each job, with its rip and transcode progress filled in."""
    tracks_by_job = await _tracks_for_ripping(session, jobs)
    job_ids = [j.id for j in jobs]
    sas_by_job, transcode_tasks_by_job = await apps_and_tasks_for(session, job_ids)

    views: list[JobView] = []
    for j in jobs:
        view = job_view(j)
        if j.status == JobStatus.RIPPING:
            view.rip_progress = _summarize_rip_progress(tracks_by_job.get(j.id, []))
        view.transcode_progress = _summarize_transcode_progress(
            sas_by_job.get(j.id, []),
            transcode_tasks_by_job.get(j.id, []),
            parked_settled=_parked_apps_are_settled(j),
        )
        view.parked_applications = _parked_applications(sas_by_job.get(j.id, []))
        views.append(view)
    return views


def _latest_task_by_track(tasks: list[TranscodeTask]) -> dict[str, TranscodeTask]:
    """The most recent transcode task of each source track."""
    # Most-recent transcode task per source track (ULID ids are monotonic,
    # so the greatest id is the newest task). Built from the already-loaded
    # job_tasks — no extra query.
    latest_task: dict[str, TranscodeTask] = {}
    for task in tasks:
        prev = latest_task.get(task.source_track_id)
        if prev is None or task.id > prev.id:
            latest_task[task.source_track_id] = task
    return latest_task


async def _stages_by_track(session: AsyncSession, job_id: str) -> dict[str, TrackStage]:
    """The job's stage rows by track id."""
    rows = (await session.execute(select(TrackStage).where(col(TrackStage.job_id) == job_id))).scalars().all()
    return {row.track_id: row for row in rows}


type DecoyPicks = Mapping[str, tuple[frozenset[int], bool]]


def _picked_over(decoy: Track, picks: DecoyPicks) -> str | None:
    """The ref of the kept title `decoy` was a candidate beside: the one it points at, when the two have the same
    clips in the same dimension. None for a decoy that followed a demoted title to the one kept over that (a
    2D twin's decoy under the 3D film, a shorter cut's under the longer one), and for a title that is no decoy."""
    ref = decoy.title_class_ref
    if decoy.title_class != TitleClass.DECOY or ref is None:
        return None
    pick = picks.get(decoy.source_ref)
    return ref if pick is not None and pick == picks.get(ref) else None


def decoy_groups(tracks: Sequence[Track], picks: DecoyPicks) -> dict[str, list[Track]]:
    """The decoys of each kept title, by the kept title's ref: with the kept title, the group of playlists with
    the same clips the classifier picked it from (`picks`: each title's clip set and dimension by ref). Copies,
    repeats, alternates and the decoys of a title demoted to the kept one are not part of that pick."""
    groups: dict[str, list[Track]] = {}
    for t in tracks:
        ref = _picked_over(t, picks)
        if ref is not None:
            groups.setdefault(ref, []).append(t)
    return groups


def kept_reason(track: Track, groups: dict[str, list[Track]], preferred: frozenset[str]) -> KeptBy | None:
    """Why `track` won its group, in the order the classifier keeps one: the operator's choice, being the only
    title of the group with a playlist name, being the only one TheDiscDB calls the main movie, else it was
    listed first. None for a title that is not a kept title of a group of two or more (it has no decoys)."""
    if track.title_class not in (TitleClass.PRIMARY, TitleClass.EDITION) or track.source_ref not in groups:
        return None
    if (track.identity_provenance or {}).get("title_class") == MANUAL:
        return KeptBy.OPERATOR
    members = [track, *groups[track.source_ref]]
    named = [m for m in members if m.playlist_name]
    if named == [track]:
        return KeptBy.PLAYLIST_NAME
    if [m for m in members if m.source_ref in preferred] == [track]:
        return KeptBy.THEDISCDB
    return KeptBy.FIRST_LISTED


def kept_reasons(tracks: Sequence[Track], picks: DecoyPicks, preferred: frozenset[str]) -> dict[str, KeptBy]:
    """The reason of every kept title that has one, by track id."""
    groups = decoy_groups(tracks, picks)
    reasons = ((t.id, kept_reason(t, groups, preferred)) for t in tracks)
    return {track_id: reason for track_id, reason in reasons if reason is not None}


def _track_view(
    track: Track,
    latest_task: dict[str, TranscodeTask],
    stages: dict[str, TrackStage],
    *,
    job_status: JobStatus | None = None,
    media_type: MediaType | None = None,
    disc: DiscTitles | None = None,
    stereo_3d: frozenset[str] = frozenset(),
    unrippable: frozenset[str] = frozenset(),
    version_name: str | None = None,
    reason: KeptBy | None = None,
) -> TrackView:
    """The TrackView of a track, with its staging copy, the status and frame rate of its latest transcode task,
    whether its rip can be cancelled, its output category on a job of `media_type` among the titles of `disc`, the
    review facts of the job's structure scan (the refs that play 3D and the refs MakeMKV cannot rip) and its name
    among the kept versions of the film."""
    tv = TrackView.model_validate(track)
    tv.version_name = version_name
    tv.stereo_3d = track.source_ref in stereo_3d
    tv.unrippable = track.source_ref in unrippable
    tv.title_class_reason = reason
    tv.can_cancel_rip = job_status is not None and rip_cancellable(job_status, track.status)
    stage = stages.get(track.id)
    if stage is not None:
        tv.stage = TrackStageView.model_validate(stage)
    tv.category = output_category(track, media_type, disc=disc)
    task = latest_task.get(track.id)
    if task is not None:
        tv.transcode_status = task.status
        tv.transcode_fps = task.fps
        tv.transcode_avg_fps = task.avg_fps
    return tv


def _titles_read(job: Job, tracks: Sequence[Track]) -> TitlesReadView:
    """The job's title read state, with the sentence that explains a MakeMKV failure."""
    read = titles_read_view(job, tracks)
    if read.failure is not None:
        read.message = scan_failure_text(read.failure)
    return read


async def _rip_plan(session: AsyncSession, job: Job, tracks: Sequence[Track]) -> RipPlanView | None:
    """What Start would do with the job's ticks; None once it can no longer start, and for a disc with no rip method."""
    if job.rip_method is None or job.status not in PRE_RIP_JOB_STATUSES:
        return None
    plan = await plan_rip(session, job, tracks, await resolve_min_length_override(session, job))
    return None if plan is None else rip_plan_view(plan)


async def job_detail_view(session: AsyncSession, job: Job) -> JobDetailView:
    """The job with its tracks, fingerprints, transcode progress and earlier rip."""
    tracks = (
        (await session.execute(select(Track).where(col(Track.job_id) == job.id).order_by(col(Track.index))))
        .scalars()
        .all()
    )
    fingerprints = (
        (
            await session.execute(
                select(DiscFingerprint).where(col(DiscFingerprint.job_id) == job.id).order_by(col(DiscFingerprint.algo))
            )
        )
        .scalars()
        .all()
    )
    sas_by_job, tasks_by_job = await apps_and_tasks_for(session, [job.id])
    sas = sas_by_job.get(job.id, [])
    job_tasks = tasks_by_job.get(job.id, [])
    detail_job = job_view(job)
    detail_job.transcode_progress = _summarize_transcode_progress(
        sas,
        job_tasks,
        parked_settled=_parked_apps_are_settled(job),
    )
    detail_job.parked_applications = _parked_applications(sas)
    detail_job.rip_plan = await _rip_plan(session, job, tracks)
    latest_task = _latest_task_by_track(job_tasks)
    stages = await _stages_by_track(session, job.id)
    scan = stored_scan(job)
    stereo_3d = frozenset() if scan is None else stereo_3d_refs(scan)
    unrippable = frozenset() if scan is None else unrippable_refs(scan)
    disc = disc_titles(tracks)
    # Named as `compute_outputs` names them: the titles filed as extras apart from the film's.
    extras = {t.id for t in tracks if output_category(t, job.media_type, disc=disc) in EXTRA_ROLES}
    names = filed_version_names(tracks, extras, stereo_3d)
    reasons = kept_reasons(tracks, {} if scan is None else decoy_picks(scan), preferred_titles(job))
    return JobDetailView(
        job=detail_job,
        tracks=[
            _track_view(
                t,
                latest_task,
                stages,
                job_status=job.status,
                media_type=job.media_type,
                disc=disc,
                stereo_3d=stereo_3d,
                unrippable=unrippable,
                version_name=names.get(t.id),
                reason=reasons.get(t.id),
            )
            for t in tracks
        ],
        titles_read=_titles_read(job, tracks),
        fingerprints=[DiscFingerprintView.model_validate(fp) for fp in fingerprints],
        previous_rip=await _previous_rip_view(session, job),
        decision=await _job_decision_view(session, job),
    )


def _session_decision_view(sess: Session | None, decision: SessionDecision) -> SessionDecisionView | None:
    if sess is None:
        return None
    return SessionDecisionView(
        id=sess.id,
        name=sess.name,
        media_type=sess.media_type,
        reason=decision.reason,
        notes=list(decision.notes),
        is_builtin=sess.is_builtin,
    )


async def _automatic_view(
    db: AsyncSession, job: Job, decision: SessionDecision, sess: Session | None
) -> AutomaticDecisionView:
    """What routing gives with the pick ignored; the routed decision itself when the job has no pick."""
    if job.pending_session_id:
        decision = await decide_session(db, job, ignore_pick=True)
        sess = await load_session_row(db, decision.session_id)
    return AutomaticDecisionView(
        id=sess.id if sess else None,
        name=sess.name if sess else None,
        reason=decision.reason,
        notes=list(decision.notes),
    )


async def _governing_rip_preset(
    db: AsyncSession, job: Job, sess: Session | None
) -> tuple[RipPreset, RipPresetReason] | None:
    """The rip preset row that governs the job's rip and where it came from, None when none resolves."""
    try:
        preset_id, reason = rip_preset_choice(sess, job.disc_type)
    except RipPresetUnavailable:
        return None
    preset = await load_rip_preset_row(db, preset_id)
    return None if preset is None else (preset, reason)


def _rip_preset_decision_view(
    governing: tuple[RipPreset, RipPresetReason] | None, sess: Session | None
) -> RipPresetDecisionView | None:
    if governing is None:
        return None
    preset, reason = governing
    return RipPresetDecisionView(
        id=preset.id,
        name=preset.name,
        reason=reason,
        track_selection=preset.track_selection,
        output_mode=preset.output_mode,
        min_length_seconds=min_length_override_from_session(sess),
    )


async def _transcode_preset_decision_view(
    db: AsyncSession, parked: Session | None, routed: Session | None
) -> TranscodePresetDecisionView | None:
    """The transcode preset of the session that will process the job: the parked one wins over the routed
    one, as it does at rip-start and in the preview (`effective_session`)."""
    sess = parked or routed
    preset = await load_transcode_preset(db, sess) if sess is not None else None
    if preset is None:
        return None
    return TranscodePresetDecisionView(
        id=preset.id,
        name=preset.name,
        tool=preset.tool,
        container=preset.container,
        passthrough=is_passthrough_preset(preset),
        reason=TranscodePresetReason.PARKED if parked is not None else TranscodePresetReason.ROUTED,
    )


async def _after_rip_hold(db: AsyncSession, job: Job, routed: Session | None) -> AutoApplyHold | None:
    """What keeps the after-rip pass from queueing the routed session unattended, None when nothing
    does. A rip that finished before its identity landed gets that pass when the disc is identified,
    so until then it is held as `auto_apply_held_back` says, else as unidentified. Any other job
    whose rip is over has had the pass. Before the rip, a job nothing routes to has no session to
    queue."""
    if rip_waited_for_identity(job):
        return await auto_apply_held_back(db, job) or AutoApplyHold.UNIDENTIFIED
    if job.status in TERMINAL_JOB_STATUSES:
        return AutoApplyHold.RIP_FINISHED
    return await auto_apply_held_back(db, job) or (AutoApplyHold.NO_SESSION if routed is None else None)


async def _after_rip_view(db: AsyncSession, job: Job, routed: Session | None) -> AfterRipView:
    """Whether the after-rip pass may still queue the routed session unattended, and why not."""
    hold = await _after_rip_hold(db, job, routed)
    return AfterRipView(auto=hold is None, held_back=hold)


def _decision_warnings(job: Job, processing: Session | None, rip_preset: RipPreset | None) -> list[DecisionWarning]:
    """`no_session` when nothing will process the rip (nothing routes and nothing is parked);
    `needs_bluray` when the rip preset backs up a disc that is not a Blu-ray."""
    warnings: list[DecisionWarning] = []
    if processing is None:
        warnings.append(DecisionWarning(code="no_session"))
    if rip_preset is not None and backup_needs_bluray(rip_preset, job.disc_type):
        warnings.append(DecisionWarning(code="needs_bluray"))
    return warnings


async def _job_decision_view(db: AsyncSession, job: Job) -> JobDecisionView:
    """What routing decided for the job: session (and the Automatic alternative to a pick), the rip
    preset it brings, the transcode preset of the session that will process the rip (a parked one
    first), whether rip-complete may queue the routed session, and the warnings."""
    decision = await decide_session(db, job)
    sess = await load_session_row(db, decision.session_id)
    parked = await parked_session(db, job)
    governing = await _governing_rip_preset(db, job, sess)
    rip_preset = governing[0] if governing else None
    return JobDecisionView(
        session=_session_decision_view(sess, decision),
        automatic=await _automatic_view(db, job, decision, sess),
        routing_media_type=routing_media_type(job),
        disc_type=job.disc_type,
        rip_preset=_rip_preset_decision_view(governing, sess),
        transcode_preset=await _transcode_preset_decision_view(db, parked, sess),
        after_rip=await _after_rip_view(db, job, sess),
        warnings=_decision_warnings(job, parked or sess, rip_preset),
    )


async def _previous_rip_view(db: AsyncSession, job: Job) -> PreviousRipView | None:
    """The earlier rip a previously-ripped hold names, with whether its
    finished outputs are still on disk. None when there is none or it has
    since been deleted."""
    previous_id = previously_ripped_job_id(job.metadata_json)
    if previous_id is None:
        return None
    previous = (await db.execute(select(Job).where(col(Job.id) == previous_id))).scalar_one_or_none()
    if previous is None:
        return None
    # Two single-table reads rather than _resolve_media_outputs' join, so the
    # detail endpoint stays FakeSession-compatible.
    track_ids = [
        t.id for t in (await db.execute(select(Track).where(col(Track.job_id) == previous.id))).scalars().all()
    ]
    media_root = Path(settings.MEDIA_ROOT)
    outputs: list[Path] = []
    if track_ids:
        done = (
            (
                await db.execute(
                    select(TranscodeTask)
                    .where(col(TranscodeTask.source_track_id).in_(track_ids))
                    .where(col(TranscodeTask.status) == TranscodeTaskStatus.DONE)
                )
            )
            .scalars()
            .all()
        )
        outputs = [media_root / t.output_path for t in done if t.output_path]
    # An output recorded outside the media root counts as not present.
    return PreviousRipView(
        job_id=previous.id,
        title=previous.title,
        year=previous.year,
        status=previous.status,
        ripped_at=previous.ripped_at,
        outputs_present=all(is_within(p, media_root) and p.exists() for p in outputs) if outputs else None,
    )
