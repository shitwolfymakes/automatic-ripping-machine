"""Every finished track is staged at once while the stager runs, except a disabled (excluded) one; a track's
`excluded` flipping later releases or restages it."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from sqlmodel import select

from arm_backend import early_staging
from arm_backend.early_staging import stage_finished_track, stage_selection_change
from arm_common import Config, JobStatus, StageStatus, TrackStage, TrackStatus, TranscodeTask, TranscodeTaskStatus
from arm_common.models import Job, Track
from tests._stage_env import JOB, Env, add_job, add_stage, add_track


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


# --- stage_selection_change ----------------------------------------------------------------


async def _seed_staged(env: Env, track_id: str = "trk_a") -> Path:
    """A job, a DONE track and a STAGED row with a real staged file; returns the staged file."""
    async with env.factory() as db:
        await add_job(db)
        track = await add_track(env, db, track_id)
        stage = await add_stage(env, db, track, status=StageStatus.STAGED)
        staged = Path(stage.dest_path)
        staged.parent.mkdir(parents=True, exist_ok=True)
        staged.write_bytes(b"staged")
        await db.commit()
    return staged


async def _change(env: Env, track_ids: list[str], *, excluded: bool) -> None:
    async with env.factory() as db:
        tracks = [t for tid in track_ids if (t := await db.get(Track, tid)) is not None]
        for track in tracks:
            track.excluded = excluded
        await db.flush()
        await stage_selection_change(db, tracks, hub=env.hub)  # type: ignore[arg-type]
        await db.commit()


@pytest.mark.usefixtures("running")
async def test_excluding_a_staged_track_releases_its_stage_once_the_change_commits(env: Env, woken: list[int]) -> None:
    staged = await _seed_staged(env)
    async with env.factory() as db:
        track = await db.get(Track, "trk_a")
        assert track is not None
        track.excluded = True
        await stage_selection_change(db, [track])
        assert staged.exists()  # not before the commit
        await db.commit()
    assert await _rows(env) == []
    assert not staged.exists()
    assert woken == []


@pytest.mark.usefixtures("running")
async def test_a_rolled_back_selection_change_keeps_the_staged_file(env: Env, woken: list[int]) -> None:
    staged = await _seed_staged(env)
    async with env.factory() as db:
        track = await db.get(Track, "trk_a")
        assert track is not None
        track.excluded = True
        await stage_selection_change(db, [track])
        await db.rollback()
        await db.commit()  # the rolled-back release does not run on a later commit
    assert staged.exists()
    assert len(await _rows(env)) == 1


@pytest.mark.usefixtures("running")
async def test_a_savepoint_ending_keeps_the_release_for_the_outer_commit(env: Env, woken: list[int]) -> None:
    staged = await _seed_staged(env)
    async with env.factory() as db:
        track = await db.get(Track, "trk_a")
        assert track is not None
        track.excluded = True
        await stage_selection_change(db, [track])
        async with db.begin_nested():
            pass
        assert staged.exists()
        await db.commit()
    assert not staged.exists()


@pytest.mark.usefixtures("running")
async def test_enabling_a_finished_track_stages_it_again(env: Env, woken: list[int]) -> None:
    """A track still ripping is left to `stage_finished_track`."""
    async with env.factory() as db:
        await add_job(db)
        await add_track(env, db)
        await add_track(env, db, "trk_b", status=TrackStatus.IN_PROGRESS, index=2)
        await db.commit()
    await _change(env, ["trk_a", "trk_b"], excluded=False)
    assert [r.track_id for r in await _rows(env)] == ["trk_a"]
    assert woken == [1]
    assert env.hub.types() == ["stage.queued"]


async def test_enabling_a_track_while_the_stager_is_stopped_stages_nothing(
    env: Env, woken: list[int], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(early_staging, "settings", env.settings)
    monkeypatch.setattr(early_staging, "stager_running", lambda: False)
    async with env.factory() as db:
        await add_job(db)
        await add_track(env, db)
        await db.commit()
    await _change(env, ["trk_a"], excluded=False)
    assert await _rows(env) == []
    assert woken == []


@pytest.mark.usefixtures("running")
async def test_no_flipped_track_changes_nothing(env: Env, woken: list[int]) -> None:
    async with env.factory() as db:
        await stage_selection_change(db, [])
        await db.commit()
    assert woken == []


@pytest.mark.usefixtures("running")
async def test_an_excluded_track_with_a_live_task_keeps_its_stage_through_a_selection_change(
    env: Env, woken: list[int]
) -> None:
    staged = await _seed_staged(env)
    async with env.factory() as db:
        db.add(
            TranscodeTask(
                id="txt_a",
                session_application_id="sap_x",
                source_track_id="trk_a",
                status=TranscodeTaskStatus.IN_PROGRESS,
                output_path="out.mkv",
            )
        )
        await db.commit()
    await _change(env, ["trk_a"], excluded=True)
    assert staged.exists()
    assert len(await _rows(env)) == 1
    assert woken == []


@pytest.mark.usefixtures("running")
async def test_a_failing_post_commit_action_is_logged_and_the_rest_still_run(
    env: Env, woken: list[int], monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """The change already committed: a failing unlink neither raises out of the commit nor skips the copy
    stop that follows."""
    await _seed_staged(env)
    stopped: list[str] = []

    def _unlink_fails(_paths: Any) -> None:
        raise OSError("share gone")

    monkeypatch.setattr(early_staging, "unlink_staged_copies", _unlink_fails)
    monkeypatch.setattr(early_staging, "cancel_track_staging", stopped.append)
    with caplog.at_level("ERROR", logger="arm_backend.early_staging"):
        await _change(env, ["trk_a"], excluded=True)
    assert await _rows(env) == []
    assert stopped == ["trk_a"]
    assert "after a selection change: unlink released copies failed" in caplog.text
