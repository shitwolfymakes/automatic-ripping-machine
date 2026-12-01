"""Read-only queries over the transcode queue.

The transcode limits, the live slots, the stage-copy cap, the preset a task runs with, and the encode backlog.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from arm_backend.config import settings
from arm_backend.constants import CONFIG_SINGLETON_ID
from arm_backend.live_slots import LiveSlot
from arm_common import (
    Config,
    Session,
    SessionApplication,
    TranscodePreset,
    TranscodeTask,
    TranscodeTaskStatus,
)
from arm_common.models.config import DEFAULT_MAX_PARALLEL_AUDIO_TRANSCODES, DEFAULT_MAX_PARALLEL_CPU_TRANSCODES

LIVE_SLOT_STATUSES: tuple[TranscodeTaskStatus, ...] = (TranscodeTaskStatus.QUEUED, TranscodeTaskStatus.IN_PROGRESS)


async def live_slots(db: AsyncSession) -> list[LiveSlot]:
    """Every spawned, unfinished task: `pool` set and a live status. The one read the slot counts come from."""
    rows = (
        await db.execute(
            select(TranscodeTask.id, TranscodeTask.pool, TranscodeTask.gpu_id).where(
                col(TranscodeTask.pool).is_not(None),
                col(TranscodeTask.status).in_(LIVE_SLOT_STATUSES),
            )
        )
    ).all()
    return [LiveSlot(task_id=r.id, pool=r.pool, gpu_id=r.gpu_id) for r in rows]


@dataclass(frozen=True)
class PoolLimits:
    """The operator's transcode limits: `total` over every transcode container, and the CPU and audio pools'
    own limits under it. The GPU pool has no limit of its own; each device's `max_concurrent_tasks` is."""

    total: int
    cpu: int
    audio: int


async def _config_row(db: AsyncSession) -> Config | None:
    """The operator config row the transcode limits and the stage-copy cap are read from; None before it is
    seeded."""
    return (await db.execute(select(Config).where(col(Config.id) == CONFIG_SINGLETON_ID))).scalar_one_or_none()


async def pool_limits(db: AsyncSession, *, default_total: int | None = None) -> PoolLimits:
    """Every transcode limit from operator config (Settings > Transcoding), in one read of the config row.

    `total` falls back to `default_total` (the caller's env-derived value, else the env setting) only while
    the row has no value for it yet (the seeder fills it on the next boot); the pool limits fall back to
    their column defaults when there is no row at all."""
    cfg = await _config_row(db)
    total = cfg.max_parallel_transcodes if cfg is not None else None
    if total is None:
        total = default_total if default_total is not None else settings.MAX_PARALLEL_TRANSCODES
    if cfg is None:
        return PoolLimits(
            total=total, cpu=DEFAULT_MAX_PARALLEL_CPU_TRANSCODES, audio=DEFAULT_MAX_PARALLEL_AUDIO_TRANSCODES
        )
    return PoolLimits(total=total, cpu=cfg.max_parallel_cpu_transcodes, audio=cfg.max_parallel_audio_transcodes)


async def max_parallel_stages(db: AsyncSession) -> int:
    """How many stage copies the stager may run at once (Settings > Transcoding); 1 without a config row."""
    cfg = await _config_row(db)
    return cfg.max_parallel_stages if cfg is not None else 1


async def resolve_preset_for_task(db: AsyncSession, task: TranscodeTask) -> TranscodePreset | None:
    """The preset a task runs with: its application's session's preset."""
    application = (
        await db.execute(select(SessionApplication).where(col(SessionApplication.id) == task.session_application_id))
    ).scalar_one_or_none()
    if application is None:
        return None
    sess = (await db.execute(select(Session).where(col(Session.id) == application.session_id))).scalar_one_or_none()
    if sess is None or sess.transcode_preset_id is None:
        return None
    return (
        await db.execute(select(TranscodePreset).where(col(TranscodePreset.id) == sess.transcode_preset_id))
    ).scalar_one_or_none()


async def count_queued_encode_tasks(db: AsyncSession) -> int:
    """QUEUED tasks that need an encoder (not a passthrough move). On a box
    that cannot transcode these are held by `spawn_pending` indefinitely."""
    from arm_backend.transcode_apply import is_passthrough_preset

    # One query per table, not per task: the Transcoder page polls this.
    queued = (
        (await db.execute(select(TranscodeTask).where(col(TranscodeTask.status) == TranscodeTaskStatus.QUEUED)))
        .scalars()
        .all()
    )
    if not queued:
        return 0
    app_ids = {task.session_application_id for task in queued}
    session_by_app = {
        app.id: app.session_id
        for app in (await db.execute(select(SessionApplication).where(col(SessionApplication.id).in_(app_ids))))
        .scalars()
        .all()
    }
    preset_by_session = {
        sess.id: sess.transcode_preset_id
        for sess in (await db.execute(select(Session).where(col(Session.id).in_(set(session_by_app.values())))))
        .scalars()
        .all()
    }
    preset_ids = {pid for pid in preset_by_session.values() if pid is not None}
    presets = {
        preset.id: preset
        for preset in (await db.execute(select(TranscodePreset).where(col(TranscodePreset.id).in_(preset_ids))))
        .scalars()
        .all()
    }
    count = 0
    for task in queued:
        session_id = session_by_app.get(task.session_application_id)
        preset_id = preset_by_session.get(session_id) if session_id is not None else None
        if not is_passthrough_preset(presets.get(preset_id) if preset_id is not None else None):
            count += 1
    return count
