"""Direct tests on `reset_job_for_recovery` and `sweep_in_flight_jobs`."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from arm_backend.crash_recovery import _sweep, reset_job_for_recovery, should_recover
from arm_common import (
    DiscType,
    Job,
    JobStatus,
    Track,
    TrackKind,
    TrackStatus,
)

from tests._fakes import FakeSession


# When the synthetic rip began; a ripper container started before it has been
# ripping it all along, one started after it was restarted mid-rip.
_RIP_STARTED = datetime(2026, 11, 27, 8, 0, tzinfo=UTC)
_BEFORE_RIP = _RIP_STARTED - timedelta(hours=1)
_AFTER_RIP = _RIP_STARTED + timedelta(minutes=5)


def _make_job(
    *,
    job_id: str = "job_01JZXR7K3M5Q8N4VWA00000001",
    status: JobStatus = JobStatus.RIPPING,
    disc_type: DiscType = DiscType.DVD,
) -> Job:
    return Job(
        id=job_id,
        drive_id="drv_x",
        disc_type=disc_type,
        title="Iron Man",
        year=2008,
        status=status,
        metadata_json={},
        resumed_from_crash=False,
        started_at=_RIP_STARTED,
    )


def _make_track(
    *, track_id: str, job_id: str, status: TrackStatus, attempts: int = 1, kind: TrackKind = TrackKind.VIDEO_TITLE
) -> Track:
    return Track(
        id=track_id,
        job_id=job_id,
        kind=kind,
        index=1,
        source_ref="1",
        status=status,
        attempts=attempts,
    )


@pytest.mark.asyncio
async def test_reset_flips_in_progress_to_queued_and_increments_attempts() -> None:
    db = FakeSession()
    job = _make_job()
    db.rows["jobs"] = [job]
    track = _make_track(track_id="trk_1", job_id=job.id, status=TrackStatus.IN_PROGRESS, attempts=2)
    db.rows["tracks"] = [track]

    touched = (await reset_job_for_recovery(db, job)).touched  # type: ignore[arg-type]

    assert touched == 1
    assert job.resumed_from_crash is True
    assert track.status == TrackStatus.QUEUED
    assert track.attempts == 3


@pytest.mark.asyncio
async def test_reset_idempotent_on_already_queued_tracks() -> None:
    db = FakeSession()
    job = _make_job()
    job.resumed_from_crash = True  # Pretend we already swept once.
    db.rows["jobs"] = [job]
    track = _make_track(track_id="trk_1", job_id=job.id, status=TrackStatus.QUEUED, attempts=2)
    db.rows["tracks"] = [track]

    touched = (await reset_job_for_recovery(db, job)).touched  # type: ignore[arg-type]

    assert touched == 0
    assert track.attempts == 2  # Not inflated.
    assert job.resumed_from_crash is True


def _finished_file(tmp_path: Path, name: str, size: int) -> str:
    path = tmp_path / name
    path.write_bytes(b"x" * size)
    return str(path)


@pytest.mark.asyncio
async def test_reset_keeps_a_done_track_whose_file_is_at_its_recorded_size(tmp_path: Path) -> None:
    db = FakeSession()
    job = _make_job()
    db.rows["jobs"] = [job]
    done = _make_track(track_id="trk_1", job_id=job.id, status=TrackStatus.DONE, attempts=1)
    done.output_path = _finished_file(tmp_path, "title_t00.mkv", 16)
    done.size_bytes = 16
    db.rows["tracks"] = [done]

    touched = (await reset_job_for_recovery(db, job)).touched  # type: ignore[arg-type]

    assert touched == 0
    assert done.status == TrackStatus.DONE
    assert done.attempts == 1
    assert job.resumed_from_crash is True


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("disc_type", "kind"),
    [
        (DiscType.CD, TrackKind.AUDIO_TRACK),
        (DiscType.DATA, TrackKind.DATA_DUMP),
        (DiscType.BLURAY, TrackKind.DATA_DUMP),
        (DiscType.DVD, TrackKind.DISC_BACKUP),
    ],
)
async def test_reset_requeues_an_intact_done_track_on_a_rip_that_reads_the_whole_disc_again(
    tmp_path: Path, disc_type: DiscType, kind: TrackKind
) -> None:
    # The CD, data and backup rips rewrite every track; a track kept DONE would be reported DONE again (a 409).
    db = FakeSession()
    job = _make_job(disc_type=disc_type)
    db.rows["jobs"] = [job]
    done = _make_track(track_id="trk_1", job_id=job.id, status=TrackStatus.DONE, attempts=1, kind=kind)
    done.output_path = _finished_file(tmp_path, "track01.flac", 16)
    done.size_bytes = 16
    db.rows["tracks"] = [done]

    touched = (await reset_job_for_recovery(db, job)).touched  # type: ignore[arg-type]

    assert touched == 1
    assert done.status == TrackStatus.QUEUED
    assert done.attempts == 2


@pytest.mark.asyncio
async def test_reset_requeues_a_done_track_whose_file_is_short(tmp_path: Path) -> None:
    db = FakeSession()
    job = _make_job()
    db.rows["jobs"] = [job]
    done = _make_track(track_id="trk_1", job_id=job.id, status=TrackStatus.DONE, attempts=1)
    done.output_path = _finished_file(tmp_path, "title_t00.mkv", 8)
    done.size_bytes = 16
    db.rows["tracks"] = [done]

    touched = (await reset_job_for_recovery(db, job)).touched  # type: ignore[arg-type]

    assert touched == 1
    assert done.status == TrackStatus.QUEUED
    assert done.attempts == 2


@pytest.mark.asyncio
async def test_reset_requeues_a_done_track_whose_file_is_missing_or_unrecorded(tmp_path: Path) -> None:
    db = FakeSession()
    job = _make_job()
    db.rows["jobs"] = [job]
    missing = _make_track(track_id="trk_1", job_id=job.id, status=TrackStatus.DONE, attempts=1)
    missing.output_path = str(tmp_path / "gone.mkv")
    missing.size_bytes = 16
    unrecorded = _make_track(track_id="trk_2", job_id=job.id, status=TrackStatus.DONE, attempts=1)
    db.rows["tracks"] = [missing, unrecorded]

    touched = (await reset_job_for_recovery(db, job)).touched  # type: ignore[arg-type]

    assert touched == 2
    assert missing.status == TrackStatus.QUEUED
    assert unrecorded.status == TrackStatus.QUEUED


@pytest.mark.asyncio
async def test_reset_requeues_failed_tracks() -> None:
    db = FakeSession()
    job = _make_job()
    db.rows["jobs"] = [job]
    failed = _make_track(track_id="trk_2", job_id=job.id, status=TrackStatus.FAILED, attempts=2)
    queued = _make_track(track_id="trk_3", job_id=job.id, status=TrackStatus.QUEUED, attempts=0)
    db.rows["tracks"] = [failed, queued]

    touched = (await reset_job_for_recovery(db, job)).touched  # type: ignore[arg-type]

    assert touched == 1
    assert failed.status == TrackStatus.QUEUED
    assert failed.attempts == 3
    assert queued.attempts == 0


@pytest.mark.asyncio
async def test_sweep_no_ripping_jobs_returns_zero() -> None:
    db = FakeSession()
    db.rows["jobs"] = [_make_job(job_id="job_01JZXR7K3M5Q8N4VWA00000007", status=JobStatus.RIPPED)]
    db.rows["tracks"] = []

    swept = await _sweep(db, {})  # type: ignore[arg-type]

    assert swept == 0
    assert db.committed == 0


@pytest.mark.asyncio
async def test_sweep_resets_only_ripping_jobs() -> None:
    db = FakeSession()
    ripping_a = _make_job(job_id="job_01JZXR7K3M5Q8N4VWA00000002", status=JobStatus.RIPPING)
    ripping_b = _make_job(job_id="job_01JZXR7K3M5Q8N4VWA00000003", status=JobStatus.RIPPING)
    ripped = _make_job(job_id="job_01JZXR7K3M5Q8N4VWA00000004", status=JobStatus.RIPPED)
    db.rows["jobs"] = [ripping_a, ripping_b, ripped]
    db.rows["tracks"] = [
        _make_track(track_id="trk_a", job_id="job_01JZXR7K3M5Q8N4VWA00000002", status=TrackStatus.IN_PROGRESS),
        _make_track(track_id="trk_b", job_id="job_01JZXR7K3M5Q8N4VWA00000003", status=TrackStatus.IN_PROGRESS),
        _make_track(track_id="trk_c", job_id="job_01JZXR7K3M5Q8N4VWA00000004", status=TrackStatus.DONE, attempts=1),
    ]

    swept = await _sweep(db, {})  # type: ignore[arg-type]

    assert swept == 2
    assert ripping_a.resumed_from_crash is True
    assert ripping_b.resumed_from_crash is True
    assert ripped.resumed_from_crash is False
    # Ripped job's track should be untouched.
    ripped_track = db.rows["tracks"][2]
    assert ripped_track.status == TrackStatus.DONE
    assert ripped_track.attempts == 1
    assert db.committed == 1


def test_should_recover_when_the_jobs_drive_has_no_adopted_ripper() -> None:
    job = _make_job()
    assert should_recover(job, {}) is True
    assert should_recover(job, {"drv_other": _BEFORE_RIP}) is True
    job.drive_id = None
    assert should_recover(job, {"drv_x": _BEFORE_RIP}) is True


def test_should_not_recover_when_the_ripper_has_run_since_before_the_rip_began() -> None:
    assert should_recover(_make_job(), {"drv_x": _BEFORE_RIP}) is False


@pytest.mark.parametrize("container_started", [_AFTER_RIP, _RIP_STARTED, None])
def test_should_recover_when_the_ripper_is_not_known_to_predate_the_rip(container_started: datetime | None) -> None:
    """A container (re)started at or after the rip began is a new ripper
    process that never resumed the rip; an unknown start time is treated
    the same, which recovers the job."""
    assert should_recover(_make_job(), {"drv_x": container_started}) is True


def test_should_recover_a_job_with_no_rip_start_time() -> None:
    job = _make_job()
    job.started_at = None
    assert should_recover(job, {"drv_x": _BEFORE_RIP}) is True


def test_should_recover_compares_a_naive_rip_start_as_utc() -> None:
    """SQLite hands back naive datetimes; they are UTC."""
    job = _make_job()
    job.started_at = _RIP_STARTED.replace(tzinfo=None)
    assert should_recover(job, {"drv_x": _BEFORE_RIP}) is False
    assert should_recover(job, {"drv_x": _AFTER_RIP}) is True


@pytest.mark.asyncio
async def test_sweep_leaves_a_job_with_a_live_ripper_alone() -> None:
    """A backend restart while the ripper keeps ripping: the adopted drive's
    container predates the rip, so its RIPPING job keeps its in-progress
    track and is not stamped crashed."""
    db = FakeSession()
    live = _make_job(job_id="job_01JZXR7K3M5Q8N4VWA00000008")
    live.drive_id = "drv_live"
    gone = _make_job(job_id="job_01JZXR7K3M5Q8N4VWA00000009")
    gone.drive_id = "drv_gone"
    db.rows["jobs"] = [live, gone]
    live_track = _make_track(track_id="trk_live", job_id=live.id, status=TrackStatus.IN_PROGRESS, attempts=1)
    gone_track = _make_track(track_id="trk_gone", job_id=gone.id, status=TrackStatus.IN_PROGRESS, attempts=1)
    db.rows["tracks"] = [live_track, gone_track]

    swept = await _sweep(db, {"drv_live": _BEFORE_RIP})  # type: ignore[arg-type]

    assert swept == 1
    assert live.resumed_from_crash is False
    assert live_track.status == TrackStatus.IN_PROGRESS
    assert live_track.attempts == 1
    assert gone.resumed_from_crash is True
    assert gone_track.status == TrackStatus.QUEUED
    assert gone_track.attempts == 2


@pytest.mark.asyncio
async def test_sweep_skipping_every_job_commits_nothing() -> None:
    db = FakeSession()
    job = _make_job()
    db.rows["jobs"] = [job]
    db.rows["tracks"] = [_make_track(track_id="trk_1", job_id=job.id, status=TrackStatus.IN_PROGRESS)]

    swept = await _sweep(db, {"drv_x": _BEFORE_RIP})  # type: ignore[arg-type]

    assert swept == 0
    assert db.committed == 0


@pytest.mark.asyncio
async def test_sweep_recovers_a_job_whose_ripper_restarted_after_the_rip_began(tmp_path: Path) -> None:
    """The host rebooted mid-rip and docker restarted the ripper, whose boot
    probe gave up without resuming (disc not ready). The reconcile adopts the
    running container, but it started after the rip began, so the job is a
    crashed rip: the unfinished track goes back to queued, and a DONE track
    whose file is intact stays DONE."""
    db = FakeSession()
    job = _make_job()
    db.rows["jobs"] = [job]
    done = _make_track(track_id="trk_done", job_id=job.id, status=TrackStatus.DONE, attempts=1)
    done.output_path = _finished_file(tmp_path, "title_t00.mkv", 8)
    done.size_bytes = 8
    ripping = _make_track(track_id="trk_rip", job_id=job.id, status=TrackStatus.IN_PROGRESS, attempts=1)
    db.rows["tracks"] = [done, ripping]

    swept = await _sweep(db, {"drv_x": _AFTER_RIP})  # type: ignore[arg-type]

    assert swept == 1
    assert job.resumed_from_crash is True
    assert done.status == TrackStatus.DONE
    assert ripping.status == TrackStatus.QUEUED
    assert db.committed == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [TrackStatus.SKIPPED, TrackStatus.CANCELLED])
async def test_reset_leaves_an_unripped_track_as_it_is(status: TrackStatus) -> None:
    """A skipped or cancelled title was never going to be read; a restart does not queue it again."""
    db = FakeSession()
    job = _make_job()
    db.rows["jobs"] = [job]
    track = _make_track(track_id="trk_1", job_id=job.id, status=status, attempts=1)
    db.rows["tracks"] = [track]

    touched = (await reset_job_for_recovery(db, job)).touched  # type: ignore[arg-type]

    assert touched == 0
    assert track.status == status
    assert track.attempts == 1
