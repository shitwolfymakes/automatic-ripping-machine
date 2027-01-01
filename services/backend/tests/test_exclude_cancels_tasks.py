"""Disabling (excluding) a track cancels its transcode work: queued and failed tasks are deleted at once, a
running one is cancelled through the dispatcher after the commit, its stage is released, and each touched
session application settles right away."""

from __future__ import annotations

import asyncio
from pathlib import Path
import pytest
from sqlmodel import select

from arm_backend import early_staging, transcode_dispatcher
from arm_backend import transcode_dispatcher as tdmod
from arm_backend.early_staging import stage_selection_change
from arm_backend.staging import ensure_stage_rows
from arm_backend.routers import transcoder as transcoder_router
from arm_backend.task_cancel import cancel_requested, cancelling, settle_after_cancel
from arm_backend.transcode_apply import aggregate_session_application
from arm_backend.transcode_dispatcher import TranscodeDispatcher, cancel_running_task
from arm_common import (
    SessionApplication,
    SessionApplicationStatus,
    StageStatus,
    Track,
    TrackStage,
    TranscodeTask,
    TranscodeTaskStatus,
)
from tests._logs import LineCapture
from tests._stage_env import JOB, Env, add_job, add_stage, add_track

APP = "sap_01JZXR7K3M5Q8N4VWA00000001"


@pytest.fixture
def cancelled(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Records the running tasks the exclude hook hands to the dispatcher after the commit."""
    calls: list[str] = []
    monkeypatch.setattr(early_staging, "cancel_running_task", calls.append)
    monkeypatch.setattr(early_staging, "wake_active_stager", lambda: None)
    return calls


async def _seed(
    env: Env,
    tasks: dict[str, TranscodeTaskStatus],
    *,
    stage_status: StageStatus | None = StageStatus.PENDING,
    app_status: SessionApplicationStatus = SessionApplicationStatus.RUNNING,
) -> Path:
    """A job, one DONE track per task (`trk_<suffix>` for `txt_<suffix>`), each with a stage row and one task
    of the application; returns the first track's staged file (written when its stage is STAGED)."""
    staged: Path | None = None
    async with env.factory() as db:
        await add_job(db)
        db.add(SessionApplication(id=APP, session_id="ses_x", job_id=JOB, status=app_status, overwrite=False))
        for index, (task_id, status) in enumerate(tasks.items(), start=1):
            track = await add_track(env, db, f"trk_{task_id[4:]}", index=index)
            if stage_status is not None:
                stage = await add_stage(env, db, track, status=stage_status)
                if staged is None:
                    staged = Path(stage.dest_path)
                    if stage_status == StageStatus.STAGED:
                        staged.parent.mkdir(parents=True, exist_ok=True)
                        staged.write_bytes(b"staged")
            db.add(
                TranscodeTask(
                    id=task_id,
                    session_application_id=APP,
                    source_track_id=track.id,
                    status=status,
                    output_path=f"{task_id}.mkv",
                )
            )
        await db.commit()
    return staged or Path()


async def _exclude(env: Env, track_ids: list[str], *, hub: bool = True) -> None:
    async with env.factory() as db:
        tracks = [t for tid in track_ids if (t := await db.get(Track, tid)) is not None]
        for track in tracks:
            track.excluded = True
        await db.flush()
        await stage_selection_change(db, tracks, hub=env.hub if hub else None)  # type: ignore[arg-type]
        await db.commit()


async def _task_ids(env: Env) -> list[str]:
    async with env.factory() as db:
        return sorted(t.id for t in (await db.execute(select(TranscodeTask))).scalars().all())


async def _stage_tracks(env: Env) -> list[str]:
    async with env.factory() as db:
        return sorted(s.track_id for s in (await db.execute(select(TrackStage))).scalars().all())


async def _application(env: Env) -> SessionApplication:
    async with env.factory() as db:
        application = await db.get(SessionApplication, APP)
        assert application is not None
        return application


async def test_excluding_a_track_cancels_its_queued_task_and_releases_its_pending_stage(
    env: Env, cancelled: list[str]
) -> None:
    """Nothing is left waiting: the task row is gone, the stage row is gone, and the application, which
    covered only this track, is CANCELLED right after the commit (not left to the orphan sweep's FAILED)."""
    await _seed(env, {"txt_a": TranscodeTaskStatus.QUEUED})
    await _exclude(env, ["trk_a"])
    assert await _task_ids(env) == []
    assert await _stage_tracks(env) == []
    assert cancelled == []
    application = await _application(env)
    assert application.status == SessionApplicationStatus.CANCELLED
    assert application.completed_at is not None
    assert env.hub.types() == ["task.deleted", "session.cancelled", "stage.released"]
    deleted = env.hub.calls[0]
    assert deleted["payload"] == {"task_id": "txt_a", "session_application_id": APP}
    assert deleted["job_id"] == JOB and deleted["track_id"] == "trk_a"


async def test_excluding_a_track_deletes_its_failed_task_so_no_retry_can_restage_it(
    env: Env, cancelled: list[str]
) -> None:
    await _seed(env, {"txt_a": TranscodeTaskStatus.FAILED}, stage_status=None)
    await _exclude(env, ["trk_a"])
    assert await _task_ids(env) == []
    async with env.factory() as db:
        track = await db.get(Track, "trk_a")
        assert track is not None
        assert await ensure_stage_rows(db, env.settings, [track]) == []
    assert await _stage_tracks(env) == []


async def test_excluding_a_track_removes_the_partial_output_of_its_failed_task(
    env: Env, cancelled: list[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The failed encode left `<output>.arm-inprogress` behind; once the row is deleted nothing else names it."""
    media = tmp_path / "media"
    media.mkdir()
    partial = media / "txt_a.mkv.arm-inprogress"
    partial.write_text("half")
    monkeypatch.setattr(early_staging.settings, "MEDIA_ROOT", str(media))
    await _seed(env, {"txt_a": TranscodeTaskStatus.FAILED}, stage_status=None)
    await _exclude(env, ["trk_a"])
    assert await _task_ids(env) == []
    assert not partial.exists()


async def test_excluding_a_track_with_a_running_task_cancels_it_after_the_commit_and_keeps_its_stage(
    env: Env, cancelled: list[str]
) -> None:
    staged = await _seed(env, {"txt_a": TranscodeTaskStatus.IN_PROGRESS}, stage_status=StageStatus.STAGED)
    await _exclude(env, ["trk_a"])
    assert cancelled == ["txt_a"]
    assert await _task_ids(env) == ["txt_a"]
    assert await _stage_tracks(env) == ["trk_a"]
    assert staged.exists()
    assert (await _application(env)).status == SessionApplicationStatus.RUNNING


async def test_a_rolled_back_exclusion_cancels_no_running_task(env: Env, cancelled: list[str]) -> None:
    await _seed(env, {"txt_a": TranscodeTaskStatus.IN_PROGRESS}, stage_status=StageStatus.STAGED)
    async with env.factory() as db:
        track = await db.get(Track, "trk_a")
        assert track is not None
        track.excluded = True
        await stage_selection_change(db, [track], hub=env.hub)  # type: ignore[arg-type]
        await db.rollback()
    assert cancelled == []


async def test_the_dispatchers_cancel_of_an_excluded_tracks_running_task_releases_its_stage_and_settles(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    staged = await _seed(env, {"txt_a": TranscodeTaskStatus.IN_PROGRESS}, stage_status=StageStatus.STAGED)
    async with env.factory() as db:
        track = await db.get(Track, "trk_a")
        assert track is not None
        track.excluded = True
        await db.commit()

    async def _no_grace(_secs: float) -> None:
        return None

    monkeypatch.setattr(tdmod.asyncio, "sleep", _no_grace)
    dispatcher = TranscodeDispatcher(env.settings, env.factory, None, env.hub)  # type: ignore[arg-type]
    await dispatcher.cancel_running("txt_a")
    assert await _task_ids(env) == []
    assert await _stage_tracks(env) == []
    assert not staged.exists()
    assert (await _application(env)).status == SessionApplicationStatus.CANCELLED
    assert env.hub.types()[-3:] == ["task.deleted", "session.cancelled", "stage.released"]


async def test_cancelling_the_last_running_task_frees_the_job_staged_copies_and_cancels_the_application(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The UI's own cancel of a job's last running task: nothing reads a staged copy again, so the cancelled
    track's own copy and that of a track with no task are freed (rows gone, files unlinked after the commit);
    the application, left with no task, is CANCELLED through the same settle the exclude hook uses."""
    staged = await _seed(env, {"txt_a": TranscodeTaskStatus.IN_PROGRESS}, stage_status=StageStatus.STAGED)
    async with env.factory() as db:
        idle = await add_track(env, db, "trk_idle", index=2)
        idle_stage = await add_stage(env, db, idle, status=StageStatus.STAGED)
        idle_file = Path(idle_stage.dest_path)
        idle_file.parent.mkdir(parents=True, exist_ok=True)
        idle_file.write_bytes(b"staged")
        await db.commit()

    async def _no_grace(_secs: float) -> None:
        return None

    monkeypatch.setattr(tdmod.asyncio, "sleep", _no_grace)
    await TranscodeDispatcher(env.settings, env.factory, None, env.hub).cancel_running("txt_a")  # type: ignore[arg-type]
    assert await _task_ids(env) == []
    assert await _stage_tracks(env) == []
    assert not staged.exists()
    assert not idle_file.exists()
    assert (await _application(env)).status == SessionApplicationStatus.CANCELLED


async def test_cancelling_one_of_two_live_tasks_frees_nothing_the_other_still_reads(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    staged = await _seed(
        env,
        {"txt_a": TranscodeTaskStatus.IN_PROGRESS, "txt_b": TranscodeTaskStatus.QUEUED},
        stage_status=StageStatus.STAGED,
    )
    async with env.factory() as db:
        stage_b = (await db.execute(select(TrackStage).where(TrackStage.track_id == "trk_b"))).scalar_one()
        other = Path(stage_b.dest_path)
        other.parent.mkdir(parents=True, exist_ok=True)
        other.write_bytes(b"staged")

    async def _no_grace(_secs: float) -> None:
        return None

    monkeypatch.setattr(tdmod.asyncio, "sleep", _no_grace)
    await TranscodeDispatcher(env.settings, env.factory, None, env.hub).cancel_running("txt_a")  # type: ignore[arg-type]
    assert await _task_ids(env) == ["txt_b"]
    assert await _stage_tracks(env) == ["trk_a", "trk_b"]
    assert staged.exists() and other.exists()
    assert (await _application(env)).status == SessionApplicationStatus.RUNNING


async def test_a_transcoder_honouring_the_cancel_with_fail_announces_no_failure(
    env: Env, monkeypatch: pytest.MonkeyPatch, job_log: LineCapture
) -> None:
    """The transcoder answers the cancel with `/fail` "cancelled by user" inside the grace window: the task is
    recorded FAILED silently (no `task.failed`, no settle, no job-log failure), and the delete then settles
    the application to CANCELLED, the only outcome announced."""
    await _seed(env, {"txt_a": TranscodeTaskStatus.IN_PROGRESS})
    async with env.factory() as db:
        task = await db.get(TranscodeTask, "txt_a")
        assert task is not None
        task.claimed_by = "arm-transcode-a"
        await db.commit()

    async def _transcoder_fails_the_task(_secs: float) -> None:
        assert cancel_requested("txt_a")
        async with env.factory() as db:
            await transcoder_router.fail(
                "txt_a",
                transcoder_router.FailTaskRequest(last_error="cancelled by user"),
                db=db,
                x_arm_hostname="arm-transcode-a",
                hub=env.hub,  # type: ignore[arg-type]
            )
        assert (await _application(env)).status == SessionApplicationStatus.RUNNING

    monkeypatch.setattr(tdmod.asyncio, "sleep", _transcoder_fails_the_task)
    await TranscodeDispatcher(env.settings, env.factory, None, env.hub).cancel_running("txt_a")  # type: ignore[arg-type]
    assert not cancel_requested("txt_a")
    assert await _task_ids(env) == []
    assert (await _application(env)).status == SessionApplicationStatus.CANCELLED
    assert env.hub.types() == ["task.cancel", "task.deleted", "session.cancelled"]
    assert job_log.lines(event="transcode.failed") == []
    assert job_log.lines(event="session.completed") == []


async def test_a_sibling_finishing_inside_the_cancel_window_announces_no_partial(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Task A is being cancelled and its transcoder answers with `/fail`; sibling B completes inside the
    same grace window. B's settle ignores the cancel-marked A, so nothing announces `session.partial`: the
    application ends DONE (B done), announced once."""
    await _seed(env, {"txt_a": TranscodeTaskStatus.IN_PROGRESS, "txt_b": TranscodeTaskStatus.IN_PROGRESS})
    async with env.factory() as db:
        for task_id in ("txt_a", "txt_b"):
            task = await db.get(TranscodeTask, task_id)
            assert task is not None
            task.claimed_by = "arm-transcode-a"
        await db.commit()

    async def _a_fails_and_b_completes(_secs: float) -> None:
        async with env.factory() as db:
            await transcoder_router.fail(
                "txt_a",
                transcoder_router.FailTaskRequest(last_error="cancelled by user"),
                db=db,
                x_arm_hostname="arm-transcode-a",
                hub=env.hub,  # type: ignore[arg-type]
            )
        async with env.factory() as db:
            await transcoder_router.complete(
                "txt_b",
                transcoder_router.CompleteTaskRequest(output_path="txt_b.mkv"),
                db=db,
                x_arm_hostname="arm-transcode-a",
                hub=env.hub,  # type: ignore[arg-type]
            )
        assert (await _application(env)).status != SessionApplicationStatus.DONE_PARTIAL

    monkeypatch.setattr(tdmod.asyncio, "sleep", _a_fails_and_b_completes)
    await TranscodeDispatcher(env.settings, env.factory, None, env.hub).cancel_running("txt_a")  # type: ignore[arg-type]
    assert await _task_ids(env) == ["txt_b"]
    assert (await _application(env)).status == SessionApplicationStatus.DONE
    sessions = [t for t in env.hub.types() if t.startswith("session.")]
    assert sessions == ["session.completed"]


async def test_a_cancelled_task_completing_inside_the_window_leaves_the_settle_to_the_delete(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The only task completes DONE inside its cancel's grace window: its own settle ignores it (it is being
    cancelled), and the cancel's delete settles the emptied application to CANCELLED."""
    await _seed(env, {"txt_a": TranscodeTaskStatus.IN_PROGRESS})
    async with env.factory() as db:
        task = await db.get(TranscodeTask, "txt_a")
        assert task is not None
        task.claimed_by = "arm-transcode-a"
        await db.commit()

    async def _a_completes(_secs: float) -> None:
        async with env.factory() as db:
            await transcoder_router.complete(
                "txt_a",
                transcoder_router.CompleteTaskRequest(output_path="txt_a.mkv"),
                db=db,
                x_arm_hostname="arm-transcode-a",
                hub=env.hub,  # type: ignore[arg-type]
            )
        assert (await _application(env)).status == SessionApplicationStatus.RUNNING

    monkeypatch.setattr(tdmod.asyncio, "sleep", _a_completes)
    await TranscodeDispatcher(env.settings, env.factory, None, env.hub).cancel_running("txt_a")  # type: ignore[arg-type]
    assert await _task_ids(env) == []
    assert (await _application(env)).status == SessionApplicationStatus.CANCELLED
    sessions = [t for t in env.hub.types() if t.startswith("session.")]
    assert sessions == ["session.cancelled"]


def test_two_overlapping_cancels_of_one_task_keep_it_marked_until_both_end() -> None:
    with cancelling("txt_a"):
        with cancelling("txt_a"):
            assert cancel_requested("txt_a")
        assert cancel_requested("txt_a")
    assert not cancel_requested("txt_a")


async def test_a_failed_cancel_still_forgets_the_task(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    async def _interrupted(_secs: float) -> None:
        raise RuntimeError("cancelled mid-grace")

    monkeypatch.setattr(tdmod.asyncio, "sleep", _interrupted)
    with pytest.raises(RuntimeError):
        await TranscodeDispatcher(env.settings, env.factory, None, env.hub).cancel_running("txt_a")  # type: ignore[arg-type]
    assert not cancel_requested("txt_a")


async def test_excluding_one_of_two_tracks_leaves_the_application_to_settle_when_the_other_task_ends(
    env: Env, cancelled: list[str]
) -> None:
    await _seed(env, {"txt_a": TranscodeTaskStatus.QUEUED, "txt_b": TranscodeTaskStatus.QUEUED})
    await _exclude(env, ["trk_a"])
    assert await _task_ids(env) == ["txt_b"]
    assert (await _application(env)).status == SessionApplicationStatus.RUNNING
    async with env.factory() as db:
        task = await db.get(TranscodeTask, "txt_b")
        application = await db.get(SessionApplication, APP)
        assert task is not None and application is not None
        task.status = TranscodeTaskStatus.DONE
        await db.flush()
        outcome = await aggregate_session_application(db, application)
        await db.commit()
    assert outcome.event_type == "session.completed"
    assert (await _application(env)).status == SessionApplicationStatus.DONE


async def test_excluding_the_failed_track_of_a_partial_application_settles_it_done(
    env: Env, cancelled: list[str]
) -> None:
    await _seed(
        env,
        {"txt_a": TranscodeTaskStatus.FAILED, "txt_b": TranscodeTaskStatus.DONE},
        app_status=SessionApplicationStatus.DONE_PARTIAL,
    )
    await _exclude(env, ["trk_a"])
    assert await _task_ids(env) == ["txt_b"]
    assert (await _application(env)).status == SessionApplicationStatus.DONE
    assert "session.completed" in env.hub.types()


async def test_excluding_without_a_hub_still_cancels_and_settles(env: Env, cancelled: list[str]) -> None:
    await _seed(env, {"txt_a": TranscodeTaskStatus.QUEUED})
    await _exclude(env, ["trk_a"], hub=False)
    assert await _task_ids(env) == []
    assert await _stage_tracks(env) == []
    assert (await _application(env)).status == SessionApplicationStatus.CANCELLED
    assert env.hub.types() == []


async def test_excluding_a_track_leaves_its_done_task(env: Env, cancelled: list[str]) -> None:
    await _seed(
        env,
        {"txt_a": TranscodeTaskStatus.DONE},
        stage_status=None,
        app_status=SessionApplicationStatus.DONE,
    )
    await _exclude(env, ["trk_a"])
    assert await _task_ids(env) == ["txt_a"]
    assert env.hub.types() == []


@pytest.mark.parametrize("app_status", [SessionApplicationStatus.WAITING_IDENTIFY, SessionApplicationStatus.CANCELLED])
async def test_settling_after_a_cancel_leaves_a_parked_or_cancelled_application(
    env: Env, app_status: SessionApplicationStatus
) -> None:
    await _seed(env, {}, app_status=app_status)
    async with env.factory() as db:
        await settle_after_cancel(db, env.hub, APP)  # type: ignore[arg-type]
        await db.commit()
    assert (await _application(env)).status == app_status
    assert env.hub.types() == []


async def test_settling_after_a_cancel_of_a_missing_application_does_nothing(env: Env) -> None:
    async with env.factory() as db:
        await settle_after_cancel(db, env.hub, "sap_gone")  # type: ignore[arg-type]
    assert env.hub.types() == []


async def test_settling_an_application_already_settled_emits_nothing_again(env: Env) -> None:
    await _seed(env, {"txt_a": TranscodeTaskStatus.DONE}, stage_status=None, app_status=SessionApplicationStatus.DONE)
    async with env.factory() as db:
        await settle_after_cancel(db, env.hub, APP)  # type: ignore[arg-type]
        await db.commit()
    assert (await _application(env)).status == SessionApplicationStatus.DONE
    assert env.hub.types() == []


async def test_cancel_running_task_hands_the_task_to_the_running_dispatchers_tracked_cancels(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[str] = []
    dispatcher = TranscodeDispatcher(env.settings, env.factory, None, env.hub)  # type: ignore[arg-type]

    async def _cancel_running(task_id: str) -> None:
        seen.append(task_id)

    monkeypatch.setattr(dispatcher, "cancel_running", _cancel_running)
    monkeypatch.setattr(transcode_dispatcher, "_active_dispatcher", dispatcher)
    cancel_running_task("txt_a")
    assert len(dispatcher.background_cancels) == 1
    await asyncio.wait(dispatcher.background_cancels.pending())
    await asyncio.sleep(0)
    assert seen == ["txt_a"]
    assert len(dispatcher.background_cancels) == 0


async def test_the_routes_background_cancel_announces_no_failure(
    env: Env, monkeypatch: pytest.MonkeyPatch, job_log: LineCapture
) -> None:
    """The task DELETE route's cancel (`cancel_in_background`, held by the dispatcher's tracked cancels): the
    transcoder's `/fail` inside the grace window is recorded silently, and the delete settles the application
    to CANCELLED, the only outcome announced."""
    await _seed(env, {"txt_a": TranscodeTaskStatus.IN_PROGRESS})
    async with env.factory() as db:
        task = await db.get(TranscodeTask, "txt_a")
        assert task is not None
        task.claimed_by = "arm-transcode-a"
        await db.commit()

    async def _transcoder_fails_the_task(_secs: float) -> None:
        assert cancel_requested("txt_a")
        async with env.factory() as db:
            await transcoder_router.fail(
                "txt_a",
                transcoder_router.FailTaskRequest(last_error="cancelled by user"),
                db=db,
                x_arm_hostname="arm-transcode-a",
                hub=env.hub,  # type: ignore[arg-type]
            )

    monkeypatch.setattr(tdmod.asyncio, "sleep", _transcoder_fails_the_task)
    dispatcher = TranscodeDispatcher(env.settings, env.factory, None, env.hub)  # type: ignore[arg-type]
    dispatcher.cancel_in_background("txt_a")
    assert len(dispatcher.background_cancels) == 1
    await asyncio.wait(dispatcher.background_cancels.pending())
    assert not cancel_requested("txt_a")
    assert await _task_ids(env) == []
    assert (await _application(env)).status == SessionApplicationStatus.CANCELLED
    assert env.hub.types() == ["task.cancel", "task.deleted", "session.cancelled"]
    assert job_log.lines(event="transcode.failed") == []
    assert job_log.lines(event="session.completed") == []


def test_cancel_running_task_without_a_dispatcher_does_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(transcode_dispatcher, "_active_dispatcher", None)
    cancel_running_task("txt_a")  # no running loop needed: nothing is scheduled
