"""The output paths a session would give a job's tracks, computed the way the apply path computes them, for the
previews that show names before anything is written: the naming preview and the episode match preview."""

from __future__ import annotations

from collections.abc import Sequence

from sqlalchemy.ext.asyncio import AsyncSession

from arm_backend.auto_session import load_transcode_preset
from arm_backend.title_map_service import job_stereo_3d_refs
from arm_backend.transcode_apply import OutputNaming, ResolvedTask, compute_outputs
from arm_common import Job, Session, Track


async def session_naming(db: AsyncSession, job: Job, session: Session, tracks: Sequence[Track]) -> OutputNaming:
    """What `compute_outputs` names the tracks' outputs from under `session`: the tracks in track order (the apply
    path's, so item order is deterministic) and the session's transcode preset (None leaves `{transcode_slug}` and
    `{ext}` empty, which template validation already forbids where they matter)."""
    preset = await load_transcode_preset(db, session)
    return OutputNaming(job, sorted(tracks, key=lambda t: t.index), session, preset, job_stereo_3d_refs(job))


async def session_outputs(db: AsyncSession, job: Job, session: Session, tracks: Sequence[Track]) -> list[ResolvedTask]:
    """Each track's output under `session` (`session_naming`). Raises `TemplateValidationError` when the template
    cannot name the tracks."""
    return compute_outputs(*await session_naming(db, job, session, tracks))
