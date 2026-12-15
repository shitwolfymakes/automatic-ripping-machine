"""Background dispatcher: spawn transcoder containers, sweep stale claims.

The dispatcher is a single asyncio task started in `main.py` lifespan. Every
`ARM_TRANSCODE_DISPATCH_INTERVAL_SECONDS` ticks it:

1. Sweeps stale claims (every tick — cheap: one select, plus a docker check
   for each stale task).
2. Reads the live slots once and admits queued tasks, locked via
   `SELECT ... FOR UPDATE SKIP LOCKED`, into their pool (GPU, CPU or audio)
   while that pool and the overall ceiling (`max_parallel_transcodes`) have
   room, spawning one container per admitted task via the docker socket.
3. The `.arm-inprogress` orphan sweep runs once at lifespan startup (called
   directly by `main.py` before the dispatcher loop kicks off).

Cancel-running flow lives here too: emit `task.cancel` on
`transcoder.commands.{task_id}`, wait 10 s for the transcoder to call
/fail, then docker-stop any survivor by label scan.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import math
import time
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from typing import TYPE_CHECKING, Any

from docker.errors import APIError  # type: ignore[import-untyped]
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlmodel import col, select, update

from arm_backend.config import Settings
from arm_backend.container_logging import log_config
from arm_backend.docker_client import HealingDockerClient
from arm_backend.docker_probe import (
    TtlProbe,
    certs_dir_difference,
    probe_backend_url,
    probe_docker,
    probe_transcode_ca,
)
from arm_backend.transcode_container_output import save_container_output, task_log_path
from arm_backend.gpu_claim import (
    GpuAssignment,
    assignment_before_device_lookup,
    assignment_when_only_family_invalid,
    assignment_with_no_candidate,
    cpu_fallback_reason,
    exclude_ffmpeg_engine,
    exclude_invalid_families,
    exclude_without_ten_bit,
    invalid_families_or_failure,
    pick_free_gpu,
    record_assignment,
    release_gpu_for_task,
)
from arm_backend.live_slots import claims_per_gpu, slots_per_pool
from arm_backend.log_safely import log_safely
from arm_backend.passthrough_worker import PassthroughWorker
from arm_backend.session_raw_cleanup import remove_raw_when_session_settled
from arm_backend.ten_bit import schema_wait_refusal, ten_bit_rule, ten_bit_wait
from arm_backend.tracked_tasks import TrackedTasks
from arm_backend.transcode_container_spec import (
    DOCKER_LABEL_KEY,
    backend_url_for_spawn,
    container_identity_env,
    gpu_env,
    gpu_run_kwargs,
    spawn_network,
    stop_task_containers,
    task_env,
    task_volumes,
    task_container_name,
)
from arm_backend.transcode_image_pool import TranscodeImagePool
from arm_backend.transcode_images import image_for
from arm_backend.stager import wake_active_stager
from arm_backend.staging import (
    ensure_stage_rows,
    release_excluded_stage,
    release_if_settled,
    stage_failed_task_error,
    stage_for_track,
    unlink_staged_copies,
)
from arm_backend.task_cancel import cancelling, delete_task_row
from arm_backend.transcode_slots import SlotBudget, pool_before_claim, task_pool
from arm_backend.transcode_sweeps import TranscodeSweeps
from arm_backend.transcode_task_events import GpuWaitLog, announce_failed, announce_skipped_families
from arm_backend.transcode_queue import LIVE_SLOT_STATUSES, live_slots, pool_limits, resolve_preset_for_task
from arm_common import (
    Gpu,
    GpuVendor,
    SessionApplication,
    StageStatus,
    Track,
    TrackStage,
    TranscodePool,
    TranscodePreset,
    TranscodeTask,
    TranscodeTaskStatus,
    with_log_context,
)
from arm_common.encoders import (
    gpu_encoder_for,
    gpu_is_eligible,
    vendor_supports_container,
)

if TYPE_CHECKING:
    from arm_backend.handbrake_schema_store import SchemaStore
    from arm_backend.ws.hub import WSHub
    from arm_common.encoders import EncoderSpec
    from arm_common.handbrake_schema.types import HandbrakeSchema
    from arm_common.schemas import SettingIssue

logger = logging.getLogger("arm_backend.transcode_dispatcher")


# How long after `task.cancel` we wait for the transcoder to call /fail
# gracefully before falling back to `docker stop`.
_CANCEL_GRACE_SECONDS = 10
# Task containers are kept after they exit, so an unclaimed one's output can be
# saved (see transcode_container_output). Once per this interval the dispatcher
# removes the exited ones nothing needs any more.
_REAP_INTERVAL_SECONDS = 60.0
# Why a deployment cannot run encode work (or a GPU probe) at all: shared by
# `probe()` and the GPU probe endpoints so both report the same reason.
NO_DOCKER_CLIENT_DETAIL = "no docker client (ripper-only deployment or docker unavailable)"

# Per-tick caps on the encode tasks spawn_pending acts on: at most this many
# spawn attempts or failures, and at most this many device lookups that end
# with the task still queued (its device busy, or its CPU fallback pool full).
# A task whose pool is known to be full before any lookup counts toward
# neither, and passthrough tasks are exempt, so the queued scan itself is
# unbounded: a run of held tasks at the head of the FIFO queue never crowds
# a passthrough task, a CD track or a free device's task out of the pass.
_QUEUE_SCAN_LIMIT = 50
# While `probe()` says the transcode image or docker host is unusable, encode
# spawns are skipped and one line says why, repeated at most this often.
_PROBE_HOLD_LOG_SECONDS = 600
# At startup the backend URL check runs before this backend is serving, so it fails on the
# backend's own restart; the startup check rechecks it this many times, this far apart, before
# reporting it.
STARTUP_URL_RECHECKS = 6
STARTUP_URL_RECHECK_SECONDS = 5.0


def _enabled_vendors(gpus: Sequence[Gpu]) -> set[GpuVendor]:
    """The vendors that have at least one enabled device in `gpus`."""
    return {g.vendor for g in gpus if g.enabled}


async def _load_queued_task(db: AsyncSession, task_id: str, *, lock: bool) -> TranscodeTask | None:
    """Fresh load of `task_id`, or None once it is no longer QUEUED (claimed,
    finished or gone). `lock` takes its row lock until the next commit.

    `populate_existing=True` is required even with the lock: an identity-map
    hit that is not expired would otherwise keep serving the attributes it
    already had cached, ignoring this query's result."""
    query = select(TranscodeTask).where(col(TranscodeTask.id) == task_id)
    if lock:
        query = query.with_for_update()
    task = (await db.execute(query.execution_options(populate_existing=True))).scalar_one_or_none()
    if task is None or task.status != TranscodeTaskStatus.QUEUED:
        return None
    return task


# The running backend's dispatcher, for code paths with no app handle (the
# apply-time encoder gate). None outside a running backend.
_active_dispatcher: TranscodeDispatcher | None = None


def set_active_dispatcher(dispatcher: TranscodeDispatcher | None) -> None:
    global _active_dispatcher  # noqa: PLW0603 - one dispatcher per backend process
    _active_dispatcher = dispatcher


def cancel_running_task(task_id: str) -> None:
    """Start the running dispatcher's `cancel_running` for a task without waiting for it
    (`TranscodeDispatcher.cancel_in_background`); a no-op when no dispatcher runs. Synchronous so a
    post-commit hook can call it on the event loop."""
    if _active_dispatcher is not None:
        _active_dispatcher.cancel_in_background(task_id)


def gpu_awaiting_probe(gpu: Gpu) -> bool:
    """`TranscodeDispatcher.awaiting_probe` on the running dispatcher; False
    when none is running."""
    return _active_dispatcher is not None and _active_dispatcher.awaiting_probe(gpu)


def active_handbrake_schema() -> HandbrakeSchema | None:
    """The running dispatcher's loaded HandBrake schema; None when none is
    loaded or no dispatcher is running."""
    return _active_dispatcher._current_schema() if _active_dispatcher is not None else None


def held_for_staging(stage: TrackStage | None, preset: TranscodePreset | None) -> bool:
    """Whether a queued task must wait for its source track's stage.

    Staging is the one route to completion: an encode needs the staged copy, and a passthrough moves it into
    media. Both wait unless the stage is STAGED (a FAILED stage fails an encode first, see
    `failed_stage_reason`). A passthrough whose track has no stage row (the stager isn't running) proceeds and
    moves raw; an encode has no such fallback, so it waits."""
    from arm_backend.transcode_apply import is_passthrough_preset

    if is_passthrough_preset(preset) and stage is None:
        return False
    return stage is None or stage.status != StageStatus.STAGED


def _is_name_conflict(exc: Exception) -> bool:
    """Docker refused the spawn because a container of the task's name still exists."""
    return isinstance(exc, APIError) and exc.status_code == 409


def _log_background_cancel_end(task_id: str, done: asyncio.Task[None]) -> None:
    """Log a background cancel that raised or was cut off at shutdown; one that finished says nothing."""
    if done.cancelled():
        logger.warning("background cancel of task_id=%s was cut off at shutdown", task_id)
        return
    exc = done.exception()
    if exc is not None:
        logger.error("background cancel failed task_id=%s: %s", task_id, exc, exc_info=exc)


def failed_stage_reason(stage: TrackStage | None, preset: TranscodePreset | None) -> str | None:
    """Why an encode task can never run because its source's stage failed; None when it can still run.

    A passthrough is never failed here: a FAILED stage holds it until the stage is retried (S7, see
    `_SpawnPass._log_failed_stage_hold`)."""
    from arm_backend.transcode_apply import is_passthrough_preset

    if is_passthrough_preset(preset) or stage is None or stage.status != StageStatus.FAILED:
        return None
    return stage_failed_task_error(stage)


class _SpawnPass:
    """One `TranscodeDispatcher.spawn_pending` pass over the queued tasks, holding the pass's counters and its
    cached host probe."""

    def __init__(self, dispatcher: TranscodeDispatcher, db: AsyncSession) -> None:
        self._dispatcher = dispatcher
        self._db = db
        self.enabled: bool = False
        self.host_probe: tuple[bool, str | None] | None = None
        # Read once at the start of `run`; the pass adds its own spawns to both.
        self.budget: SlotBudget
        self.gpu_claims: Counter[str]
        self.spawned: int = 0
        self.held_encode: int = 0
        self.held_staging: int = 0
        self.queued_stages: int = 0
        self.held_pool: int = 0
        self.encode_examined: int = 0
        self.held_lookups: int = 0

    async def run(self) -> int:
        from arm_backend.transcode_apply import transcode_enabled_now

        self.enabled = await transcode_enabled_now(self._db)
        # `probe()` (cached, blocking) is consulted once per tick, and only
        # when an encode task is actually ready to spawn.
        self.host_probe = None

        # The pass's one read of the live slots and the limits.
        slots = await live_slots(self._db)
        limits = await pool_limits(self._db, default_total=self._dispatcher._settings.MAX_PARALLEL_TRANSCODES)
        self.budget = SlotBudget(limits, slots_per_pool(slots))
        self.gpu_claims = claims_per_gpu(slots)
        # A spawned task keeps its pool set while it waits for its transcoder
        # to claim it, so `_queued_task_ids` skips it (#642). One whose pool
        # could not be written back after a failed claim commit is still
        # tracked in process; `sweep_unclaimed_spawns` handles one that never claims.
        awaiting_claim = await self._dispatcher._still_awaiting_claim(self._db)
        for task_id in await self._queued_task_ids():
            if task_id not in awaiting_claim:
                await self._handle_queued(task_id)
        self._log_held()
        await self._db.commit()
        if self.queued_stages:
            wake_active_stager()
        await log_safely("transcode.waiting", self._dispatcher.gpu_waits.settle(self._db))
        return self.spawned

    def _log_held(self) -> None:
        if self.held_encode:
            logger.debug(
                "%d encode task(s) held (enabled=%s docker=%s)",
                self.held_encode,
                self.enabled,
                self._dispatcher._docker is not None,
            )
        if self.held_pool:
            logger.debug("%d encode task(s) held for a full pool", self.held_pool)
        if self.held_staging:
            logger.debug("%d task(s) held waiting for staged files", self.held_staging)

    async def _queued_task_ids(self) -> list[str]:
        queued_rows = (
            (
                await self._db.execute(
                    select(TranscodeTask)
                    # A task with its pool set is spawned already, waiting
                    # for its transcoder to claim it.
                    .where(
                        col(TranscodeTask.status) == TranscodeTaskStatus.QUEUED,
                        col(TranscodeTask.pool).is_(None),
                    )
                    # The id breaks created_at ties (one insert transaction
                    # shares its now()): the job delete check locks tasks in
                    # this same order, so neither waits on the other in a cycle.
                    .order_by(col(TranscodeTask.created_at).asc(), col(TranscodeTask.id).asc())
                    .with_for_update(skip_locked=True)
                )
            )
            .scalars()
            .all()
        )
        return [row.id for row in queued_rows]

    async def _reload_locked(self, task_id: str) -> TranscodeTask | None:
        # Fresh, locked load of this row's CURRENT state -- never the
        # batch-select object in `_queued_task_ids` (see the
        # `TranscodeDispatcher.spawn_pending` docstring).
        task = await _load_queued_task(self._db, task_id, lock=True)
        if task is None:
            logger.debug("task_id=%s no longer claimable (gone or status changed); skipping", task_id)
            return None
        return task

    async def _job_id_for(self, task: TranscodeTask) -> str | None:
        # Load the owning application once so the spawn log lines carry
        # job_id for the per-job log view.
        application = (
            await self._db.execute(
                select(SessionApplication).where(col(SessionApplication.id) == task.session_application_id)
            )
        ).scalar_one_or_none()
        return application.job_id if application is not None else None

    async def _submit_passthrough(self, task_id: str) -> None:
        """Hand a passthrough task to the worker; it stays queued when the worker is busy.

        Never counted against a pool or `encode_examined` and never held by
        the disabled/docker-less gates in `_admit_encode`: a file move needs
        neither a container nor a transcode slot."""
        self._dispatcher.passthrough.submit(task_id)
        # Release the row locks `_queued_task_ids` and `_reload_locked` took:
        # the worker's session locks this row to claim it. A failed commit
        # rolls back and moves on, never aborting the tick.
        try:
            await self._db.commit()
        except Exception as exc:
            logger.exception("releasing the row locks after submitting passthrough task_id=%s failed: %s", task_id, exc)
            await self._db.rollback()

    async def _admit_encode(self, preset: TranscodePreset | None) -> bool:
        """Whether this encode task goes on to its claim this pass. A held task is skipped, never a
        `break`: tasks further back (passthrough, another pool) must still run."""
        if self.encode_examined >= _QUEUE_SCAN_LIMIT:
            return False
        if not self._encodes_can_run():
            self.held_encode += 1
            return False
        if not self._room_before_claim(preset):
            return False
        return await self._host_ready()

    def _encodes_can_run(self) -> bool:
        """Transcoding is enabled and this host can spawn containers."""
        return self.enabled and self._dispatcher._docker is not None and self._dispatcher.host_paths_set()

    def _room_before_claim(self, preset: TranscodePreset | None) -> bool:
        """Room under the ceiling, and in the task's pool when that is known before a device lookup. A
        task whose pool is decided by its lookup waits once this pass's held lookups reach the cap."""
        if not self.budget.has_room():
            return False
        pool = pool_before_claim(preset)
        if pool is None:
            return self.held_lookups < _QUEUE_SCAN_LIMIT
        if self.budget.can_admit(pool):
            return True
        self.held_pool += 1
        return False

    async def _host_ready(self) -> bool:
        """The transcode image and docker host are usable (probed once per pass)."""
        if self.host_probe is None:
            self.host_probe = await asyncio.to_thread(self._dispatcher._probe_pulling_base_image)
            self._dispatcher._log_probe_hold(self.host_probe)
        if not self.host_probe[0]:
            # A missing image or unreachable host fails every spawn
            # the same way; hold the task instead of looping a
            # traceback per tick or burning its attempts.
            self.held_encode += 1
            return False
        return True

    async def _handle_queued(self, task_id: str) -> None:
        from arm_backend.transcode_apply import is_passthrough_preset

        task = await self._reload_locked(task_id)
        if task is None:
            return
        job_id = await self._job_id_for(task)
        with with_log_context(job_id=job_id, session_application_id=task.session_application_id):
            preset = await resolve_preset_for_task(self._db, task)
            stage = await stage_for_track(self._db, task.source_track_id)
            if stage is None and not is_passthrough_preset(preset):
                stage = await self._queue_missing_stage(task)
            stage_failure = failed_stage_reason(stage, preset)
            if stage_failure is not None:
                await self._fail_isolated(task, task_id, stage_failure)
                return
            if held_for_staging(stage, preset):
                self.held_staging += 1
                self._log_failed_stage_hold(task, stage)
                return
            if is_passthrough_preset(preset):
                await self._submit_passthrough(task_id)
                return
            if not await self._admit_encode(preset):
                return
            await self._claim_and_spawn(task, task_id, preset)

    def _log_failed_stage_hold(self, task: TranscodeTask, stage: TrackStage | None) -> None:
        """Warn, once per stage failure, that a FAILED stage holds the passthrough task: nothing runs it until
        the stage is retried. A passthrough has no raw fallback while its track has a stage (S7); an encode
        task is failed instead (`failed_stage_reason`)."""
        logged = self._dispatcher._failed_stage_logged
        if stage is None or stage.status != StageStatus.FAILED:
            logged.discard(task.id)  # held by a retried stage: its next failure warns again
            return
        if task.id in logged:
            return
        logged.add(task.id)
        logger.warning(
            "task_id=%s held: the stage of track_id=%s failed (%s); retry the stage to run it",
            task.id,
            task.source_track_id,
            stage.last_error,
        )

    async def _queue_missing_stage(self, task: TranscodeTask) -> TrackStage | None:
        """Queue a stage row for an encode task whose track has none (a task queued before staging existed).

        None when the track can't be staged; the task stays held and that is logged once."""
        track = (
            await self._db.execute(select(Track).where(col(Track.id) == task.source_track_id))
        ).scalar_one_or_none()
        created = (
            []
            if track is None
            else await ensure_stage_rows(self._db, self._dispatcher._settings, [track], self._dispatcher._hub)
        )
        if created:
            self.queued_stages += 1
            logger.info("task_id=%s had no stage row; queued one", task.id)
            return created[0]
        if task.id not in self._dispatcher._unstaged_logged:
            self._dispatcher._unstaged_logged.add(task.id)
            logger.warning("task_id=%s has no stage row and its track can't be staged; held", task.id)
        return None

    async def _claim_and_spawn(self, task: TranscodeTask, task_id: str, preset: TranscodePreset | None) -> None:
        # No separate re-verify needed here: the fresh,
        # `populate_existing`-forced, FOR UPDATE-locked load at the
        # top of this iteration (`_reload_locked`) already confirmed `task` is
        # current and still QUEUED, right before we act on it.
        assignment = await self._dispatcher._claim_gpu_for_task(self._db, task, preset, live_claims=self.gpu_claims)
        if assignment.action == "queue":
            self.held_lookups += 1
            await self._log_waiting(task, assignment)
            return
        if assignment.action == "fail":
            self.encode_examined += 1
            self._dispatcher.gpu_waits.resumed(task_id)
            await self._fail_isolated(task, task_id, str(assignment.reason))
            return
        pool = self._admit_to_pool(task, preset, assignment)
        if pool is None:
            self.held_lookups += 1
            return
        self.encode_examined += 1
        # Only now has the wait ended: an `any_*` task back from a GPU wait
        # may have fallen back to a full CPU pool and still be queued.
        self._dispatcher.gpu_waits.resumed(task_id)
        if assignment.skipped:
            # Logged once the task has its slot: a task held for a full pool claims again every tick.
            await log_safely("transcode.encoder_skipped", announce_skipped_families(self._db, task, assignment.skipped))
        await self._spawn_claimed_task(task, task_id, assignment, pool)

    def _admit_to_pool(
        self, task: TranscodeTask, preset: TranscodePreset | None, assignment: GpuAssignment
    ) -> TranscodePool | None:
        """Set the task's pool and take its slot, or, with that pool full, leave the task queued holding
        nothing.

        Today only an `any_*` task that fell back to a full CPU pool is held here, holding no device:
        `_admit_encode` checked the ceiling and any pool known before the lookup, the GPU pool has no
        limit of its own, and an audio (abcde) preset only takes the `preset` encoder. A held task that
        does hold a device gives it back, so no claim is left pending."""
        pool = task_pool(preset, assignment)
        if not self.budget.can_admit(pool):
            self.held_pool += 1
            self._release_device(task, assignment)
            return None
        task.pool = pool
        record_assignment(task, preset, assignment)
        self.budget.take(pool)
        return pool

    def _release_device(self, task: TranscodeTask, assignment: GpuAssignment) -> None:
        """Undo the device claim `_claim_device` made for a task that is not spawning this pass."""
        if assignment.gpu is None:
            return
        task.gpu_id = None
        self._dispatcher.drop_pending_claim(assignment.gpu.id)

    async def _log_waiting(self, task: TranscodeTask, assignment: GpuAssignment) -> None:
        """Log the task's GPU wait the first time it queues for one (see `GpuWaitLog`)."""
        encoder = assignment.encoder.id if assignment.encoder is not None else None
        await log_safely(
            "transcode.waiting", self._dispatcher.gpu_waits.waiting(self._db, task, encoder, assignment.reason)
        )

    async def _fail_isolated(self, task: TranscodeTask, task_id: str, reason: str) -> None:
        # A raise while
        # failing this task (hub.emit, aggregate, commit) rolls
        # back and moves on, never aborting the tick; `task_id`
        # (loop variable) is logged, never an ORM attribute.
        try:
            await self._dispatcher._fail_queued_task(self._db, task, reason)
        except Exception as exc:
            logger.exception("failing unrunnable transcode task failed task_id=%s: %s", task_id, exc)
            await self._db.rollback()

    async def _spawn_claimed_task(
        self, task: TranscodeTask, task_id: str, assignment: GpuAssignment, pool: TranscodePool
    ) -> None:
        # Read before the try: after a failed flush/commit no ORM
        # attribute is readable until the rollback in the except below.
        claimed_gpu_id = assignment.gpu.id if assignment.gpu is not None else None
        started = False
        try:
            # `_spawn_container` is a blocking call: a plain docker
            # socket round-trip normally, but on the SSH-transport-
            # rebuild path (see arm_backend.docker_client) it also does a
            # blocking TCP+SSH handshake that can take tens of
            # seconds against a black-holed remote host. Run it off
            # the event loop so a stuck spawn doesn't freeze
            # HTTP/WS/ripper callbacks for the whole tick.
            # `_spawn_container` touches only the docker client,
            # `self._settings`, and its own
            # locals/args (never the AsyncSession), so moving it to a
            # thread doesn't put any DB access off the loop.
            await asyncio.to_thread(self._dispatcher._spawn_container, task, assignment=assignment)
            started = True
            # Recorded before the commit: even if the GPU-claim commit fails,
            # the container exists and must not be spawned a second time.
            self._dispatcher._awaiting_claim[task_id] = self._dispatcher._clock()
            self.spawned += 1
            self._dispatcher.gpu_waits.spawned(task_id)
            self._dispatcher.last_spawn_error = None
            # Commit this task's pool and GPU claim promptly, per task, right
            # after its container is confirmed running: a later task's
            # exception (and its rollback of the shared session) must never
            # revert a claim whose container already exists.
            await self._db.commit()
            if claimed_gpu_id is not None:
                # Committed after this pass read the live slots: count it here.
                self.gpu_claims[claimed_gpu_id] += 1
        except Exception as exc:
            self._dispatcher.last_spawn_error = f"{type(exc).__name__}: {exc}"[:300]
            leftover = not started and _is_name_conflict(exc)
            # `task_id` (loop variable), never `task.id`: after a failed
            # flush or commit no ORM attribute may be read before the
            # rollback below.
            if leftover:
                logger.warning("transcode spawn met a leftover container, removing it task_id=%s: %s", task_id, exc)
            else:
                logger.exception("transcode spawn failed task_id=%s: %s", task_id, exc)
            await self._db.rollback()
            if started:
                await self._keep_started_claim(task_id, claimed_gpu_id, pool)
            else:
                await self._revert_failed_claim(task_id, count_attempt=not leftover)
                # No container: the slot is free again for the rest of this pass.
                self.budget.give_back(pool)
                if leftover:
                    await asyncio.to_thread(self._dispatcher._remove_leftover_container, task_id)
        finally:
            # Committed (counted in `gpu_claims`) or rolled back and released:
            # either way the pending claim is done.
            if claimed_gpu_id is not None:
                self._dispatcher.drop_pending_claim(claimed_gpu_id)

    # Both run after `_spawn_claimed_task`'s rollback. The raise that brought
    # us there comes from `_spawn_container` itself (the container never
    # started) or from the commit at the end of its try (the container is
    # running but the claim commit failed). Either way it rolls back first:
    # a raise from inside a flush/commit leaves the session in "pending
    # rollback" state, and the next statement, for the next queued task,
    # would raise PendingRollbackError outside any try/except and abort the
    # whole tick.

    async def _keep_started_claim(self, task_id: str, gpu_id: str | None, pool: TranscodePool) -> None:
        """The container is running but its claim commit failed: write the task's device and pool again and
        commit, so the container keeps its slot and device claim until it finishes. A task the transcoder
        already finished gets nothing back."""
        await self._db.execute(
            update(TranscodeTask)
            .where(col(TranscodeTask.id) == task_id, col(TranscodeTask.status).in_(LIVE_SLOT_STATUSES))
            .values(gpu_id=gpu_id, pool=pool)
        )
        await self._db.commit()
        if gpu_id is not None:
            self.gpu_claims[gpu_id] += 1

    async def _revert_failed_claim(self, task_id: str, *, count_attempt: bool) -> None:
        """The container never started: release the task's pool and device and, unless a leftover
        container of the task's own name was in the way, count the attempt."""
        # Release the pool and any GPU claim so the task holds nothing
        # and is admitted afresh on a later tick. A real SQLAlchemy session's
        # rollback (expire_on_rollback=True by default) already
        # discards the uncommitted gpu_id and pool the claim and
        # `_admit_to_pool` set, but relying on that
        # implicit expire-on-rollback behavior for correctness is
        # fragile (and the in-memory test fake doesn't model it
        # at all), so the revert is re-applied explicitly here,
        # AFTER the rollback -- applying it before would just
        # have the rollback above discard it again. It's
        # committed immediately rather than deferred to the
        # trailing end-of-loop commit: an uncommitted revert
        # sitting in the shared session for the rest of the loop
        # would be discarded again by a LATER task's own rollback
        # (the per-task commits guard against the same hazard).
        await release_gpu_for_task(self._db, task_id)
        await self._db.commit()
        # Only a container that never started counts as an attempt: when
        # just the commit failed, the transcoder is running and will claim the task.
        # A leftover of the task's previous run (a stale reset or recovered
        # spawn whose container is still stopping) says nothing about the
        # task: it is removed and the spawn retried on a later pass.
        if not count_attempt:
            return
        try:
            await self._dispatcher._count_failed_spawn(self._db, task_id)
        except Exception:
            logger.exception("could not count the failed spawn task_id=%s", task_id)
            await self._db.rollback()


class TranscodeDispatcher:
    def __init__(
        self,
        settings: Settings,
        db_factory: async_sessionmaker[AsyncSession],
        docker_client: Any,
        hub: WSHub,
        docker_client_factory: Callable[[], Any] | None = None,
        *,
        schema_store: SchemaStore | None = None,
    ) -> None:
        self._settings = settings
        self._db_factory = db_factory
        # The loaded HandBrake schema the claim checks a preset's settings
        # against; with none (or none loaded) settings are not checked.
        self._schema_store = schema_store
        # Every docker call goes through this wrapper, which reopens a dead
        # docker-over-SSH transport (see arm_backend.docker_client) and then
        # drops every cached probe answer made against the dead client.
        self._docker_client: HealingDockerClient | None = (
            HealingDockerClient(docker_client, docker_client_factory, on_rebuild=self._invalidate_docker_probes)
            if docker_client is not None
            else None
        )
        self.images = TranscodeImagePool(settings, self._docker_client)
        self._hub = hub
        self.sweeps = TranscodeSweeps(settings, hub, db_factory, self._docker_client, clock=lambda: self._clock())
        self._stop = asyncio.Event()
        # Set to cut the wait between ticks short: by `stop()` and by the
        # passthrough worker when a move ends.
        self._wake = asyncio.Event()
        # Runs passthrough moves one at a time, off the tick; a finished move
        # wakes the loop so the next queued one starts without waiting a tick.
        self.passthrough = PassthroughWorker(db_factory, hub, settings, on_move_done=self._wake.set)
        self._tick_interval = settings.ARM_TRANSCODE_DISPATCH_INTERVAL_SECONDS
        # Surfaced by /api/system/diagnostics so a crash-looping or
        # un-pullable transcoder is visible in the UI, not only in the log.
        self.last_spawn_error: str | None = None
        # (detail, monotonic time) of the last "spawns held" log line.
        self._probe_hold_logged: tuple[str | None, float] | None = None
        # Task ids already logged as held for having no stage row at all.
        self._unstaged_logged: set[str] = set()
        # Task ids already logged as held by a FAILED stage (dropped once the stage is retried).
        self._failed_stage_logged: set[str] = set()
        self._probe = TtlProbe(lambda: probe_docker(self._docker_client, self._settings.ARM_TRANSCODE_IMAGE))
        # Local transcoders mount ARM_HOST_CERTS_PATH/arm-ca.crt; it must be
        # the CA this backend serves under (see `probe_transcode_ca`).
        self._ca_probe = TtlProbe(lambda: probe_transcode_ca(self._docker_client, self._settings))
        # Set by `probe`: rippers and local transcoders use different certs dirs.
        self.certs_dir_warning: str | None = None
        # The URL a remote-spawned transcoder calls home on; only checked
        # when spawning remotely (see `probe`).
        self._backend_url_probe = TtlProbe(lambda: probe_backend_url(self._settings.ARM_TRANSCODE_BACKEND_URL))
        # The URL check's failure while ARM_TRANSCODE_BACKEND_URL_CHECK=warn
        # lets spawns through; diagnostics still reports it. Set by `probe`.
        self.backend_url_warning: str | None = None
        # The startup check's recheck of a backend URL it could not reach (see `startup_checks`).
        self._startup_recheck: asyncio.Task[None] | None = None
        # GPU rows currently running a device probe; the claim never hands
        # one of these to a task.
        self.probing_gpu_ids: set[str] = set()
        # GPU rows a probe pass has reserved but not yet finished (queued
        # behind other rows of the boot pass), and whether the boot pass is
        # still listing its rows. Together with `probing_gpu_ids` they say
        # whether an unprobed row is about to be verified (`awaiting_probe`),
        # so work waits for it instead of falling back to the CPU or failing.
        self.pending_probe_gpu_ids: set[str] = set()
        self.boot_probe_listing = False
        # Claims per GPU row that this process has written to a task but not
        # yet committed or rolled back. Other sessions cannot see them until
        # the per-task commit, which only happens after the container spawn
        # (an image pull or ssh rebuild can take minutes), so the probe runner
        # and the /api/gpus routers count them like live claims. Within a pass
        # a later claim sees an earlier one through the pass's `gpu_claims`,
        # bumped after each per-task commit; the device pick adds these too, as
        # a guard. Kept in-process: the claim and the probes share one event loop.
        self.pending_gpu_claims: Counter[str] = Counter()
        # Vendors seen holding an enabled GPU row. Refreshed once per tick
        # (see `_refresh_enabled_gpu_vendors`, called from `_tick`) so it
        # reflects the current inventory even with an idle queue or a
        # freshly-started process, and again whenever `_claim_gpu_for_task`
        # loads the gpus table for a GPU-eligible encoder. `probe()` is
        # synchronous (no DB access), so it reads this cache rather than
        # querying live; it is only ever stale for the window between a GPU
        # being enabled and the next tick or claim.
        self._enabled_gpu_vendors: set[GpuVendor] = set()
        # Tasks logged as waiting for a GPU: each wait logs once on entry and
        # once when the task spawns, fails or leaves the queue.
        self.gpu_waits = GpuWaitLog()
        # Spawned transcoders that have not claimed their task yet: task id ->
        # spawn time on `_clock`, the timer for `sweep_unclaimed_spawns`. Kept
        # in-process; after a restart `watch_restart_claims` re-adds every
        # spawned task still queued.
        self._awaiting_claim: dict[str, float] = {}
        self._clock: Callable[[], float] = time.monotonic
        # Cancels the delete route started and returned before: held here so
        # none is garbage-collected mid-cancel.
        self.background_cancels = TrackedTasks()
        # `_clock` time of the last pass removing exited task containers.
        self._last_reap = -math.inf

    @property
    def docker_client(self) -> HealingDockerClient | None:
        """The docker client every transcode-host caller shares (None for a
        ripper-only deployment). Calls through it reopen a dead ssh
        transport, so holding it across a rebuild is safe."""
        return self._docker_client

    @property
    def _docker(self) -> Any:
        """The docker-py client the shared wrapper currently forwards to."""
        return self._docker_client.current if self._docker_client is not None else None

    def _invalidate_docker_probes(self) -> None:
        """Forget every cached probe answer: they were made against the client
        a rebuild just replaced."""
        self._probe.invalidate()
        self._ca_probe.invalidate()
        self.images.invalidate()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()

    async def startup_checks(self) -> None:
        """Log, once at startup, what `probe` finds wrong with the transcode
        host (a CA mismatch above all), so it is not first met as failed
        spawns. Never raises.

        A backend URL that does not answer is only a warning here: this runs
        before the backend is serving, so its own URL fails on every restart.
        A background recheck reports it as an error only if it keeps failing."""
        if self._docker_client is None:
            return
        try:
            ok, detail = await asyncio.to_thread(self.probe)
            url_failed = not ok and await asyncio.to_thread(self._is_backend_url_failure, detail)
        except Exception:
            logger.exception("transcode startup check failed")
            return
        if url_failed:
            logger.warning("transcode startup check: %s; rechecking while this backend starts serving", detail)
            self._startup_recheck = asyncio.create_task(self._recheck_backend_url(detail))
        elif not ok:
            logger.error("transcode startup check failed; encode spawns held: %s", detail)
        if self.certs_dir_warning:
            logger.warning("transcode startup check: %s", self.certs_dir_warning)

    def _is_backend_url_failure(self, detail: str | None) -> bool:
        """Whether `detail` is the backend URL check's failure (blocking; the probe is cached)."""
        if not (self._settings.ARM_TRANSCODE_DOCKER_HOST and self._settings.ARM_TRANSCODE_BACKEND_URL):
            return False
        url_ok, url_detail = self._backend_url_probe()
        return not url_ok and url_detail == detail

    async def _recheck_backend_url(self, detail: str | None) -> None:
        """Probe the backend URL again until it answers (logged once) or the
        recheck window ends (the startup error). Ends quietly on stop. Never raises."""
        try:
            for _ in range(STARTUP_URL_RECHECKS):
                if self._stop.is_set():
                    return
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(self._stop.wait(), STARTUP_URL_RECHECK_SECONDS)
                    return
                self._backend_url_probe.invalidate()
                ok, detail = await asyncio.to_thread(self._backend_url_probe)
                if ok:
                    logger.info(
                        "transcode startup check: backend URL %s reachable now",
                        self._settings.ARM_TRANSCODE_BACKEND_URL,
                    )
                    self._wake.set()
                    return
        except Exception:
            logger.exception("transcode startup check failed")
            return
        logger.error("transcode startup check failed; encode spawns held: %s", detail)

    async def run(self) -> None:
        await self.startup_checks()
        logger.info(
            "transcode dispatcher starting: max_parallel=db-config (env seed %d) image=%s tick=%ds",
            self._settings.MAX_PARALLEL_TRANSCODES,
            self._settings.ARM_TRANSCODE_IMAGE,
            self._tick_interval,
        )
        try:
            async with self._db_factory() as db:
                await self.watch_restart_claims(db)
        except Exception as exc:  # never keep the loop from starting
            logger.exception("could not pick up GPU claims left by a restart: %s", exc)
        while not self._stop.is_set():
            # Cleared before the tick, so a move that ends during it still wakes the next wait.
            self._wake.clear()
            try:
                await self._tick()
            except Exception as exc:  # never crash the loop
                logger.exception("transcode dispatcher tick failed: %s", exc)
            try:
                await asyncio.wait_for(self._wake.wait(), timeout=self._tick_interval)
            except asyncio.TimeoutError:
                pass
        logger.info("transcode dispatcher stopped")

    async def _tick(self) -> None:
        async with self._db_factory() as db:
            await self._refresh_enabled_gpu_vendors(db)
            await self.sweeps.sweep_stale_claims(db)
            await self.sweep_unclaimed_spawns(db)
            await self.reap_exited_containers()
            await self.sweeps.sweep_orphaned_applications(db)
            await db.commit()
            await self.spawn_pending(db)

    async def _refresh_enabled_gpu_vendors(self, db: AsyncSession) -> None:
        """Refresh `self._enabled_gpu_vendors` once per tick, independent of
        queue state (the gpus table is tiny -- 1-4 rows on real hosts -- so
        one extra unconditional select is trivial). Without this, a fresh
        process or an idle queue never populates the set at all (only a
        GPU-eligible claim in `_claim_gpu_for_task` did), which meant
        `probe()`'s missing-variant note could never appear until a job
        actually queued -- defeating its purpose of catching a forgotten
        variant build before jobs fail over to base. Read-only and
        best-effort: it never raises past this method's own select (a DB
        error here surfaces the same as any other tick-body exception, via
        `run()`'s per-tick catch-all) and never affects `ok`."""
        all_gpus = (await db.execute(select(Gpu))).scalars().all()
        self._enabled_gpu_vendors = _enabled_vendors(all_gpus)

    # --- spawned, not yet claimed -----------------------------------------------

    async def _still_awaiting_claim(self, db: AsyncSession) -> set[str]:
        """The tracked spawns whose task is still QUEUED. Forgets the rest: a
        task that was claimed, finished, failed or deleted needs no watching."""
        if not self._awaiting_claim:
            return set()
        rows = (
            (await db.execute(select(TranscodeTask).where(col(TranscodeTask.id).in_(tuple(self._awaiting_claim)))))
            .scalars()
            .all()
        )
        queued = {r.id for r in rows if r.status == TranscodeTaskStatus.QUEUED}
        for task_id in set(self._awaiting_claim) - queued:
            del self._awaiting_claim[task_id]
        return queued

    async def watch_restart_claims(self, db: AsyncSession) -> None:
        """After a restart, treat every QUEUED task with its pool set (spawned,
        not yet claimed) as spawned now. Its transcoder may have outlived the
        restart and claim shortly; if it never does, `sweep_unclaimed_spawns`
        frees its slot after the stale threshold instead of holding it for
        good (#251)."""
        tasks = (
            (
                await db.execute(
                    select(TranscodeTask).where(
                        col(TranscodeTask.status) == TranscodeTaskStatus.QUEUED,
                        col(TranscodeTask.pool).is_not(None),
                    )
                )
            )
            .scalars()
            .all()
        )
        now = self._clock()
        for task in tasks:
            self._awaiting_claim.setdefault(task.id, now)

    def drop_pending_claim(self, gpu_id: str) -> None:
        """One pending claim on `gpu_id` was committed or undone."""
        self.pending_gpu_claims[gpu_id] -= 1
        if self.pending_gpu_claims[gpu_id] <= 0:
            del self.pending_gpu_claims[gpu_id]

    async def sweep_unclaimed_spawns(self, db: AsyncSession) -> int:
        """Recover spawns still unclaimed after ARM_TRANSCODE_STALE_THRESHOLD_SECONDS.

        A transcoder claims within seconds of starting; one that has not (it
        cannot reach the backend: a wrong URL, a certificate without that
        address, DNS) would otherwise hold its GPU forever, and on a single-GPU
        host every other task would wait behind it (#251). Each one is stopped,
        its slot and device released and the attempt counted, ending the task at
        ARM_TRANSCODE_MAX_ATTEMPTS. Returns how many were recovered.
        """
        threshold = self._settings.ARM_TRANSCODE_STALE_THRESHOLD_SECONDS
        now = self._clock()
        overdue = [t for t in await self._still_awaiting_claim(db) if now - self._awaiting_claim[t] > threshold]
        for task_id in overdue:
            try:
                await self._recover_unclaimed_spawn(db, task_id, threshold)
                del self._awaiting_claim[task_id]
            except Exception as exc:
                # Never abort the tick. The rollback undoes the GPU release and
                # the attempt count, so the task stays tracked and the next
                # tick's sweep retries the recovery; the spawn pass cannot, as
                # the task's GPU is still claimed.
                logger.exception("could not recover unclaimed transcode spawn task_id=%s: %s", task_id, exc)
                await db.rollback()
        return len(overdue)

    async def _recover_unclaimed_spawn(self, db: AsyncSession, task_id: str, threshold: float) -> None:
        """Stop an overdue spawn, then requeue or fail its task. The stop takes
        seconds and holds no row lock; the task is re-read under its lock after
        it, so a claim that committed during the stop keeps the task."""
        if await _load_queued_task(db, task_id, lock=False) is None:
            return  # claimed (or gone) since the check
        reason = (
            f"transcoder never claimed the task within {threshold:g} s of starting (can it reach the backend?); "
            f"its output is in {task_log_path(task_id).name}"
        )
        self.last_spawn_error = reason
        logger.warning("transcode spawn unclaimed, stopping it task_id=%s: %s", task_id, reason)
        # Stop it first, so a late claim cannot race the next spawn of the task.
        await asyncio.to_thread(self._stop_and_save_task_containers, task_id)
        task = await _load_queued_task(db, task_id, lock=True)
        if task is None:
            logger.warning("transcode task claimed while its unclaimed spawn was stopping task_id=%s", task_id)
            await db.rollback()  # drop the row lock before the next recovery's stop
            return
        await release_gpu_for_task(db, task_id)
        await self._count_attempt(db, task, reason)

    def _stop_and_save_task_containers(self, task_id: str) -> None:
        """Stop every container of `task_id`, save its output to the task's log
        file and remove it; best effort. A container whose output could not be
        saved is kept, and the reaper removes it later. Blocking."""
        if self._docker_client is None:
            return
        try:
            containers = self._docker_client.containers.list(
                all=True, ignore_removed=True, filters={"label": f"{DOCKER_LABEL_KEY}={task_id}"}
            )
        except Exception as exc:
            logger.warning("could not stop the unclaimed transcoder task_id=%s: %s", task_id, exc)
            return
        for container in containers:
            try:
                container.stop(timeout=5)
                save_container_output(container, task_id)
                container.remove()
            except Exception as exc:
                logger.warning("could not save the unclaimed transcoder's output task_id=%s: %s", task_id, exc)

    async def reap_exited_containers(self) -> int:
        """Remove the exited task containers, and those whose start failed, at most once every
        `_REAP_INTERVAL_SECONDS`, and return how many went. One whose task is
        still awaiting its claim is kept for the unclaimed-spawn sweep."""
        if self._docker_client is None or self._clock() - self._last_reap < _REAP_INTERVAL_SECONDS:
            return 0
        self._last_reap = self._clock()
        try:
            return await asyncio.to_thread(self._remove_exited_containers, set(self._awaiting_claim))
        except Exception as exc:  # never abort the tick
            logger.warning("could not remove exited transcode containers: %s", exc)
            return 0

    def _remove_exited_containers(self, keep: set[str]) -> int:
        """Remove every exited task container whose task is not in `keep`. Blocking; needs a docker client."""
        assert self._docker_client is not None
        removed = 0
        # `created`: a start that failed (a GPU or runtime error) leaves the
        # container behind, now that docker no longer removes it. The reaper
        # runs in the tick before `spawn_pending`, so it never meets a spawn
        # between its create and its start.
        exited = self._docker_client.containers.list(
            all=True, ignore_removed=True, filters={"label": DOCKER_LABEL_KEY, "status": ["created", "exited", "dead"]}
        )
        for container in exited:
            if container.labels.get(DOCKER_LABEL_KEY) in keep:
                continue
            try:
                container.remove()
            except Exception as exc:
                logger.warning("could not remove exited transcoder container=%s: %s", container.name, exc)
                continue
            removed += 1
        return removed

    def _remove_leftover_container(self, task_id: str) -> None:
        """Force-remove the container holding `task_id`'s name, so its next spawn can
        take the name. Only a queued task that holds no slot is spawned, so nothing
        live owns it. Best effort: a removal that fails leaves the task queued and the
        next spawn meets the name again. Blocking."""
        assert self._docker_client is not None
        try:
            self._docker_client.containers.get(task_container_name(task_id)).remove(force=True)
        except Exception as exc:
            logger.warning("could not remove the leftover transcoder task_id=%s: %s", task_id, exc)

    # --- spawn loop ---------------------------------------------------------

    async def spawn_pending(self, db: AsyncSession) -> int:
        """Hand queued passthrough tasks to the passthrough worker and spawn
        transcoder containers for encode tasks while their pool (GPU, CPU or
        audio) and the overall `config.max_parallel_transcodes` ceiling have
        room.

        Passthrough (no preset, or TranscodeTool.NONE) never spawns a
        container and is not counted against any pool. The worker moves one
        file at a time in the background, so a long copy never holds up an
        encode spawn; a task submitted while it is busy stays queued for a
        later tick. Encode tasks are additionally gated by
        `config.transcode_enabled` (held in QUEUED when off) and by having a
        docker client + host paths at all (a ripper-only deployment has
        neither); held tasks stay queued for a later tick, never dropped.

        The queued scan is unbounded (no LIMIT) so a run of held encode
        tasks at the head of the FIFO queue can never crowd passthrough
        tasks further back out of this tick entirely; `_QUEUE_SCAN_LIMIT`
        instead caps how many ENCODE tasks are examined per tick (a
        passthrough task never counts against that cap either). Submitting a
        passthrough task commits, so the `FOR UPDATE SKIP LOCKED` row locks
        from the initial select are released before the worker claims it.

        Only task ids are kept from that initial batch select. Every task's
        SQLAlchemy identity-map object is expired by ANY commit or rollback
        that happens earlier in this same loop (the session's
        `expire_on_commit=False` only suppresses expiry after OUR OWN
        commits above the ORM layer; `Session.rollback()` always expires
        the whole identity map, and a plain `db.commit()` for a DIFFERENT
        row still ends the transaction those FOR UPDATE locks were taken
        under). A plain attribute read on an expired object triggers an
        async lazy load outside any `await` we control, raising
        `sqlalchemy.exc.MissingGreenlet` -- unprotected, aborting the whole
        tick (FakeSession's no-op rollback hides this entirely; it only
        reproduces against a real session). Worse, even a NOT-expired but
        stale object (this session's identity map hasn't been told about a
        concurrent writer's committed change) would silently reuse
        out-of-date state without `populate_existing`. So every iteration
        re-loads its own row fresh, locked, and forced to repopulate from
        the current row before touching a single attribute of it.
        """
        return await _SpawnPass(self, db).run()

    def _log_probe_hold(self, host_probe: tuple[bool, str | None]) -> None:
        ok, detail = host_probe
        if ok:
            if self._probe_hold_logged is not None:
                logger.info("transcode docker host and image ok again; encode spawns resume")
                self._probe_hold_logged = None
            return
        now = time.monotonic()
        last = self._probe_hold_logged
        if last is None or last[0] != detail or now - last[1] >= _PROBE_HOLD_LOG_SECONDS:
            logger.warning("transcode spawns held: %s", detail)
            self._probe_hold_logged = (detail, now)

    async def _count_failed_spawn(self, db: AsyncSession, task_id: str) -> None:
        """A spawn that failed although the host probe passed is likely
        task-specific (a bad mount, a preset the image rejects): count it
        toward ARM_TRANSCODE_MAX_ATTEMPTS so it ends instead of looping."""
        task = await _load_queued_task(db, task_id, lock=False)
        if task is None:
            return
        await self._count_attempt(db, task, f"transcode container could not start: {self.last_spawn_error}")

    async def _count_attempt(self, db: AsyncSession, task: TranscodeTask, reason: str) -> None:
        """Count one attempt of a queued task that did not run, failing it for
        `reason` once it reaches ARM_TRANSCODE_MAX_ATTEMPTS. Commits."""
        task.attempts = (task.attempts or 0) + 1
        if task.attempts >= self._settings.ARM_TRANSCODE_MAX_ATTEMPTS:
            await self._fail_queued_task(db, task, f"{reason} (attempts={task.attempts})")
            return
        await db.commit()

    def awaiting_probe(self, gpu: Gpu) -> bool:
        """A never-probed row whose probe is reserved, running, or about to be
        listed by the boot pass."""
        return gpu.probed_at is None and (
            self.boot_probe_listing or gpu.id in self.pending_probe_gpu_ids or gpu.id in self.probing_gpu_ids
        )

    async def _claim_gpu_for_task(
        self,
        db: AsyncSession,
        task: TranscodeTask,
        preset: TranscodePreset | None,
        *,
        live_claims: Mapping[str, int],
    ) -> GpuAssignment:
        """Encoder-first claim: map the preset's catalog encoder onto the
        devices whose probe verified its codec.

        - no preset, or the `preset` encoder -> spawn, no GPU, no encoder.
        - a `cpu_<codec>` encoder -> spawn on CPU with that encoder.
        - eligible device free -> claim the best-ranked one (vendor rank,
          then device path) and spawn with the resolved GPU encoder.
        - eligible devices all busy, or the only eligible ones are being
          probed right now -> queue (retry next tick).
        - no eligible device, but a never-probed device that could serve the
          encoder is awaiting its probe (`awaiting_probe`) -> queue.
        - otherwise no eligible device: `any_<codec>` falls back to
          `cpu_<codec>`; a vendor-pinned encoder fails the task.
        - an encoder id missing from the catalog fails the task.
        - a HandBrake preset with settings, whatever its encoder, queues
          (`SCHEMA_WAIT_DETAIL`) until a schema is loaded to check them
          against.
        - under Require 10-bit (the profile's, else the global setting), a
          device that has not verified 10-bit for the codec is not eligible
          when the profile would encode its family at 10 bits. When that
          leaves no eligible device the task queues (a device awaiting its
          probe, else `TEN_BIT_REQUIRED_DETAIL`), never falling back to the
          CPU; `any_<codec>` takes the CPU only when no device has the codec.
        - with a schema loaded, the families a HandBrake preset cannot run
          on (no base preset of that family's encoder, or settings invalid
          against that family's base) are skipped under `any_<codec>`
          (other devices, then CPU; the task fails only when none is valid)
          and fail a single-family encoder; an unknown base preset fails the
          task. A user preset carrying HandBrake settings never claims a
          VAAPI device (ffmpeg engine).

        Eligibility (enabled, probed, codec verified) is `gpu_is_eligible`;
        a device in `probing_gpu_ids` is never claimed. A device is free while
        its `live_claims` plus this process's `pending_gpu_claims` are below
        its `max_concurrent_tasks`.
        """
        decided = assignment_before_device_lookup(preset)
        if isinstance(decided, GpuAssignment) and (preset is None or decided.action == "fail"):
            return decided
        assert preset is not None  # a no-preset claim is always decided above
        schema = self._current_schema()
        schema_wait = schema_wait_refusal(preset, schema)
        if schema_wait is not None:
            encoder = decided.encoder if isinstance(decided, GpuAssignment) else decided
            return GpuAssignment(gpu=None, encoder=encoder, action="queue", reason=schema_wait)
        invalid = invalid_families_or_failure(schema, preset)
        if isinstance(invalid, GpuAssignment):
            return invalid
        blocked = assignment_when_only_family_invalid(decided, invalid)
        if blocked is not None:
            return blocked
        if isinstance(decided, GpuAssignment):
            return decided
        assignment = await self._claim_device(db, task, preset, decided, invalid, live_claims)
        if assignment.action == "spawn" and invalid:
            # A failed claim carries every family in its reason instead.
            return assignment._replace(skipped=invalid)
        return assignment

    def _current_schema(self) -> HandbrakeSchema | None:
        return self._schema_store.current() if self._schema_store is not None else None

    async def _claim_device(
        self,
        db: AsyncSession,
        task: TranscodeTask,
        preset: TranscodePreset,
        spec: EncoderSpec,
        invalid: dict[str, list[SettingIssue]],
        live_claims: Mapping[str, int],
    ) -> GpuAssignment:
        """Claim the best device with room that can run `spec` for this preset,
        or decide what to do when none can (`ten_bit_wait`,
        `assignment_with_no_candidate`)."""
        codec = str(spec.codec)
        # Filter in Python: `text[]` ANY predicates are awkward to express in
        # SQLAlchemy ORM and the in-memory test fake doesn't grok them. The
        # gpus table is small (1-4 rows on real hosts) so the cost is trivial.
        rows = (await db.execute(select(Gpu))).scalars().all()
        self._enabled_gpu_vendors = _enabled_vendors(rows)
        # An `any_*` WebM preset must not land on a VAAPI device, whose
        # ffmpeg engine cannot write WebM (a pinned vaapi_* + WebM preset is
        # refused at create time).
        all_gpus = [g for g in rows if vendor_supports_container(g.vendor, preset.container)]
        all_gpus = self._exclude_for_settings(all_gpus, preset, codec, invalid)
        eligible = [
            g for g in all_gpus if gpu_is_eligible(g, codec) and (spec.kind == "any" or g.vendor == spec.vendor)
        ]
        # Require 10-bit narrows the eligible devices only: `all_gpus` keeps
        # the never-probed ones the awaiting-probe wait looks at.
        ten_bit_eligible = exclude_without_ten_bit(
            eligible, rule=await ten_bit_rule(db, self._current_schema(), preset, codec)
        )
        if eligible and not ten_bit_eligible:
            return ten_bit_wait(spec, all_gpus, self.awaiting_probe)
        eligible = ten_bit_eligible
        candidates = [g for g in eligible if g.id not in self.probing_gpu_ids]
        if not candidates:
            assignment = assignment_with_no_candidate(spec, codec, eligible, all_gpus, self.awaiting_probe, invalid)
            if assignment.action == "spawn":
                # Only an `any_*` preset spawns from here, on its CPU encoder.
                return assignment._replace(fallback_reason=cpu_fallback_reason(rows, codec, preset, invalid))
            return assignment
        gpu = pick_free_gpu(candidates, Counter(live_claims) + self.pending_gpu_claims)
        if gpu is None:
            return GpuAssignment(gpu=None, encoder=spec, action="queue")
        task.gpu_id = gpu.id
        self.pending_gpu_claims[gpu.id] += 1
        resolved = spec if spec.kind == "gpu" else gpu_encoder_for(gpu.vendor, codec)
        return GpuAssignment(gpu=gpu, encoder=resolved, action="spawn")

    def _exclude_for_settings(
        self, gpus: list[Gpu], preset: TranscodePreset, codec: str, invalid: dict[str, list[SettingIssue]]
    ) -> list[Gpu]:
        """Drop the devices the preset rules out: the ffmpeg VAAPI engine
        whenever a user preset has settings, and the families the claim-time
        check found invalid (`invalid` is empty without a loaded schema)."""
        return exclude_invalid_families(exclude_ffmpeg_engine(gpus, preset), codec, invalid)

    async def _fail_queued_task(self, db: AsyncSession, task: TranscodeTask, reason: str) -> None:
        """Terminal-fail a queued task that can never run as configured, emit
        `task.failed`, settle its session application, release the staged copies
        no task will read again, commit, then log
        `transcode.failed` and any `session.completed` to the job log and run
        the raw cleanup a settle may call for."""
        from arm_backend.transcode_apply import emit_task_failed, log_session_settled, settle_session_application

        task.status = TranscodeTaskStatus.FAILED
        task.last_error = reason
        logger.debug("transcode task failed before spawn task_id=%s: %s", task.id, reason)
        await emit_task_failed(self._hub, db, task)
        application = (
            await db.execute(
                select(SessionApplication).where(col(SessionApplication.id) == task.session_application_id)
            )
        ).scalar_one()
        outcome = await settle_session_application(db, self._hub, application)
        released = await release_if_settled(db, task.source_track_id)
        await db.commit()
        unlink_staged_copies(released)
        await log_safely("transcode.failed", announce_failed(db, task, reason))
        await log_session_settled(db, application, outcome)
        await remove_raw_when_session_settled(db, application, outcome)

    def host_paths_set(self) -> bool:
        return bool(
            (self._settings.ARM_HOST_RAW_PATH or self._settings.ARM_HOST_STAGING_PATH)
            and self._settings.ARM_HOST_MEDIA_PATH
            and self._settings.ARM_HOST_CERTS_PATH
        )

    def probe(self) -> tuple[bool, str | None]:
        """Can this dispatcher actually run a transcode right now? Pings the
        docker host and checks the BASE image exists there; when spawning
        locally, that the CA transcoders mount is this backend's
        (`probe_transcode_ca`; `certs_dir_warning` notes differing ripper and
        host certs dirs); when spawning on a remote host (`ARM_TRANSCODE_DOCKER_HOST` + `ARM_TRANSCODE_BACKEND_URL`),
        also that the backend URL the transcoder dials home on answers over
        TLS with the ARM CA (`probe_backend_url`). Never raises;
        cached for docker_probe.PROBE_TTL_SECONDS (see there for why). A
        ripper-only deployment (no docker client at all) can't run encode
        tasks; that's not a probe failure to retry, just a fixed fact, so
        short-circuit before touching `self._probe`.

        The base image is the gate for `ok`; a missing per-vendor variant
        never fails the probe, since `image_for` falls back to the base
        image automatically. When `ok` and a vendor with an enabled GPU row
        (per `self._enabled_gpu_vendors`, see its docstring for how that's
        kept current) lacks its derived variant image, that's noted in the
        detail so an operator who built the split images can see a stale
        vendor build without it ever showing up as a failure.
        """
        if self._docker is None:
            return (False, NO_DOCKER_CLIENT_DETAIL)
        ok, detail = self._probe()
        if not ok:
            return ok, detail
        self.certs_dir_warning = certs_dir_difference(self._settings)
        ca_ok, ca_detail = self._ca_probe()
        if not ca_ok:
            return ca_ok, ca_detail
        if self._settings.ARM_TRANSCODE_DOCKER_HOST and self._settings.ARM_TRANSCODE_BACKEND_URL:
            # A remote transcoder that cannot reach this URL (moved address,
            # a certificate without that SAN) spawns fine and then never
            # claims; catch it here instead.
            url_ok, url_detail = self._backend_url_probe()
            warn_only = self._settings.ARM_TRANSCODE_BACKEND_URL_CHECK == "warn"
            # With warn, the operator said this backend cannot judge the URL
            # (no hairpin, split DNS): report the failure, spawn anyway.
            self.backend_url_warning = url_detail if not url_ok and warn_only else None
            if not url_ok and not warn_only:
                return url_ok, url_detail
        notes = self.images.missing_variant_notes(self._enabled_gpu_vendors)
        return ok, "; ".join(notes) if notes else detail

    def _probe_pulling_base_image(self) -> tuple[bool, str | None]:
        """`probe()`, but when it fails because the base image is missing, try
        to pull it first, as docker's own `containers.run` would have before
        the probe gated spawning. Blocking."""
        result = self.probe()
        image = self._settings.ARM_TRANSCODE_IMAGE
        if result[0] or self._docker is None or self.images.image_exists(image):
            return result
        if not self.images.pull_image(image, kind="base", fallback="encode tasks stay held"):
            return result
        self._probe.invalidate()
        return self.probe()

    def _spawn_container(self, task: TranscodeTask, *, assignment: GpuAssignment) -> Any:
        backend_url = backend_url_for_spawn(self._settings)
        gpu = assignment.gpu
        gpu_vendor = gpu.vendor if gpu is not None else None
        env = {
            **task_env(self._settings, task, backend_url),
            **container_identity_env(self._settings, gpu_vendor),
            **gpu_env(gpu, assignment.encoder),
        }
        volumes = task_volumes(self._settings)
        extra_run_kwargs = gpu_run_kwargs(gpu) if gpu is not None else {}
        hostname = task_container_name(task.id)
        image = image_for(self._settings, gpu_vendor, exists=self.images.variant_available)
        run_kwargs: dict[str, Any] = dict(
            image=image,
            name=hostname,
            hostname=hostname,
            labels={DOCKER_LABEL_KEY: task.id},
            environment=env,
            volumes=volumes,
            network=spawn_network(self._settings),
            detach=True,
            # Kept after it exits: see `_stop_and_save_task_containers` and `reap_exited_containers`.
            auto_remove=False,
            log_config=log_config(),
            **extra_run_kwargs,
        )
        assert self._docker_client is not None
        # A dead ssh transport is rebuilt and the run retried once by the
        # client; a second failure propagates into spawn_pending's handling.
        container = self._docker_client.containers.run(**run_kwargs)
        logger.debug(
            "transcode spawned task_id=%s container=%s image=%s gpu=%s",
            task.id,
            hostname,
            image,
            assignment.gpu.device_path if assignment and assignment.gpu else "cpu",
        )
        return container

    # --- cancel running -----------------------------------------------------

    def cancel_in_background(self, task_id: str) -> None:
        """Run `cancel_running` without waiting for it; the dispatcher holds the task until it ends."""
        self.background_cancels.spawn(
            self.cancel_running(task_id), on_done=lambda done: _log_background_cancel_end(task_id, done)
        )

    def stop_in_background(self, task_id: str) -> None:
        """Run `stop_running` without waiting for it; tracked with the cancels."""
        self.background_cancels.spawn(
            self.stop_running(task_id), on_done=lambda done: _log_background_cancel_end(task_id, done)
        )

    async def stop_background_cancels(self) -> None:
        """Cancel every cancel still running, at shutdown."""
        await self.background_cancels.cancel_all()

    async def stop_running(self, task_id: str) -> None:
        """Stop the transcoder of a task the stop route already marked CANCELLED:
        send `task.cancel`, wait `_CANCEL_GRACE_SECONDS`, then docker-stop a
        survivor. The row stays. A task retried during the grace is queued
        again and its new container is left alone."""
        await self._send_cancel(task_id)
        await asyncio.sleep(_CANCEL_GRACE_SECONDS)
        async with self._db_factory() as db:
            row = (await db.execute(select(TranscodeTask).where(col(TranscodeTask.id) == task_id))).scalar_one_or_none()
            if row is None or row.status != TranscodeTaskStatus.CANCELLED:
                return
        self._stop_survivors(task_id)

    async def _send_cancel(self, task_id: str) -> None:
        """Ask the task's transcoder to stop over WS, and stop an in-process passthrough copy directly."""
        # An in-process passthrough has no container and no WS listener;
        # stop its copy directly (it then fails itself as "cancelled", or
        # leaves a row the stop route already marked CANCELLED as it is).
        from arm_backend.passthrough_executor import request_cancel

        request_cancel(task_id)
        async with self._db_factory() as db:
            await self._hub.emit(
                topic=f"transcoder.commands.{task_id}",
                event_type="task.cancel",
                payload={"task_id": task_id},
                job_id=None,
                session=db,
            )
            await db.commit()

    def _stop_survivors(self, task_id: str) -> None:
        """Force-stop a container that did not honour the WS cancel inside the
        grace window. No docker client (ripper-only deployment) means there is
        no container to stop."""
        if self._docker_client is None:
            return
        try:
            for container_id in stop_task_containers(self._docker_client, task_id):
                logger.warning("force-stopped unresponsive transcoder task_id=%s container=%s", task_id, container_id)
        except Exception as exc:
            logger.exception("docker-stop fallback failed for task_id=%s: %s", task_id, exc)

    async def cancel_running(self, task_id: str) -> None:
        """Send `task.cancel` over WS (and stop an in-process passthrough
        copy directly), wait `_CANCEL_GRACE_SECONDS`, then docker-stop any
        survivor and delete the row.

        Cancel = delete: the row vanishes from the DB and `task.deleted`
        fires over WS. If the transcoder honoured the cancel cleanly by
        calling `/fail` during the grace window the row was already
        marked FAILED — we delete it anyway, since the user's intent was
        to remove it entirely. The task is held in `cancelling` throughout,
        so that `/fail` (or a stopped passthrough) records it silently; the
        delete then settles the task's application (CANCELLED once no task
        is left, so a cancel never ends as or announces a failure) and
        releases the stage of a disabled track.
        """
        with cancelling(task_id):
            await self._send_cancel(task_id)
            await asyncio.sleep(_CANCEL_GRACE_SECONDS)

            # Fetch once to decide whether docker-stop is still needed and to
            # capture the track whose stage the delete may release.
            async with self._db_factory() as db:
                row = (
                    await db.execute(select(TranscodeTask).where(col(TranscodeTask.id) == task_id))
                ).scalar_one_or_none()
                if row is None:
                    return  # already gone (race with another delete or rollback)
                still_running = row.status == TranscodeTaskStatus.IN_PROGRESS
                track_id = row.source_track_id

            # The row delete below runs whether or not a survivor was stopped.
            if still_running:
                self._stop_survivors(task_id)

            # Delete the row + emit task.deleted. Re-select fresh in case the
            # transcoder /fail call mutated the row between our fetch and now.
            async with self._db_factory() as db:
                row = (
                    await db.execute(select(TranscodeTask).where(col(TranscodeTask.id) == task_id))
                ).scalar_one_or_none()
                # Race guard: row deleted between the post-grace fetch and here.
                if row is None:  # pragma: no cover
                    return
                # A docker-stopped transcoder never calls /fail; the task's slot and device claim live on
                # its row and go with the delete.
                await delete_task_row(db, self._hub, row)
                # A disabled track's stage goes even while the job still has live tasks (announced first).
                released = await release_excluded_stage(db, track_id, hub=self._hub)
                # Then, once no live task is left, the cancelled task's copy and the job's copies no task
                # reads (the silent `/fail` and passthrough paths return before they would).
                released += await release_if_settled(db, track_id)
                await db.commit()
            unlink_staged_copies(released)
