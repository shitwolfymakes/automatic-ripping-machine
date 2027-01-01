"""Stage a track as soon as it finishes ripping, while later titles still rip.

Every finished track is staged while the stager runs, except a disabled (excluded) one. No session, route
or auto-apply decides it, and a job held for review stages too: identity edits never change which file a
track is. Disabling a track cancels its transcode work and releases its stage; a track enabled again after
it finished is staged again. Every writer of `excluded` goes through the identity resolver, and `resolve_job` hands the
tracks it flipped to `stage_selection_change`. A session's fan-out later finds the row already there."""

from __future__ import annotations

import logging
import functools
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session, SessionTransaction
from sqlmodel import col, select

from arm_backend.config import settings
from arm_backend.stager import cancel_track_staging, stager_running, wake_active_stager
from arm_backend.staging import ensure_stage_rows, release_excluded_stage, unlink_staged_copies
from arm_backend.task_cancel import cancel_excluded_track_tasks
from arm_backend.transcode_dispatcher import cancel_running_task
from arm_backend.ws import WSHub
from arm_common import Job, Track, TrackStage, TrackStatus

logger = logging.getLogger("arm_backend.early_staging")


async def _queue_stages(db: AsyncSession, hub: WSHub | None, tracks: Sequence[Track]) -> list[TrackStage]:
    """Queue a stage row for each enabled track that has none, while the stager runs; returns the new rows.

    Flushes; does not commit."""
    if not stager_running():
        return []
    return await ensure_stage_rows(db, settings, tracks, hub)


async def stage_finished_track(db: AsyncSession, hub: WSHub, track: Track) -> None:
    """Queue a stage row for a track that just finished ripping, unless it is disabled or no stager runs.

    Commits when it queued one. Never raises: staging is a head start for the transcode, not part of the rip."""
    try:
        job = (await db.execute(select(Job).where(col(Job.id) == track.job_id))).scalar_one_or_none()
        if job is None:
            return
        if await _queue_stages(db, hub, [track]):
            await db.commit()
            wake_active_stager()
    except Exception as exc:  # noqa: BLE001 - must never fail the track's DONE update
        await db.rollback()
        logger.warning("early staging skipped track_id=%s: %s", track.id, exc)


@dataclass(frozen=True)
class _SelectionStaging:
    """What a change to tracks' `excluded` did to their stages, to finish once the change committed."""

    released: list[Path]
    released_tracks: list[str]
    queued: bool
    running_tasks: list[str]

    def after_commit(self) -> None:
        """Remove the released copies, stop any copy of a released track still in flight (it removes its own
        files), cancel the disabled tracks' running tasks through the dispatcher and wake the stager for the
        queued rows.

        Each action is guarded: the request already committed, so a failing one is logged and the rest still
        run. The unlink runs on the event loop thread: the sync `after_commit` hook can't hand it to a worker
        thread, and removing a few files is cheap on a local disk (a slow network share would stall the loop
        for that long)."""
        actions: list[tuple[str, Callable[[], None]]] = [
            ("unlink released copies", functools.partial(unlink_staged_copies, self.released))
        ]
        actions += [
            (f"stop copy track_id={t}", functools.partial(cancel_track_staging, t)) for t in self.released_tracks
        ]
        actions += [(f"cancel task_id={t}", functools.partial(cancel_running_task, t)) for t in self.running_tasks]
        if self.queued:
            actions.append(("wake the stager", wake_active_stager))
        for label, action in actions:
            try:
                action()
            except Exception:  # noqa: BLE001 - the change committed; one action must not stop the rest
                logger.exception("after a selection change: %s failed", label)


# `Session.info` key for the selection changes a transaction made, finished by `_finish_after_commit`.
_PENDING_KEY = "arm_backend.early_staging.pending"


@event.listens_for(Session, "after_commit")
def _finish_after_commit(session: Session) -> None:
    """The transaction committed: remove the copies it released and wake the stager for what it queued. A
    savepoint's commit waits for the outer one.

    Savepoints are not scoped: work a rolled-back savepoint recorded still runs at the outer commit (see
    `stage_selection_change`)."""
    if session.in_nested_transaction():
        return
    for staging in session.info.pop(_PENDING_KEY, []):
        staging.after_commit()


@event.listens_for(Session, "after_transaction_end")
def _forget_after_transaction(session: Session, transaction: SessionTransaction) -> None:
    """The transaction ended without a commit (rolled back or closed): its released rows are back, so their
    copies stay. After a commit `_finish_after_commit` has already taken them."""
    if not transaction.nested:
        session.info.pop(_PENDING_KEY, None)


async def stage_selection_change(db: AsyncSession, tracks: Sequence[Track], *, hub: WSHub | None = None) -> None:
    """Follow tracks whose `excluded` just flipped: cancel each disabled track's transcode work and release
    its stage, and stage each enabled track that has finished ripping (one still ripping is staged when it
    finishes); `hub` announces the deleted tasks, settled applications, released and queued rows.

    A disabled track's QUEUED and FAILED tasks are deleted and their applications settled at once; its
    IN_PROGRESS tasks are cancelled through the dispatcher after the commit, which releases the stage once
    they are gone. Joins the caller's transaction. Once it commits, the released copies are removed, the
    running tasks cancelled and the stager woken; a rollback keeps the copies and the tasks.

    Not for use inside a savepoint (`begin_nested`): the post-commit work is kept per session, not per
    savepoint, so a rolled-back savepoint would still unlink the files of rows that exist again. Nothing in
    the backend calls it inside one."""
    if not tracks:
        return
    released: list[Path] = []
    released_tracks: list[str] = []
    running_tasks: list[str] = []
    for track in tracks:
        if not track.excluded:
            continue
        running_tasks.extend(await cancel_excluded_track_tasks(db, hub, track.id, Path(settings.MEDIA_ROOT)))
        paths = await release_excluded_stage(db, track.id, hub=hub)
        if paths:
            released.extend(paths)
            released_tracks.append(track.id)
    queued = await _queue_stages(db, hub, [t for t in tracks if t.status == TrackStatus.DONE])
    if released or queued or running_tasks:
        db.sync_session.info.setdefault(_PENDING_KEY, []).append(
            _SelectionStaging(released, released_tracks, bool(queued), running_tasks)
        )
