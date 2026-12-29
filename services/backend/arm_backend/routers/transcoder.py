"""Transcoder ↔ Backend REST endpoints.

The endpoints per `03-protocol.md § Transcode container ↔ Backend`:
- `POST /register` — bootstrap; transcoder receives the task, session, preset,
  source track, the `source_path` it should read from, and a music
  track's tags (only those the task's session switches on).
- `GET /tasks/{task_id}/cover-art` — a music track's cover to embed: the
  operator's poster override, else the automatic cover; 404 when neither
  can be fetched as a JPEG or PNG, or the cover is switched off.
- `POST /tasks/{task_id}/claim` — atomic CAS to `in_progress`. First claim
  on a session_application also flips the application to RUNNING and emits
  `session.started`.
- `PATCH /tasks/{task_id}/heartbeat` — `claim_heartbeat_at` + `progress_pct`,
  plus the encoder telemetry (`current_pass`, `eta_seconds`, `fps`,
  `avg_fps`) so polling clients see the same numbers as the live event.
  The transcoder also publishes `transcode.progress.{task_id}` over WS at
  ~1 Hz; the REST heartbeat is the durable surface the stale-claim sweep
  reads.
- `POST /tasks/{task_id}/logs` — a batch of the task's log lines, appended
  to `LOG_DIR/arm-transcode-<task_id[-12:]>.log`; lines already written by
  an earlier send of the same instance are skipped.
- `PATCH /tasks/{task_id}/complete` — `done`. Aggregator runs.
- `PATCH /tasks/{task_id}/fail` — `failed` + `last_error`. Aggregator runs.
"""

import asyncio
import logging
from datetime import UTC, datetime
from pathlib import Path

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from arm_backend import transcode_task_events
from arm_backend.auth import require_service_token
from arm_backend.db import get_session
from arm_backend.gpu_claim import release_gpu_for_task
from arm_backend.log_safely import log_safely
from arm_backend.metadata.poster import cover_art_candidates
from arm_backend.handbrake_schema_runner import HandbrakeSchemaRunner
from arm_backend.handbrake_schema_store import SchemaStore, get_schema_store
from arm_backend.preset_views import preset_view
from arm_backend.config import Settings, staging_root
from arm_backend.routers._deps import get_hub, get_log_cursor, get_schema_runner
from arm_backend.routers.images import ImageTooLarge, ImageUnavailable, fetch_allowed_image
from arm_backend.ten_bit import claimed_device_lacks_ten_bit
from arm_backend.session_routing import routing_media_type
from arm_backend.session_raw_cleanup import remove_raw_when_session_settled
from arm_backend.staging import release_if_settled, stage_for_track, unlink_staged_copies
from arm_backend.task_cancel import cancel_requested
from arm_backend.music_tag_settings import (
    cover_max_bytes,
    music_tag_fields_setting,
    session_genre_choice,
    session_music_tags,
)
from arm_backend.transcode_container_output import task_log_path
from arm_backend.transcode_log_ingest import IngestCursor, LogIngestError, append_lines, validate_lines
from arm_backend.transcode_globals import load_global_behaviours
from arm_backend.transcode_apply import log_session_settled, music_tags_for, settle_session_application
from arm_backend.ws import WSHub
from arm_backend.ws.topics import TRANSCODE_EVENTS_TOPIC
from arm_common import (
    Gpu,
    MediaType,
    Session,
    SessionApplication,
    SessionApplicationStatus,
    StageStatus,
    TrackStage,
    TranscodePreset,
    TranscodeTask,
    TranscodeTaskStatus,
)
from arm_common.enums import MusicCoverSize
from arm_common.models import Job, Track
from arm_common.music_tags import COVER
from arm_common.schemas import (
    ClaimTaskResponse,
    CompleteTaskRequest,
    FailTaskRequest,
    HeartbeatRequest,
    RegisterTranscoderRequest,
    RegisterTranscoderResponse,
    SessionView,
    TrackView,
    TranscodeLogAck,
    TranscodeLogBatch,
    TranscodeTaskView,
)
from arm_common.transcode_behaviours import PresetBehaviours, ResolvedBehaviours, resolve_behaviours

logger = logging.getLogger("arm_backend.routers.transcoder")

router = APIRouter(prefix="/api/transcoder", tags=["transcoder"], dependencies=[Depends(require_service_token)])


async def _load_task(db: AsyncSession, task_id: str) -> TranscodeTask:
    row = (await db.execute(select(TranscodeTask).where(col(TranscodeTask.id) == task_id))).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"unknown transcode_task_id: {task_id}")
    return row


_NOT_STAGED = "source not staged yet"


def _require_staged(stage: TrackStage | None) -> TrackStage:
    """The stage row when its copy is committed; 409 otherwise (no row, or still copying, failed, stalled)."""
    if stage is None or stage.status != StageStatus.STAGED:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=_NOT_STAGED)
    return stage


def transcoder_source_path(stage: TrackStage, settings: Settings) -> str:
    """The staged file as the transcoder sees it: under its `/staging` mount, whatever the backend's own path."""
    return str(Path("/staging") / Path(stage.dest_path).relative_to(staging_root(settings)))


async def _load_task_session(db: AsyncSession, task: TranscodeTask) -> Session:
    """The session whose application queued this task."""
    application = (
        await db.execute(select(SessionApplication).where(col(SessionApplication.id) == task.session_application_id))
    ).scalar_one()
    return (await db.execute(select(Session).where(col(Session.id) == application.session_id))).scalar_one()


def _require_owner(task: TranscodeTask, hostname: str | None) -> None:
    if not hostname:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="missing X-ARM-Hostname header")
    if task.claimed_by != hostname:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"task is not claimed by {hostname} (claimed_by={task.claimed_by})",
        )


_PREDATES_SETTINGS = "transcode image predates HandBrake settings; rebuild or pull it"


def _refuse_image_without_settings_support(req: RegisterTranscoderRequest, preset: TranscodePreset | None) -> None:
    """An image that reports no schema hash cannot apply HandBrake settings, so it must not get a preset that has them."""
    if req.schema_hash is None and preset is not None and preset.handbrake_settings:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=_PREDATES_SETTINGS)


def _request_schema_refresh(
    req: RegisterTranscoderRequest, store: SchemaStore, runner: HandbrakeSchemaRunner | None
) -> None:
    """Version skew: an image whose schema differs from ours (or ours is missing) triggers a background refresh."""
    if req.schema_hash is None or runner is None:
        return
    current = store.current()
    if current is None or current.content_hash != req.schema_hash:
        runner.request_refresh_if_hash_differs(req.schema_hash)


async def _resolved_behaviours(
    db: AsyncSession, preset: TranscodePreset, job: Job, gpus: list[Gpu], task: TranscodeTask
) -> ResolvedBehaviours:
    """The global behaviours (their defaults without a config row) under the profile's overrides, for the job's
    disc and the device the task claimed."""
    g = await load_global_behaviours(db)
    return resolve_behaviours(
        global_deinterlace=g.deinterlace,
        global_hw_decode=g.hw_decode,
        profile=PresetBehaviours.model_validate(preset.behaviours) if preset.behaviours is not None else None,
        disc_type=job.disc_type,
        global_ten_bit=g.ten_bit,
        global_language_lists=g.language_lists,
        audio_languages=g.audio_languages,
        subtitle_languages=g.subtitle_languages,
        device_lacks_ten_bit=claimed_device_lacks_ten_bit(preset, gpus, task.gpu_id),
    )


@router.post("/register", response_model=RegisterTranscoderResponse)
async def register(
    req: RegisterTranscoderRequest,
    db: AsyncSession = Depends(get_session),
    store: SchemaStore = Depends(get_schema_store),
    runner: HandbrakeSchemaRunner | None = Depends(get_schema_runner),
) -> RegisterTranscoderResponse:
    task = await _load_task(db, req.task_id)
    if task.status not in (TranscodeTaskStatus.QUEUED, TranscodeTaskStatus.IN_PROGRESS):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"task is in terminal status={task.status.value}",
        )
    if (
        task.claimed_by is not None
        and task.claimed_by != req.hostname
        and task.status == TranscodeTaskStatus.IN_PROGRESS
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"task is claimed by a different host: {task.claimed_by}",
        )

    sess = await _load_task_session(db, task)
    transcode_preset: TranscodePreset | None = None
    if sess.transcode_preset_id is not None:
        transcode_preset = (
            await db.execute(select(TranscodePreset).where(col(TranscodePreset.id) == sess.transcode_preset_id))
        ).scalar_one_or_none()
    track = (await db.execute(select(Track).where(col(Track.id) == task.source_track_id))).scalar_one()

    stage = _require_staged(await stage_for_track(db, track.id))

    _refuse_image_without_settings_support(req, transcode_preset)
    _request_schema_refresh(req, store, runner)
    gpus = list((await db.execute(select(Gpu))).scalars().all())
    job = (await db.execute(select(Job).where(col(Job.id) == track.job_id))).scalar_one()
    media_root = request_media_root()
    return RegisterTranscoderResponse(
        task=TranscodeTaskView.model_validate(task),
        session=SessionView.model_validate(sess),
        transcode_preset=preset_view(transcode_preset, store.current(), gpus) if transcode_preset is not None else None,
        behaviours=await _resolved_behaviours(db, transcode_preset, job, gpus, task)
        if transcode_preset is not None
        else None,
        source_track=TrackView.model_validate(track),
        source_path=transcoder_source_path(stage, request_settings()),
        media_root=media_root,
        music_tags=session_music_tags(music_tags_for(job, track, session_genre_choice(sess)), sess),
    )


# The picture types FLAC and ID3 players all read; anything else is skipped.
_EMBEDDABLE_COVER_TYPES = frozenset({"image/jpeg", "image/png"})


@router.get("/tasks/{task_id}/cover-art")
async def cover_art(task_id: str, db: AsyncSession = Depends(get_session)) -> Response:
    task = await _load_task(db, task_id)
    track = (await db.execute(select(Track).where(col(Track.id) == task.source_track_id))).scalar_one()
    job = (await db.execute(select(Job).where(col(Job.id) == track.job_id))).scalar_one()
    if routing_media_type(job) != MediaType.MUSIC:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="no cover art")
    sess = await _load_task_session(db, task)
    if COVER not in music_tag_fields_setting(sess):
        logger.info("cover art task_id=%s skipped: switched off in session %s", task_id, sess.id)
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="cover art switched off")
    cover = await _first_embeddable_cover(task_id, job, sess.music_cover_size, cover_max_bytes(sess))
    if cover is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="no cover art")
    return cover


async def _first_embeddable_cover(
    task_id: str, job: Job, size: MusicCoverSize, max_bytes: int | None
) -> Response | None:
    """The override, else the automatic cover in `size` or the largest smaller
    size within `max_bytes`: the first that can be fetched as an embeddable
    image. None when neither can."""
    for variants in cover_art_candidates(job, size):
        cover = await _largest_embeddable_variant(task_id, variants, max_bytes)
        if cover is not None:
            return cover
    return None


async def _largest_embeddable_variant(
    task_id: str, variants: tuple[str, ...], max_bytes: int | None
) -> Response | None:
    """The first of one cover's `variants`, largest first, that fits `max_bytes`
    and can be embedded. A variant too large, or of a type the files can't
    embed, gives way to the next smaller one; any other failure means the
    cover can't be had, so the rest are not tried. None when no variant serves."""
    for url in variants:
        try:
            content, media_type = await fetch_allowed_image(url, max_bytes=max_bytes)
        except ImageTooLarge:
            logger.info("cover art task_id=%s url=%s skipped: over %s bytes", task_id, url, max_bytes)
            continue
        except ImageUnavailable as e:
            logger.info("cover art task_id=%s url=%s skipped: %s", task_id, url, e.detail)
            return None
        if media_type in _EMBEDDABLE_COVER_TYPES:
            return Response(content=content, media_type=media_type)
        logger.info("cover art task_id=%s url=%s skipped: type %s", task_id, url, media_type)
    return None


def request_settings() -> Settings:
    # Imported lazily so test settings don't have to be hot-loaded just to import the router.
    from arm_backend.config import settings

    return settings


def request_media_root() -> str:
    return request_settings().MEDIA_ROOT


@router.post("/tasks/{task_id}/claim", response_model=ClaimTaskResponse)
async def claim(
    task_id: str,
    request: Request,
    db: AsyncSession = Depends(get_session),
    x_arm_hostname: str | None = Header(default=None),
    hub: WSHub = Depends(get_hub),
) -> ClaimTaskResponse:
    if not x_arm_hostname:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="missing X-ARM-Hostname header")

    task = await _load_task(db, task_id)
    if task.status == TranscodeTaskStatus.IN_PROGRESS and task.claimed_by == x_arm_hostname:
        # Idempotent re-claim by the same host — return the row unchanged.
        return ClaimTaskResponse(task=TranscodeTaskView.model_validate(task))
    if task.status != TranscodeTaskStatus.QUEUED:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"task is in status={task.status.value}, not queued",
        )
    _require_staged(await stage_for_track(db, task.source_track_id))

    # The dispatcher's `FOR UPDATE SKIP LOCKED` spawn loop guarantees one
    # container per row, so the race window here is small. The natural-key
    # idempotency check above (same hostname + IN_PROGRESS) absorbs the
    # case where the transcoder restarts and re-claims its own task.
    now = datetime.now(UTC)
    task.status = TranscodeTaskStatus.IN_PROGRESS
    task.claimed_by = x_arm_hostname
    task.claim_heartbeat_at = now
    task.started_at = now
    task.attempts = (task.attempts or 0) + 1
    task.progress_pct = 0
    task.current_pass = None
    task.eta_seconds = None
    task.fps = None
    task.avg_fps = None
    await db.flush()

    application = (
        await db.execute(select(SessionApplication).where(col(SessionApplication.id) == task.session_application_id))
    ).scalar_one()
    if application.status == SessionApplicationStatus.QUEUED:
        application.status = SessionApplicationStatus.RUNNING
        await db.flush()
        await hub.emit(
            topic=TRANSCODE_EVENTS_TOPIC,
            event_type="session.started",
            payload={
                "session_application_id": application.id,
                "session_id": application.session_id,
                "job_id": application.job_id,
            },
            job_id=application.job_id,
            session=db,
        )

    await hub.emit(
        topic=TRANSCODE_EVENTS_TOPIC,
        event_type="task.started",
        payload={
            "task_id": task.id,
            "session_application_id": task.session_application_id,
            "claimed_by": task.claimed_by,
            "attempts": task.attempts,
        },
        job_id=application.job_id,
        track_id=task.source_track_id,
        session=db,
    )
    await db.commit()
    await db.refresh(task)
    logger.debug("transcode claim task_id=%s host=%s attempts=%d", task.id, task.claimed_by, task.attempts)
    await log_safely("transcode.started", transcode_task_events.announce_started(db, task))
    return ClaimTaskResponse(task=TranscodeTaskView.model_validate(task))


@router.patch("/tasks/{task_id}/heartbeat", response_model=TranscodeTaskView)
async def heartbeat(
    task_id: str,
    req: HeartbeatRequest,
    db: AsyncSession = Depends(get_session),
    x_arm_hostname: str | None = Header(default=None),
) -> TranscodeTask:
    task = await _load_task(db, task_id)
    _require_owner(task, x_arm_hostname)
    if task.status != TranscodeTaskStatus.IN_PROGRESS:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"task is in status={task.status.value}, not in_progress",
        )
    previous_pct = task.progress_pct
    task.claim_heartbeat_at = datetime.now(UTC)
    task.progress_pct = req.progress_pct
    task.current_pass = req.current_pass
    task.eta_seconds = req.eta_seconds
    task.fps = req.fps
    task.avg_fps = req.avg_fps
    await db.commit()
    await db.refresh(task)
    await log_safely(
        "transcode.progress", transcode_task_events.announce_progress(db, task, previous_pct, req.progress_pct)
    )
    return task


@router.post("/tasks/{task_id}/logs", response_model=TranscodeLogAck)
async def ship_logs(
    task_id: str,
    batch: TranscodeLogBatch,
    db: AsyncSession = Depends(get_session),
    cursor: IngestCursor = Depends(get_log_cursor),
    x_arm_hostname: str | None = Header(default=None),
) -> TranscodeLogAck:
    task = await _load_task(db, task_id)
    _require_owner(task, x_arm_hostname)
    # Nothing to write to the database; end the lookup's transaction before the file I/O.
    await db.commit()
    suffix = task_id[-12:]
    try:
        validate_lines(batch.lines, f"arm-transcode-{suffix}")
    except LogIngestError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from None
    async with cursor.batch_lock(task_id, batch.instance):
        skip, accepted_through = cursor.accept(task_id, batch.instance, batch.seq_start, len(batch.lines))
        new_lines = batch.lines[skip:]
        if new_lines:
            await asyncio.to_thread(append_lines, task_log_path(task_id), new_lines)
        cursor.advance(task_id, batch.instance, accepted_through)
    return TranscodeLogAck(accepted_through=accepted_through)


@router.patch("/tasks/{task_id}/complete", response_model=TranscodeTaskView)
async def complete(
    task_id: str,
    req: CompleteTaskRequest,
    db: AsyncSession = Depends(get_session),
    x_arm_hostname: str | None = Header(default=None),
    hub: WSHub = Depends(get_hub),
) -> TranscodeTask:
    task = await _load_task(db, task_id)
    _require_owner(task, x_arm_hostname)
    if task.status != TranscodeTaskStatus.IN_PROGRESS:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"task is in status={task.status.value}, not in_progress",
        )
    task.status = TranscodeTaskStatus.DONE
    task.progress_pct = 100
    task.output_path = req.output_path
    task.last_error = None
    await release_gpu_for_task(db, task.id)
    await db.flush()

    application = (
        await db.execute(select(SessionApplication).where(col(SessionApplication.id) == task.session_application_id))
    ).scalar_one()
    job_id = application.job_id

    await hub.emit(
        topic=TRANSCODE_EVENTS_TOPIC,
        event_type="task.completed",
        payload={
            "task_id": task.id,
            "session_application_id": task.session_application_id,
            "output_path": task.output_path,
            "size_bytes": req.size_bytes,
            "duration_seconds": req.duration_seconds,
        },
        job_id=job_id,
        track_id=task.source_track_id,
        session=db,
    )

    outcome = await settle_session_application(db, hub, application)
    released = await release_if_settled(db, task.source_track_id)
    await db.commit()
    unlink_staged_copies(released)
    await db.refresh(task)
    logger.debug("transcode complete task_id=%s output=%s", task.id, task.output_path)
    await log_safely(
        "transcode.completed", transcode_task_events.announce_completed(db, task, req.output_path, req.size_bytes)
    )
    await log_session_settled(db, application, outcome)
    await remove_raw_when_session_settled(db, application, outcome)
    return task


@router.patch("/tasks/{task_id}/fail", response_model=TranscodeTaskView)
async def fail(
    task_id: str,
    req: FailTaskRequest,
    db: AsyncSession = Depends(get_session),
    x_arm_hostname: str | None = Header(default=None),
    hub: WSHub = Depends(get_hub),
) -> TranscodeTask:
    task = await _load_task(db, task_id)
    _require_owner(task, x_arm_hostname)
    if task.status != TranscodeTaskStatus.IN_PROGRESS:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"task is in status={task.status.value}, not in_progress",
        )
    task.status = TranscodeTaskStatus.FAILED
    task.last_error = req.last_error
    await release_gpu_for_task(db, task.id)
    await db.flush()
    if cancel_requested(task.id):
        # The transcoder honoured a cancel: FAILED tells cancel_running to skip the docker-stop, and its
        # delete settles and announces the application. Nothing here announces a failure.
        await db.commit()
        await db.refresh(task)
        logger.info("transcode task_id=%s stopped by its cancel; the cancel settles its application", task.id)
        return task

    application = (
        await db.execute(select(SessionApplication).where(col(SessionApplication.id) == task.session_application_id))
    ).scalar_one()
    job_id = application.job_id

    await hub.emit(
        topic=TRANSCODE_EVENTS_TOPIC,
        event_type="task.failed",
        payload={
            "task_id": task.id,
            "session_application_id": task.session_application_id,
            "last_error": task.last_error,
        },
        job_id=job_id,
        track_id=task.source_track_id,
        session=db,
    )

    outcome = await settle_session_application(db, hub, application)
    released = await release_if_settled(db, task.source_track_id)
    await db.commit()
    unlink_staged_copies(released)
    await db.refresh(task)
    logger.debug("transcode fail task_id=%s last_error=%s", task.id, task.last_error)
    await log_safely("transcode.failed", transcode_task_events.announce_failed(db, task, req.last_error))
    await log_session_settled(db, application, outcome)
    await remove_raw_when_session_settled(db, application, outcome)
    return task
