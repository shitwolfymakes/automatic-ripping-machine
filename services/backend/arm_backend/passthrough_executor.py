"""In-process passthrough execution (TranscodeTool.NONE / no-preset tasks).

Passthrough is a file move, not an encode, so the backend performs it
itself instead of spawning a transcoder container.
The task lifecycle mirrors the container path exactly, so the transcodes UI
and session rollups cannot tell the difference. The blocking move runs in a
thread; a large cross-mount copy must not stall the event loop.

NFS note: writes happen as the BACKEND's uid. The deployment doc requires
the backend PUID to have write access to /media; when ARM_TRANSCODE_PUID is
set we chown best-effort after the move (a root-squashed export makes that
a harmless no-op).
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Awaitable, Callable
import logging
import os
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from arm_backend.config import Settings
from arm_backend.log_safely import log_safely
from arm_backend.session_raw_cleanup import remove_raw_when_session_settled
from arm_backend.task_cancel import cancel_requested
from arm_backend.transcode_task_events import (
    announce_completed,
    announce_failed,
    announce_progress,
    announce_started,
)
from arm_backend.ws.topics import TRANSCODE_EVENTS_TOPIC, transcode_progress_topic
from arm_backend.stager import wake_active_stager
from arm_backend.staging import (
    emit_stage_event,
    has_other_unfinished_task,
    release_if_settled,
    stage_for_track,
    unlink_staged_copies,
)
from arm_common import (
    SessionApplication,
    SessionApplicationStatus,
    StageStatus,
    Track,
    TrackKind,
    TrackStage,
    TranscodeTask,
    TranscodeTaskStatus,
    with_log_context,
)
from arm_common.fileops import CopyCancelled, move_tree, transcode_none, tree_size
from arm_common.path_containment import safe_join

if TYPE_CHECKING:
    from arm_backend.transcode_apply import AggregateOutcome
    from arm_backend.ws.hub import WSHub

logger = logging.getLogger("arm_backend.passthrough_executor")

# The in-process claim's heartbeat is refreshed every
# `PROGRESS_INTERVAL_SECONDS` while the move runs (`_publish_progress`), and a
# failed write is retried at the next interval. The stale-claim sweep runs on
# the dispatcher tick while the worker moves a file, so a live move is swept
# only if the database stays unreachable for the whole stale threshold; the
# move then finds its row no longer claimed and leaves it alone (`_finish`,
# which checks the claim under a row lock, so a sweep cannot slip in between).
# A claim left by a process that died stops heartbeating and is swept like any
# other stale claim.
IN_PROCESS_CLAIMANT = "backend-inprocess"

# task_id -> cancel event for the move running now. There is no container
# to stop, so `cancel_running` sets the event and the copy stops at its
# next chunk.
_cancel_events: dict[str, threading.Event] = {}

# The event names of a move's job-log lines (`log_safely`) and its progress publish.
_STARTED_EVENT = "transcode.started"
_PROGRESS_EVENT = "transcode.progress"
_COMPLETED_EVENT = "transcode.completed"
_FAILED_EVENT = "transcode.failed"

# How often a running copy's progress is written to the task row (the
# durable surface the Transcoder page reads) and published over WS.
PROGRESS_INTERVAL_SECONDS = 2.0


class _CopyProgress:
    """Bytes copied so far; written by the worker thread only.

    `sizer` gives the total on the first copied bytes: a same-filesystem
    move is a rename that copies nothing, so it never walks the tree."""

    def __init__(self, sizer: Callable[[], int] | None = None) -> None:
        self.total = 0
        self.done = 0
        self._sizer = sizer

    def add(self, n: int) -> None:
        if self._sizer is not None:
            self.total = self._sizer()
            self._sizer = None
        self.done += n


def request_cancel(task_id: str) -> bool:
    """Stop an in-flight in-process move. False when none is running."""
    event = _cancel_events.get(task_id)
    if event is None:
        return False
    event.set()
    return True


def passthrough_source(track: Track, stage: TrackStage | None) -> Path:
    """What a passthrough moves into media: the staged copy when its stage is STAGED and the file exists,
    otherwise the raw output (a track the stager never reached, or whose copy has gone)."""
    if stage is not None and stage.status == StageStatus.STAGED and Path(stage.dest_path).exists():
        return Path(stage.dest_path)
    return Path(track.output_path or "")


def _remove_raw(raw: Path) -> None:
    """Delete the raw file the staged move left behind (a folder is never staged); a failure is logged, never
    raised."""
    try:
        raw.unlink(missing_ok=True)
    except OSError as exc:
        logger.warning("raw source not removed path=%s: %s", raw, exc)


class _PassthroughRun:
    """One passthrough task's in-process run, from the claim to its terminal state."""

    # `run` sets these while claiming; they come from the re-selected row.
    _application: SessionApplication | None
    _job_id: str | None
    _source_track_id: str
    _session_application_id: str
    _track: Track | None
    _track_output_path: str | None
    _task_output_path: str | None
    _stage: TrackStage | None
    # The raw file to delete once the DONE commit holds, set when the staged copy is what moves.
    _raw_to_remove: Path | None = None

    def __init__(self, db: AsyncSession, task: TranscodeTask, hub: "WSHub", settings: Settings) -> None:
        self._db = db
        self._task = task
        self._hub = hub
        self._settings = settings
        self._task_id = task.id

    async def run(self) -> bool | None:
        """Run the task; see `execute_passthrough_task`."""
        current = await self._lock_if_claimable()
        if current is None:
            return None
        self._task = current

        await self._load_application()
        self._source_track_id = self._task.source_track_id
        self._session_application_id = self._task.session_application_id
        with with_log_context(
            job_id=self._job_id, track_id=self._source_track_id, session_application_id=self._session_application_id
        ):
            await self._load_track()
            await self._load_stage()
            self._task_output_path = self._task.output_path

            await self._write_claim()
            # Same claim-time side effects as the container path's
            # POST /tasks/{id}/claim: flip the application QUEUED -> RUNNING
            # (session.started) and announce the task (task.started), so the
            # transcodes UI and the session rollup see an identical lifecycle.
            await self._start_application()
            await self._announce_task_started()
            # Commit the claim before the (possibly slow, cross-mount) file
            # move so the tick's FOR UPDATE row locks aren't held across
            # blocking I/O (see docstring).
            await self._db.commit()
            await log_safely(_STARTED_EVENT, announce_started(self._db, self._task))

            size, error = await self._move_or_reject()

            return await self._finish(size, error)

    async def _lock_if_claimable(self) -> TranscodeTask | None:
        """Re-select the task row locked; None when it is gone or no longer QUEUED."""
        # `populate_existing=True` is required in addition to `with_for_update()`:
        # if `task` (or another reference to the same row) is already in this
        # session's identity map and ISN'T expired, a plain re-select would
        # silently return the cached, possibly-stale object without overwriting
        # its attributes from this query's result -- exactly the gap that let a
        # concurrent writer's committed status change go unnoticed.
        current = (
            await self._db.execute(
                select(TranscodeTask)
                .where(col(TranscodeTask.id) == self._task_id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        ).scalar_one_or_none()
        if current is None or current.status != TranscodeTaskStatus.QUEUED:
            logger.debug(
                "passthrough task_id=%s no longer claimable (gone or status changed); skipping",
                self._task_id,
            )
            return None
        return current

    async def _load_application(self) -> None:
        """Load the task's session application and its job id."""
        self._application = (
            await self._db.execute(
                select(SessionApplication).where(col(SessionApplication.id) == self._task.session_application_id)
            )
        ).scalar_one_or_none()
        self._job_id = self._application.job_id if self._application is not None else None

    async def _load_track(self) -> None:
        """Load the source track and its output path."""
        self._track = (
            await self._db.execute(select(Track).where(col(Track.id) == self._source_track_id))
        ).scalar_one_or_none()
        self._track_output_path = self._track.output_path if self._track is not None else None

    async def _load_stage(self) -> None:
        """Load the track's stage, unless another unfinished task still reads it: the move would consume that copy."""
        stage = await stage_for_track(self._db, self._source_track_id)
        if stage is not None and await has_other_unfinished_task(self._db, self._source_track_id, self._task_id):
            stage = None
        self._stage = stage

    async def _write_claim(self) -> None:
        """Stamp the claim fields on the task and flush."""
        self._task.status = TranscodeTaskStatus.IN_PROGRESS
        self._task.claimed_by = IN_PROCESS_CLAIMANT
        self._task.claim_heartbeat_at = self._task.started_at = datetime.now(UTC)
        self._task.attempts = (self._task.attempts or 0) + 1
        self._task.progress_pct = 0
        await self._db.flush()

    async def _start_application(self) -> None:
        """Flip a QUEUED application to RUNNING and emit session.started."""
        if self._application is not None and self._application.status == SessionApplicationStatus.QUEUED:
            self._application.status = SessionApplicationStatus.RUNNING
            await self._db.flush()
            await self._hub.emit(
                topic=TRANSCODE_EVENTS_TOPIC,
                event_type="session.started",
                payload={
                    "session_application_id": self._application.id,
                    "session_id": self._application.session_id,
                    "job_id": self._application.job_id,
                },
                job_id=self._job_id,
                session=self._db,
            )

    async def _announce_task_started(self) -> None:
        """Emit task.started for the claimed task."""
        await self._hub.emit(
            topic=TRANSCODE_EVENTS_TOPIC,
            event_type="task.started",
            payload={
                "task_id": self._task_id,
                "session_application_id": self._session_application_id,
                "claimed_by": self._task.claimed_by,
                "attempts": self._task.attempts,
            },
            job_id=self._job_id,
            track_id=self._source_track_id,
            session=self._db,
        )

    async def _move_or_reject(self) -> tuple[int | None, str | None]:
        """Move the file, or reject a task with no source or output path; returns (size, error)."""
        track = self._track
        if track is None or not self._track_output_path:
            return None, "source track has no output_path on disk; rip not complete or raw deleted"
        if not self._task_output_path:
            return None, "task has no output_path"
        try:
            final = safe_join(Path(self._settings.MEDIA_ROOT), self._task_output_path)
        except ValueError as exc:
            return None, str(exc)
        source = passthrough_source(track, self._stage)
        if source != Path(self._track_output_path):
            self._raw_to_remove = Path(self._track_output_path)
        return await self._move(track, source, final)

    async def _move(self, track: Track, source: Path, final: Path) -> tuple[int | None, str | None]:
        """Move `source` to `final` in a worker thread with progress publishing; returns (size, error)."""
        error: str | None = None
        size: int | None = None
        is_folder = track.kind == TrackKind.DISC_BACKUP
        cancel = _cancel_events[self._task_id] = threading.Event()
        progress = _CopyProgress(sizer=(lambda: tree_size(source)) if is_folder else None)
        stop_publisher = asyncio.Event()
        publisher = asyncio.ensure_future(
            _publish_progress(
                self._db,
                self._hub,
                self._task_id,
                self._job_id,
                self._source_track_id,
                progress,
                stop_publisher,
                report=self._report_progress,
            )
        )
        try:
            # Move and chown together in the worker thread: a backup
            # tree's chown walks every file, too much for the event loop.
            size = await asyncio.to_thread(_move_and_chown, source, final, self._settings, is_folder, cancel, progress)
        except CopyCancelled:
            error = "cancelled"
            logger.info("passthrough task_id=%s cancelled mid-copy; source kept", self._task_id)
        except OSError as exc:
            error = f"{type(exc).__name__}: {exc}"[:300]
        finally:
            _cancel_events.pop(self._task_id, None)
            await self._stop_publisher(publisher, stop_publisher)
        return size, error

    async def _report_progress(self, previous_pct: int, current_pct: int) -> None:
        """Log the quarter a copy's progress write crossed, if any."""
        await log_safely(_PROGRESS_EVENT, announce_progress(self._db, self._task, previous_pct, current_pct))

    async def _stop_publisher(self, publisher: asyncio.Future[None], stop: asyncio.Event) -> None:
        """Stop the progress publisher and wait for it, logging rather than raising its failure."""
        # Stop the publisher before this coroutine uses `db` again. It
        # checks the event between writes, so a commit is never cut
        # off part way; and nothing it raises replaces the move's result.
        stop.set()
        try:
            await publisher
        except Exception:
            logger.exception("passthrough progress publisher failed task_id=%s", self._task_id)

    async def _finish(self, size: int | None, error: str | None) -> bool:
        """Write the terminal state and its events, commit, and return whether the task succeeded. A failure
        `cancel_running` caused is recorded without events or a settle (`task_cancel.cancel_requested`)."""
        fresh_task = await self._refetch_task()
        await self._reload_application()
        if fresh_task is None:
            logger.info("passthrough task_id=%s deleted mid-move; skipping terminal update", self._task_id)
            return error is None
        if fresh_task.status != TranscodeTaskStatus.IN_PROGRESS or fresh_task.claimed_by != IN_PROCESS_CLAIMANT:
            # The stale sweep requeued or failed the row while the copy ran (or
            # another claimant holds it now): its state and events stand.
            logger.warning(
                "passthrough task_id=%s no longer claimed after its move (status=%s); leaving the row as it is",
                self._task_id,
                fresh_task.status,
            )
            return False

        # The last progress the copy wrote, before the terminal state sets 100.
        previous_pct = fresh_task.progress_pct
        event_type, payload_extra = await self._record_terminal(fresh_task, size, error)
        if error is not None and cancel_requested(self._task_id):
            # Stopped by cancel_running, whose delete settles and announces the application; the source stays.
            await self._db.commit()
            logger.info(
                "passthrough task_id=%s stopped by its cancel; the cancel settles its application", self._task_id
            )
            return False
        await self._announce_terminal(event_type, payload_extra)
        outcome = await self._settle_application()
        restaged = await self._keep_raw_for_late_reader(error)
        released = await release_if_settled(self._db, self._source_track_id)
        # Commit the terminal state (+ any aggregate transition) as its own
        # transaction, separate from the claim commit above.
        await self._db.commit()
        if restaged:
            wake_active_stager()
        await self._log_terminal(fresh_task, size, error, previous_pct)
        await self._run_settle_hooks(outcome)
        unlink_staged_copies(released)
        if error is None and self._raw_to_remove is not None:
            # The staged copy was what moved, so the raw original goes too, once the DONE commit holds.
            await asyncio.to_thread(_remove_raw, self._raw_to_remove)
        return error is None

    async def _keep_raw_for_late_reader(self, error: str | None) -> bool:
        """When a task for the track appeared during the move, keep raw and send the consumed stage back to
        PENDING (announced as `stage.restarted`), so that task gets a fresh copy; returns whether it did, so
        the caller wakes the stager after the commit. Joins the caller's transaction."""
        stage = self._stage
        if error is not None or self._raw_to_remove is None or stage is None:
            return False
        if not await has_other_unfinished_task(self._db, self._source_track_id, self._task_id):
            return False
        self._raw_to_remove = None
        stage.status = StageStatus.PENDING
        stage.bytes_durable = 0
        stage.linked = None
        stage.staged_at = None
        await self._db.flush()
        await emit_stage_event(self._hub, self._db, "stage.restarted", stage)
        return True

    async def _settle_application(self) -> AggregateOutcome | None:
        """Recompute the task's application from its tasks; None when the application row is gone."""
        if self._application is None:
            return None
        from arm_backend.transcode_apply import (  # noqa: PLC0415 - matches dispatcher's lazy import
            settle_session_application,
        )

        return await settle_session_application(self._db, self._hub, self._application)

    async def _run_settle_hooks(self, outcome: AggregateOutcome | None) -> None:
        """After the task's own line: log the committed settle's `session.completed`,
        then run the raw cleanup it may call for."""
        if outcome is None or self._application is None:
            return
        from arm_backend.transcode_apply import log_session_settled  # noqa: PLC0415 - matches the settle import

        await log_session_settled(self._db, self._application, outcome)
        await remove_raw_when_session_settled(self._db, self._application, outcome)

    async def _log_terminal(self, task: TranscodeTask, size: int | None, error: str | None, previous_pct: int) -> None:
        """Log the committed terminal state: the last progress quarter and `transcode.completed`, or
        `transcode.failed`. The copy's progress writes cap at 99 %, so completion reports the 100 % mark."""
        if error is None:
            await log_safely(_PROGRESS_EVENT, announce_progress(self._db, task, previous_pct, 100))
            await log_safely(_COMPLETED_EVENT, announce_completed(self._db, task, self._task_output_path or "", size))
        else:
            await log_safely(_FAILED_EVENT, announce_failed(self._db, task, error))

    async def _refetch_task(self) -> TranscodeTask | None:
        """Re-select the task row, None when a concurrent cancel deleted it."""
        # Re-fetch: cancel_running (a different session) may have deleted
        # this row while the move was in flight. `populate_existing=True`
        # for the same reason as the claim re-select above -- force a
        # refresh from the current row rather than silently reusing
        # whatever this identity-mapped object already had cached.
        #
        # Locked (`FOR UPDATE`), and the lock is held until `_finish` commits:
        # the stale sweep's UPDATE takes the same row lock, so a sweep still in
        # flight makes this select wait and then see its result, and one that
        # starts afterwards waits for the terminal commit. The ownership check
        # and the terminal write therefore cannot straddle a sweep's commit.
        return (
            await self._db.execute(
                select(TranscodeTask)
                .where(col(TranscodeTask.id) == self._task_id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        ).scalar_one_or_none()

    async def _reload_application(self) -> None:
        """Reload the session application after the move, when there is one."""
        if self._application is not None:
            # The progress publisher committed (or rolled back) on this
            # session while the move ran; reload before the aggregate reads it.
            self._application = (
                await self._db.execute(
                    select(SessionApplication)
                    .where(col(SessionApplication.id) == self._session_application_id)
                    .execution_options(populate_existing=True)
                )
            ).scalar_one_or_none()

    async def _record_terminal(
        self, fresh_task: TranscodeTask, size: int | None, error: str | None
    ) -> tuple[str, dict[str, Any]]:
        """Mark the task DONE or FAILED and flush; returns the event type and its extra payload."""
        if error is None:
            fresh_task.status = TranscodeTaskStatus.DONE
            fresh_task.progress_pct = 100
            fresh_task.last_error = None
            event_type, payload_extra = (
                "task.completed",
                {"output_path": self._task_output_path, "size_bytes": size},
            )
            logger.debug("passthrough complete task_id=%s output=%s", self._task_id, self._task_output_path)
        else:
            fresh_task.status = TranscodeTaskStatus.FAILED
            fresh_task.last_error = error
            event_type, payload_extra = "task.failed", {"last_error": error}
            logger.debug("passthrough failed task_id=%s: %s", self._task_id, error)
        await self._db.flush()
        return event_type, payload_extra

    async def _announce_terminal(self, event_type: str, payload_extra: dict[str, Any]) -> None:
        """Emit the task's terminal event."""
        await self._hub.emit(
            topic=TRANSCODE_EVENTS_TOPIC,
            event_type=event_type,
            payload={
                "task_id": self._task_id,
                "session_application_id": self._session_application_id,
                **payload_extra,
            },
            job_id=self._job_id,
            track_id=self._source_track_id,
            session=self._db,
        )


async def execute_passthrough_task(
    db: AsyncSession, task: TranscodeTask, hub: "WSHub", settings: Settings
) -> bool | None:
    """Run one QUEUED passthrough task to completion in-process.

    Mirrors the container path's lifecycle exactly (claim fields,
    application QUEUED -> RUNNING, session.started / task.started /
    task.completed / task.failed WS events, application aggregation).
    Returns True on DONE, False on FAILED, or None if the task could not be
    claimed at all (see below), not an error, just a lost race.

    Commits internally at two points instead of leaving the commit to the
    caller: once right after the claim (before the move), and once after
    the terminal state + events are written. The dispatcher tick's
    `SELECT ... FOR UPDATE SKIP LOCKED` holds row locks on every queued row
    it fetched; under the shipped compose layout /raw and /media are
    separate bind mounts, so the "move" is actually a full cross-mount copy
    (`os.rename` fails EXDEV, `transcode_none` falls back to copy+unlink),
    slow enough that holding those locks (and a long-open transaction) across
    it would stall a freshly spawned encode container's `/claim` call past
    its HTTP timeout. Committing the claim first ends that locking
    transaction before any blocking I/O runs.

    Because the tick's initial select may have grabbed this row minutes
    earlier (an earlier task's move can run long) and ANY earlier
    passthrough task's claim commit releases every lock that transaction
    held (COMMIT is transaction-scoped, not row-scoped), not just its
    own row's; a concurrent writer (`DELETE /api/transcodes/{id}`, an
    `overwrite` eviction, a job-delete cascade) can remove or repurpose
    this row before we get to it. Re-select it by id, locked, and bail out
    cleanly if it's gone or no longer QUEUED instead of attempting a claim
    UPDATE against a row that isn't there (which raises
    `sqlalchemy.orm.exc.StaleDataError`).

    Because the claim is durably committed before the move, the row can
    also be deleted out from under this function by a concurrent
    `cancel_running` while the copy itself is in flight. Before writing the
    terminal state we re-fetch the row by id again; if it's gone, we log and
    return cleanly instead of resurrecting a cancelled task.
    """
    return await _PassthroughRun(db, task, hub, settings).run()


async def _write_progress(db: AsyncSession, task_id: str, values: dict[str, int]) -> bool:
    """Heartbeat the task row, with `values` (its progress) when given. False when the write failed."""
    try:
        await db.execute(
            update(TranscodeTask)
            .where(col(TranscodeTask.id) == task_id, col(TranscodeTask.status) == TranscodeTaskStatus.IN_PROGRESS)
            .values(claim_heartbeat_at=datetime.now(UTC), **values)
        )
        await db.commit()
    except Exception as exc:
        # Telemetry only: the copy carries on, and the next interval writes again.
        # The rollback expires the caller's objects, which it reloads after the move.
        logger.warning("passthrough progress write failed task_id=%s: %s; retrying next interval", task_id, exc)
        await db.rollback()
        return False
    return True


async def _wait_interval(stop: asyncio.Event) -> bool:
    """Wait one progress interval; True when `stop` ended the wait."""
    with contextlib.suppress(TimeoutError):
        await asyncio.wait_for(stop.wait(), PROGRESS_INTERVAL_SECONDS)
    return stop.is_set()


def _copy_pct(progress: _CopyProgress) -> int | None:
    """The copy's percentage so far, capped at 99; None while the total is unknown."""
    return min(99, progress.done * 100 // progress.total) if progress.total > 0 else None


def _eta_seconds(progress: _CopyProgress, started: float) -> int | None:
    """Seconds the copy has left at the rate so far; None when nothing has been copied yet."""
    rate = progress.done / max(time.monotonic() - started, 1e-6)
    return int((progress.total - progress.done) / rate) if rate > 0 else None


async def _emit_progress(
    hub: "WSHub", task_id: str, job_id: str | None, track_id: str | None, pct: int, eta: int | None
) -> None:
    """Publish `transcode.progress.{task_id}`; a publish failure is logged, never raised."""
    try:
        await hub.emit(
            topic=transcode_progress_topic(task_id),
            event_type=_PROGRESS_EVENT,
            payload={"task_id": task_id, "progress_pct": pct, "eta_seconds": eta, "current_pass": None},
            persist=False,
            job_id=job_id,
            track_id=track_id,
        )
    except Exception as exc:
        logger.warning("passthrough progress publish failed task_id=%s: %s", task_id, exc)


async def _report_safely(
    report: Callable[[int, int], Awaitable[None]], task_id: str, previous: int, current: int
) -> None:
    """Hand a written percentage to `report`; a failure is logged, never raised, so the heartbeat goes on."""
    try:
        await report(previous, current)
    except Exception as exc:
        logger.warning("passthrough progress report failed task_id=%s: %s", task_id, exc)


async def _publish_progress(
    db: AsyncSession,
    hub: "WSHub",
    task_id: str,
    job_id: str | None,
    track_id: str | None,
    progress: _CopyProgress,
    stop: asyncio.Event,
    *,
    report: Callable[[int, int], Awaitable[None]],
) -> None:
    """While a copy runs, until `stop` is set, heartbeat the row every interval and write `progress_pct` to it, hand each written
    percentage and the one before it to `report`, and publish `transcode.progress.{task_id}`, as a
    container transcoder does. A failed write is retried at the next interval, so the heartbeat
    outlasts a transient database error.

    A Core UPDATE rather than an ORM write: `cancel_running` may delete the
    row at any moment, and an UPDATE of a missing row is a no-op where an
    ORM flush would raise and force a rollback."""
    started = time.monotonic()
    last_pct = -1
    while not await _wait_interval(stop):
        pct = _copy_pct(progress)
        if pct is None or pct == last_pct:
            # No new percentage: the heartbeat alone shows the move is alive
            # (a slow copy can sit on one percent longer than the stale threshold).
            await _write_progress(db, task_id, {})
            continue
        if not await _write_progress(db, task_id, {"progress_pct": pct}):
            continue
        previous_pct, last_pct = last_pct, pct
        await _report_safely(report, task_id, previous_pct, pct)
        await _emit_progress(hub, task_id, job_id, track_id, pct, _eta_seconds(progress, started))


def _move_and_chown(
    source: Path,
    final: Path,
    settings: Settings,
    is_folder: bool,
    cancel: threading.Event,
    progress: _CopyProgress,
) -> int:
    """Move a file or a folder and return its size, then chown."""
    if is_folder:
        size = move_tree(source, final, cancel=cancel, on_bytes=progress.add)
    else:
        progress.total = source.stat().st_size
        size = transcode_none(source, final, cancel=cancel, on_bytes=progress.add).size
    if settings.ARM_TRANSCODE_PUID:
        _best_effort_chown(final, settings, tree=is_folder)
    return size


def _best_effort_chown(final: Path, settings: Settings, *, tree: bool = False) -> None:
    try:
        uid = int(settings.ARM_TRANSCODE_PUID)
        gid = int(settings.ARM_TRANSCODE_PGID) if settings.ARM_TRANSCODE_PGID else -1
        paths = [final, *final.rglob("*")] if tree else [final]
        for path in paths:
            os.chown(path, uid, gid)
    except (OSError, ValueError) as exc:
        logger.debug("post-move chown skipped: %s", exc)
