"""`arm_backend.partial_outputs`: the `.arm-inprogress` leftovers of this ARM's own tasks."""

from __future__ import annotations

from pathlib import Path

import pytest

from arm_backend import partial_outputs
from arm_backend.partial_outputs import (
    job_tasks,
    partial_output_paths,
    remove_partial_output,
    remove_partial_outputs,
    stopped_tasks,
    tasks_in_progress,
)
from arm_common import Track, TrackKind, TrackStatus, TranscodeTask, TranscodeTaskStatus

from tests._fakes import FakeSession

QUEUED, IN_PROGRESS, DONE, FAILED = (
    TranscodeTaskStatus.QUEUED,
    TranscodeTaskStatus.IN_PROGRESS,
    TranscodeTaskStatus.DONE,
    TranscodeTaskStatus.FAILED,
)


def _task(task_id: str, status: TranscodeTaskStatus, output_path: str | None, track_id: str = "trk_x") -> TranscodeTask:
    return TranscodeTask(
        id=task_id,
        session_application_id="sap_x",
        source_track_id=track_id,
        status=status,
        output_path=output_path,
        attempts=1,
        progress_pct=0,
    )


def _track(track_id: str, job_id: str) -> Track:
    return Track(
        id=track_id,
        job_id=job_id,
        kind=TrackKind.VIDEO_TITLE,
        index=0,
        source_ref="0",
        status=TrackStatus.DONE,
        attempts=0,
    )


def _partial(media: Path, output_path: str) -> Path:
    path = media / (output_path + ".arm-inprogress")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("partial")
    return path


def test_partial_output_paths_skips_done_unplaced_and_live_paths() -> None:
    tasks = [
        _task("a", QUEUED, "B.mkv"),
        _task("b", FAILED, "A.mkv"),
        _task("c", FAILED, "A.mkv"),
        _task("d", DONE, "Done.mkv"),
        _task("e", QUEUED, None),
        _task("f", FAILED, "Live.mkv"),
    ]
    assert partial_output_paths(tasks, [_task("live", IN_PROGRESS, "Live.mkv")]) == ["A.mkv", "B.mkv"]


def test_remove_partial_output_removes_a_file_and_a_folder(tmp_path: Path) -> None:
    file = _partial(tmp_path, "Movie (2020)/Movie.mkv")
    folder = tmp_path / "Backup (2020).arm-inprogress"
    (folder / "BDMV").mkdir(parents=True)

    assert remove_partial_output(tmp_path, "Movie (2020)/Movie.mkv") is True
    assert remove_partial_output(tmp_path, "Backup (2020)") is True
    assert not file.exists()
    assert not folder.exists()


def test_remove_partial_output_finds_the_partial_of_a_folder_output_named_with_a_trailing_slash(tmp_path: Path) -> None:
    """A data copy's output path is `Title/`; its writer stages in `Title.arm-inprogress`, beside the folder."""
    partial = tmp_path / "Backup Disc.arm-inprogress"
    partial.mkdir()
    (partial / "file.bin").write_text("half")

    assert remove_partial_output(tmp_path, "Backup Disc/") is True
    assert not partial.exists()


def test_remove_partial_output_unlinks_a_symlinked_partial_and_keeps_its_target(tmp_path: Path) -> None:
    target = tmp_path / "Other (2001).mkv"
    target.write_text("whole")
    partial = tmp_path / "Movie.mkv.arm-inprogress"
    partial.symlink_to(target)

    assert remove_partial_output(tmp_path, "Movie.mkv") is True
    assert not partial.is_symlink()
    assert target.read_text() == "whole"


def test_remove_partial_output_refuses_an_empty_path(tmp_path: Path) -> None:
    stray = tmp_path / ".arm-inprogress"
    stray.write_text("not a task's partial")

    assert remove_partial_output(tmp_path, "") is False
    assert stray.exists()


def test_remove_partial_output_without_a_partial_is_false(tmp_path: Path) -> None:
    assert remove_partial_output(tmp_path, "Nothing.mkv") is False


def test_remove_partial_output_never_leaves_the_media_folder(tmp_path: Path) -> None:
    media = tmp_path / "media"
    media.mkdir()
    outside = _partial(tmp_path, "x.mkv")

    assert remove_partial_output(media, "../x.mkv") is False
    assert outside.exists()


def test_remove_partial_output_swallows_a_delete_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    partial = _partial(tmp_path, "Movie.mkv")

    def _locked(_path: Path) -> None:
        raise OSError("locked")

    monkeypatch.setattr(partial_outputs, "remove_path", _locked)
    assert remove_partial_output(tmp_path, "Movie.mkv") is False
    assert partial.exists()


async def test_remove_partial_outputs_with_nothing_to_do_asks_the_database_nothing(tmp_path: Path) -> None:
    db = FakeSession()
    assert await remove_partial_outputs(db, tmp_path, []) == 0
    assert await remove_partial_outputs(db, tmp_path / "missing", [_task("a", FAILED, "A.mkv")]) == 0
    assert db.call_log == []


async def test_remove_partial_outputs_removes_the_given_tasks_own_partials(tmp_path: Path) -> None:
    """A cancelled task is still in progress when its row goes; its own row is not another writer."""
    own = _partial(tmp_path, "Mine.mkv")
    task = _task("txt_mine", IN_PROGRESS, "Mine.mkv")
    db = FakeSession()
    db.rows["transcode_tasks"] = [task]

    assert await remove_partial_outputs(db, tmp_path, [task]) == 1
    assert not own.exists()


async def test_remove_partial_outputs_keeps_a_path_another_task_is_writing(tmp_path: Path) -> None:
    shared = _partial(tmp_path, "Again.mkv")
    old = _task("txt_old", FAILED, "Again.mkv")
    db = FakeSession()
    db.rows["transcode_tasks"] = [old, _task("txt_new", IN_PROGRESS, "Again.mkv")]

    assert await remove_partial_outputs(db, tmp_path, [old]) == 0
    assert shared.exists()


async def test_tasks_in_progress_and_stopped_tasks_partition_by_status() -> None:
    db = FakeSession()
    db.rows["transcode_tasks"] = [
        _task("q", QUEUED, "q"),
        _task("i", IN_PROGRESS, "i"),
        _task("d", DONE, "d"),
        _task("f", FAILED, "f"),
    ]
    assert [t.id for t in await tasks_in_progress(db)] == ["i"]
    assert [t.id for t in await tasks_in_progress(db, except_ids=["i"])] == []
    assert sorted(t.id for t in await stopped_tasks(db)) == ["f", "q"]


async def test_job_tasks_follows_the_jobs_tracks() -> None:
    db = FakeSession()
    db.rows["tracks"] = [_track("trk_1", "job_1"), _track("trk_2", "job_1"), _track("trk_9", "job_9")]
    db.rows["transcode_tasks"] = [
        _task("a", QUEUED, "a", "trk_1"),
        _task("b", DONE, "b", "trk_2"),
        _task("z", QUEUED, "z", "trk_9"),
    ]
    assert sorted(t.id for t in await job_tasks(db, "job_1")) == ["a", "b"]
    assert await job_tasks(db, "job_none") == []
