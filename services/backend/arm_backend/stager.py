"""The stager: copies ripped tracks from /raw into staging, up to `config.max_parallel_stages` at once.

A `TrackStager` worker runs in the backend. It claims PENDING `track_stages`
rows whose tracks finished ripping, places each file (a hard link when raw and
staging share a mount, else a resumable checkpointed copy whose size and the
source's stamp are checked before the rename), and commits STAGED. Every disk
write is behind a checkpoint the database has seen, so a crash resumes instead
of restarting.

Layout, top to bottom: pure decisions, the claim, the blocking placement, the
progress publisher, one run (`_StageRun`), the worker loop, the startup sweep.
"""

from __future__ import annotations

import asyncio
import contextlib
import functools
import logging
import threading
import time
from collections import deque
from collections.abc import AsyncIterator, Callable, Collection, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING, Any

from sqlalchemy import ColumnElement, case, delete, func, update
from sqlalchemy.orm import aliased
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from arm_backend.config import Settings, staging_root
from arm_backend.job_files import remove_staging_dir
from arm_backend.staging import emit_stage_event, staged_path_for_source
from arm_backend.transcode_queue import max_parallel_stages
from arm_common import Job, StageStatus, Track, TrackStage, TrackStatus
from arm_common.fileops import (
    INPROGRESS_SUFFIX,
    CancelFlag,
    CopyCancelled,
    LinkUnavailable,
    PlaceResult,
    SourceChanged,
    SourceStamp,
    copy_file_resumable,
    inprogress_path,
    is_link_of,
    is_placed,
    place_by_link,
)
from arm_common.ulid import is_valid_id

if TYPE_CHECKING:
    from arm_backend.ws.hub import WSHub

logger = logging.getLogger("arm_backend.stager")

# How long an idle worker waits for a wake before it looks for work again.
IDLE_POLL_SECONDS = 5.0
# How often a running copy's progress is published and its stall checked.
PROGRESS_INTERVAL_SECONDS = 2.0
# Transfer speed and ETA are averaged over this span so a sync pause between ticks doesn't blank them.
RATE_WINDOW_SECONDS = 10.0
# How long `cancel_job` waits for a copy to stop at its next chunk boundary.
CANCEL_WAIT_SECONDS = 10.0
SOURCE_MISSING = "raw source missing"
SOURCE_OUTSIDE_RAW = "raw source outside the job's raw folder"
STAGE_FAILED = "stage.failed"
_ERROR_CHARS = 300

DbFactory = Callable[[], AsyncSession]


# --- Pure decisions ---------------------------------------------------------------------------


def is_stalled(last_advance: float, now: float, threshold: float) -> bool:
    """True when no byte has moved for more than `threshold` seconds."""
    return now - last_advance > threshold


def status_after_failure(attempts: int, max_attempts: int) -> StageStatus:
    """Where a stage goes after an attempt failed: another try while attempts remain, else FAILED."""
    return StageStatus.PENDING if attempts < max_attempts else StageStatus.FAILED


def transfer_rate(delta_bytes: int, delta_seconds: float) -> float:
    """Bytes per second over an interval; 0 for an empty interval."""
    return delta_bytes / delta_seconds if delta_seconds > 0 else 0.0


def eta_seconds(done: int, total: int, rate: float) -> int | None:
    """Seconds left at `rate`; None when nothing is moving."""
    return int((total - done) / rate) if rate > 0 else None


class _RateWindow:
    """Bytes per second over the recent `RATE_WINDOW_SECONDS` of (time, bytes done) samples."""

    def __init__(self, now: float, done: int) -> None:
        self._samples: deque[tuple[float, int]] = deque([(now, done)])

    def add(self, now: float, done: int) -> float:
        self._samples.append((now, done))
        while self._samples[0][0] < now - RATE_WINDOW_SECONDS:
            self._samples.popleft()
        start_time, start_done = self._samples[0]
        return transfer_rate(done - start_done, now - start_time)


def refund_attempt(attempts: int) -> int:
    """An attempt that doesn't count (shutdown cut it short; the copy resumes from its checkpoint)."""
    return max(attempts - 1, 0)


def error_text(exc: BaseException) -> str:
    """`last_error` text for an exception."""
    return f"{type(exc).__name__}: {exc}"[:_ERROR_CHARS]


# --- Claim --------------------------------------------------------------------------------------


def stage_claim_order() -> list[ColumnElement[Any]]:
    """`ORDER BY` terms for claiming: jobs by their earliest stage row (stages already done included), the job
    id so two jobs with the same earliest row stay apart, then within a job resumes first, then disc order."""
    sibling = aliased(TrackStage)
    job_first_created = (
        select(func.min(col(sibling.created_at))).where(col(sibling.job_id) == col(TrackStage.job_id)).scalar_subquery()
    )
    return [
        job_first_created,
        col(TrackStage.job_id).asc(),
        case((col(TrackStage.bytes_durable) > 0, 0), else_=1),
        col(Track.index).asc(),
        col(TrackStage.id).asc(),
    ]


async def claim_next_stage(
    db: AsyncSession, hub: WSHub, *, exclude: Collection[str] = (), exclude_tracks: Collection[str] = ()
) -> str | None:
    """Claim the next PENDING stage (see `stage_claim_order`) whose track finished ripping and is not disabled,
    and which neither `exclude` (stage ids) nor `exclude_tracks` names; commits. Returns its id, or None."""
    stage = (
        await db.execute(
            select(TrackStage)
            .join(Track, col(Track.id) == col(TrackStage.track_id))
            .where(
                col(TrackStage.status) == StageStatus.PENDING,
                col(Track.status) == TrackStatus.DONE,
                col(Track.excluded).is_(False),
                col(TrackStage.id).not_in(list(exclude)),
                col(TrackStage.track_id).not_in(list(exclude_tracks)),
            )
            .order_by(*stage_claim_order())
            .limit(1)
            .with_for_update(skip_locked=True, of=TrackStage)
        )
    ).scalar_one_or_none()
    if stage is None:
        return None
    stage.status = StageStatus.COPYING
    stage.attempts = (stage.attempts or 0) + 1
    stage.heartbeat_at = datetime.now(UTC)
    stage.last_error = None
    stage_id = stage.id
    await emit_stage_event(hub, db, "stage.started", stage)
    await db.commit()
    return stage_id


# --- Blocking placement (worker thread) -------------------------------------------------------


class _StageProgress:
    """Bytes placed so far. The worker thread writes it; the publisher reads it."""

    def __init__(self, total: int, clock: Callable[[], float]) -> None:
        self.total = total
        self.done = 0
        self.linked: bool | None = None  # unknown until the link attempt is over
        self._clock = clock
        self.last_advance = clock()

    def add(self, n: int) -> None:
        self.done += n
        self.last_advance = self._clock()


@dataclass(frozen=True)
class _Plan:
    """Everything the blocking placement and the publisher need, read from the claimed row."""

    stage_id: str
    track_id: str
    job_id: str
    source: Path
    dest: Path
    stamp: SourceStamp
    resume_from: int
    attempts: int  # the claim this run is: a live sample belongs to one attempt


def _current_stamp(path: Path) -> SourceStamp | None:
    """The file's stamp, or None when it can't be read."""
    try:
        return SourceStamp.of(path)
    except OSError:
        return None


def _row_stamp(stage: TrackStage) -> SourceStamp | None:
    """The stamp recorded on the row, or None before the first run."""
    if stage.source_size is None or stage.source_mtime_ns is None:
        return None
    return SourceStamp(size=stage.source_size, mtime_ns=stage.source_mtime_ns)


def _file_size(path: Path) -> int | None:
    try:
        return path.stat().st_size
    except OSError:
        return None


def _adopt_placed(source: Path, dest: Path, stamp: SourceStamp) -> PlaceResult:
    """A finished placement whose commit was lost: confirm raw is still the stamped source and report it."""
    if SourceStamp.of(source) != stamp:
        raise SourceChanged(f"source changed since it was stamped: {source}")
    return PlaceResult(size=dest.stat().st_size, linked=source.samefile(dest))


def _has_partial_copy(plan: _Plan) -> bool:
    """A checkpointed temp file that holds copied bytes; a link of raw left under the temp name does not."""
    temp = inprogress_path(plan.dest)
    return plan.resume_from > 0 and temp.exists() and not is_link_of(temp, plan.source)


def place_staged(
    plan: _Plan,
    cancel: CancelFlag,
    progress: _StageProgress,
    on_checkpoint: Callable[[int], None],
) -> PlaceResult:
    """Put the source at the destination: adopt a finished placement, else link, else copy.

    A checkpointed temp file means an earlier run already found the link refused, so the copy resumes
    straight away (a link attempt would delete the temp file first). The stager never renames, because
    raw must survive for a re-stage."""
    if plan.resume_from == 0 and is_placed(plan.stamp, plan.dest):
        return _adopt_placed(plan.source, plan.dest, plan.stamp)
    if not _has_partial_copy(plan):
        linked = _try_link(plan, progress)
        if linked is not None:
            return linked
    progress.linked = False
    return copy_file_resumable(
        plan.source,
        plan.dest,
        resume_from=plan.resume_from,
        expect=plan.stamp,
        cancel=cancel,
        on_bytes=progress.add,
        on_checkpoint=on_checkpoint,
    )


def _try_link(plan: _Plan, progress: _StageProgress) -> PlaceResult | None:
    """Hard-link the source into place; None when the link is refused."""
    try:
        result = place_by_link(plan.source, plan.dest, keep_source=True, expect=plan.stamp)
    except LinkUnavailable:
        return None
    progress.linked = True
    return result


def _start_daemon(name: str, fn: Callable[..., PlaceResult], *args: Any) -> asyncio.Future[PlaceResult]:
    """Run `fn(*args)` on a new daemon thread; the returned future gets its result or exception.

    Unlike `asyncio.to_thread`, the process never waits for this thread on exit, and a result that
    arrives after the loop closed is dropped."""
    loop = asyncio.get_running_loop()
    future: asyncio.Future[PlaceResult] = loop.create_future()

    def deliver(outcome: PlaceResult | Exception) -> None:
        if future.done():
            return
        if isinstance(outcome, Exception):
            future.set_exception(outcome)
        else:
            future.set_result(outcome)

    def target() -> None:
        outcome: PlaceResult | Exception
        try:
            outcome = fn(*args)
        except Exception as exc:
            outcome = exc
        with contextlib.suppress(RuntimeError):  # the loop is gone
            loop.call_soon_threadsafe(deliver, outcome)

    threading.Thread(target=target, name=name, daemon=True).start()
    # A result nobody awaits (the run gave up on the thread) is retrieved here, not reported as lost.
    future.add_done_callback(lambda f: f.cancelled() or f.exception())
    return future


def _remove_staged_files(dest: Path) -> None:
    """Delete a destination and its temp file."""
    inprogress_path(dest).unlink(missing_ok=True)
    dest.unlink(missing_ok=True)


# --- Progress publisher -----------------------------------------------------------------------


class _ProgressPublisher:
    """While a copy runs: move `heartbeat_at` when bytes advance, publish progress, call a stall."""

    def __init__(self, run: _StageRun, progress: _StageProgress) -> None:
        self._run = run
        self._progress = progress
        self._last_done = progress.done
        self._rates = _RateWindow(run.clock(), progress.done)

    async def run(self, stop: asyncio.Event) -> None:
        """Tick every `PROGRESS_INTERVAL_SECONDS` until `stop` is set."""
        while True:
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), PROGRESS_INTERVAL_SECONDS)
            if stop.is_set():
                return
            try:
                await self._tick()
            except Exception as exc:
                # Telemetry and the stall watch only: the copy carries on.
                logger.warning("stage progress tick failed stage_id=%s: %s", self._run.plan.stage_id, exc)

    async def _tick(self) -> None:
        now = self._run.clock()
        done = self._progress.done
        if done != self._last_done:
            await self._run.write_heartbeat()
        elif not self._run.stalled and is_stalled(
            self._progress.last_advance, now, self._run.settings.ARM_STAGE_STALL_SECONDS
        ):
            await self._run.mark_stalled(now - self._progress.last_advance)
        rate = self._rates.add(now, done)
        self._last_done = done
        await self._emit(done, rate)

    async def _emit(self, done: int, rate: float) -> None:
        plan = self._run.plan
        await self._run.hub.emit(
            topic=f"staging.progress.{plan.track_id}",
            event_type="stage.progress",
            payload={
                "track_id": plan.track_id,
                "job_id": plan.job_id,
                "attempts": plan.attempts,
                "bytes_done": done,
                "bytes_total": self._progress.total,
                "rate_bps": rate,
                "eta_seconds": eta_seconds(done, self._progress.total, rate),
                "linked": self._progress.linked,
            },
            persist=False,
            job_id=plan.job_id,
            track_id=plan.track_id,
        )


# --- One run ----------------------------------------------------------------------------------


class _StageGone(Exception):
    """The stage row was deleted while the run held it (its job went away)."""


class _RunCancel:
    """The cancel one copy reads: set when its own run cancels it (a stall, its job going away) or
    when the stager shuts down, so stopping one copy never stops another."""

    def __init__(self, own: threading.Event, shutdown: threading.Event) -> None:
        self._own = own
        self._shutdown = shutdown

    def is_set(self) -> bool:
        return self._own.is_set() or self._shutdown.is_set()


class _StageRun:
    """One claimed stage, from placement to its terminal transition."""

    plan: _Plan

    def __init__(
        self,
        stage_id: str,
        settings: Settings,
        hub: WSHub,
        db_factory: DbFactory,
        shutdown: threading.Event,
        clock: Callable[[], float],
    ) -> None:
        self.stage_id = stage_id
        self.settings = settings
        self.hub = hub
        self.clock = clock
        # This run's own stop (a stall, its job going away); `copy_cancel` adds the stager's shutdown.
        self.cancel = threading.Event()
        self.copy_cancel = _RunCancel(self.cancel, shutdown)
        self.stalled_event = asyncio.Event()
        # Known once the row is read; `discarded` means the stage went away (its job was deleted or
        # abandoned, or its track was disabled).
        self.job_id: str | None = None
        self.track_id: str | None = None
        self.discarded = False
        # The placement of a copy thread this run gave up on after a stall, until that thread returns.
        self.left_behind: asyncio.Future[PlaceResult] | None = None
        self.finished = asyncio.Event()
        self._db_factory = db_factory

    async def run(self) -> None:
        """Place the file and write the outcome. A deleted row ends the run quietly."""
        try:
            plan = await self._prepare()
            if plan is not None:
                self.plan = plan
                await self._place()
        except _StageGone:
            logger.info("stage_id=%s deleted mid-run; nothing to record", self.stage_id)
        finally:
            self.finished.set()

    @property
    def stalled(self) -> bool:
        return self.stalled_event.is_set()

    def discard(self) -> None:
        """The stage is gone: stop the copy at its next chunk boundary and discard what it wrote."""
        self.discarded = True
        self.cancel.set()

    @contextlib.asynccontextmanager
    async def stage_txn(self) -> AsyncIterator[tuple[AsyncSession, TrackStage]]:
        """A fresh session with the stage row locked; commits when the block ends."""
        async with self._db_factory() as db:
            stage = (
                await db.execute(select(TrackStage).where(col(TrackStage.id) == self.stage_id).with_for_update())
            ).scalar_one_or_none()
            if stage is None:
                raise _StageGone
            yield db, stage
            await db.commit()

    # -- start --

    async def _prepare(self) -> _Plan | None:
        """Read the claimed row, stamping the source on a first run. None when the source is gone."""
        async with self.stage_txn() as (db, stage):
            self.job_id, self.track_id = stage.job_id, stage.track_id
            source = Path(stage.source_path)
            current = _current_stamp(source)
            if current is None:
                await self._fail(db, stage, SOURCE_MISSING)
                return None
            stamp = _row_stamp(stage)
            if stamp is None:
                stamp = current
                stage.source_size, stage.source_mtime_ns = stamp.size, stamp.mtime_ns
            return _Plan(
                stage_id=stage.id,
                track_id=stage.track_id,
                job_id=stage.job_id,
                source=source,
                dest=Path(stage.dest_path),
                stamp=stamp,
                resume_from=stage.bytes_durable,
                attempts=stage.attempts,
            )

    # -- the blocking part --

    def checkpoint_from_thread(self, loop: asyncio.AbstractEventLoop, offset: int) -> None:
        """Commit a durable offset from the copy thread, blocking the copy until it lands, so the
        database never runs ahead of the disk (the copier fsynced before calling). Refused once the
        copy is cancelled: a thread that was given up on must not move the checkpoint of a later run."""
        if self.copy_cancel.is_set():
            raise CopyCancelled(f"stage_id={self.stage_id} checkpoint after cancel")
        asyncio.run_coroutine_threadsafe(self._commit_checkpoint(offset), loop).result()

    async def _await_placement(self, placement: asyncio.Future[Any]) -> PlaceResult:
        """The placement's result, or `CopyCancelled` once the copy is marked stalled and its thread
        has not returned."""
        stalled: asyncio.Future[Any] = asyncio.ensure_future(self.stalled_event.wait())
        try:
            await asyncio.wait({placement, stalled}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            stalled.cancel()
        if placement.done():
            result: PlaceResult = placement.result()
            return result
        logger.warning("stage_id=%s copy thread is not returning after a stall; leaving it behind", self.stage_id)
        self.left_behind = placement
        raise CopyCancelled(str(self.plan.source))

    async def _place(self) -> None:
        """Run the placement in a thread beside the publisher, then settle the outcome.

        The thread is a daemon and the run waits for it only until it stalls: a copy stuck in a
        syscall on a dead mount cannot be interrupted, so the run settles the stall and moves on, and
        the process can still exit while that thread hangs."""
        progress = _StageProgress(self.plan.stamp.size, self.clock)
        stop = asyncio.Event()
        publisher = asyncio.ensure_future(_ProgressPublisher(self, progress).run(stop))
        loop = asyncio.get_running_loop()
        placement = _start_daemon(
            f"stage-{self.stage_id}",
            place_staged,
            self.plan,
            self.copy_cancel,
            progress,
            functools.partial(self.checkpoint_from_thread, loop),
        )
        outcome: PlaceResult | Exception
        try:
            outcome = await self._await_placement(placement)
        except Exception as exc:
            outcome = exc
        finally:
            await self._stop_publisher(publisher, stop)
        try:
            await self._settle(outcome)
        except _StageGone:
            # The row was released or dropped while the copy ran: nothing owns the placed file.
            await asyncio.to_thread(_remove_staged_files, self.plan.dest)
            raise

    async def _stop_publisher(self, publisher: asyncio.Future[None], stop: asyncio.Event) -> None:
        """Stop the publisher and wait for it, so nothing else writes the row while it is settled."""
        stop.set()
        try:
            await publisher
        except Exception:
            logger.exception("stage progress publisher failed stage_id=%s", self.stage_id)

    async def _settle(self, outcome: PlaceResult | Exception) -> None:
        """Pick the terminal transition for how the placement ended."""
        if self.discarded:
            await asyncio.to_thread(_remove_staged_files, self.plan.dest)
        elif self.stalled:
            await self._after_stall()
        elif isinstance(outcome, PlaceResult):
            await self._commit_staged(outcome)
        elif isinstance(outcome, SourceChanged):
            await self._reset_for_changed_source()
        elif isinstance(outcome, CopyCancelled):
            await self._requeue_after_shutdown()
        else:
            await self._retry_or_fail(outcome)

    # -- writes while the copy runs --

    async def _commit_checkpoint(self, offset: int) -> None:
        """Record a durable offset, only while the row is still COPYING."""
        async with self._db_factory() as db:
            await db.execute(
                update(TrackStage)
                .where(col(TrackStage.id) == self.stage_id, col(TrackStage.status) == StageStatus.COPYING)
                .values(bytes_durable=offset)
            )
            await db.commit()

    async def write_heartbeat(self) -> None:
        """Bytes advanced: stamp `heartbeat_at` (a Core UPDATE; the row may be gone)."""
        async with self._db_factory() as db:
            await db.execute(
                update(TrackStage)
                .where(col(TrackStage.id) == self.stage_id, col(TrackStage.status) == StageStatus.COPYING)
                .values(heartbeat_at=datetime.now(UTC))
            )
            await db.commit()

    async def mark_stalled(self, idle_seconds: float) -> None:
        """No bytes for too long: STALLED, announce it, and ask the copy to stop."""
        async with self.stage_txn() as (db, stage):
            stage.status = StageStatus.STALLED
            stage.last_error = f"no progress for {int(idle_seconds)} s"
            await emit_stage_event(self.hub, db, "stage.stalled", stage)
        self.cancel.set()
        self.stalled_event.set()

    # -- terminal transitions --

    async def _fail(self, db: AsyncSession, stage: TrackStage, reason: str) -> None:
        stage.status = StageStatus.FAILED
        stage.last_error = reason
        await emit_stage_event(self.hub, db, STAGE_FAILED, stage)

    async def _commit_staged(self, result: PlaceResult) -> None:
        """The file is placed at the stamped size: STAGED."""
        async with self.stage_txn() as (db, stage):
            stage.status = StageStatus.STAGED
            stage.staged_at = datetime.now(UTC)
            stage.linked = result.linked
            stage.bytes_durable = result.size
            stage.last_error = None
            await emit_stage_event(self.hub, db, "stage.completed", stage)

    async def _requeue_or_fail(self, db: AsyncSession, stage: TrackStage, error: str | None) -> None:
        """PENDING while attempts remain, else FAILED (announced)."""
        stage.status = status_after_failure(stage.attempts, self.settings.ARM_STAGE_MAX_ATTEMPTS)
        if error is not None:
            stage.last_error = error
        if stage.status == StageStatus.FAILED:
            await emit_stage_event(self.hub, db, STAGE_FAILED, stage)

    async def _after_stall(self) -> None:
        """The thread returned after a stall; whatever it did is discarded (STALLED never commits STAGED)."""
        async with self.stage_txn() as (db, stage):
            await self._requeue_or_fail(db, stage, None)

    async def _retry_or_fail(self, failure: Exception) -> None:
        """A read, write or database error: try again from the last checkpoint, or give up."""
        async with self.stage_txn() as (db, stage):
            await self._requeue_or_fail(db, stage, error_text(failure))

    async def _reset_for_changed_source(self) -> None:
        """A re-rip replaced the source: start over from 0. The attempt stays spent: this is a real restart,
        and an `attempts` change is what tells the UI a lower percent is a new copy."""
        await asyncio.to_thread(_remove_staged_files, self.plan.dest)
        async with self.stage_txn() as (db, stage):
            stage.status = StageStatus.PENDING
            stage.bytes_durable = 0
            stage.source_size = stage.source_mtime_ns = None
            stage.linked = None
            await emit_stage_event(self.hub, db, "stage.restarted", stage)

    async def _requeue_after_shutdown(self) -> None:
        """Shutdown stopped the copy at a chunk boundary: PENDING, keeping its last checkpoint."""
        async with self.stage_txn() as (_db, stage):
            stage.status = StageStatus.PENDING
            stage.attempts = refund_attempt(stage.attempts)


# --- The worker -------------------------------------------------------------------------------


class TrackStager:
    """Worker that stages ripped tracks in claim order, running up to `max_parallel_stages` copies at once."""

    def __init__(
        self,
        settings: Settings,
        hub: WSHub,
        db_factory: DbFactory,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._settings = settings
        self._hub = hub
        self._db_factory = db_factory
        self._clock = clock
        self._wake = asyncio.Event()
        self._stop = asyncio.Event()
        self._exited = asyncio.Event()
        self._running = False
        # Set once by `stop`: every copy reads it beside its own run's cancel.
        self._shutdown = threading.Event()
        self._runs: dict[str, _StageRun] = {}
        # The tasks running `_runs`, held so none is garbage-collected mid-copy.
        self._tasks: set[asyncio.Task[None]] = set()
        # Claimed stages whose run ended in an error before their outcome was written.
        self._unsettled: set[str] = set()
        # Runs whose copy thread was given up on after a stall and has not returned yet. That thread may still
        # write to, or rename, the temp file a new claim would resume, so their tracks are not claimed.
        self._left_behind: set[_StageRun] = set()

    def wake(self) -> None:
        """New work may be waiting."""
        self._wake.set()

    async def run(self) -> None:
        """Claim, copy, commit; wait for a wake or `IDLE_POLL_SECONDS` between passes. On stop, waits for the
        running copies to settle. Cancelled instead, it cancels the running copies' tasks and waits for them
        (their rows stay COPYING until the startup sweep requeues them)."""
        self._running = True
        try:
            while not self._stop.is_set():
                if not await self._work_once():
                    await self._idle()
            await asyncio.gather(*self._tasks)
        finally:
            await self._cancel_tasks()
            self._exited.set()

    async def _cancel_tasks(self) -> None:
        """Cancel the run tasks still going and wait for them; nothing after a clean stop."""
        tasks = list(self._tasks)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def stop(self) -> None:
        """Ask every running copy to stop at a chunk boundary and return once `run` has exited."""
        self._stop.set()
        self._shutdown.set()
        self._wake.set()
        if self._running:
            await self._exited.wait()

    async def _idle(self) -> None:
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(self._wake.wait(), IDLE_POLL_SECONDS)

    async def _work_once(self) -> bool:
        """Start a run for each free slot, then wait for a run to end, a wake or `IDLE_POLL_SECONDS`. False
        when no copy is running (or the pass failed).

        The bounded wait lets a raised `max_parallel_stages`, or a row queued without a wake, start a copy
        while a long one runs."""
        self._wake.clear()
        try:
            await self._requeue_unsettled()
            await self._fill_slots()
        except Exception:
            logger.exception("stager pass failed")
            return False
        if not self._runs:
            return False
        await self._idle()
        return True

    async def _fill_slots(self) -> None:
        """Claim while fewer than `max_parallel_stages` copies run. A lowered limit lets the running copies
        finish; no new one starts until the count is under it."""
        async with self._db_factory() as db:
            limit = await max_parallel_stages(db)
        while len(self._runs) < limit and not self._stop.is_set():
            stage_id = await self._claim()
            if stage_id is None:
                return
            self._start_run(stage_id)

    def _start_run(self, stage_id: str) -> None:
        run = _StageRun(stage_id, self._settings, self._hub, self._db_factory, self._shutdown, self._clock)
        self._runs[stage_id] = run
        task = asyncio.ensure_future(self._run_stage(run))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _run_stage(self, run: _StageRun) -> None:
        """Run one stage; an error before its outcome was written leaves it for `_requeue_unsettled`. When it
        ends, its slot frees and the worker wakes to fill it."""
        try:
            await run.run()
        except Exception:
            logger.exception("stage run failed stage_id=%s", run.stage_id)
            self._unsettled.add(run.stage_id)
        finally:
            self._hold_while_left_behind(run)
            self._runs.pop(run.stage_id, None)
            self.wake()

    def _hold_while_left_behind(self, run: _StageRun) -> None:
        """Keep the stage out of the claim until the copy thread its run gave up on returns."""
        thread = run.left_behind
        if thread is None:
            return
        self._left_behind.add(run)

        def returned(_placement: asyncio.Future[PlaceResult]) -> None:
            self._left_behind.discard(run)
            self.wake()

        thread.add_done_callback(returned)

    async def _requeue_unsettled(self) -> None:
        """Put stages whose run failed to record an outcome back in the queue (or fail them once their
        attempts are spent), so an error while writing a result never leaves a row COPYING until a restart.
        A row that still can't be written stays on the list for the next pass, and so does a stage that is
        running again."""
        for stage_id in sorted(self._unsettled - self._runs.keys()):
            try:
                await self._requeue_one(stage_id)
            except Exception as exc:
                logger.warning("stage_id=%s could not be requeued yet: %s", stage_id, exc)
                continue
            self._unsettled.discard(stage_id)

    async def _requeue_one(self, stage_id: str) -> None:
        async with self._db_factory() as db:
            stage = (
                await db.execute(select(TrackStage).where(col(TrackStage.id) == stage_id).with_for_update())
            ).scalar_one_or_none()
            if stage is not None and stage.status in (StageStatus.COPYING, StageStatus.STALLED):
                stage.status = status_after_failure(stage.attempts, self._settings.ARM_STAGE_MAX_ATTEMPTS)
                stage.last_error = stage.last_error or "the stager failed to record the outcome"
                if stage.status == StageStatus.FAILED:
                    await emit_stage_event(self._hub, db, STAGE_FAILED, stage)
            await db.commit()

    async def cancel_job(self, job_id: str, *, wait: float = CANCEL_WAIT_SECONDS) -> None:
        """Stop staging a job that is going away: drop its stage rows, then stop every copy of it.

        The rows go first, so nothing of the job can be claimed again and a claim already made finds
        its row gone. A copy in flight stops at a chunk boundary and removes its own files; this
        returns once they all have (or after `wait` seconds, logged), so the caller can remove the folder.
        Other jobs' copies carry on."""
        async with self._db_factory() as db:
            await db.execute(delete(TrackStage).where(col(TrackStage.job_id) == job_id))
            await db.commit()
        runs = self._discard_runs(lambda run: run.job_id == job_id)
        if not runs:
            return
        try:
            await asyncio.wait_for(asyncio.gather(*(run.finished.wait() for run in runs)), wait)
        except TimeoutError:
            logger.warning("stage copy for job_id=%s did not stop within %.1f s", job_id, wait)

    def cancel_track(self, track_id: str) -> None:
        """Stop the copy of a disabled track whose stage row was already deleted. It stops at a chunk
        boundary and removes its own files; other copies carry on."""
        self._discard_runs(lambda run: run.track_id == track_id)

    def _discard_runs(self, matches: Callable[[_StageRun], bool]) -> list[_StageRun]:
        """Discard every running copy `matches` picks; returns them."""
        runs = [run for run in self._runs.values() if matches(run)]
        for run in runs:
            run.discard()
        return runs

    async def _claim(self) -> str | None:
        # A stage whose run has not ended yet is never claimed again, even once its row is PENDING (a run
        # that gave up on its thread requeues the row before it ends), nor one whose thread was left behind.
        # Nor is a newer row of the same track (disabled, then enabled again): both write the same path.
        busy = [*self._runs.values(), *self._left_behind]
        async with self._db_factory() as db:
            return await claim_next_stage(
                db,
                self._hub,
                exclude=sorted(run.stage_id for run in busy),
                exclude_tracks=sorted(run.track_id for run in busy if run.track_id is not None),
            )


# The stager the running backend uses, so a fan-out can wake it (see `set_active_stager`).
_active_stager: TrackStager | None = None


def set_active_stager(stager: TrackStager | None) -> None:
    """Publish the running stager (or clear it)."""
    global _active_stager
    _active_stager = stager


async def cancel_job_staging(job_id: str) -> None:
    """Stop and forget the running stager's work for a job that is being deleted or abandoned."""
    if _active_stager is not None:
        await _active_stager.cancel_job(job_id)


def cancel_track_staging(track_id: str) -> None:
    """Stop the running stager's copy of a track that was disabled after its stage row was deleted.

    Synchronous, unlike `cancel_job_staging`: it runs once the delete committed and does not wait for
    the copy, which removes its own files."""
    if _active_stager is not None:
        _active_stager.cancel_track(track_id)


def ensure_staging_root(settings: Settings) -> None:
    """Create the staging folder before a transcoder or GPU probe binds it.

    Docker creates a missing bind source as root, and the stager could not write into that folder."""
    root = staging_root(settings)
    try:
        root.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        logger.warning("staging folder not created path=%s: %s", root, exc)


def stager_running() -> bool:
    """Whether a stager runs in this backend, so a queued stage gets copied."""
    return _active_stager is not None


def wake_active_stager() -> None:
    """Tell the running stager that work was queued; a no-op when none runs."""
    if _active_stager is not None:
        _active_stager.wake()


# --- Startup sweep ----------------------------------------------------------------------------


class SweepAction(StrEnum):
    KEEP = "keep"
    FAIL_SOURCE_MISSING = "fail_source_missing"
    RESET_CHANGED_SOURCE = "reset_changed_source"
    REQUEUE_PLACED = "requeue_placed"
    REQUEUE_RESUME = "requeue_resume"
    REQUEUE_FRESH = "requeue_fresh"
    RESTAGE = "restage"


@dataclass(frozen=True)
class DiskFacts:
    """What the disk says about one stage row."""

    source_exists: bool
    source_changed: bool  # the row is stamped and the source no longer matches it
    placed: bool  # the destination is a finished placement of the stamped source
    temp_exists: bool
    dest_intact: bool  # the destination exists and has the stamped size


def _classify_interrupted(facts: DiskFacts) -> SweepAction:
    """A COPYING or STALLED row: the process died or stalled mid-copy."""
    if not facts.source_exists:
        return SweepAction.FAIL_SOURCE_MISSING
    if facts.source_changed:
        return SweepAction.RESET_CHANGED_SOURCE
    if facts.placed:
        return SweepAction.REQUEUE_PLACED
    if facts.temp_exists:
        return SweepAction.REQUEUE_RESUME
    return SweepAction.REQUEUE_FRESH


def classify_stage(status: StageStatus, facts: DiskFacts) -> SweepAction:
    """What the startup sweep does with a row."""
    if status in (StageStatus.COPYING, StageStatus.STALLED):
        return _classify_interrupted(facts)
    if status == StageStatus.STAGED and not facts.dest_intact:
        return SweepAction.RESTAGE
    return SweepAction.KEEP


def observe_stage(stage: TrackStage) -> DiskFacts:
    """Read the disk facts `classify_stage` needs."""
    source, dest = Path(stage.source_path), Path(stage.dest_path)
    current, row_stamp, dest_size = _current_stamp(source), _row_stamp(stage), _file_size(dest)
    return DiskFacts(
        source_exists=current is not None,
        source_changed=row_stamp is not None and current != row_stamp,
        placed=row_stamp is not None and is_placed(row_stamp, dest),
        temp_exists=inprogress_path(dest).exists(),
        dest_intact=dest_size is not None and dest_size == stage.source_size,
    )


def _sweep_fail_source_missing(stage: TrackStage) -> None:
    stage.status = StageStatus.FAILED
    stage.last_error = SOURCE_MISSING


def _sweep_reset_changed_source(stage: TrackStage) -> None:
    _remove_staged_files(Path(stage.dest_path))
    stage.status = StageStatus.PENDING
    stage.bytes_durable = 0
    stage.source_size = stage.source_mtime_ns = None
    stage.linked = None


def _sweep_requeue_placed(stage: TrackStage) -> None:
    # The worker adopts the finished file: it checks raw is unchanged and commits STAGED.
    stage.status = StageStatus.PENDING
    stage.bytes_durable = 0


def _sweep_requeue_resume(stage: TrackStage) -> None:
    # The copier truncates the temp file to `bytes_durable` (or restarts when it is short).
    stage.status = StageStatus.PENDING


def _sweep_requeue_fresh(stage: TrackStage) -> None:
    stage.status = StageStatus.PENDING
    stage.bytes_durable = 0


def _sweep_restage(stage: TrackStage) -> None:
    inprogress_path(Path(stage.dest_path)).unlink(missing_ok=True)
    stage.status = StageStatus.PENDING
    stage.bytes_durable = 0
    stage.linked = None
    stage.staged_at = None


_SWEEP_HANDLERS: dict[SweepAction, Callable[[TrackStage], None]] = {
    SweepAction.FAIL_SOURCE_MISSING: _sweep_fail_source_missing,
    SweepAction.RESET_CHANGED_SOURCE: _sweep_reset_changed_source,
    SweepAction.REQUEUE_PLACED: _sweep_requeue_placed,
    SweepAction.REQUEUE_RESUME: _sweep_requeue_resume,
    SweepAction.REQUEUE_FRESH: _sweep_requeue_fresh,
    SweepAction.RESTAGE: _sweep_restage,
}


def _move_to_staging_root(stage: TrackStage, root: Path, settings: Settings) -> bool:
    """A row whose destination lies outside the current staging root (the root was changed): point it at the
    current root and stage it again there, leaving the old files alone. True when it moved."""
    if Path(stage.dest_path).is_relative_to(root):
        return False
    try:
        stage.dest_path = str(staged_path_for_source(settings, stage.job_id, stage.source_path))
    except ValueError:
        stage.status = StageStatus.FAILED
        stage.last_error = SOURCE_OUTSIDE_RAW
        return True
    stage.status = StageStatus.PENDING
    stage.bytes_durable = 0
    stage.linked = None
    stage.staged_at = None
    return True


def _sweep_stage_row(stage: TrackStage) -> bool:
    """Apply the sweep to one row; True when it changed."""
    action = classify_stage(stage.status, observe_stage(stage))
    if action == SweepAction.KEEP:
        return False
    _SWEEP_HANDLERS[action](stage)
    return True


def _orphan_temp_files(root: Path, job_ids: Sequence[str], live_dests: set[str]) -> list[Path]:
    """`*.arm-inprogress` files under `root/<job_id>/` for each of `job_ids` whose final path no PENDING or
    COPYING row owns.

    Only the folders of known jobs: staging may sit on storage that also holds media or other tools' files."""
    orphans: list[Path] = []
    for job_id in job_ids:
        job_dir = root / job_id
        if job_dir.is_dir():
            orphans.extend(
                p for p in job_dir.rglob(f"*{INPROGRESS_SUFFIX}") if str(p.with_suffix("")) not in live_dests
            )
    return orphans


def _delete_orphans(orphans: list[Path]) -> int:
    deleted = 0
    for path in orphans:
        try:
            path.unlink()
        except OSError as exc:
            logger.warning("failed to delete staging orphan path=%s err=%s", path, exc)
            continue
        deleted += 1
        logger.info("swept staging orphan path=%s", path)
    return deleted


def orphan_job_dirs(root: Path, live_job_ids: set[str]) -> list[Path]:
    """The `root/<job_id>/` folders of jobs not in `live_job_ids`, sorted.

    Only real folders named like a job id (`job_<ULID>`): staging may sit on storage that also holds media
    or other tools' files, and anything else under the root is not ours."""
    if not root.is_dir():
        return []
    return sorted(
        p
        for p in root.iterdir()
        if is_valid_id("job", p.name) and p.name not in live_job_ids and p.is_dir() and not p.is_symlink()
    )


def _remove_job_dirs(root: Path, job_dirs: list[Path]) -> int:
    removed = 0
    for job_dir in job_dirs:
        if remove_staging_dir(job_dir.name, root):
            removed += 1
            logger.info("swept staging folder of a deleted job path=%s", job_dir)
    return removed


def _forget_deleted_copies(stages: Sequence[TrackStage]) -> None:
    """A FAILED row keeps no checkpoint once its temp file is gone, so a retry starts from nothing."""
    for stage in stages:
        if stage.status == StageStatus.FAILED and not inprogress_path(Path(stage.dest_path)).exists():
            stage.bytes_durable = 0


async def sweep_track_stages(db: AsyncSession, settings: Settings) -> int:
    """Reconcile stage rows with the disk after a restart; returns how many rows, files and folders it touched.

    Removes leftover temp files in live jobs' folders and the folders of jobs that no longer exist.
    Attempts are never incremented here. The caller commits."""
    stages = (await db.execute(select(TrackStage))).scalars().all()
    root = staging_root(settings)
    changed = sum(_move_to_staging_root(stage, root, settings) or _sweep_stage_row(stage) for stage in stages)
    await db.flush()
    live = {s.dest_path for s in stages if s.status in (StageStatus.PENDING, StageStatus.COPYING)}
    job_ids = [str(j) for j in (await db.execute(select(Job.id))).scalars().all()]
    orphans = _delete_orphans(_orphan_temp_files(root, job_ids, live))
    _forget_deleted_copies(stages)
    return changed + orphans + _remove_job_dirs(root, orphan_job_dirs(root, set(job_ids)))
