"""Stage rows: destination paths, `ensure_stage_rows`, and the event payload."""

from __future__ import annotations

import logging
from pathlib import Path

import pytest
from sqlmodel import select

from arm_backend.staging import (
    dest_path_for,
    ensure_stage_rows,
    has_other_unfinished_task,
    release_excluded_stage,
    release_if_settled,
    retry_failed_stage,
    stage_for_track,
    stage_payload,
    unlink_staged_copies,
)
from arm_common import (
    SessionApplication,
    SessionApplicationStatus,
    StageStatus,
    Track,
    TrackKind,
    TrackStage,
    TranscodeTask,
    TranscodeTaskStatus,
)
from tests._stage_env import JOB, Env, add_job, add_stage, add_track


async def test_dest_path_mirrors_the_path_under_the_raw_job_dir(env: Env) -> None:
    async with env.factory() as db:
        await add_job(db)
        track = await add_track(env, db)
        track.output_path = str(env.raw / JOB / "sub" / "t.mkv")
    assert dest_path_for(env.settings, track) == env.raw / ".staging" / JOB / "sub" / "t.mkv"


async def test_dest_path_needs_an_output_path(env: Env) -> None:
    async with env.factory() as db:
        await add_job(db)
        track = await add_track(env, db, content=None)
    with pytest.raises(ValueError, match="no output_path"):
        dest_path_for(env.settings, track)


async def test_dest_path_refuses_a_path_outside_the_raw_job_dir(env: Env) -> None:
    async with env.factory() as db:
        await add_job(db)
        track = await add_track(env, db)
        track.output_path = "/elsewhere/t.mkv"
    with pytest.raises(ValueError):
        dest_path_for(env.settings, track)


async def test_ensure_inserts_a_pending_row_once_and_announces_it(env: Env) -> None:
    async with env.factory() as db:
        await add_job(db)
        track = await add_track(env, db)
        created = await ensure_stage_rows(db, env.settings, [track], env.hub)
        again = await ensure_stage_rows(db, env.settings, [track], env.hub)
        await db.commit()
    assert [c.track_id for c in created] == [track.id]
    assert again == []
    row = created[0]
    assert row.status == StageStatus.PENDING
    assert row.source_path == track.output_path
    assert row.dest_path == str(env.raw / ".staging" / JOB / "trk_a.mkv")
    assert env.hub.types() == ["stage.queued"]
    call = env.hub.calls[0]
    assert call["topic"] == "staging.events"
    assert call["payload"]["stage_id"] == row.id
    assert call["job_id"] == JOB and call["track_id"] == track.id


async def test_ensure_leaves_an_existing_row_of_any_status_alone(env: Env) -> None:
    async with env.factory() as db:
        await add_job(db)
        track = await add_track(env, db)
        await add_stage(env, db, track, status=StageStatus.FAILED, last_error="boom")
        created = await ensure_stage_rows(db, env.settings, [track], env.hub)
        rows = (await db.execute(select(TrackStage))).scalars().all()
    assert created == []
    assert [(r.status, r.last_error) for r in rows] == [(StageStatus.FAILED, "boom")]
    assert env.hub.calls == []


async def test_ensure_skips_tracks_without_a_file(env: Env) -> None:
    async with env.factory() as db:
        await add_job(db)
        track = await add_track(env, db, content=None)
        assert await ensure_stage_rows(db, env.settings, [track], env.hub) == []


async def test_ensure_skips_a_disc_backup_folder(env: Env) -> None:
    async with env.factory() as db:
        await add_job(db)
        track = await add_track(env, db, kind=TrackKind.DISC_BACKUP)
        assert await ensure_stage_rows(db, env.settings, [track], env.hub) == []


async def test_ensure_skips_and_logs_a_path_outside_raw(env: Env, caplog: pytest.LogCaptureFixture) -> None:
    async with env.factory() as db:
        await add_job(db)
        track = await add_track(env, db)
        track.output_path = "/elsewhere/t.mkv"
        with caplog.at_level(logging.WARNING, logger="arm_backend.staging"):
            assert await ensure_stage_rows(db, env.settings, [track], env.hub) == []
    assert "outside its raw dir" in caplog.text


async def test_ensure_without_a_hub_inserts_silently(env: Env) -> None:
    async with env.factory() as db:
        await add_job(db)
        track = await add_track(env, db)
        created = await ensure_stage_rows(db, env.settings, [track])
    assert len(created) == 1
    assert env.hub.calls == []


async def test_stage_for_track_finds_the_row_or_none(env: Env) -> None:
    async with env.factory() as db:
        await add_job(db)
        track = await add_track(env, db)
        stage = await add_stage(env, db, track)
        found = await stage_for_track(db, track.id)
        missing = await stage_for_track(db, "trk_none")
    assert found is stage
    assert missing is None


async def test_payload_shape_and_a_raw_status_string(env: Env) -> None:
    async with env.factory() as db:
        await add_job(db)
        track = await add_track(env, db)
        stage = await add_stage(env, db, track, bytes_durable=7, attempts=2, last_error="e", linked=True)
    assert stage_payload(stage) == {
        "track_id": track.id,
        "job_id": JOB,
        "stage_id": stage.id,
        "status": "pending",
        "attempts": 2,
        "last_error": "e",
        "bytes_durable": 7,
        "linked": True,
    }
    stage.status = "from_a_newer_build"  # type: ignore[assignment]
    assert stage_payload(stage)["status"] == "from_a_newer_build"


async def _seed_staged_with_tasks(
    env: Env, statuses: list[TranscodeTaskStatus], track_id: str = "trk_a", *, with_job: bool = True
) -> Path:
    """A STAGED row with a real staged file and one task per status; returns the staged file."""
    async with env.factory() as db:
        if with_job:
            await add_job(db)
        track = await add_track(env, db, track_id)
        stage = await add_stage(env, db, track, status=StageStatus.STAGED)
        staged = Path(stage.dest_path)
        staged.parent.mkdir(parents=True, exist_ok=True)
        staged.write_bytes(b"staged")
        for n, status in enumerate(statuses):
            db.add(
                TranscodeTask(
                    id=f"txt_{track_id}_{n}",
                    session_application_id="sap_x",
                    source_track_id=track.id,
                    status=status,
                    output_path=f"out_{track_id}_{n}.mkv",
                )
            )
        await db.commit()
    return staged


async def _release(env: Env, track_id: str = "trk_a") -> list[Path]:
    async with env.factory() as db:
        released = await release_if_settled(db, track_id)
        await db.commit()
    return released


async def _stage_rows(env: Env) -> list[TrackStage]:
    async with env.factory() as db:
        return list((await db.execute(select(TrackStage))).scalars().all())


@pytest.mark.parametrize(
    ("statuses", "expected"),
    [
        ([TranscodeTaskStatus.DONE], False),
        ([TranscodeTaskStatus.DONE, TranscodeTaskStatus.DONE], False),
        ([TranscodeTaskStatus.DONE, TranscodeTaskStatus.QUEUED], True),
        ([TranscodeTaskStatus.DONE, TranscodeTaskStatus.IN_PROGRESS], True),
        ([TranscodeTaskStatus.DONE, TranscodeTaskStatus.FAILED], True),
    ],
)
async def test_another_task_that_is_not_done_still_reads_the_stage(
    env: Env, statuses: list[TranscodeTaskStatus], expected: bool
) -> None:
    """Mirrors `_releasable`: the first task is the asker; any other not DONE (a FAILED one retries) counts."""
    await _seed_staged_with_tasks(env, statuses)
    async with env.factory() as db:
        tasks = (await db.execute(select(TranscodeTask).order_by(TranscodeTask.output_path))).scalars().all()
        assert await has_other_unfinished_task(db, "trk_a", tasks[0].id) is expected


async def test_a_track_with_no_other_task_has_no_other_reader(env: Env) -> None:
    await _seed_staged_with_tasks(env, [])
    async with env.factory() as db:
        assert await has_other_unfinished_task(db, "trk_a", "txt_none") is False


async def test_release_drops_the_row_and_returns_the_copy_to_unlink_once_every_task_is_done(env: Env) -> None:
    staged = await _seed_staged_with_tasks(env, [TranscodeTaskStatus.DONE, TranscodeTaskStatus.DONE])
    assert await _release(env) == [staged]
    assert staged.exists()  # unlinking is the caller's job, after its commit
    assert await _stage_rows(env) == []


@pytest.mark.parametrize(
    "other", [TranscodeTaskStatus.QUEUED, TranscodeTaskStatus.IN_PROGRESS, TranscodeTaskStatus.FAILED]
)
async def test_release_keeps_the_row_while_any_task_is_not_done(env: Env, other: TranscodeTaskStatus) -> None:
    staged = await _seed_staged_with_tasks(env, [TranscodeTaskStatus.DONE, other])
    assert await _release(env) == []
    assert staged.exists()
    assert len(await _stage_rows(env)) == 1


@pytest.mark.parametrize("settled_as", [TranscodeTaskStatus.DONE, TranscodeTaskStatus.FAILED])
async def test_once_the_job_settles_a_staged_track_no_task_reads_is_released(
    env: Env, settled_as: TranscodeTaskStatus
) -> None:
    """A track staged as it finished ripping that no session encodes would otherwise keep its copy for good."""
    taskless = await _seed_staged_with_tasks(env, [], "trk_a")
    encoded = await _seed_staged_with_tasks(env, [settled_as], "trk_b", with_job=False)
    released = await _release(env, "trk_b")
    assert taskless in released
    assert (encoded in released) is (settled_as == TranscodeTaskStatus.DONE)
    assert [s.track_id for s in await _stage_rows(env)] == ([] if settled_as == TranscodeTaskStatus.DONE else ["trk_b"])


@pytest.mark.parametrize("live", [TranscodeTaskStatus.QUEUED, TranscodeTaskStatus.IN_PROGRESS])
async def test_a_staged_track_no_task_reads_is_kept_while_the_job_still_transcodes(
    env: Env, live: TranscodeTaskStatus
) -> None:
    await _seed_staged_with_tasks(env, [], "trk_a")
    await _seed_staged_with_tasks(env, [TranscodeTaskStatus.DONE], "trk_b", with_job=False)
    await _seed_staged_with_tasks(env, [live], "trk_c", with_job=False)
    released = await _release(env, "trk_b")
    assert [p.name for p in released] == ["trk_b.mkv"]
    assert sorted(s.track_id for s in await _stage_rows(env)) == ["trk_a", "trk_c"]


async def test_release_without_a_stage_row_does_nothing(env: Env) -> None:
    async with env.factory() as db:
        assert await release_if_settled(db, "trk_none") == []


async def test_a_rolled_back_release_keeps_the_row(env: Env) -> None:
    await _seed_staged_with_tasks(env, [TranscodeTaskStatus.DONE])
    async with env.factory() as db:
        assert await release_if_settled(db, "trk_a") != []
        await db.rollback()
    assert len(await _stage_rows(env)) == 1


async def _exclude(env: Env, track_id: str = "trk_a") -> None:
    async with env.factory() as db:
        track = await db.get(Track, track_id)
        assert track is not None
        track.excluded = True
        await db.commit()


async def _release_excluded(env: Env, track_id: str = "trk_a") -> list[Path]:
    async with env.factory() as db:
        released = await release_excluded_stage(db, track_id)
        await db.commit()
    unlink_staged_copies(released)
    return released


@pytest.mark.parametrize("settled", [TranscodeTaskStatus.DONE, TranscodeTaskStatus.FAILED])
async def test_excluding_a_staged_track_releases_its_stage(env: Env, settled: TranscodeTaskStatus) -> None:
    staged = await _seed_staged_with_tasks(env, [settled])
    await _exclude(env)
    assert await _release_excluded(env) == [staged]
    assert await _stage_rows(env) == []
    assert not staged.exists()


@pytest.mark.parametrize("live", [TranscodeTaskStatus.QUEUED, TranscodeTaskStatus.IN_PROGRESS])
async def test_an_excluded_track_with_a_live_task_keeps_its_stage(env: Env, live: TranscodeTaskStatus) -> None:
    staged = await _seed_staged_with_tasks(env, [TranscodeTaskStatus.DONE, live])
    await _exclude(env)
    assert await _release_excluded(env) == []
    assert staged.exists()
    assert len(await _stage_rows(env)) == 1


async def test_a_rolled_back_exclude_keeps_the_staged_file(env: Env) -> None:
    staged = await _seed_staged_with_tasks(env, [])
    await _exclude(env)
    async with env.factory() as db:
        assert await release_excluded_stage(db, "trk_a") == [staged]
        await db.rollback()
    assert staged.exists()
    assert len(await _stage_rows(env)) == 1


async def test_a_track_still_enabled_keeps_its_stage(env: Env) -> None:
    staged = await _seed_staged_with_tasks(env, [])
    assert await _release_excluded(env) == []
    assert staged.exists()


async def test_releasing_an_unknown_or_unstaged_track_does_nothing(env: Env) -> None:
    async with env.factory() as db:
        await add_job(db)
        track = await add_track(env, db)
        track.excluded = True
        await db.commit()
    assert await _release_excluded(env, "trk_none") == []
    assert await _release_excluded(env) == []


async def _seed_excluded_copying(env: Env, tasks: list[TranscodeTaskStatus]) -> None:
    async with env.factory() as db:
        await add_job(db)
        track = await add_track(env, db)
        track.excluded = True
        await add_stage(env, db, track, status=StageStatus.COPYING)
        for n, status in enumerate(tasks):
            db.add(
                TranscodeTask(
                    id=f"txt_{n}",
                    session_application_id="sap_x",
                    source_track_id="trk_a",
                    status=status,
                    output_path="o",
                )
            )
        await db.commit()


async def test_an_excluded_track_mid_copy_has_its_row_deleted(env: Env) -> None:
    """The caller then stops the copy, which removes its own files."""
    await _seed_excluded_copying(env, [])
    async with env.factory() as db:
        assert [p.name for p in await release_excluded_stage(db, "trk_a")] == ["trk_a.mkv"]
        await db.commit()
    assert await _stage_rows(env) == []


async def test_an_excluded_track_mid_copy_with_a_live_task_keeps_its_stage(env: Env) -> None:
    await _seed_excluded_copying(env, [TranscodeTaskStatus.QUEUED])
    async with env.factory() as db:
        assert await release_excluded_stage(db, "trk_a") == []
    assert len(await _stage_rows(env)) == 1


def test_unlink_removes_the_files(tmp_path: Path) -> None:
    staged = [tmp_path / "a.mkv", tmp_path / "b.mkv"]
    for path in staged:
        path.write_bytes(b"x")
    unlink_staged_copies(staged)
    assert not any(path.exists() for path in staged)


def test_unlink_of_nothing_or_a_missing_file_is_a_no_op(tmp_path: Path) -> None:
    unlink_staged_copies([])
    unlink_staged_copies([tmp_path / "gone.mkv"])


def test_unlink_logs_a_file_that_will_not_go(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def _boom(self: Path, missing_ok: bool = False) -> None:
        raise PermissionError("read-only")

    monkeypatch.setattr(Path, "unlink", _boom)
    with caplog.at_level(logging.WARNING, logger="arm_backend.staging"):
        unlink_staged_copies([tmp_path / "t.mkv"])
    assert "staged copy not removed" in caplog.text


# --- a stage retry requeues the encode tasks its failure failed ---------------

_STAGE_FAILED = "staging the source failed: source file is gone"


async def _seed_failed_stage_with_tasks(env: Env, errors: dict[str, str | None]) -> None:
    """A FAILED stage, a FAILED (settled) application and one FAILED task per id with the given error."""
    async with env.factory() as db:
        await add_job(db)
        track = await add_track(env, db)
        await add_stage(env, db, track, status=StageStatus.FAILED, attempts=3, last_error="source file is gone")
        db.add(
            SessionApplication(
                id="sap_x", session_id="ses_x", job_id=JOB, status=SessionApplicationStatus.FAILED, overwrite=False
            )
        )
        for task_id, error in errors.items():
            db.add(
                TranscodeTask(
                    id=task_id,
                    session_application_id="sap_x",
                    source_track_id=track.id,
                    status=TranscodeTaskStatus.FAILED,
                    attempts=1,
                    last_error=error,
                    output_path=f"{task_id}.mkv",
                )
            )
        await db.commit()


async def _retry_stage(env: Env) -> None:
    async with env.factory() as db:
        stage = await stage_for_track(db, "trk_a")
        assert stage is not None
        await retry_failed_stage(db, env.hub, stage)  # type: ignore[arg-type]
        await db.commit()


async def _tasks(env: Env) -> dict[str, TranscodeTask]:
    async with env.factory() as db:
        return {t.id: t for t in (await db.execute(select(TranscodeTask))).scalars().all()}


async def test_a_stage_retry_requeues_the_task_its_failure_failed_and_reopens_the_application(env: Env) -> None:
    await _seed_failed_stage_with_tasks(env, {"txt_enc": _STAGE_FAILED})

    await _retry_stage(env)

    task = (await _tasks(env))["txt_enc"]
    assert (task.status, task.last_error, task.attempts) == (TranscodeTaskStatus.QUEUED, None, 1)
    async with env.factory() as db:
        application = (await db.execute(select(SessionApplication))).scalar_one()
    assert application.status == SessionApplicationStatus.RUNNING
    assert env.hub.types() == ["task.retried", "stage.retried"]
    assert (await _stage_rows(env))[0].status == StageStatus.PENDING


async def test_a_stage_retry_leaves_tasks_failed_for_other_reasons(env: Env) -> None:
    await _seed_failed_stage_with_tasks(env, {"txt_spawn": "transcode container could not start", "txt_none": None})

    await _retry_stage(env)

    tasks = await _tasks(env)
    assert {t.status for t in tasks.values()} == {TranscodeTaskStatus.FAILED}
    assert tasks["txt_spawn"].last_error == "transcode container could not start"
    assert env.hub.types() == ["stage.retried"]


async def test_the_restaged_copy_is_released_once_the_requeued_encode_is_done(env: Env) -> None:
    await _seed_failed_stage_with_tasks(env, {"txt_enc": _STAGE_FAILED})
    await _retry_stage(env)
    async with env.factory() as db:
        stage = await stage_for_track(db, "trk_a")
        assert stage is not None
        stage.status = StageStatus.STAGED  # the stager copied it again
        task = (await db.execute(select(TranscodeTask))).scalar_one()
        task.status = TranscodeTaskStatus.DONE  # the requeued encode finished
        await db.commit()

    assert await _release(env) == [Path(stage.dest_path)]
    assert await _stage_rows(env) == []
