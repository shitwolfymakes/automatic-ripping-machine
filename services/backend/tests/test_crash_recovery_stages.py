"""Crash recovery re-queues a finished track: its stage row and staged copy go with its old bytes."""

from __future__ import annotations

from pathlib import Path

from sqlmodel import select

from arm_backend.crash_recovery import _sweep, reset_job_for_recovery
from arm_common import Job, JobStatus, StageStatus, Track, TrackStage, TrackStatus
from tests._stage_env import JOB, Env, add_job, add_stage, add_track


async def _seed_staged_done_track(env: Env, track_id: str = "trk_a") -> Path:
    """A RIPPING job whose DONE track has a STAGED row and its staged file; returns the file."""
    async with env.factory() as db:
        await add_job(db)
        job = await db.get(Job, JOB)
        assert job is not None
        job.status = JobStatus.RIPPING
        track = await add_track(env, db, track_id)
        stage = await add_stage(env, db, track, status=StageStatus.STAGED)
        staged = Path(stage.dest_path)
        staged.parent.mkdir(parents=True, exist_ok=True)
        staged.write_bytes(b"staged from the old rip")
        await db.commit()
    return staged


async def _stage_rows(env: Env) -> list[TrackStage]:
    async with env.factory() as db:
        return list((await db.execute(select(TrackStage))).scalars().all())


async def test_a_reset_drops_the_stage_of_a_finished_track_and_returns_its_copy(env: Env) -> None:
    staged = await _seed_staged_done_track(env)
    async with env.factory() as db:
        job = await db.get(Job, JOB)
        assert job is not None
        reset = await reset_job_for_recovery(db, job)
        await db.commit()
    assert reset.touched == 1
    assert reset.released == [staged]
    assert staged.exists()  # unlinking is the caller's job, after its commit
    assert await _stage_rows(env) == []


async def test_a_reset_leaves_other_jobs_stages_alone(env: Env) -> None:
    await _seed_staged_done_track(env)
    async with env.factory() as db:
        other = "job_01JZXR7K3M5Q8N4VWA00000009"
        await add_job(db, other)
        track = await add_track(env, db, "trk_other", job_id=other)
        await add_stage(env, db, track, status=StageStatus.STAGED)
        await db.commit()
    async with env.factory() as db:
        job = await db.get(Job, JOB)
        assert job is not None
        await reset_job_for_recovery(db, job)
        await db.commit()
    assert [s.track_id for s in await _stage_rows(env)] == ["trk_other"]


async def test_the_crash_sweep_removes_a_requeued_tracks_staged_copy(env: Env) -> None:
    """The dispatcher would otherwise encode the old copy once the track is ripped again."""
    staged = await _seed_staged_done_track(env)
    async with env.factory() as db:
        assert await _sweep(db, {}) == 1
    assert await _stage_rows(env) == []
    assert not staged.exists()
    async with env.factory() as db:
        track = await db.get(Track, "trk_a")
        assert track is not None and track.status == TrackStatus.QUEUED
