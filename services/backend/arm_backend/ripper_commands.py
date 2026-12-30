"""The one way the backend commands a drive's ripper: an event on the drive's command topic.

A ripper subscribes to its own drive's topic only (`ws/authz.py`); the backend publishes the command inside
the caller's transaction so the audit `Event` row commits with whatever the caller changed."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from sqlalchemy.ext.asyncio import AsyncSession

if TYPE_CHECKING:
    from arm_backend.ws import WSHub


def ripper_command_topic(drive_id: str | None) -> str:
    """A job's drive id is optional on the model; a command for a job without one goes to nobody, as before."""
    return f"ripper.commands.{drive_id}"


async def emit_ripper_command(
    hub: WSHub,
    db: AsyncSession,
    drive_id: str | None,
    event_type: str,
    payload: dict[str, Any],
    *,
    job_id: str | None = None,
    track_id: str | None = None,
) -> None:
    """Publish `event_type` to the drive's ripper. The caller commits."""
    await hub.emit(
        topic=ripper_command_topic(drive_id),
        event_type=event_type,
        payload=payload,
        job_id=job_id,
        track_id=track_id,
        session=db,
    )
