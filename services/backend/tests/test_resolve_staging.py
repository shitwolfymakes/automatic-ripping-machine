"""A resolver run that flips a track's `excluded` releases or restages its stage, whichever caller ran it.

The release joins the resolver's transaction; the staged file goes only once the caller commits."""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlmodel import select

from arm_backend import config_effects, early_staging
from arm_backend.identity.pipeline import resolve_job
from arm_backend.identity.proposals import put_source
from arm_common import Job, StageStatus, Track, TrackStage
from arm_common.schemas.identity import SourceClaims, TrackClaim
from tests._stage_env import JOB, Env, add_job, add_stage, add_track


@pytest.fixture
def woken(monkeypatch: pytest.MonkeyPatch, env: Env) -> list[int]:
    calls: list[int] = []
    monkeypatch.setattr(early_staging, "settings", env.settings)
    monkeypatch.setattr(early_staging, "stager_running", lambda: True)
    monkeypatch.setattr(early_staging, "wake_active_stager", lambda: calls.append(1))
    return calls


async def _rows(env: Env) -> list[TrackStage]:
    async with env.factory() as db:
        return list((await db.execute(select(TrackStage))).scalars().all())


async def _seed(env: Env, *, excluded: bool, staged: bool, selected: bool) -> Path:
    """A ripped job, a DONE track and a stored disc-map claim that selects (or drops) it, not yet resolved.

    With `staged`, the track has a STAGED row and a real staged file. Returns the staged file's path."""
    async with env.factory() as db:
        await add_job(db)
        track = await add_track(env, db)
        track.excluded = excluded
        staged_file = env.raw / ".staging" / JOB / "trk_a.mkv"
        if staged:
            stage = await add_stage(env, db, track, status=StageStatus.STAGED)
            staged_file = Path(stage.dest_path)
            staged_file.parent.mkdir(parents=True, exist_ok=True)
            staged_file.write_bytes(b"staged")
        job = await db.get(Job, JOB)
        assert job is not None
        put_source(job, "thediscdb", SourceClaims(tracks={"1": TrackClaim(selected=selected)}))
        db.add(job)
        await db.commit()
    return staged_file


async def _excluded(env: Env) -> bool:
    async with env.factory() as db:
        track = await db.get(Track, "trk_a")
        assert track is not None
        return track.excluded


async def test_a_resolver_run_that_disables_a_staged_track_releases_its_stage_after_the_commit(
    env: Env, woken: list[int]
) -> None:
    staged = await _seed(env, excluded=False, staged=True, selected=False)
    async with env.factory() as db:
        job = await db.get(Job, JOB)
        assert job is not None
        await resolve_job(db, job)
        assert staged.exists()  # the caller has not committed yet
        await db.commit()
    assert not staged.exists()
    assert await _rows(env) == []
    assert await _excluded(env) is True
    assert woken == []


async def test_a_rolled_back_resolver_run_keeps_the_stage(env: Env, woken: list[int]) -> None:
    staged = await _seed(env, excluded=False, staged=True, selected=False)
    async with env.factory() as db:
        job = await db.get(Job, JOB)
        assert job is not None
        await resolve_job(db, job)
        await db.rollback()
        await db.commit()  # a later commit on the same session does not run the rolled-back release
    assert staged.exists()
    assert len(await _rows(env)) == 1


async def test_reresolving_after_a_source_change_releases_a_disabled_tracks_stage(env: Env, woken: list[int]) -> None:
    """End to end through a resolver caller other than PATCH: the config change's re-resolve."""
    staged = await _seed(env, excluded=False, staged=True, selected=False)
    async with env.factory() as db:
        await config_effects.reresolve_identity(db, env.hub, None)  # type: ignore[arg-type]
    assert await _excluded(env) is True
    assert await _rows(env) == []
    assert not staged.exists()


async def test_reresolving_re_enables_a_finished_track_and_stages_it(env: Env, woken: list[int]) -> None:
    await _seed(env, excluded=True, staged=False, selected=True)
    async with env.factory() as db:
        await config_effects.reresolve_identity(db, env.hub, None)  # type: ignore[arg-type]
    assert await _excluded(env) is False
    assert [(s.track_id, s.status) for s in await _rows(env)] == [("trk_a", StageStatus.PENDING)]
    assert woken == [1]
    assert "stage.queued" in env.hub.types()


async def test_a_resolver_run_that_leaves_excluded_alone_touches_no_stage(env: Env, woken: list[int]) -> None:
    staged = await _seed(env, excluded=False, staged=True, selected=True)
    async with env.factory() as db:
        await config_effects.reresolve_identity(db, env.hub, None)  # type: ignore[arg-type]
    assert staged.exists()
    assert len(await _rows(env)) == 1
    assert woken == []


async def test_applying_episode_outcomes_announces_a_re_enabled_tracks_stage(env: Env, woken: list[int]) -> None:
    """The episode path (`apply_outcomes_and_emit`) hands its hub to the resolver, so the row it queues is
    announced, not left for a refresh to find."""
    from arm_backend.identity.events import apply_outcomes_and_emit

    await _seed(env, excluded=True, staged=False, selected=True)
    async with env.factory() as db:
        job = await db.get(Job, JOB)
        assert job is not None
        await apply_outcomes_and_emit(db, job, [], env.hub)  # type: ignore[arg-type]
    assert await _excluded(env) is False
    assert [(s.track_id, s.status) for s in await _rows(env)] == [("trk_a", StageStatus.PENDING)]
    assert "stage.queued" in env.hub.types()
