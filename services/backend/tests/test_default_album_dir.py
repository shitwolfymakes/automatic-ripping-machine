"""claim_default_album_dir: a CD named with defaults gets a numbered album
folder ("Unknown Album (1)", ...) when the plain one is taken on disk or by
another job's live task, and keeps the index it claimed for later applies.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from arm_backend.transcode_apply import ResolvedTask, claim_default_album_dir, preview_default_album_dir
from arm_common import DiscType, Job, JobStatus, SessionApplication, SessionApplicationStatus, TranscodeTaskStatus
from arm_common.models import TranscodeTask

from tests._fakes import FakeSession

_JOB_ID = "job_01JZXR7K3M5Q8N4VWA00000001"
_FOLDER = "Unknown Artist/Unknown Album"


def _job(meta: dict | None = None) -> Job:
    return Job(
        id=_JOB_ID,
        drive_id="drv_x",
        disc_type=DiscType.CD,
        title="AUDIO_CD",
        status=JobStatus.RIPPED,
        metadata_json=meta or {},
        resumed_from_crash=False,
    )


def _resolved(*paths: str) -> list[ResolvedTask]:
    return [ResolvedTask(track_id=f"trk_{i}", output_path=p) for i, p in enumerate(paths, start=1)]


def _album(folder: str = _FOLDER) -> list[ResolvedTask]:
    return _resolved(f"{folder}/01 - Track 01.flac", f"{folder}/02 - Track 02.flac")


def _hold(
    db: FakeSession,
    path: str,
    *,
    job_id: str,
    status: TranscodeTaskStatus = TranscodeTaskStatus.DONE,
) -> None:
    n = len(db.rows.get("transcode_tasks", [])) + 1
    db.rows.setdefault("session_applications", []).append(
        SessionApplication(
            id=f"sap_{n}",
            session_id="ses_x",
            job_id=job_id,
            status=SessionApplicationStatus.QUEUED,
            overwrite=False,
        )
    )
    db.rows.setdefault("transcode_tasks", []).append(
        TranscodeTask(
            id=f"txt_{n}",
            session_application_id=f"sap_{n}",
            source_track_id="trk_x",
            status=status,
            output_path=path,
            progress_pct=0,
            attempts=0,
        )
    )


async def _claim(db: FakeSession, job: Job, resolved: list[ResolvedTask], root: Path) -> list[str]:
    out = await claim_default_album_dir(db, job, resolved, root)  # type: ignore[arg-type]
    return [r.output_path for r in out]


async def test_a_free_folder_is_kept_and_its_index_stored(tmp_path: Path) -> None:
    job = _job()
    assert await _claim(FakeSession(), job, _album(), tmp_path) == [r.output_path for r in _album()]
    assert job.metadata_json["default_album_indexes"] == {_FOLDER: 0}
    assert (tmp_path / _FOLDER).is_dir()


async def test_a_folder_on_disk_is_numbered(tmp_path: Path) -> None:
    (tmp_path / _FOLDER).mkdir(parents=True)
    (tmp_path / f"{_FOLDER} (1)").mkdir()
    job = _job()
    assert await _claim(FakeSession(), job, _album(), tmp_path) == [r.output_path for r in _album(f"{_FOLDER} (2)")]
    assert job.metadata_json["default_album_indexes"] == {_FOLDER: 2}


async def test_a_folder_another_job_writes_into_is_numbered(tmp_path: Path) -> None:
    db = FakeSession()
    _hold(db, f"{_FOLDER}/01 - Track 01.flac", job_id="job_other", status=TranscodeTaskStatus.QUEUED)
    assert await _claim(db, _job(), _album(), tmp_path) == [r.output_path for r in _album(f"{_FOLDER} (1)")]


async def test_a_task_with_no_known_owner_holds_the_folder(tmp_path: Path) -> None:
    db = FakeSession()
    _hold(db, f"{_FOLDER}/01 - Track 01.flac", job_id="job_other")
    db.rows["session_applications"] = []
    assert await _claim(db, _job(), _album(), tmp_path) == [r.output_path for r in _album(f"{_FOLDER} (1)")]


@pytest.mark.parametrize(
    ("path", "status"),
    [
        # The job's own live task does not take the folder from it.
        (f"{_FOLDER}/01 - Track 01.flac", TranscodeTaskStatus.DONE),
        # A failed task holds nothing.
        (f"{_FOLDER}/01 - Track 01.flac", TranscodeTaskStatus.FAILED),
        # A folder whose name only starts the same is another folder.
        (f"{_FOLDER} Two/01 - Track 01.flac", TranscodeTaskStatus.DONE),
    ],
)
async def test_tasks_that_do_not_hold_the_folder(path: str, status: TranscodeTaskStatus, tmp_path: Path) -> None:
    db = FakeSession()
    own = path.startswith(f"{_FOLDER}/") and status == TranscodeTaskStatus.DONE
    _hold(db, path, job_id=_JOB_ID if own else "job_other", status=status)
    assert await _claim(db, _job(), _album(), tmp_path) == [r.output_path for r in _album()]


async def test_a_folder_name_with_like_wildcards_is_matched_literally(tmp_path: Path) -> None:
    db = FakeSession()
    _hold(db, "Unknown Artist/UnknownXAlbum 100/01.flac", job_id="job_other")
    folder = "Unknown Artist/Unknown_Album 1%"
    assert await _claim(db, _job(), _album(folder), tmp_path) == [r.output_path for r in _album(folder)]


async def test_the_job_reuses_the_index_it_claimed(tmp_path: Path) -> None:
    # Its own files are on disk by now; a second session must not move on to (2).
    (tmp_path / f"{_FOLDER} (1)").mkdir(parents=True)
    job = _job({"default_album_indexes": {_FOLDER: 1}})
    assert await _claim(FakeSession(), job, _album(), tmp_path) == [r.output_path for r in _album(f"{_FOLDER} (1)")]
    assert job.metadata_json["default_album_indexes"] == {_FOLDER: 1}


async def test_two_cds_applied_at_once_claim_different_folders(tmp_path: Path) -> None:
    """Neither fan-out has committed its tasks when the other probes (two
    sessions, nothing in either), so only the folder on disk can tell them
    apart."""
    first, second = _job(), _job()
    second.id = "job_01JZXR7K3M5Q8N4VWA00000002"
    assert await _claim(FakeSession(), first, _album(), tmp_path) == [r.output_path for r in _album()]
    assert await _claim(FakeSession(), second, _album(), tmp_path) == [r.output_path for r in _album(f"{_FOLDER} (1)")]


async def test_a_renamed_album_folder_is_numbered_afresh(tmp_path: Path) -> None:
    """The index claimed for "Unknown Album" says nothing about "X": a free
    "X" is used as it is, and the old claim is kept for its own folder."""
    (tmp_path / f"{_FOLDER} (3)").mkdir(parents=True)
    job = _job({"default_album_indexes": {_FOLDER: 3}})
    renamed = "Unknown Artist/X"
    assert await _claim(FakeSession(), job, _album(renamed), tmp_path) == [r.output_path for r in _album(renamed)]
    assert job.metadata_json["default_album_indexes"] == {_FOLDER: 3, renamed: 0}


@pytest.mark.parametrize(
    "paths",
    [("A/01.flac", "B/02.flac"), ("01.flac", "02.flac")],
    ids=["several-folders", "media-root"],
)
async def test_outputs_not_in_one_folder_are_left_alone(paths: tuple[str, ...], tmp_path: Path) -> None:
    (tmp_path / "A").mkdir()
    job = _job()
    assert await _claim(FakeSession(), job, _resolved(*paths), tmp_path) == list(paths)
    assert "default_album_indexes" not in job.metadata_json


async def test_fan_out_numbers_an_unidentified_cds_album_folder(tmp_path: Path) -> None:
    """The apply fan-out claims the numbered folder before checking
    collisions, so a second unidentified CD queues beside the first instead
    of colliding with it."""
    from arm_backend.auto_session import fan_out_tasks_for_application
    from arm_common import MediaType, TrackKind

    from tests.test_auto_session import _seed, _set_media_root

    _set_media_root(tmp_path)
    (tmp_path / _FOLDER).mkdir(parents=True)
    db = FakeSession()
    job = _seed(db)
    job.disc_type = DiscType.CD
    job.media_type = None
    job.metadata_json = {"flags": {"unidentified": True}}
    sess = db.rows["sessions"][0]
    sess.media_type = MediaType.MUSIC
    sess.output_path_template = "{artist}/{album}/{track} - {track_title}.{ext}"
    track = db.rows["tracks"][0]
    track.kind = TrackKind.AUDIO_TRACK
    outcome = await fan_out_tasks_for_application(
        db,  # type: ignore[arg-type]
        application=None,
        job=job,
        sess=sess,
        rip_preset=db.rows["rip_presets"][0],
        transcode_preset=db.rows["transcode_presets"][0],
        tracks=[track],
        hub=None,
        source="manual",
        overwrite=False,
        created_by_user_id=None,
    )
    assert outcome.skipped_reason is None
    assert [t.output_path for t in outcome.tasks] == [f"{_FOLDER} (1)/01 - Track 01.mkv"]
    assert job.metadata_json["default_album_indexes"] == {_FOLDER: 1}


# --- preview_default_album_dir: the same answer, nothing claimed ---


async def _preview(db: FakeSession, job: Job, resolved: list[ResolvedTask], root: Path) -> list[str]:
    out = await preview_default_album_dir(db, job, resolved, root)  # type: ignore[arg-type]
    return [r.output_path for r in out]


async def test_a_preview_creates_no_folder_and_stores_no_index(tmp_path: Path) -> None:
    job = _job()
    assert await _preview(FakeSession(), job, _album(), tmp_path) == [r.output_path for r in _album()]
    assert job.metadata_json == {}
    assert list(tmp_path.iterdir()) == []


async def test_a_preview_numbers_past_a_folder_on_disk_or_held_by_another_job(tmp_path: Path) -> None:
    (tmp_path / _FOLDER).mkdir(parents=True)
    db = FakeSession()
    _hold(db, f"{_FOLDER} (1)/01 - Track 01.flac", job_id="job_other", status=TranscodeTaskStatus.QUEUED)
    job = _job()
    assert await _preview(db, job, _album(), tmp_path) == [r.output_path for r in _album(f"{_FOLDER} (2)")]
    assert job.metadata_json == {}
    assert not (tmp_path / f"{_FOLDER} (2)").exists()


async def test_a_preview_reuses_the_index_the_job_claimed(tmp_path: Path) -> None:
    job = _job({"default_album_indexes": {_FOLDER: 3}})
    assert await _preview(FakeSession(), job, _album(), tmp_path) == [r.output_path for r in _album(f"{_FOLDER} (3)")]


async def test_a_preview_leaves_outputs_in_several_folders_as_they_are(tmp_path: Path) -> None:
    resolved = _resolved("A/01.flac", "B/02.flac")
    assert await _preview(FakeSession(), _job(), resolved, tmp_path) == ["A/01.flac", "B/02.flac"]
