"""The startup sweep: one test per row of the reconciliation table."""

from __future__ import annotations

import logging
import os
import shutil
from pathlib import Path

import pytest

from arm_backend import stager
from arm_backend.stager import (
    DiskFacts,
    SweepAction,
    classify_stage,
    observe_stage,
    orphan_job_dirs,
    sweep_track_stages,
)
from arm_common import StageStatus
from arm_common.fileops import SourceStamp, inprogress_path
from tests._stage_env import JOB, Env, add_job, add_stage, add_track, load_stage

BYTES = b"ripped bytes"


async def _seed(
    env: Env,
    *,
    status: StageStatus,
    stamped: bool = True,
    **fields: object,
) -> tuple[str, Path, Path]:
    """A stage row (stamped with the source's real stamp unless `stamped` is False); returns id, source, dest."""
    async with env.factory() as db:
        await add_job(db)
        track = await add_track(env, db)
        src = Path(str(track.output_path))
        if stamped:
            stamp = SourceStamp.of(src)
            fields.setdefault("source_size", stamp.size)
            fields.setdefault("source_mtime_ns", stamp.mtime_ns)
        stage = await add_stage(env, db, track, status=status, attempts=2, **fields)
        await db.commit()
        return stage.id, src, Path(stage.dest_path)


async def _sweep(env: Env) -> int:
    async with env.factory() as db:
        count = await sweep_track_stages(db, env.settings)
        await db.commit()
    return count


def _put_dest(src: Path, dest: Path, *, link: bool = False) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    os.link(src, dest) if link else shutil.copy2(src, dest)


@pytest.mark.parametrize("status", [StageStatus.COPYING, StageStatus.STALLED])
async def test_an_interrupted_stage_whose_source_is_gone_fails(env: Env, status: StageStatus) -> None:
    stage_id, src, _ = await _seed(env, status=status)
    src.unlink()
    assert await _sweep(env) == 1
    stage = await load_stage(env, stage_id)
    assert (stage.status, stage.last_error, stage.attempts) == (StageStatus.FAILED, "raw source missing", 2)


async def test_an_interrupted_stage_whose_source_changed_is_reset(env: Env) -> None:
    stage_id, src, dest = await _seed(env, status=StageStatus.COPYING, bytes_durable=5, linked=False)
    _put_dest(src, dest)
    inprogress_path(dest).write_bytes(b"tmp")
    src.write_bytes(b"re-ripped with other bytes")
    assert await _sweep(env) == 1
    stage = await load_stage(env, stage_id)
    assert stage.status == StageStatus.PENDING
    assert (stage.bytes_durable, stage.source_size, stage.source_mtime_ns, stage.linked) == (0, None, None, None)
    assert not dest.exists() and not inprogress_path(dest).exists()
    assert stage.attempts == 2


async def test_a_placement_whose_commit_was_lost_is_requeued_for_the_worker_to_adopt(env: Env) -> None:
    stage_id, src, dest = await _seed(env, status=StageStatus.COPYING, bytes_durable=5)
    _put_dest(src, dest, link=True)
    assert await _sweep(env) == 1
    stage = await load_stage(env, stage_id)
    assert (stage.status, stage.bytes_durable) == (StageStatus.PENDING, 0)
    assert dest.exists()  # kept: the worker checks raw is unchanged and commits STAGED


async def test_a_partial_copy_is_requeued_keeping_its_checkpoint(env: Env) -> None:
    stage_id, _, dest = await _seed(env, status=StageStatus.STALLED, bytes_durable=4)
    dest.parent.mkdir(parents=True)
    inprogress_path(dest).write_bytes(b"ripp")
    assert await _sweep(env) == 1
    stage = await load_stage(env, stage_id)
    assert (stage.status, stage.bytes_durable) == (StageStatus.PENDING, 4)
    assert inprogress_path(dest).exists()  # the PENDING row owns it


async def test_an_interrupted_stage_with_nothing_on_disk_starts_over(env: Env) -> None:
    stage_id, _, _ = await _seed(env, status=StageStatus.COPYING, bytes_durable=4)
    assert await _sweep(env) == 1
    stage = await load_stage(env, stage_id)
    assert (stage.status, stage.bytes_durable) == (StageStatus.PENDING, 0)


async def test_an_unstamped_interrupted_stage_is_never_called_changed_or_placed(env: Env) -> None:
    stage_id, _, _ = await _seed(env, status=StageStatus.COPYING, stamped=False)
    assert await _sweep(env) == 1
    assert (await load_stage(env, stage_id)).status == StageStatus.PENDING


async def test_a_staged_row_whose_file_vanished_is_restaged(env: Env) -> None:
    stage_id, _, dest = await _seed(env, status=StageStatus.STAGED, bytes_durable=12, linked=True)
    dest.parent.mkdir(parents=True)
    inprogress_path(dest).write_bytes(b"leftover")
    assert await _sweep(env) == 1  # the row; its temp went with it, so no orphan is left
    stage = await load_stage(env, stage_id)
    assert (stage.status, stage.bytes_durable, stage.linked, stage.staged_at) == (StageStatus.PENDING, 0, None, None)
    assert not inprogress_path(dest).exists()


async def test_a_staged_row_with_the_wrong_size_is_restaged(env: Env) -> None:
    stage_id, _, dest = await _seed(env, status=StageStatus.STAGED)
    dest.parent.mkdir(parents=True)
    dest.write_bytes(b"short")
    assert await _sweep(env) == 1
    assert (await load_stage(env, stage_id)).status == StageStatus.PENDING


async def test_a_staged_row_with_an_intact_file_is_left_alone(env: Env) -> None:
    stage_id, src, dest = await _seed(env, status=StageStatus.STAGED)
    _put_dest(src, dest, link=True)
    assert await _sweep(env) == 0
    assert (await load_stage(env, stage_id)).status == StageStatus.STAGED


@pytest.mark.parametrize("status", [StageStatus.PENDING, StageStatus.FAILED])
async def test_pending_and_failed_rows_are_left_alone(env: Env, status: StageStatus) -> None:
    stage_id, _, _ = await _seed(env, status=status)
    assert await _sweep(env) == 0
    assert (await load_stage(env, stage_id)).status == status


async def test_orphan_temp_files_go_but_a_live_rows_temp_stays(env: Env, caplog: pytest.LogCaptureFixture) -> None:
    _, _, dest = await _seed(env, status=StageStatus.PENDING)
    dest.parent.mkdir(parents=True)
    inprogress_path(dest).write_bytes(b"mine")
    orphan = env.raw / ".staging" / JOB / "sub" / "x.mkv.arm-inprogress"
    orphan.parent.mkdir(parents=True)
    orphan.write_bytes(b"orphan")
    with caplog.at_level(logging.INFO, logger="arm_backend.stager"):
        assert await _sweep(env) == 1
    assert not orphan.exists() and inprogress_path(dest).exists()
    assert "swept staging orphan" in caplog.text


async def test_a_failed_row_forgets_its_checkpoint_with_its_temp_file(env: Env) -> None:
    stage_id, _, dest = await _seed(env, status=StageStatus.FAILED, bytes_durable=4)
    dest.parent.mkdir(parents=True)
    inprogress_path(dest).write_bytes(b"ripp")
    assert await _sweep(env) == 1
    stage = await load_stage(env, stage_id)
    assert not inprogress_path(dest).exists()
    assert (stage.status, stage.bytes_durable) == (StageStatus.FAILED, 0)


async def test_a_failed_row_keeps_its_checkpoint_when_its_temp_file_will_not_go(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    stage_id, _, dest = await _seed(env, status=StageStatus.FAILED, bytes_durable=4)
    dest.parent.mkdir(parents=True)
    inprogress_path(dest).write_bytes(b"ripp")
    monkeypatch.setattr(stager, "_delete_orphans", lambda _paths: 0)
    assert await _sweep(env) == 0
    assert (await load_stage(env, stage_id)).bytes_durable == 4


async def test_the_sweep_touches_only_the_folders_of_existing_jobs(env: Env) -> None:
    """Staging may share storage with media or other tools: a temp file outside a known job's folder is not ours."""
    _, src, dest = await _seed(env, status=StageStatus.STAGED)
    _put_dest(src, dest, link=True)
    staging = env.raw / ".staging"
    foreign = [
        staging / "Movies" / "Iron Man (2008).mkv.arm-inprogress",
        staging / "loose.mkv.arm-inprogress",
    ]
    for path in foreign:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"not a stage")
    assert await _sweep(env) == 0
    assert all(path.exists() for path in foreign)


async def test_an_orphan_that_cannot_be_deleted_is_logged_and_skipped(
    env: Env,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    async with env.factory() as db:
        await add_job(db)
        await db.commit()
    orphan = env.raw / ".staging" / JOB / "x.mkv.arm-inprogress"
    orphan.parent.mkdir(parents=True)
    orphan.write_bytes(b"orphan")

    def deny(self: Path, *a: object, **k: object) -> None:
        raise PermissionError("read-only")

    monkeypatch.setattr(Path, "unlink", deny)
    with caplog.at_level(logging.WARNING, logger="arm_backend.stager"):
        assert await _sweep(env) == 0
    assert "failed to delete staging orphan" in caplog.text


GONE_JOB = "job_01JZXR7K3M5Q8N4VWA0000000Z"


async def test_a_staged_folder_of_a_deleted_job_is_removed(env: Env, caplog: pytest.LogCaptureFixture) -> None:
    gone = env.raw / ".staging" / GONE_JOB
    (gone / "sub").mkdir(parents=True)
    (gone / "sub" / "t.mkv").write_bytes(b"staged")
    with caplog.at_level(logging.INFO, logger="arm_backend.stager"):
        assert await _sweep(env) == 1
    assert not gone.exists()
    assert "swept staging folder of a deleted job" in caplog.text


async def test_folders_that_are_not_job_ids_are_left_alone(env: Env) -> None:
    """Staging may share storage with media or other tools: only `job_<ULID>` folders are ours."""
    staging = env.raw / ".staging"
    foreign = [
        staging / "Movies",
        staging / "job_not_a_ulid",
        staging / "JOB_01JZXR7K3M5Q8N4VWA0000000Z",
        staging / f"{GONE_JOB}.bak",
    ]
    for path in foreign:
        path.mkdir(parents=True)
        (path / "x.mkv").write_bytes(b"not ours")
    (staging / GONE_JOB).write_bytes(b"a file, not a folder")
    assert await _sweep(env) == 0
    assert all(path.exists() for path in foreign)
    assert (staging / GONE_JOB).is_file()


async def test_a_live_jobs_folder_is_kept(env: Env) -> None:
    _, src, dest = await _seed(env, status=StageStatus.STAGED)
    _put_dest(src, dest, link=True)
    assert await _sweep(env) == 0
    assert dest.exists()


def test_orphan_job_dirs_lists_only_job_id_folders_of_jobs_not_live(tmp_path: Path) -> None:
    for name in (JOB, GONE_JOB, "other"):
        (tmp_path / name).mkdir()
    assert orphan_job_dirs(tmp_path, {JOB}) == [tmp_path / GONE_JOB]


def test_orphan_job_dirs_skips_a_symlinked_job_folder(tmp_path: Path) -> None:
    target = tmp_path / "elsewhere"
    target.mkdir()
    (tmp_path / GONE_JOB).symlink_to(target)
    assert orphan_job_dirs(tmp_path, set()) == []


def test_orphan_job_dirs_of_a_missing_root_is_empty(tmp_path: Path) -> None:
    assert orphan_job_dirs(tmp_path / "nope", set()) == []


async def test_a_deleted_jobs_folder_that_will_not_go_is_not_counted(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    (env.raw / ".staging" / GONE_JOB).mkdir(parents=True)
    monkeypatch.setattr(stager, "remove_staging_dir", lambda _job_id, _root: 0)
    assert await _sweep(env) == 0


async def test_a_missing_staging_root_has_nothing_to_sweep(env: Env) -> None:
    assert await _sweep(env) == 0


# --- the classifiers, pure --------------------------------------------------------------------


def _facts(**kw: bool) -> DiskFacts:
    base = {"source_exists": True, "source_changed": False, "placed": False, "temp_exists": False, "dest_intact": True}
    return DiskFacts(**{**base, **kw})


@pytest.mark.parametrize(
    ("status", "facts", "expected"),
    [
        (StageStatus.COPYING, _facts(source_exists=False), SweepAction.FAIL_SOURCE_MISSING),
        (StageStatus.COPYING, _facts(source_changed=True, placed=True), SweepAction.RESET_CHANGED_SOURCE),
        (StageStatus.STALLED, _facts(placed=True, temp_exists=True), SweepAction.REQUEUE_PLACED),
        (StageStatus.COPYING, _facts(temp_exists=True), SweepAction.REQUEUE_RESUME),
        (StageStatus.COPYING, _facts(), SweepAction.REQUEUE_FRESH),
        (StageStatus.STAGED, _facts(dest_intact=False), SweepAction.RESTAGE),
        (StageStatus.STAGED, _facts(), SweepAction.KEEP),
        (StageStatus.PENDING, _facts(dest_intact=False), SweepAction.KEEP),
        (StageStatus.FAILED, _facts(source_exists=False), SweepAction.KEEP),
    ],
)
def test_classify_stage(status: StageStatus, facts: DiskFacts, expected: SweepAction) -> None:
    assert classify_stage(status, facts) == expected


async def test_observe_reads_the_disk(env: Env) -> None:
    stage_id, src, dest = await _seed(env, status=StageStatus.COPYING)
    _put_dest(src, dest)
    facts = observe_stage(await load_stage(env, stage_id))
    assert facts == DiskFacts(
        source_exists=True, source_changed=False, placed=True, temp_exists=False, dest_intact=True
    )


def test_every_action_but_keep_has_a_handler() -> None:
    assert set(stager._SWEEP_HANDLERS) == set(SweepAction) - {SweepAction.KEEP}


@pytest.mark.parametrize("status", [StageStatus.STAGED, StageStatus.COPYING, StageStatus.FAILED])
async def test_a_row_under_an_old_staging_root_is_moved_to_the_current_one_and_restaged(
    env: Env, tmp_path: Path, status: StageStatus
) -> None:
    old_dest = tmp_path / "old-staging" / JOB / "trk_a.mkv"
    stage_id, src, _ = await _seed(env, status=status, dest_path=str(old_dest), bytes_durable=12, linked=True)
    _put_dest(src, old_dest)
    assert await _sweep(env) == 1
    stage = await load_stage(env, stage_id)
    assert Path(stage.dest_path) == env.raw / ".staging" / JOB / "trk_a.mkv"
    assert (stage.status, stage.bytes_durable, stage.linked, stage.staged_at) == (StageStatus.PENDING, 0, None, None)
    assert old_dest.exists()  # the old share is left alone


async def test_a_row_under_an_old_root_whose_source_is_outside_raw_fails(env: Env, tmp_path: Path) -> None:
    stray = tmp_path / "elsewhere.mkv"
    stray.write_bytes(BYTES)
    stage_id, _, _ = await _seed(
        env, status=StageStatus.STAGED, stamped=False, dest_path=str(tmp_path / "old" / "x.mkv"), source_path=str(stray)
    )
    assert await _sweep(env) == 1
    stage = await load_stage(env, stage_id)
    assert stage.status == StageStatus.FAILED and stage.last_error == "raw source outside the job's raw folder"
