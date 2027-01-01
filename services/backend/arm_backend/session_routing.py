"""Which session is routed to a job (the pending choice, the compatibility-gated drive default, then
`session_routes`), and whether rip-complete may queue it unattended."""

from __future__ import annotations

import logging
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from arm_common import (
    Config,
    DiscType,
    Drive,
    DriveKind,
    Job,
    JobStatus,
    MediaType,
    Session,
    SessionApplication,
    SessionApplicationStatus,
    SessionRoute,
)
from arm_common.enums import POST_RIP_JOB_STATUSES, VIDEO_MEDIA_TYPES, AutoApplyHold, SessionNote, SessionReason
from arm_common.schemas.job_metadata import flag_is_set

logger = logging.getLogger("arm_backend.session_routing")


def media_types_compatible(job_mt: MediaType, sess_mt: MediaType) -> bool:
    """Whether a session of `sess_mt` can meaningfully apply to a job of `job_mt`.

    movie and tv are the same track kind (`TrackKind.VIDEO_TITLE`, see
    `_track_kinds_for_media` in transcode_apply.py) - a TV session applied to
    a job that got identified as a movie (or vice versa) still fans out real
    tasks. An iso/data session consumes a dump of any video disc (or another
    data disc) - no identified job is ever `iso`, so an iso-typed
    drive-default/route must still apply to movie/tv/data jobs. Music is
    strictly music: never compatible with anything else.
    """
    if job_mt == sess_mt:
        return True
    if sess_mt in VIDEO_MEDIA_TYPES and job_mt in VIDEO_MEDIA_TYPES:
        return True
    if sess_mt in (MediaType.ISO, MediaType.DATA) and job_mt in VIDEO_MEDIA_TYPES | {MediaType.DATA}:
        return True
    return False


def _pending_session_id(job: Job) -> str | None:
    return job.pending_session_id or None


def routing_media_type(job: Job) -> MediaType | None:
    """The media type routing keys on: the identified kind, else what the disc
    type alone says. An audio CD is music whether or not MusicBrainz knew it,
    so an unidentified CD still reaches the music routes and the drive
    default's compatibility gate instead of a video default."""
    if job.media_type is not None:
        return job.media_type
    if job.disc_type == DiscType.CD:
        return MediaType.MUSIC
    return None


@dataclass(frozen=True)
class SessionDecision:
    """Which session routing chose and why: the rung that produced it and the rungs it passed over."""

    session_id: str | None
    reason: SessionReason
    notes: tuple[SessionNote, ...] = ()


async def _drive_default_rung(
    db: AsyncSession, job: Job, media_type: MediaType | None
) -> tuple[str | None, SessionNote | None]:
    """The drive-default rung: the session id when it applies, else the note for why it was passed.

    The default wins only when it is compatibility-gated: the routing media type is None (nothing to
    disagree with yet) or the default session's media type is `media_types_compatible` with it, so a
    movie default never swallows a music CD. A dangling default (the session row is gone) is passed
    over, logged at DEBUG."""
    drive = (await db.execute(select(Drive).where(col(Drive.id) == job.drive_id))).scalar_one_or_none()
    if drive is None or drive.default_session_id is None:
        virtual = drive is not None and drive.kind == DriveKind.VIRTUAL
        return None, SessionNote.VIRTUAL_DRIVE if virtual else SessionNote.NO_DRIVE_DEFAULT
    if media_type is None:
        return drive.default_session_id, None
    default_sess = (
        await db.execute(select(Session).where(col(Session.id) == drive.default_session_id))
    ).scalar_one_or_none()
    if default_sess is None:
        logger.debug(
            "decide_session: drive default session_id=%s missing for drive_id=%s; falling through to routes",
            drive.default_session_id,
            drive.id,
        )
        return None, SessionNote.DRIVE_DEFAULT_MISSING
    if default_sess.media_type is None or media_types_compatible(media_type, default_sess.media_type):
        return drive.default_session_id, None
    return None, SessionNote.DRIVE_DEFAULT_INCOMPATIBLE


async def decide_session(db: AsyncSession, job: Job, *, ignore_pick: bool = False) -> SessionDecision:
    """Which session is ROUTED to this job, and why (the one place routing is decided: rip-start's
    preset choice and the naming preview resolve through it so neither can drift from the apply path).

    Resolution order:
      1. `job.pending_session_id` - explicit per-rip choice (skipped with `ignore_pick`).
      2. `drive.default_session_id`, compatibility-gated (see `_drive_default_rung`).
      3. `session_routes` row matching `(job.media_type, job.disc_type)` exactly.
      4. `session_routes` wildcard row matching `(job.media_type, NULL)`.
      5. Nothing.
    Steps 3-4 are skipped when the routing media type is None (a never-identified non-CD disc): a
    route is keyed on media_type, so there is nothing to match. No `auto_transcode_on_idle` gating:
    routing shapes the rip and the preview; whether rip-complete may QUEUE the routed session
    unattended is `auto_apply_allowed`'s question.
    """
    pending = None if ignore_pick else _pending_session_id(job)
    if pending is not None:
        return SessionDecision(pending, SessionReason.PICKED)
    media_type = routing_media_type(job)
    default_id, note = await _drive_default_rung(db, job, media_type)
    if default_id is not None:
        return SessionDecision(default_id, SessionReason.DRIVE_DEFAULT)
    notes: list[SessionNote] = [] if note is None else [note]
    if media_type is None:
        notes.append(SessionNote.MEDIA_TYPE_UNKNOWN)
        return SessionDecision(None, SessionReason.NONE, tuple(notes))
    route_id, route_reason = await _route_for(db, media_type, job.disc_type)
    if route_id is None:
        notes.append(SessionNote.NO_ROUTE)
    return SessionDecision(route_id, route_reason, tuple(notes))


async def resolve_routed_session_id(db: AsyncSession, job: Job) -> str | None:
    """The id of the session routed to this job, None when nothing routes (see `decide_session`)."""
    return (await decide_session(db, job)).session_id


async def _route_for(
    db: AsyncSession, media_type: MediaType, disc_type: DiscType | None
) -> tuple[str | None, SessionReason]:
    """SessionRoute lookup: the exact (media_type, disc_type) route, then the (media_type, NULL) wildcard."""
    routes = (await db.execute(select(SessionRoute).where(col(SessionRoute.media_type) == media_type))).scalars().all()
    exact = next((r for r in routes if r.disc_type == disc_type), None)
    if exact is not None:
        return exact.session_id, SessionReason.ROUTE
    wildcard = next((r for r in routes if r.disc_type is None), None)
    if wildcard is not None:
        return wildcard.session_id, SessionReason.ROUTE_ANY_DISC
    return None, SessionReason.NONE


async def route_session_id_for(db: AsyncSession, media_type: MediaType, disc_type: DiscType | None) -> str | None:
    """The session id `_route_for` finds. Shared by job routing and the setup walkthrough's read-only
    disc-routes summary."""
    return (await _route_for(db, media_type, disc_type))[0]


# Every application status but CANCELLED: the job still carries that choice.
_LIVE_APPLICATION_STATUSES = tuple(s for s in SessionApplicationStatus if s != SessionApplicationStatus.CANCELLED)


async def _has_live_application(db: AsyncSession, job: Job) -> bool:
    """Whether the job has a session application that is not cancelled."""
    row = (
        (
            await db.execute(
                select(SessionApplication)
                .where(col(SessionApplication.job_id) == job.id)
                .where(col(SessionApplication.status).in_(_LIVE_APPLICATION_STATUSES))
                .limit(1)
            )
        )
        .scalars()
        .first()
    )
    return row is not None


async def auto_apply_held_back(db: AsyncSession, job: Job) -> AutoApplyHold | None:
    """Why rip-complete may not queue the ROUTED session
    (`decide_session` — pending choice, else the
    compatibility-gated drive default, else `session_routes`) unattended,
    or None when it may.

    Always held back when the job already has a live (non-cancelled)
    application: a session the operator applied is their choice, and
    auto-apply adds nothing next to it. Otherwise an explicit per-rip choice
    is the user opting in for that one rip and bypasses the flag; everything
    else (drive default or a route) needs a disc that is no longer
    `unidentified`, so nothing is filed under the volume label unattended
    (an audio CD is exempt: it is applied at once, named with defaults for
    anything blank), and `auto_transcode_on_idle`.
    """
    if await _has_live_application(db, job):
        return AutoApplyHold.SESSION_APPLIED
    if _pending_session_id(job) is not None:
        return None
    if job.disc_type != DiscType.CD and flag_is_set(job.metadata_json, "unidentified"):
        return AutoApplyHold.UNIDENTIFIED
    config_row = (await db.execute(select(Config).where(col(Config.id) == 1))).scalar_one_or_none()
    if config_row is None or not config_row.auto_transcode_on_idle:
        return AutoApplyHold.AUTO_APPLY_OFF
    return None


async def auto_apply_allowed(db: AsyncSession, job: Job) -> bool:
    """May rip-complete queue the ROUTED session unattended? (see `auto_apply_held_back`)"""
    return await auto_apply_held_back(db, job) is None


def rip_waited_for_identity(job: Job) -> bool:
    """Whether the job's rip finished before its identity landed: a ripped
    placeholder, or a ripped (or partial) video job still flagged
    `unidentified`. Its auto-apply waits for a match, and the resolve that
    brings one runs the after-rip pass. An unidentified CD was applied at
    once, so it already had that pass."""
    if job.status == JobStatus.RIPPED_AWAITING_IDENTIFY:
        return True
    return (
        job.status in POST_RIP_JOB_STATUSES
        and job.disc_type != DiscType.CD
        and flag_is_set(job.metadata_json, "unidentified")
    )
