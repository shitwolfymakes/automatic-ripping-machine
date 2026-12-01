"""Every finished track is staged at once while the stager runs, except a disabled (excluded) one."""

from __future__ import annotations

from typing import Any

import pytest
from sqlmodel import select

from arm_backend import early_staging
from arm_backend.early_staging import stage_finished_track
from arm_common import Config, JobStatus, StageStatus, TrackStage
from arm_common.models import Job, Track
from tests._stage_env import JOB, Env, add_job, add_track


@pytest.fixture
def woken(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    calls: list[int] = []
    monkeypatch.setattr(early_staging, "wake_active_stager", lambda: calls.append(1))
    return calls


@pytest.fixture
def running(monkeypatch: pytest.MonkeyPatch, env: Env) -> None:
    monkeypatch.setattr(early_staging, "settings", env.settings)
    monkeypatch.setattr(early_staging, "stager_running", lambda: True)


async def _rows(env: Env) -> list[TrackStage]:
    async with env.factory() as db:
        return list((await db.execute(select(TrackStage))).scalars().all())


# --- stage_finished_track ------------------------------------------------------------------


async def _run(
    env: Env,
    *,
    job_status: JobStatus = JobStatus.RIPPING,
    manual_pause: bool = False,
    seed_job: bool = True,
    excluded: bool = False,
) -> list[TrackStage]:
    async with env.factory() as db:
        if seed_job:
            await add_job(db)
            job = await db.get(Job, JOB)
            assert job is not None
            job.status, job.manual_pause = job_status, manual_pause
        track = await add_track(env, db)
        track.excluded = excluded
        await stage_finished_track(db, env.hub, track)  # type: ignore[arg-type]
    return await _rows(env)


@pytest.mark.usefixtures("running")
async def test_every_finished_track_is_staged_when_the_stager_runs(env: Env, woken: list[int]) -> None:
    """No auto-apply, no route, no session: the stage row is still created, committed and the stager woken."""
    async with env.factory() as db:
        db.add(Config(id=1, auto_transcode_on_idle=False, auto_rip_on_insert=True, block_on_miss=True))
        await db.commit()
    rows = await _run(env)
    assert [(r.track_id, r.status) for r in rows] == [("trk_a", StageStatus.PENDING)]
    assert woken == [1]
    assert env.hub.types() == ["stage.queued"]


@pytest.mark.usefixtures("running")
async def test_an_excluded_track_is_never_staged(env: Env, woken: list[int]) -> None:
    assert await _run(env, excluded=True) == []
    assert woken == []


async def test_nothing_is_staged_when_the_stager_is_not_running(
    env: Env, woken: list[int], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(early_staging, "settings", env.settings)
    monkeypatch.setattr(early_staging, "stager_running", lambda: False)
    assert await _run(env) == []
    assert woken == []


@pytest.mark.usefixtures("running")
@pytest.mark.parametrize(("status", "manual_pause"), [(JobStatus.AWAITING_REVIEW, False), (JobStatus.RIPPING, True)])
async def test_a_held_for_review_job_still_stages_its_tracks(
    env: Env, woken: list[int], status: JobStatus, manual_pause: bool
) -> None:
    rows = await _run(env, job_status=status, manual_pause=manual_pause)
    assert [r.track_id for r in rows] == ["trk_a"]
    assert woken == [1]


@pytest.mark.usefixtures("running")
async def test_a_missing_job_stages_nothing(env: Env, woken: list[int]) -> None:
    assert await _run(env, seed_job=False) == []
    assert woken == []


@pytest.mark.usefixtures("running")
async def test_a_track_that_already_has_a_row_does_not_wake_the_stager_again(env: Env, woken: list[int]) -> None:
    await _run(env)
    woken.clear()
    async with env.factory() as db:
        track = await db.get(Track, "trk_a")
        assert track is not None
        await stage_finished_track(db, env.hub, track)  # type: ignore[arg-type]
    assert woken == []


@pytest.mark.usefixtures("running")
async def test_a_failure_is_swallowed_so_the_track_update_still_succeeds(
    env: Env, woken: list[int], monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    async def boom(*_a: Any, **_k: Any) -> Any:
        raise RuntimeError("db down")

    monkeypatch.setattr(early_staging, "ensure_stage_rows", boom)
    assert await _run(env) == []
    assert woken == []
    assert "early staging skipped track_id=trk_a: db down" in caplog.text
