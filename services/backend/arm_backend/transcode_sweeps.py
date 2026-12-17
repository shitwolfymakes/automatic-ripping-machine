"""Recovery sweeps over the transcode queue.

Stale claims, orphaned applications and orphaned `.arm-inprogress` files.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlmodel import col, select

from arm_backend.config import Settings
from arm_backend.gpu_claim import release_gpu_for_task
from arm_backend.log_safely import log_safely
from arm_backend.session_raw_cleanup import remove_raw_when_session_settled
from arm_backend.staging import release_if_settled, unlink_staged_copies
from arm_backend.transcode_container_spec import running_task_containers, stop_task_containers
from arm_backend.transcode_task_events import announce_failed
from arm_common import (
    SessionApplication,
    SessionApplicationStatus,
    TranscodeTask,
    TranscodeTaskStatus,
    with_log_context,
)
from arm_common.fileops import INPROGRESS_SUFFIX, remove_path
from arm_common.path_containment import safe_join

if TYPE_CHECKING:
    from arm_backend.docker_client import HealingDockerClient
    from arm_backend.transcode_apply import AggregateOutcome
    from arm_backend.ws.hub import WSHub

logger = logging.getLogger(__name__)


class _HardFailed(NamedTuple):
    """A task the stale sweep failed, kept to log once the sweep commits."""

    task: TranscodeTask
    application: SessionApplication
    outcome: AggregateOutcome
    error: str
    released: list[Path]  # staged copies to unlink once the sweep commits


# Why the stale sweep took a task's claim away, kept in `last_error` so the
# transcoder page explains the next attempt; a completed attempt clears it.
_SILENT_STOPPED = "its transcoder stayed silent and was stopped"
_CONTAINER_GONE = "its transcoder stopped responding and its container was gone"
_NO_RESPONSE = "its transcoder stopped responding"


def _requeue(task: TranscodeTask, reason: str) -> None:
    """Put a stale task back on the queue for another attempt, noting why its claim was taken."""
    task.status = TranscodeTaskStatus.QUEUED
    task.claimed_by = None
    task.claim_heartbeat_at = None
    task.last_error = reason
    logger.warning(
        "transcode task reset to queued after stale claim task_id=%s attempts=%d: %s", task.id, task.attempts, reason
    )


async def _unfinished_output_paths(db: AsyncSession) -> set[str]:
    """Output paths of tasks that stopped before finishing and that no running task is writing.
    A done task is left out: it renamed its partial file away."""
    unfinished = [status for status in TranscodeTaskStatus if status != TranscodeTaskStatus.DONE]
    tasks = (await db.execute(select(TranscodeTask).where(col(TranscodeTask.status).in_(unfinished)))).scalars().all()
    live = {t.output_path for t in tasks if t.status == TranscodeTaskStatus.IN_PROGRESS}
    return {t.output_path for t in tasks if t.output_path and t.output_path not in live}


def _remove_leftover(media_root: Path, output_path: str) -> bool:
    """Delete the partial file or folder beside `output_path`; True when there was one and it is gone."""
    try:
        path = safe_join(media_root, output_path + INPROGRESS_SUFFIX)
        if not path.exists():
            return False
        remove_path(path)
    except (OSError, ValueError) as exc:
        logger.warning("failed to delete arm-inprogress orphan output_path=%s err=%s", output_path, exc)
        return False
    logger.info("swept arm-inprogress orphan path=%s", path)
    return True


class TranscodeSweeps:
    """The recovery passes: re-queue or fail stale claims, settle orphaned
    applications, delete orphaned `.arm-inprogress` files."""

    def __init__(
        self,
        settings: Settings,
        hub: WSHub,
        db_factory: async_sessionmaker[AsyncSession],
        docker: HealingDockerClient | None,
        clock: Callable[[], float],
    ) -> None:
        self._settings = settings
        self._hub = hub
        self._db_factory = db_factory
        # The client the dispatcher spawns with (a remote host under
        # ARM_TRANSCODE_DOCKER_HOST); None on a ripper-only deployment.
        self._docker = docker
        self._clock = clock
        # Stale tasks whose container was still running: task id -> when
        # this process first saw it so, on `clock`.
        self._silent_since: dict[str, float] = {}

    # --- stale claim sweep ---------------------------------------------------

    async def sweep_stale_claims(self, db: AsyncSession) -> int:
        """Reset stale `in_progress` rows back to `queued` (or terminal-fail
        when attempts exhausted). Returns the number of rows touched.

        A missed heartbeat only means the backend did not hear from the
        transcoder (a backend stall, a network blip to a remote GPU host): its
        container may still be encoding. A stale task whose container still
        runs keeps its claim until it has stayed silent for another threshold
        while this backend watched (`_release_reason`), so a transcoder that was
        only cut off finishes its encode once it reaches the backend again.
        """
        threshold = self._stale_before()
        stale_ids = [
            task.id
            for task in (
                await db.execute(
                    select(TranscodeTask)
                    .where(col(TranscodeTask.status) == TranscodeTaskStatus.IN_PROGRESS)
                    .where(col(TranscodeTask.claim_heartbeat_at) < threshold)
                )
            )
            .scalars()
            .all()
        ]
        # A task no longer stale has heartbeated (or ended): its next silence starts a new grace.
        for task_id in set(self._silent_since) - set(stale_ids):
            del self._silent_since[task_id]
        if not stale_ids:
            return 0
        touched = 0
        hard_failed: list[_HardFailed] = []
        for task_id in stale_ids:
            reason = await self._release_reason(task_id)
            if reason is None:
                continue
            # Re-read under its row lock: the container check took time, and a
            # heartbeat, /complete or /fail may have landed meanwhile. A silent
            # container is stopped only after that, holding the lock, so one
            # that just spoke up is never stopped under a live task.
            task = await self._load_stale_task(db, task_id)
            if task is None:
                continue
            if reason == _SILENT_STOPPED:
                logger.warning("transcode container still silent, stopping it before requeueing task_id=%s", task_id)
                await asyncio.to_thread(self._stop_containers, task_id)
            touched += 1
            failure = await self._sweep_stale_task(db, task, reason)
            if failure is not None:
                hard_failed.append(failure)
        await db.commit()
        for failure in hard_failed:
            unlink_staged_copies(failure.released)
            await self._log_hard_failed(db, failure)
            await remove_raw_when_session_settled(db, failure.application, failure.outcome)
        return touched

    def _stale_before(self) -> datetime:
        return datetime.now(UTC) - timedelta(seconds=self._settings.ARM_TRANSCODE_STALE_THRESHOLD_SECONDS)

    async def _load_stale_task(self, db: AsyncSession, task_id: str) -> TranscodeTask | None:
        """Fresh, locked load of `task_id`, or None once it is no longer a stale `in_progress` claim."""
        query = (
            select(TranscodeTask)
            .where(col(TranscodeTask.id) == task_id)
            .where(col(TranscodeTask.status) == TranscodeTaskStatus.IN_PROGRESS)
            .where(col(TranscodeTask.claim_heartbeat_at) < self._stale_before())
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return (await db.execute(query)).scalar_one_or_none()

    async def _release_reason(self, task_id: str) -> str | None:
        """Why a stale task loses its claim this pass, or None while it keeps
        the claim because its container still runs.

        The grace is one more stale threshold, counted from the first pass
        that found the container running and silent. A container still silent
        when the grace ends is to be stopped (the caller stops it once the row
        is locked), and its task reset like one whose container is gone. A docker host that cannot be asked counts as running: the
        encode may still be going, and the grace bounds the wait."""
        if not await asyncio.to_thread(self._container_running, task_id):
            self._silent_since.pop(task_id, None)
            return _NO_RESPONSE if self._docker is None else _CONTAINER_GONE
        now = self._clock()
        if task_id not in self._silent_since:
            self._silent_since[task_id] = now
            logger.warning(
                "transcode task missed its heartbeats but its container still runs; keeping its claim task_id=%s",
                task_id,
            )
        first_seen = self._silent_since[task_id]
        if now - first_seen <= self._settings.ARM_TRANSCODE_STALE_THRESHOLD_SECONDS:
            return None
        del self._silent_since[task_id]
        return _SILENT_STOPPED

    def _container_running(self, task_id: str) -> bool:
        """Blocking."""
        if self._docker is None:
            return False
        try:
            return bool(running_task_containers(self._docker, task_id))
        except Exception as exc:
            logger.warning("could not check for a running transcoder task_id=%s: %s", task_id, exc)
            return True

    def _stop_containers(self, task_id: str) -> None:
        """Stop the task's silent container; best effort, as a respawn removes a
        leftover that is still there. Blocking."""
        assert self._docker is not None
        try:
            stop_task_containers(self._docker, task_id)
        except Exception as exc:
            logger.warning("could not stop the silent transcoder task_id=%s: %s", task_id, exc)

    async def _sweep_stale_task(self, db: AsyncSession, task: TranscodeTask, reason: str) -> _HardFailed | None:
        """Release the stale task's slot and device, then re-queue it for `reason`, or hard-fail it once its
        attempts are spent."""
        # Per-task wrap so the per-job log view picks up every line emitted
        # for this task. job_id is loaded once via application.
        stale_application = (
            await db.execute(
                select(SessionApplication).where(col(SessionApplication.id) == task.session_application_id)
            )
        ).scalar_one_or_none()
        stale_job_id = stale_application.job_id if stale_application is not None else None
        with with_log_context(
            job_id=stale_job_id,
            track_id=task.source_track_id,
            session_application_id=task.session_application_id,
        ):
            # Its container is gone or was just stopped (`_release_reason`).
            await release_gpu_for_task(db, task.id)
            if task.attempts >= self._settings.ARM_TRANSCODE_MAX_ATTEMPTS:
                return await self._hard_fail(db, task, stale_application)
            _requeue(task, reason)
            return None

    async def _hard_fail(
        self, db: AsyncSession, task: TranscodeTask, stale_application: SessionApplication | None
    ) -> _HardFailed:
        """Fail a task whose stale claims spent its attempts, emit `task.failed`, settle its application and
        release the staged copies no task will read again."""
        from arm_backend.transcode_apply import emit_task_failed, settle_session_application

        error = f"exceeded retry limit after stale claim (attempts={task.attempts})"
        task.status = TranscodeTaskStatus.FAILED
        task.last_error = error
        logger.debug("transcode task hard-failed after %d stale resets task_id=%s", task.attempts, task.id)
        await emit_task_failed(self._hub, db, task)
        # Race guard: the app row appearing between the two checks.
        if stale_application is None:  # pragma: no cover
            # Re-load defensively in case the row appeared between checks.
            stale_application = (
                await db.execute(
                    select(SessionApplication).where(col(SessionApplication.id) == task.session_application_id)
                )
            ).scalar_one()
        outcome = await settle_session_application(db, self._hub, stale_application)
        released = await release_if_settled(db, task.source_track_id)
        return _HardFailed(task, stale_application, outcome, error, released)

    async def _log_hard_failed(self, db: AsyncSession, failure: _HardFailed) -> None:
        """Log a committed hard fail: `transcode.failed`, then any `session.completed`."""
        from arm_backend.transcode_apply import log_session_settled

        await log_safely("transcode.failed", announce_failed(db, failure.task, failure.error))
        await log_session_settled(db, failure.application, failure.outcome)

    # --- orphaned application sweep -------------------------------------------

    async def sweep_orphaned_applications(self, db: AsyncSession) -> int:
        """Resolve non-terminal session_applications that have no live task.

        A `queued`/`running` application older than the grace window with zero
        live tasks is an orphan (crash between fan-out and dispatch, or its
        tasks were evicted by another application's overwrite). Settle
        terminal-only ones via `aggregate_session_application`; mark true husks
        (zero tasks) `failed`. `waiting_identify` is out of scope by design.

        Acts only on apps with zero or only-terminal tasks — disjoint from every
        live writer, so it cannot race fan-out/claim/aggregate. Does NOT commit;
        the caller commits. Returns the number of applications acted on.
        """
        from arm_backend.transcode_apply import aggregate_session_application, emit_session_outcome

        threshold = datetime.now(UTC) - timedelta(seconds=self._settings.ARM_TRANSCODE_STALE_THRESHOLD_SECONDS)
        candidates = (
            (
                await db.execute(
                    select(SessionApplication)
                    .where(
                        col(SessionApplication.status).in_(
                            [SessionApplicationStatus.QUEUED, SessionApplicationStatus.RUNNING]
                        )
                    )
                    .where(col(SessionApplication.created_at) < threshold)
                )
            )
            .scalars()
            .all()
        )
        if not candidates:
            return 0

        acted = 0
        for application in candidates:
            tasks = (
                (
                    await db.execute(
                        select(TranscodeTask).where(col(TranscodeTask.session_application_id) == application.id)
                    )
                )
                .scalars()
                .all()
            )
            statuses = [t.status for t in tasks]
            has_live = any(s in (TranscodeTaskStatus.QUEUED, TranscodeTaskStatus.IN_PROGRESS) for s in statuses)
            if has_live:
                # Not an orphan — a live task will drive aggregate on completion.
                continue

            with with_log_context(
                job_id=application.job_id,
                session_application_id=application.id,
            ):
                if statuses:
                    # Only-terminal tasks: settle via the shared aggregate logic.
                    outcome = await aggregate_session_application(db, application)
                    if outcome.event_type is None:  # pragma: no cover
                        # Reached only if a live task reappears mid-sweep (a
                        # concurrent auto-retry re-queues a task between our task
                        # read and aggregate's re-read), or every task left is being
                        # cancelled (its delete settles); declining to settle is
                        # then correct. Hard to hit deterministically in tests.
                        continue
                    event_type = outcome.event_type
                else:
                    # True husk: no tasks at all. Mark failed; reason lives in the
                    # log line + WS event (no error column on the model).
                    created_at = application.created_at or datetime.now(UTC)
                    age_s = int((datetime.now(UTC) - created_at).total_seconds())
                    application.status = SessionApplicationStatus.FAILED
                    application.completed_at = datetime.now(UTC)
                    logger.warning(
                        "session_application orphaned: no tasks (crash/eviction) sap=%s job=%s age=%ds",
                        application.id,
                        application.job_id,
                        age_s,
                    )
                    event_type = "session.failed"

                try:
                    await emit_session_outcome(self._hub, db, application, event_type)
                except Exception as exc:  # WS is best-effort; status already set
                    logger.warning("orphan sweep ws emit failed sap=%s: %s", application.id, exc)
                acted += 1
        return acted

    # --- .arm-inprogress sweep ----------------------------------------------

    async def sweep_arm_inprogress(self, media_root: Path) -> int:
        """Delete the `*.arm-inprogress` leftovers of this ARM's own unfinished tasks.

        Runs once at Backend startup. Only paths this database's tasks write to
        are looked at: another ARM may share the media folder, and a partial
        file no task here owns can be its running encode. A leftover is a file,
        or the staging folder of a disc backup copied across filesystems.
        Returns the count of deleted leftovers.
        """
        if not media_root.exists():
            return 0
        async with self._db_factory() as db:
            output_paths = await _unfinished_output_paths(db)
        return sum(_remove_leftover(media_root, output_path) for output_path in sorted(output_paths))
