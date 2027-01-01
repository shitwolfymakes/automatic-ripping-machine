import logging
from collections.abc import Callable, Sequence
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from arm_backend import iso_prepare, job_events
from arm_backend.auth import (
    require_drive_owner_by_job,
    require_drive_owner_by_track,
    require_service_token,
)
from arm_backend.session_drain import after_rip, cancel_parked_applications
from arm_backend.staging import unlink_staged_copies
from arm_backend.crash_recovery import reset_job_for_recovery
from arm_backend.db import get_session
from arm_backend.job_abandon import abandon_job_transition, abandons_on_disc_removal
from arm_backend.early_staging import stage_finished_track
from arm_backend.log_safely import log_safely, log_safely_sync
from arm_backend.metadata import MetadataDispatcher
from arm_backend.job_failure import fail_job, scan_failure_text
from arm_backend.identify_flow import DiscAlreadyRippedError, IdentifyFlow, RippingPausedError, UnknownDriveError
from arm_backend.rip_preset_resolution import (
    RipPresetUnavailable,
    load_routed_session,
    min_length_override_from_session,
    rip_preset_id_from_session,
)
from arm_backend.constants import CONFIG_SINGLETON_ID
from arm_backend.identity.episode_stage import is_tv_candidate
from arm_backend.identity.pipeline import resolve_job
from arm_backend.identity.proposals import preferred_titles, record_preset
from arm_backend.identity.stage_runner import EpisodeStageRunner
from arm_backend.routers._deps import get_hub, get_stage_runner
from arm_backend.min_title_length import min_title_length_seconds
from arm_backend.rip_outcome import every_title_cancelled, kept_tracks, rip_outcome_counts
from arm_backend.rip_settings import resolve_end_on_completion
from arm_backend.rip_snapshot import freeze_rip_plan, title_length_floor
from arm_backend.stored_scan import stored_scan
from arm_backend.title_map_service import (
    NotAStructureScan,
    apply_titles_report,
    keep_3d_refs,
    makemkv_failure,
    refresh_tracks_from_makemkv,
    rippable_refs,
    start_blocker,
    stereo_3d_refs,
    title_numbers,
)
from arm_backend.track_selection import DiscBackupNeedsBluray, select_rip_tracks
from arm_backend.version_policy import effective_session, prefers_stereo_3d, selection_policy
from arm_backend.ws import WSHub
from arm_common import (
    Config,
    Drive,
    DriveLifecycle,
    DriveMediaStatus,
    DriveMode,
    DriveStatus,
    Job,
    JobStatus,
    MakemkvKeyState,
    RipPreset,
    TrackStatus,
)
from arm_common.disc_titles import scan_candidates
from arm_common.enums import (
    NON_TERMINAL_JOB_STATUSES,
    TERMINAL_JOB_STATUSES,
    UNRIPPED_TRACK_STATUSES,
    DriveKind,
    DriveSourceKind,
)
from arm_common.logging import with_log_context
from arm_common.models import Track
from arm_common.models._columns import enum_value_str
from arm_common.schemas.drives import DEFAULT_SCAN_IDLE_TIMEOUT_SECONDS, DEFAULT_SCAN_TIMEOUT_SECONDS
from arm_common.schemas.jobs import waits_for_identity_after_rip
from arm_common.schemas import (
    DriveDevicePathUpdateRequest,
    IsoPrepareReport,
    no_countdown_reason,
    HeldJobView,
    IdentifyRequest,
    JobCompleteRequest,
    JobView,
    KeydbStatusReport,
    MakemkvKeyStatusReport,
    RegisterRequest,
    RipperConfigView,
    RipperHeartbeatRequest,
    RipStartResponse,
    ScanResult,
    SdfStatusReport,
    TitlesReport,
    TrackUpdateRequest,
    TrackView,
)

logger = logging.getLogger("arm_backend.routers.ripper")

router = APIRouter(prefix="/api/ripper", tags=["ripper"])

ISO_NO_TITLES = (
    "MakeMKV found no titles in this ISO, even after unpacking it. "
    'To keep a copy of the image anyway, rip it again with the "ISO: Full-disc dump" session.'
)
FOLDER_NO_TITLES = "MakeMKV found no titles in this disc folder. Check that its BDMV or VIDEO_TS tree is complete."


async def _virtual_source_drive(db: AsyncSession, job: Job) -> Drive | None:
    """The job's drive when it is a virtual one (an ISO or disc-folder rip)."""
    if job.drive_id is None:
        return None
    drive = (await db.execute(select(Drive).where(col(Drive.id) == job.drive_id))).scalar_one_or_none()
    return drive if drive is not None and drive.kind == DriveKind.VIRTUAL else None


def _rip_preset_or_http(exc: RipPresetUnavailable) -> HTTPException:
    code = (
        status.HTTP_422_UNPROCESSABLE_CONTENT if exc.reason == "no_default" else status.HTTP_500_INTERNAL_SERVER_ERROR
    )
    return HTTPException(status_code=code, detail=exc.detail)


def _get_dispatcher(request: Request) -> MetadataDispatcher:
    dispatcher: MetadataDispatcher = request.app.state.dispatcher
    return dispatcher


@router.get("/config", response_model=RipperConfigView, dependencies=[Depends(require_service_token)])
async def get_ripper_config(
    drive_id: str | None = None,
    session: AsyncSession = Depends(get_session),
) -> RipperConfigView:
    """Subset of the global Config the ripper reads on each disc insert to
    decide whether to fire its scan/identify/rip pipeline. Cheap enough to
    poll per-insert; avoids the WS-event invalidation dance for a single
    boolean.

    `drive_id` resolves auto-rip per drive: a non-null Drive.drive_mode
    overrides the global Config.auto_rip_on_insert default; NULL follows it
    Rippers that omit it get the global value.
    The scan timeout and idle limit resolve the same way: Drive.prescan_timeout, else
    DEFAULT_SCAN_TIMEOUT_SECONDS; Drive.scan_idle_timeout_seconds, else
    DEFAULT_SCAN_IDLE_TIMEOUT_SECONDS.
    """
    cfg = (await session.execute(select(Config).where(col(Config.id) == CONFIG_SINGLETON_ID))).scalar_one_or_none()
    if cfg is None:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="config singleton missing")
    auto_rip = bool(cfg.auto_rip_on_insert)
    scan_timeout = DEFAULT_SCAN_TIMEOUT_SECONDS
    scan_idle_timeout = DEFAULT_SCAN_IDLE_TIMEOUT_SECONDS
    if drive_id is not None:
        drive = (await session.execute(select(Drive).where(col(Drive.id) == drive_id))).scalar_one_or_none()
        if drive is not None and drive.drive_mode is not None:
            auto_rip = drive.drive_mode == DriveMode.AUTO
        if drive is not None and drive.prescan_timeout is not None:
            scan_timeout = drive.prescan_timeout
        if drive is not None and drive.scan_idle_timeout_seconds is not None:
            scan_idle_timeout = drive.scan_idle_timeout_seconds
    return RipperConfigView(
        auto_rip_on_insert=auto_rip,
        makemkv_key=cfg.makemkv_key,
        community_keydb_enabled=bool(cfg.community_keydb_enabled),
        makemkv_sdf_enabled=bool(cfg.makemkv_sdf_enabled),
        ripping_paused=bool(cfg.ripping_paused),
        manual_wait_seconds=int(cfg.manual_wait_seconds) if cfg.manual_wait_seconds is not None else 60,
        min_title_length_seconds=min_title_length_seconds(cfg),
        scan_timeout_seconds=scan_timeout,
        scan_idle_timeout_seconds=scan_idle_timeout,
    )


@router.post("/heartbeat", status_code=status.HTTP_204_NO_CONTENT, dependencies=[Depends(require_service_token)])
async def heartbeat(req: RipperHeartbeatRequest, session: AsyncSession = Depends(get_session)) -> None:
    """Each ripper posts here every HEARTBEAT_INTERVAL_SECONDS with the
    current CDROM_DRIVE_STATUS reading. The manual-trigger endpoint
    reads `media_status` + `media_status_at` to refuse clicks made
    against an empty / open tray, instead of letting identify land an
    empty scan_result.

    `last_seen_at` is bumped on every call so the drive's online state
    is implicitly refreshed too — no separate liveness ping needed."""
    drive = (await session.execute(select(Drive).where(col(Drive.id) == req.drive_id))).scalar_one_or_none()
    if drive is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"unknown drive_id: {req.drive_id}")
    now = datetime.now(timezone.utc)
    # The disc a notice was about has left the tray: the open tray an eject
    # leaves has closed empty. Only that change clears it. A slot-loading drive
    # has no open tray and reads "no disc" the moment it ejects, so its notice
    # stays until the next disc is identified.
    if drive.media_status == DriveMediaStatus.TRAY_OPEN and req.media_status is DriveMediaStatus.NO_DISC:
        drive.notice = None
    drive.media_status = req.media_status
    drive.media_status_at = now
    drive.scanning = req.scanning
    drive.last_seen_at = now
    # For an enrolled drive the ripper is authoritative on presence.
    # DETACHED = the node has no hardware behind it right now. ERROR (identity
    # mismatch) is an operator problem and is never auto-cleared.
    if req.media_status is DriveMediaStatus.DETACHED:
        drive.present = False
        if drive.status is not DriveStatus.ERROR:
            drive.status = DriveStatus.OFFLINE
    else:
        drive.present = True
        if drive.status is DriveStatus.OFFLINE:
            drive.status = DriveStatus.ONLINE
    session.add(drive)
    await session.commit()


@router.post(
    "/iso-prepare",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_service_token)],
)
async def iso_prepare_report(
    req: IsoPrepareReport, request: Request, session: AsyncSession = Depends(get_session)
) -> None:
    """An ISO ripper's phase before its job exists (scanning, extracting with
    progress). Kept in memory (`iso_prepare`) and pushed to the dashboard
    through a non-persisted `ripper.events` event, which wakes its refresh."""
    drive = (await session.execute(select(Drive).where(col(Drive.id) == req.drive_id))).scalar_one_or_none()
    if drive is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"unknown drive_id: {req.drive_id}")
    view = iso_prepare.record(req)
    await get_hub(request).emit(
        topic="ripper.events", event_type="iso.preparing", payload=view.model_dump(mode="json"), persist=False
    )


@router.get("/drives/{drive_id}", response_model=Drive, dependencies=[Depends(require_service_token)])
async def get_drive(drive_id: str, session: AsyncSession = Depends(get_session)) -> Drive:
    """This ripper's own row. Port-identity rippers read `device_path` from
    it while their drive is absent — the scanner keeps that current by port
    and the ripper cannot see a renumbering by itself without a
    by-id link. Returns the table model: the ripper validates it as `Drive`."""
    drive = (await session.execute(select(Drive).where(col(Drive.id) == drive_id))).scalar_one_or_none()
    if drive is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"unknown drive_id: {drive_id}")
    return drive


@router.patch(
    "/drives/{drive_id}/device-path",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_service_token)],
)
async def update_device_path(
    drive_id: str, req: DriveDevicePathUpdateRequest, session: AsyncSession = Depends(get_session)
) -> None:
    """Ripper → backend on a node move (replug under a new srN), so the UI
    never shows a stale node. Identity is untouched — only where it lives."""
    drive = (await session.execute(select(Drive).where(col(Drive.id) == drive_id))).scalar_one_or_none()
    if drive is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"unknown drive_id: {drive_id}")
    drive.device_path = req.device_path
    session.add(drive)
    await session.commit()


def _valid_from_state(state: MakemkvKeyState) -> bool | None:
    if state == MakemkvKeyState.VALID:
        return True
    if state == MakemkvKeyState.PROBE_FAILED:
        return None
    return False


@router.post(
    "/makemkv-key-status",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_service_token)],
)
async def makemkv_key_status(
    req: MakemkvKeyStatusReport,
    session: AsyncSession = Depends(get_session),
) -> None:
    """A ripper reports its disc-free makemkv probe outcome. Global fact —
    written to the Config singleton (last writer wins across multiple rippers,
    by design). the key check, preflight and config view read it back."""
    cfg = (await session.execute(select(Config).where(col(Config.id) == CONFIG_SINGLETON_ID))).scalar_one_or_none()
    if cfg is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="config singleton missing")
    cfg.makemkv_key_state = req.state.value
    cfg.makemkv_key_valid = _valid_from_state(req.state)
    cfg.makemkv_key_checked_at = datetime.now(timezone.utc)
    cfg.makemkv_key_checked_by_drive_id = req.drive_id
    session.add(cfg)
    await session.commit()


@router.post(
    "/keydb-status",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_service_token)],
)
async def keydb_status(
    req: KeydbStatusReport,
    session: AsyncSession = Depends(get_session),
) -> None:
    """A ripper reports its community-keydb fetch outcome. Global fact —
    written to the Config singleton (last writer wins across rippers, by
    design). /api/system/preflight reads it back. `age_days` is accepted for
    symmetry with the ripper's status line but not persisted (no column for
    it); only state + vuk_count are durable."""
    cfg = (await session.execute(select(Config).where(col(Config.id) == CONFIG_SINGLETON_ID))).scalar_one_or_none()
    if cfg is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="config singleton missing")
    cfg.community_keydb_state = req.state.value
    cfg.community_keydb_vuk_count = req.vuk_count
    cfg.community_keydb_checked_at = datetime.now(timezone.utc)
    session.add(cfg)
    await session.commit()


@router.post(
    "/sdf-status",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_service_token)],
)
async def sdf_status(
    req: SdfStatusReport,
    session: AsyncSession = Depends(get_session),
) -> None:
    """A ripper reports its MakeMKV SDF fetch outcome. Global fact — written
    to the Config singleton (last writer wins across rippers). preflight reads
    it back. `age_days` is accepted for symmetry with the status line but not
    persisted (no column)."""
    cfg = (await session.execute(select(Config).where(col(Config.id) == CONFIG_SINGLETON_ID))).scalar_one_or_none()
    if cfg is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="config singleton missing")
    cfg.makemkv_sdf_state = req.state.value
    cfg.makemkv_sdf_checked_at = datetime.now(timezone.utc)
    session.add(cfg)
    await session.commit()


@router.post("/register", response_model=Drive, dependencies=[Depends(require_service_token)])
async def register(req: RegisterRequest, session: AsyncSession = Depends(get_session)) -> Drive:
    """A ripper container announcing itself for the row the backend spawned
    it for (ARM_DRIVE_ID). Keyed on the id — hostname is written as the
    ownership token every X-ARM-Hostname check compares, never used to look
    the row up. Identity is checked, never rewritten: a by-id mismatch means
    the container is bound to a different physical drive than the row, so
    the row goes ERROR and the container is left running for diagnosis."""
    drive = (await session.execute(select(Drive).where(col(Drive.id) == req.drive_id))).scalar_one_or_none()
    if drive is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"unknown drive_id: {req.drive_id}")
    if drive.lifecycle is not DriveLifecycle.ENROLLED:
        detail = f"drive is not enrolled (lifecycle '{drive.lifecycle.value}')"
        logger.warning("register refused drive_id=%s: %s", drive.id, detail)
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=detail)
    if drive.by_id_name and drive.by_id_name != req.by_id_name:
        # The row has a by-id binding — the ripper must report the same one.
        # None on the ripper's side counts as different: a
        # port-identity container registering against a by-id-bound row is
        # exactly the identity mismatch this check exists to catch.
        if req.by_id_name is None:
            detail = (
                f"identity mismatch: row is bound to {drive.by_id_name} but the ripper has no by-id binding — "
                "unenroll and re-enroll to recreate the container"
            )
        else:
            detail = f"identity mismatch: row is bound to {drive.by_id_name} but the ripper resolved {req.by_id_name}"
        logger.error("register refused drive_id=%s: %s", drive.id, detail)
        drive.status = DriveStatus.ERROR
        drive.last_error = detail
        session.add(drive)
        await session.commit()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=detail)
    drive.hostname = req.hostname
    drive.device_path = req.device_path
    drive.status = DriveStatus.ONLINE
    drive.present = True
    drive.last_seen_at = datetime.now(timezone.utc)
    drive.last_error = None
    session.add(drive)
    await session.commit()
    # updated_at is server-generated (onupdate) and expired after the flush;
    # the ripper validates the body as Drive, which requires it.
    await session.refresh(drive)
    logger.info("ripper registered drive_id=%s hostname=%s device=%s", drive.id, req.hostname, req.device_path)
    return drive


# The 409 detail identify answers when on_previously_ripped=reject turns a disc
# away; the ripper ejects on it.
PREVIOUSLY_RIPPED_REASON = "previously_ripped"


@router.post("/identify", response_model=Job, dependencies=[Depends(require_service_token)])
async def identify(
    req: IdentifyRequest,
    request: Request,
    session: AsyncSession = Depends(get_session),
    dispatcher: MetadataDispatcher = Depends(_get_dispatcher),
    hub: WSHub = Depends(get_hub),
    stage_runner: EpisodeStageRunner | None = Depends(get_stage_runner),
) -> Job:
    flow = IdentifyFlow(
        req=req,
        thediscdb_store=getattr(request.app.state, "thediscdb", None),
        session=session,
        dispatcher=dispatcher,
        hub=hub,
        stage_runner=stage_runner,
    )
    try:
        return await flow.run()
    except UnknownDriveError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"unknown drive_id: {exc.drive_id}") from exc
    except RippingPausedError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="ripping is paused; no new jobs accepted",
        ) from exc
    except DiscAlreadyRippedError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"reason": PREVIOUSLY_RIPPED_REASON, "job_id": exc.previous_job_id},
        ) from exc


@router.get("/jobs/{job_id}", response_model=JobView, dependencies=[Depends(require_service_token)])
async def get_job(job_id: str, session: AsyncSession = Depends(get_session)) -> Job:
    job = (await session.execute(select(Job).where(col(Job.id) == job_id))).scalar_one_or_none()
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"unknown job_id: {job_id}")
    return job


async def _rip_choice(session: AsyncSession, job: Job) -> tuple[str, int | None, bool]:
    """The rip preset, the minimum-length override and whether 3D titles keep their MVC view, for one request."""
    # Resolve the routed session ONCE for this request — the preset choice and
    # the min-length override both derive from the same `sess`, so there is one
    # Session SELECT and one warning on a missing routed row.
    sess = await load_routed_session(session, job)
    try:
        preset_id = rip_preset_id_from_session(sess, job.disc_type)
    except RipPresetUnavailable as exc:
        raise _rip_preset_or_http(exc) from exc
    min_length_seconds = min_length_override_from_session(sess)
    # The transcode signal is the session that will process the job: a parked one wins over the routed one.
    prefers_3d = await prefers_stereo_3d(session, await effective_session(session, job, routed=sess))
    return preset_id, min_length_seconds, prefers_3d


async def _job_tracks(session: AsyncSession, job_id: str) -> Sequence[Track]:
    return (
        (await session.execute(select(Track).where(col(Track.job_id) == job_id).order_by(col(Track.index))))
        .scalars()
        .all()
    )


async def _end_on_completion(session: AsyncSession, job: Job) -> bool:
    """The job's end-on-completion setting: its drive's override, else the global. Resolved on every rip-start and
    resume, so turning it off reaches the next resume of a job that misbehaves."""
    cfg = (await session.execute(select(Config).where(col(Config.id) == CONFIG_SINGLETON_ID))).scalar_one_or_none()
    drive = (await session.execute(select(Drive).where(col(Drive.id) == job.drive_id))).scalar_one_or_none()
    return resolve_end_on_completion(cfg, drive)


async def _rip_start_response(
    session: AsyncSession,
    job: Job,
    preset_id: str,
    tracks: Sequence[Track],
    min_length_seconds: int | None,
    prefers_3d: bool,
) -> RipStartResponse:
    scan = stored_scan(job)
    stereo = frozenset() if scan is None else stereo_3d_refs(scan)
    return RipStartResponse(
        job_id=job.id,
        rip_preset_id=preset_id,
        tracks=[TrackView.model_validate(t).model_copy(update={"stereo_3d": t.source_ref in stereo}) for t in tracks],
        min_length_seconds=min_length_seconds,
        min_title_length_seconds=await title_length_floor(session, job),
        rip_invocation=job.rip_invocation,
        end_on_completion_message=await _end_on_completion(session, job),
        title_numbers=title_numbers(scan, tracks),
        keep_3d_refs=keep_3d_refs(scan, tracks, prefers_3d),
    )


# The statuses in which a job whose disc MakeMKV could not read has no review card to offer the outcomes on.
_NO_OUTCOME_CARD = frozenset({JobStatus.IDENTIFIED, JobStatus.RIPPING})


async def _fail_if_unreadable(session: AsyncSession, hub: WSHub, job: Job) -> None:
    """Fail a job whose disc MakeMKV could not read when nothing else would end it: it is identified with no hold,
    or already ripping, so no review card offers it a retry or a whole-disc rip. Commits when it fails the job."""
    failure = makemkv_failure(job)
    if failure is not None and job.status in _NO_OUTCOME_CARD:
        await fail_job(session, hub, job, scan_failure_text(failure))


async def _require_titles(session: AsyncSession, hub: WSHub, job: Job, tracks: Sequence[Track]) -> None:
    """409 while a structure-scan job still lacks MakeMKV's titles: the ripper cannot name the titles to rip. A job
    its failed title read leaves with no way forward is failed with the reason first (`_fail_if_unreadable`)."""
    blocker = start_blocker(job, tracks)
    if blocker is None:
        return
    await _fail_if_unreadable(session, hub, job)
    raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=blocker)


async def _ensure_ripping(session: AsyncSession, job: Job) -> None:
    # Tracks already exist: a restarted ripper re-acquiring its RIPPING job, or
    # the timed review gate persisted them at identify (the operator's Start
    # may already have moved the job to RIPPING). Move it to RIPPING, or a
    # pre-persisted-tracks job would never transition and the rip never
    # completes. Stamp started_at either way: it marks when the current rip
    # attempt began, which the startup sweep compares with the ripper
    # container's start (crash_recovery.should_recover).
    job.status = JobStatus.RIPPING
    job.started_at = datetime.now(timezone.utc)
    await session.commit()
    await session.refresh(job)


def _require_startable(job: Job) -> None:
    # IDENTIFIED is the normal pre-rip state; AWAITING_REVIEW reaches here only
    # when the timed review gate auto-started (countdown elapsed) a held disc
    # whose scan yielded NO persistable titles — _persist_review_tracks then
    # added nothing, so `existing` above was empty. Fall through and select
    # tracks now, exactly as for a never-parked disc; without this the disc
    # 409s and the ripper (4xx = non-retryable) abandons it permanently.
    if job.status not in (JobStatus.IDENTIFIED, JobStatus.AWAITING_REVIEW):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"job not in identified state: status={enum_value_str(job.status)}",
        )


def _scan_of(job: Job) -> ScanResult:
    scan_dict = (job.metadata_json or {}).get("scan_result")
    if not scan_dict:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="job missing scan_result in metadata_json",
        )
    return ScanResult.model_validate(scan_dict)


async def _load_rip_preset(session: AsyncSession, preset_id: str) -> RipPreset:
    preset = (await session.execute(select(RipPreset).where(col(RipPreset.id) == preset_id))).scalar_one_or_none()
    if preset is None:
        raise _rip_preset_or_http(RipPresetUnavailable("not_seeded", f"built-in rip preset {preset_id} not seeded"))
    return preset


async def _select_or_fail(
    session: AsyncSession, hub: WSHub, job: Job, scan: ScanResult, preset: RipPreset
) -> list[Track]:
    # A whole-disc preset (ISO dump, FOLDER backup) gives its one track
    # whatever the scan found, so it never lands in the no-titles handling
    # below; a FOLDER preset on anything but a Blu-ray is refused here.
    try:
        new_tracks = select_rip_tracks(
            job.id,
            scan,
            preset,
            preferred=preferred_titles(job),
            rippable=rippable_refs(scan),
            **await selection_policy(session, job),
        )
    except DiscBackupNeedsBluray as exc:
        # Fail the job with the reason on its event: the ripper gives up on a
        # 4xx, and the job would otherwise sit IDENTIFIED with nothing to say why.
        await fail_job(session, hub, job, str(exc))
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc
    virtual = None if new_tracks or scan_candidates(scan) else await _virtual_source_drive(session, job)
    if virtual is not None:
        # MakeMKV found nothing in the image (not even once it was unpacked,
        # arm_ripper.iso_extract) or in the disc folder. Fail it like a disc with no titles, with
        # the reason on the job's event; never switch it to a full-disc dump
        # behind the operator's back (that filed the .iso where a movie was
        # expected). The ripper then exits and the watchdog retires the drive.
        reason = FOLDER_NO_TITLES if virtual.source_kind == DriveSourceKind.FOLDER else ISO_NO_TITLES
        await fail_job(session, hub, job, reason)
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=reason)
    if not kept_tracks(new_tracks):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="track selection produced zero tracks",
        )
    refresh_tracks_from_makemkv(scan, new_tracks)
    return new_tracks


async def _begin_rip(session: AsyncSession, job: Job, new_tracks: list[Track]) -> None:
    session.add_all(new_tracks)
    await session.flush()
    record_preset(job, new_tracks, now=datetime.now(timezone.utc))
    await resolve_job(session, job)
    job.status = JobStatus.RIPPING
    job.started_at = datetime.now(timezone.utc)
    await session.commit()


async def _emit_rip_started(session: AsyncSession, hub: WSHub, job: Job, preset_id: str, track_count: int) -> None:
    await hub.emit(
        topic="ripper.events",
        event_type="rip.started",
        payload={
            "job_id": job.id,
            "drive_id": job.drive_id,
            "rip_preset_id": preset_id,
            "track_count": track_count,
        },
        job_id=job.id,
        session=session,
    )
    await session.commit()


async def _announce_rip(
    session: AsyncSession,
    hub: WSHub,
    stage_runner: EpisodeStageRunner | None,
    job: Job,
    preset_id: str,
    tracks: Sequence[Track],
) -> None:
    """Emit rip.started for a rip this request began and schedule the
    episode stage when the job may hold episodes."""
    await _emit_rip_started(session, hub, job, preset_id, len(tracks))
    if stage_runner is not None and is_tv_candidate(job, tracks):
        stage_runner.schedule(job.id)


@router.post("/jobs/{job_id}/rip-start", response_model=RipStartResponse)
async def rip_start(
    job: Job = Depends(require_drive_owner_by_job),
    session: AsyncSession = Depends(get_session),
    hub: WSHub = Depends(get_hub),
    stage_runner: EpisodeStageRunner | None = Depends(get_stage_runner),
) -> RipStartResponse:
    with with_log_context(job_id=job.id):
        existing = await _job_tracks(session, job.id)
        await _require_titles(session, hub, job, existing)
        preset_id, min_length_seconds, prefers_3d = await _rip_choice(session, job)

        if existing:
            # An IDENTIFIED job with tracks is a miss that rips straight away:
            # this request begins its rip. The operator's Start (already RIPPING)
            # announced its own; a countdown release keeps the review hold's.
            # The countdown's auto-start reaches here without the operator's Start; freezing the plan is a no-op
            # once it is chosen, and _ensure_ripping commits it.
            begins_rip = job.status == JobStatus.IDENTIFIED
            await freeze_rip_plan(session, job, min_length_seconds)
            await _ensure_ripping(session, job)
            if begins_rip:
                await _announce_rip(session, hub, stage_runner, job, preset_id, kept_tracks(existing))
            return await _rip_start_response(session, job, preset_id, existing, min_length_seconds, prefers_3d)

        _require_startable(job)
        scan = _scan_of(job)
        preset = await _load_rip_preset(session, preset_id)
        new_tracks = await _select_or_fail(session, hub, job, scan, preset)
        await _begin_rip(session, job, new_tracks)
        # Every DVD/Blu-ray title is stored, the preset's rejects excluded: in a per-title rip they are SKIPPED now,
        # as Start skips the unticked titles of a held disc.
        await freeze_rip_plan(session, job, min_length_seconds)
        await session.commit()

        refreshed = await _job_tracks(session, job.id)
        kept = kept_tracks(refreshed)
        logger.debug(
            "rip-start preset=%s tracks=%d",
            preset_id,
            len(kept),
        )

        # Without the review hold, identify creates no Track rows, so the stage
        # it scheduled saw nothing to match. The tracks appear here.
        await _announce_rip(session, hub, stage_runner, job, preset_id, kept)

        return await _rip_start_response(session, job, preset_id, refreshed, min_length_seconds, prefers_3d)


@router.post("/jobs/{job_id}/titles", status_code=status.HTTP_204_NO_CONTENT)
async def post_titles(
    req: TitlesReport,
    job: Job = Depends(require_drive_owner_by_job),
    session: AsyncSession = Depends(get_session),
    hub: WSHub = Depends(get_hub),
) -> None:
    """MakeMKV's titles for a disc whose card was posted from the playlist structure (or why it could not read
    the disc): stored in the job's scan, mapped onto the structure's title refs, unrippable refs unticked. A
    failure is stored for the review card's outcomes (retry, whole-disc rip, eject), and fails a job that has no
    review card to offer them on. 409 for a job that is over."""
    if job.status in TERMINAL_JOB_STATUSES:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=f"job is {enum_value_str(job.status)}; titles not wanted"
        )
    try:
        await apply_titles_report(session, hub, job, req)
    except NotAStructureScan as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="job has no structure scan to attach titles to"
        ) from exc
    # A job held for review keeps the failure for its card's outcomes. One that is not held rips as soon as the
    # titles are in, and one already ripping (Start was pressed while MakeMKV was still reading) waits for a map
    # that will never come: either fails with the reason.
    await _fail_if_unreadable(session, hub, job)


@router.post("/jobs/{job_id}/resume", response_model=RipStartResponse)
async def resume(
    job: Job = Depends(require_drive_owner_by_job),
    session: AsyncSession = Depends(get_session),
    hub: WSHub = Depends(get_hub),
) -> RipStartResponse:
    """Per-job crash-recovery reset for the 'only ripper crashed'
    case. Idempotent: re-running on an already-reset job is a no-op.
    Returns the same shape as `rip-start` so the ripper's existing flow
    continues unchanged.
    """
    with with_log_context(job_id=job.id):
        if job.status != JobStatus.RIPPING:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"job not in ripping state: status={job.status.value}",
            )
        await _require_titles(session, hub, job, await _job_tracks(session, job.id))

        # One routed-session resolution for this request (see _rip_choice).
        preset_id, min_length_seconds, prefers_3d = await _rip_choice(session, job)

        reset = await reset_job_for_recovery(session, job)
        # The ripper starts a new rip attempt (see _ensure_ripping).
        job.started_at = datetime.now(timezone.utc)
        await session.commit()
        unlink_staged_copies(reset.released)

        refreshed = await _job_tracks(session, job.id)
        logger.info("rip-resume tracks=%d", len(refreshed))

        await hub.emit(
            topic="ripper.events",
            event_type="rip.resumed",
            payload={
                "job_id": job.id,
                "drive_id": job.drive_id,
                "track_count": len(refreshed),
                "resumed_from_crash": True,
            },
            job_id=job.id,
            session=session,
        )
        await session.commit()

        return await _rip_start_response(session, job, preset_id, refreshed, min_length_seconds, prefers_3d)


@router.get(
    "/drives/{drive_id}/in-flight-job",
    response_model=JobView,
    dependencies=[Depends(require_service_token)],
)
async def get_in_flight_job(drive_id: str, session: AsyncSession = Depends(get_session)) -> Job:
    """Boot-probe lookup. Returns the single RIPPING job assigned
    to this drive, if any. 404 if the drive is unknown or no in-flight job
    exists. Multiple matches (data-model violation) log + return the first.
    """
    drive = (await session.execute(select(Drive).where(col(Drive.id) == drive_id))).scalar_one_or_none()
    if drive is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"unknown drive_id: {drive_id}")
    rows = (
        (
            await session.execute(
                select(Job).where(col(Job.drive_id) == drive_id).where(col(Job.status) == JobStatus.RIPPING)
            )
        )
        .scalars()
        .all()
    )
    if not rows:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="no in-flight job on this drive")
    if len(rows) > 1:
        logger.error(
            "data-model violation: %d RIPPING jobs on drive_id=%s; returning first",
            len(rows),
            drive_id,
        )
    return rows[0]


@router.get(
    "/drives/{drive_id}/current-job",
    response_model=JobView,
    dependencies=[Depends(require_service_token)],
)
async def get_current_job(drive_id: str, session: AsyncSession = Depends(get_session)) -> Job:
    """The drive's single non-terminal job, if any (any pre-rip status OR
    ripping). Lets an idle ripper re-acquire a disc whose resolution landed after
    the in-memory wait timed out. 404 when the drive is unknown or no live job."""
    drive = (await session.execute(select(Drive).where(col(Drive.id) == drive_id))).scalar_one_or_none()
    if drive is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"unknown drive_id: {drive_id}")
    rows = (
        (
            await session.execute(
                select(Job)
                .where(col(Job.drive_id) == drive_id)
                .where(col(Job.status).in_(tuple(NON_TERMINAL_JOB_STATUSES)))
            )
        )
        .scalars()
        .all()
    )
    if not rows:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="no current job on this drive")
    if len(rows) > 1:
        logger.error("data-model violation: %d non-terminal jobs on drive_id=%s; returning first", len(rows), drive_id)
    return rows[0]


@router.get(
    "/drives/{drive_id}/held-job",
    response_model=HeldJobView,
    dependencies=[Depends(require_service_token)],
)
async def get_held_job(drive_id: str, session: AsyncSession = Depends(get_session)) -> HeldJobView:
    """Boot-probe lookup for a disc held in AWAITING_REVIEW (timed review gate).

    Returns the held job plus `paused` (true when the disc should survive a ripper
    reboot as a hold: global `ripping_paused`, or the per-job `manual_pause` set by
    review-pause). The ripper uses `paused` to choose re-park vs. abandon on restart.
    404 when the drive is unknown or no held job
    exists. Distinct from `/in-flight-job` (RIPPING-only) so the two recovery
    paths stay separate.
    """
    drive = (await session.execute(select(Drive).where(col(Drive.id) == drive_id))).scalar_one_or_none()
    if drive is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"unknown drive_id: {drive_id}")
    rows = (
        (
            await session.execute(
                select(Job).where(col(Job.drive_id) == drive_id).where(col(Job.status) == JobStatus.AWAITING_REVIEW)
            )
        )
        .scalars()
        .all()
    )
    if not rows:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="no held job on this drive")
    if len(rows) > 1:
        logger.error(
            "data-model violation: %d AWAITING_REVIEW jobs on drive_id=%s; returning first",
            len(rows),
            drive_id,
        )
    cfg = (await session.execute(select(Config).where(col(Config.id) == CONFIG_SINGLETON_ID))).scalar_one_or_none()
    # paused = the hold survives a reboot: global ripping_paused OR this disc's
    # per-job manual_pause. Either means the operator deliberately held it.
    global_paused = bool(cfg.ripping_paused) if cfg is not None else False
    # A hold with no countdown (previously ripped, a held suggestion, a
    # blocked miss) or a guessed episode placement waits for the operator
    # however it got there.
    view = JobView.model_validate(rows[0])
    paused = (
        global_paused
        or bool(rows[0].manual_pause)
        or no_countdown_reason(rows[0].metadata_json) is not None
        or view.episodes_unsure
    )
    return HeldJobView(job=view, paused=paused)


@router.post(
    "/jobs/{job_id}/recovery-abandon",
    response_model=JobView,
    dependencies=[Depends(require_service_token)],
)
async def recovery_abandon(
    job_id: str,
    session: AsyncSession = Depends(get_session),
    hub: WSHub = Depends(get_hub),
) -> Job:
    """Service-token abandon for ripper reboot recovery (timed review gate).

    A held disc that was only COUNTING DOWN (not paused) when the ripper restarted
    is abandoned here so the drive frees; the seated disc then re-fires the
    ripper's InsertDetector and re-enters review with a fresh countdown. Only
    AWAITING_REVIEW is abandonable via this path (the operator-facing
    `/jobs/{id}/abandon` covers the rest); no WS job.abandoned is emitted because
    the ripper is the caller and has no active task to cancel.
    """
    job = (await session.execute(select(Job).where(col(Job.id) == job_id))).scalar_one_or_none()
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"unknown job_id: {job_id}")
    with with_log_context(job_id=job.id):
        if job.status != JobStatus.AWAITING_REVIEW:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"recovery-abandon only valid for awaiting_review, got {enum_value_str(job.status)}",
            )
        await abandon_job_transition(session, hub, job, command_ripper=False)
        await session.commit()
        return job


@router.post(
    "/jobs/{job_id}/disc-removed",
    response_model=JobView,
    dependencies=[Depends(require_service_token)],
)
async def disc_removed(
    job_id: str,
    session: AsyncSession = Depends(get_session),
    hub: WSHub = Depends(get_hub),
) -> Job:
    """The ripper saw the disc leave the drive while it waited on this job before its rip.

    A job still waiting to rip is abandoned, with no `job.abandoned` command (the
    ripper is the caller and has already stopped waiting; the disc is already
    out). Any other status is returned unchanged, so a repeat call is a no-op.
    """
    job = (await session.execute(select(Job).where(col(Job.id) == job_id))).scalar_one_or_none()
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"unknown job_id: {job_id}")
    with with_log_context(job_id=job.id):
        if not abandons_on_disc_removal(job.status):
            return job
        await abandon_job_transition(session, hub, job, command_ripper=False)
        await session.commit()
        job_events.log_disc_removed(job)
        return job


def _start_track(track: Track, req: TrackUpdateRequest) -> None:
    track.attempts += 1


def _finish_track(track: Track, req: TrackUpdateRequest) -> None:
    if req.output_path is not None:
        track.output_path = req.output_path
    if req.size_bytes is not None:
        track.size_bytes = req.size_bytes
    if req.duration_seconds is not None:
        track.duration_seconds = req.duration_seconds


def _fail_track(track: Track, req: TrackUpdateRequest) -> None:
    if req.last_error is not None:
        track.last_error = req.last_error


def _drop_track(track: Track, req: TrackUpdateRequest) -> None:
    """The operator dropped the title mid-rip (cancelled, or unticked before a per-title rip reached it): it leaves
    the rip's outcome and its output, as an unticked title does."""
    track.excluded = True


_QUEUED = frozenset({TrackStatus.QUEUED})
_IN_PROGRESS = frozenset({TrackStatus.IN_PROGRESS})

# Target status -> (the statuses it may be reached from, how to apply the request to the track).
_TRACK_TRANSITIONS: dict[TrackStatus, tuple[frozenset[TrackStatus], Callable[[Track, TrackUpdateRequest], None]]] = {
    TrackStatus.IN_PROGRESS: (_QUEUED, _start_track),
    TrackStatus.DONE: (_IN_PROGRESS, _finish_track),
    TrackStatus.FAILED: (_IN_PROGRESS, _fail_track),
    TrackStatus.CANCELLED: (_QUEUED | _IN_PROGRESS, _drop_track),
    TrackStatus.SKIPPED: (_QUEUED, _drop_track),
}

# Targets a RIPPING job's QUEUED track may reach directly (see transition_permitted).
_SETTLES_FROM_QUEUED = frozenset({TrackStatus.DONE, TrackStatus.FAILED})


def transition_permitted(current: TrackStatus, target: TrackStatus, job_status: JobStatus) -> bool:
    """Whether a ripper may move a track `current` -> `target`.

    The table is the normal path. One extra edge: a QUEUED track of a RIPPING
    job may be reported done or failed directly. The backend resets a track to
    QUEUED when it recovers a job, and a ripper that was alive through that
    reset still holds the title it is writing and reports its end. Rejecting
    it would strand a finished file as queued for good. Every other move (out
    of done/failed, queued -> done/failed on a job that is not ripping, a
    target PATCH does not allow) stays rejected: a settled track is final,
    and a job that is not ripping has no live rip to report. A title is
    dropped (cancelled or skipped) only from a rip under way."""
    if target in UNRIPPED_TRACK_STATUSES and job_status != JobStatus.RIPPING:
        return False
    if current in _TRACK_TRANSITIONS[target][0]:
        return True
    return current == TrackStatus.QUEUED and target in _SETTLES_FROM_QUEUED and job_status == JobStatus.RIPPING


def _require_transition(current: TrackStatus, target: TrackStatus, job_status: JobStatus) -> None:
    if not transition_permitted(current, target, job_status):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"cannot move {current.value} -> {target.value}",
        )


def _track_event(track: Track, new_status: TrackStatus) -> tuple[str, dict[str, object]] | None:
    """The ripper event a track's new status publishes, with the fields it carries beyond the track and job ids;
    None for a status that publishes none (a track starting)."""
    if new_status == TrackStatus.DONE:
        fields: dict[str, object] = {
            "output_path": track.output_path,
            "size_bytes": track.size_bytes,
            "duration_seconds": track.duration_seconds,
        }
        return "track.completed", fields
    if new_status == TrackStatus.FAILED:
        return "track.failed", {"last_error": track.last_error}
    if new_status in UNRIPPED_TRACK_STATUSES:
        return "track.dropped", {"status": new_status.value}
    return None


async def _emit_track_event(session: AsyncSession, hub: WSHub, track: Track, new_status: TrackStatus) -> None:
    event = _track_event(track, new_status)
    if event is None:
        return
    event_type, fields = event
    await hub.emit(
        topic="ripper.events",
        event_type=event_type,
        payload={"track_id": track.id, "job_id": track.job_id, **fields},
        job_id=track.job_id,
        track_id=track.id,
        session=session,
    )
    await session.commit()


async def _log_track_outcome(session: AsyncSession, track: Track, new_status: TrackStatus) -> None:
    """Log the track's DONE or FAILED milestone; any other target status logs nothing."""
    log = {TrackStatus.DONE: job_events.log_track_ripped, TrackStatus.FAILED: job_events.log_track_failed}.get(
        new_status
    )
    if log is None:
        return
    job = (await session.execute(select(Job).where(col(Job.id) == track.job_id))).scalar_one()
    tracks = (await session.execute(select(Track).where(col(Track.job_id) == track.job_id))).scalars().all()
    log(job, track, tracks)


@router.patch("/tracks/{track_id}", response_model=TrackView)
async def update_track(
    req: TrackUpdateRequest,
    track: Track = Depends(require_drive_owner_by_track),
    session: AsyncSession = Depends(get_session),
    hub: WSHub = Depends(get_hub),
) -> TrackView:
    with with_log_context(job_id=track.job_id, track_id=track.id):
        new_status = req.status
        rule = _TRACK_TRANSITIONS.get(new_status)
        if rule is None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"target status {new_status.value} not allowed via PATCH",
            )
        job = (await session.execute(select(Job).where(col(Job.id) == track.job_id))).scalar_one()
        _require_transition(track.status, new_status, job.status)
        apply = rule[1]
        apply(track, req)

        track.status = new_status
        await session.commit()
        await session.refresh(track)
        await _emit_track_event(session, hub, track, new_status)
        await log_safely(f"track {new_status.value}", _log_track_outcome(session, track, new_status))
        # The answer is the committed track: a failed early stage rolls the session back, expiring it.
        view = TrackView.model_validate(track)
        if new_status == TrackStatus.DONE:
            await stage_finished_track(session, hub, track)
        return view


@router.post("/jobs/{job_id}/rip-complete", response_model=JobView)
async def rip_complete(
    _: JobCompleteRequest,
    job: Job = Depends(require_drive_owner_by_job),
    session: AsyncSession = Depends(get_session),
    hub: WSHub = Depends(get_hub),
) -> JobView:
    with with_log_context(job_id=job.id):
        if job.status != JobStatus.RIPPING:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"job not in ripping state: status={job.status.value}",
            )

        tracks = (await session.execute(select(Track).where(col(Track.job_id) == job.id))).scalars().all()
        done, failed, total = rip_outcome_counts(tracks)
        if every_title_cancelled(tracks):
            # The operator cancelled every title the rip was for: nothing ripped and nothing failed, so the job
            # ends as the operator left it, abandoned. The ripper is the caller and has stopped already.
            await abandon_job_transition(session, hub, job, command_ripper=False)
            await session.commit()
            await session.refresh(job)
            log_safely_sync("rip.all_cancelled", job_events.log_rip_all_cancelled, job)
            return JobView.model_validate(job)

        job.status = _finished_status(job, done=done, failed=failed, total=total)
        if job.status == JobStatus.FAILED:
            # Nothing was ripped, so nothing will ever drain a parked application.
            await cancel_parked_applications(session, job)

        job.ripped_at = datetime.now(timezone.utc)
        await session.commit()
        await session.refresh(job)
        logger.debug(
            "rip-complete status=%s done=%d failed=%d total=%d",
            job.status.value,
            done,
            failed,
            total,
        )
        log_safely_sync("rip.completed", job_events.log_rip_completed, job, done, failed, total)

        event_type = {
            JobStatus.RIPPED: "rip.completed",
            JobStatus.RIPPED_AWAITING_IDENTIFY: "rip.completed",
            JobStatus.RIPPED_PARTIAL: "rip.partial",
            JobStatus.FAILED: "rip.failed",
        }.get(job.status, "rip.completed")
        await hub.emit(
            topic="ripper.events",
            event_type=event_type,
            payload={
                "job_id": job.id,
                "drive_id": job.drive_id,
                "status": job.status.value,
                "tracks_done": done,
                "tracks_failed": failed,
                "tracks_total": total,
            },
            job_id=job.id,
            session=session,
        )
        await session.commit()

        if job.status in (JobStatus.RIPPED, JobStatus.RIPPED_PARTIAL) and not waits_for_identity_after_rip(
            job.disc_type, job.metadata_json
        ):
            # Rip done: drain parked applications (an explicit operator choice
            # wins over the drive default), then auto-apply, which holds off on a
            # disc that is still unidentified (auto_apply_allowed). A placeholder
            # that waits for identity gets this pass from resolve instead.
            await after_rip(session, job, hub)

        return JobView.model_validate(job)


def _finished_status(job: Job, *, done: int, failed: int, total: int) -> JobStatus:
    """The status a rip ends in, from its track outcomes. Partiality wins over
    a placeholder: RIPPED_PARTIAL has no unidentified variant, and hiding the
    failed tracks would be worse. A clean placeholder rip parks at
    RIPPED_AWAITING_IDENTIFY, which resolve promotes to RIPPED."""
    if total == 0 or done == 0:
        return JobStatus.FAILED
    if failed:
        return JobStatus.RIPPED_PARTIAL
    if waits_for_identity_after_rip(job.disc_type, job.metadata_json):
        return JobStatus.RIPPED_AWAITING_IDENTIFY
    return JobStatus.RIPPED
