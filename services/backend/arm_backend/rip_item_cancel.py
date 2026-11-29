"""Dropping one title from a rip under way: the operator's per-title Cancel (D95), and an untick of a title a
per-title rip has not reached yet.

The ripper owns the drop: the backend only sends it the `track.cancel_rip` command, and the ripper marks the track
(CANCELLED or SKIPPED) once it has stopped or skipped the title's read, so a drop never crosses the title's own
report.
"""

from collections.abc import Iterable

from sqlalchemy.ext.asyncio import AsyncSession

from arm_backend.ws import WSHub
from arm_common import Job, JobStatus, RipInvocation, Track, TrackKind, TrackStatus

# A title's read can be cancelled until it has settled: queued, or being read.
_RIP_CANCELLABLE_TRACK_STATUSES = frozenset({TrackStatus.QUEUED, TrackStatus.IN_PROGRESS})


def rip_cancellable(job_status: JobStatus, track_status: TrackStatus) -> bool:
    """Whether the operator may cancel a title's rip: the job is ripping and the title has not settled."""
    return job_status == JobStatus.RIPPING and track_status in _RIP_CANCELLABLE_TRACK_STATUSES


async def command_drop(db: AsyncSession, hub: WSHub, job: Job, track_id: str, outcome: TrackStatus) -> None:
    """Tell the job's ripper to drop the track from its rip with `outcome` (CANCELLED or SKIPPED). The caller
    commits."""
    await hub.emit(
        topic=f"ripper.commands.{job.drive_id}",
        event_type="track.cancel_rip",
        payload={"job_id": job.id, "track_id": track_id, "outcome": outcome.value},
        job_id=job.id,
        track_id=track_id,
        session=db,
    )


async def skip_unticked_mid_rip(
    db: AsyncSession, hub: WSHub, job: Job, tracks: Iterable[Track], invocation: RipInvocation | None
) -> None:
    """A per-title rip reads each title only when it reaches it, and a title unticked at Start is never read. Give a
    queued video title unticked during the rip the same: the ripper skips it if it has not begun reading it. A rip
    that reads every title in one run (`mkv all`) is left alone; its untick only leaves the output out, as before.
    The caller commits."""
    if job.status != JobStatus.RIPPING or invocation is not RipInvocation.PER_TITLE or job.drive_id is None:
        return
    for track in tracks:
        if track.excluded and track.status == TrackStatus.QUEUED and track.kind == TrackKind.VIDEO_TITLE:
            await command_drop(db, hub, job, track.id, TrackStatus.SKIPPED)
