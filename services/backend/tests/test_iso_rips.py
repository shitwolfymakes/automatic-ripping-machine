from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any


import pytest

from arm_backend import iso_library, iso_rips, virtual_drive_lifecycle
from arm_backend.config import settings
from arm_backend.ripper_manager import RipperManagerError
from arm_common.enums import PRE_RIP_JOB_STATUSES
from arm_common import (
    DiscType,
    Drive,
    DriveKind,
    DriveLifecycle,
    DriveSourceKind,
    DriveStatus,
    Job,
    JobStatus,
    SessionApplication,
    SessionApplicationStatus,
    Track,
    TrackKind,
    TrackStatus,
)

from tests._fakes import FakeSession


class _Manager:
    """Stands in for RipperManager: `container_statuses` answers from a dict,
    `remove` records the drive ids (or raises)."""

    def __init__(
        self,
        states: dict[str, str] | None = None,
        remove_raises: Exception | None = None,
        start_raises: Exception | None = None,
    ) -> None:
        self._states = states or {}
        self._remove_raises = remove_raises
        self._start_raises = start_raises
        self.removed: list[str] = []
        self.started: list[str] = []
        self.status_calls: list[list[str]] = []

    def ensure_running(self, drive: Drive) -> str:
        if self._start_raises is not None:
            raise self._start_raises
        self.started.append(drive.id)
        return f"arm-ripper-iso-{drive.id}"

    def container_statuses(self, drive_ids):
        ids = list(drive_ids)
        self.status_calls.append(ids)
        return {i: (self._states.get(i, "missing"), None) for i in ids}

    def remove(self, drive_id: str) -> int:
        if self._remove_raises is not None:
            raise self._remove_raises
        self.removed.append(drive_id)
        return 1


class _OrderingManager(_Manager):
    """A `_Manager` that logs `remove` into the session's `call_log`, so a
    test can assert removal came after the commit."""

    def __init__(self, db: FakeSession, states: dict[str, str] | None = None) -> None:
        super().__init__(states)
        self._db = db
        self.committed_at_remove: list[int] = []

    def remove(self, drive_id: str) -> int:
        self._db.call_log.append("remove")
        self.committed_at_remove.append(self._db.committed)
        return super().remove(drive_id)


class _RaceSession(FakeSession):
    """Runs `on_lock(table)` the first time a table is selected FOR UPDATE:
    stands in for a cancel that committed while the sweep waited for the
    lock (between its listing and its action)."""

    def __init__(self, on_lock: dict[str, Any]) -> None:
        super().__init__()
        self._on_lock = dict(on_lock)

    async def execute(self, stmt: Any) -> Any:
        if getattr(stmt, "_for_update_arg", None) is not None:
            hook = self._on_lock.pop(stmt.get_final_froms()[0].name, None)
            if hook is not None:
                hook()
        return await super().execute(stmt)


class _Hub:
    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []

    async def emit(self, topic, event_type, payload, *, persist=True, job_id=None, track_id=None, session=None):
        self.events.append(
            {"topic": topic, "event_type": event_type, "payload": payload, "job_id": job_id, "session": session}
        )


def _virtual(drive_id: str = "drv_iso1", lifecycle: DriveLifecycle = DriveLifecycle.ENROLLED) -> Drive:
    return Drive(
        id=drive_id,
        hostname=f"iso-{drive_id}",
        device_path="/source/Blade Runner.iso",
        status=DriveStatus.ONLINE,
        lifecycle=lifecycle,
        kind=DriveKind.VIRTUAL,
        source_kind=DriveSourceKind.ISO,
        source_path="Movies/Blade Runner.iso",
    )


def _optical(drive_id: str = "drv_sr0") -> Drive:
    return Drive(
        id=drive_id,
        hostname=f"scan-{drive_id}",
        device_path="/dev/sr0",
        status=DriveStatus.ONLINE,
        lifecycle=DriveLifecycle.ENROLLED,
    )


def _job(job_id: str, drive_id: str, status: JobStatus, created_at: datetime | None = None) -> Job:
    return Job(id=job_id, drive_id=drive_id, status=status, disc_type=DiscType.DVD, created_at=created_at)


# --- library helpers ---------------------------------------------------------


def test_library_configured_requires_env_and_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "ISO_INGRESS_ROOT", str(tmp_path))
    monkeypatch.setattr(settings, "ARM_HOST_ISO_LIBRARY_PATH", "")
    assert iso_library.library_configured() is False  # env unset
    monkeypatch.setattr(settings, "ARM_HOST_ISO_LIBRARY_PATH", "/mnt/nas/iso")
    assert iso_library.library_configured() is True
    assert iso_library.library_host_path() == "/mnt/nas/iso"
    monkeypatch.setattr(settings, "ISO_INGRESS_ROOT", str(tmp_path / "absent"))
    assert iso_library.library_configured() is False  # mount missing


def test_library_configured_rejects_a_relative_host_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Docker reads a relative bind source as a named volume, so a relative
    ARM_HOST_ISO_LIBRARY_PATH is "not configured" even with the mount present."""
    monkeypatch.setattr(settings, "ISO_INGRESS_ROOT", str(tmp_path))
    monkeypatch.setattr(settings, "ARM_HOST_ISO_LIBRARY_PATH", "isos")
    assert iso_library.library_configured() is False
    monkeypatch.setattr(settings, "ARM_HOST_ISO_LIBRARY_PATH", "./mnt/iso")
    assert iso_library.library_configured() is False


def test_iso_host_path_joins_relative_path(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "ARM_HOST_ISO_LIBRARY_PATH", "/mnt/nas/iso/")
    assert iso_library.iso_host_path("Movies/Blade Runner.iso") == "/mnt/nas/iso/Movies/Blade Runner.iso"
    # An explicit library (the ripper manager's own Settings) wins over the global one.
    assert iso_library.iso_host_path("a.iso", library_host="/srv/isos") == "/srv/isos/a.iso"


# --- retire ------------------------------------------------------------------


@pytest.mark.asyncio
async def test_retire_marks_retired_offline_absent_and_removes_the_container() -> None:
    db = FakeSession()
    drive = _virtual()
    db.rows["drives"] = [drive]
    manager = _Manager()
    await virtual_drive_lifecycle.retire_virtual_drive(db, manager, drive)  # type: ignore[arg-type]
    assert drive.lifecycle is DriveLifecycle.RETIRED
    assert drive.status is DriveStatus.OFFLINE
    assert drive.present is False
    assert manager.removed == ["drv_iso1"]
    assert drive in db.added
    assert db.committed == 1


@pytest.mark.asyncio
async def test_retire_commits_before_removing_the_container() -> None:
    """The commit lands first, so a slow docker stop never holds the
    transaction (and the drive's row lock) open."""
    db = FakeSession()
    drive = _virtual()
    manager = _OrderingManager(db)
    await virtual_drive_lifecycle.retire_virtual_drive(db, manager, drive)  # type: ignore[arg-type]
    assert db.call_log[-2:] == ["commit", "remove"]
    assert manager.committed_at_remove == [1]


@pytest.mark.asyncio
async def test_retire_logs_and_continues_when_removal_fails(caplog: pytest.LogCaptureFixture) -> None:
    db = FakeSession()
    drive = _virtual()
    manager = _Manager(remove_raises=RipperManagerError("APIError: boom"))
    with caplog.at_level(logging.WARNING, logger="arm_backend.virtual_drive_lifecycle"):
        await virtual_drive_lifecycle.retire_virtual_drive(db, manager, drive)  # type: ignore[arg-type]
    assert drive.lifecycle is DriveLifecycle.RETIRED
    assert "boom" in caplog.text


@pytest.mark.asyncio
async def test_retire_removes_the_rippers_iso_extraction(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A ripper stopped mid-rip (cancel, crash) can't remove its unpacked
    image; retiring the drive does, and leaves other drives' extractions."""
    monkeypatch.setattr(settings, "RAW_ROOT", str(tmp_path))
    mine = tmp_path / ".iso-extract" / "drv_iso1" / "Blade Runner" / "BDMV"
    other = tmp_path / ".iso-extract" / "drv_iso2" / "Alien" / "BDMV"
    mine.mkdir(parents=True)
    other.mkdir(parents=True)
    (mine / "index.bdmv").write_bytes(b"x")

    await virtual_drive_lifecycle.retire_virtual_drive(FakeSession(), _Manager(), _virtual())  # type: ignore[arg-type]

    assert not (tmp_path / ".iso-extract" / "drv_iso1").exists()
    assert other.is_dir()


# --- sweep -------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sweep_returns_zero_without_virtual_drives() -> None:
    db = FakeSession()
    db.rows["drives"] = [_optical()]
    manager = _Manager()
    assert await virtual_drive_lifecycle.sweep_virtual_drives(db, manager, _Hub()) == 0  # type: ignore[arg-type]
    assert manager.status_calls == []  # docker is not asked when there is nothing to check


@pytest.mark.asyncio
async def test_sweep_skips_running() -> None:
    db = FakeSession()
    drive = _virtual()
    db.rows["drives"] = [drive]
    db.rows["jobs"] = [_job("job_1", "drv_iso1", JobStatus.RIPPING)]
    manager, hub = _Manager({"drv_iso1": "running"}), _Hub()
    assert await virtual_drive_lifecycle.sweep_virtual_drives(db, manager, hub) == 0  # type: ignore[arg-type]
    assert drive.lifecycle is DriveLifecycle.ENROLLED
    assert db.rows["jobs"][0].status is JobStatus.RIPPING
    assert manager.removed == [] and hub.events == []


@pytest.mark.asyncio
@pytest.mark.parametrize("state", ["unknown", "paused", "created", "restarting"])
async def test_sweep_leaves_unknown_and_live_states_alone(state: str) -> None:
    """Docker unreachable ("unknown") or a container not yet exited is never
    read as a dead rip: retiring on a guess would fail a live job."""
    db = FakeSession()
    drive = _virtual()
    db.rows["drives"] = [drive]
    db.rows["jobs"] = [_job("job_1", "drv_iso1", JobStatus.RIPPING)]
    manager = _Manager({"drv_iso1": state})
    assert await virtual_drive_lifecycle.sweep_virtual_drives(db, manager, _Hub()) == 0  # type: ignore[arg-type]
    assert drive.lifecycle is DriveLifecycle.ENROLLED and manager.removed == []


@pytest.mark.asyncio
async def test_sweep_grace_skips_missing_within_window() -> None:
    """A `created_at` inside `SPAWN_GRACE_SECONDS`: the create-race window
    (the row is committed before `ensure_running` makes the container) — a
    "missing" container here is just that race, not a dead rip."""
    db = FakeSession()
    drive = _virtual()
    drive.created_at = datetime.now(UTC) - timedelta(seconds=10)
    db.rows["drives"] = [drive]
    manager, hub = _Manager(), _Hub()  # no container at all -> "missing"
    assert await virtual_drive_lifecycle.sweep_virtual_drives(db, manager, hub) == 0  # type: ignore[arg-type]
    assert drive.lifecycle is DriveLifecycle.ENROLLED
    assert manager.removed == [] and hub.events == []


@pytest.mark.asyncio
async def test_sweep_grace_expired_retires() -> None:
    """Past the grace window, "missing" is judged the same as any other
    dead state."""
    db = FakeSession()
    drive = _virtual()
    drive.created_at = datetime.now(UTC) - timedelta(seconds=virtual_drive_lifecycle.SPAWN_GRACE_SECONDS + 1)
    db.rows["drives"] = [drive]
    manager, hub = _Manager(), _Hub()
    assert await virtual_drive_lifecycle.sweep_virtual_drives(db, manager, hub) == 1  # type: ignore[arg-type]
    assert drive.lifecycle is DriveLifecycle.RETIRED
    assert manager.removed == ["drv_iso1"]


@pytest.mark.asyncio
async def test_sweep_grace_none_created_at_retires_immediately() -> None:
    """A drive with no `created_at` gets no grace — nothing to measure the
    window from, so a "missing" container is judged immediately."""
    db = FakeSession()
    drive = _virtual()
    assert drive.created_at is None
    db.rows["drives"] = [drive]
    manager, hub = _Manager(), _Hub()
    assert await virtual_drive_lifecycle.sweep_virtual_drives(db, manager, hub) == 1  # type: ignore[arg-type]
    assert drive.lifecycle is DriveLifecycle.RETIRED
    assert manager.removed == ["drv_iso1"]


@pytest.mark.asyncio
async def test_sweep_retires_exited_with_terminal_job() -> None:
    db = FakeSession()
    drive = _virtual()
    db.rows["drives"] = [drive]
    db.rows["jobs"] = [_job("job_1", "drv_iso1", JobStatus.RIPPED)]
    manager, hub = _Manager({"drv_iso1": "exited"}), _Hub()
    assert await virtual_drive_lifecycle.sweep_virtual_drives(db, manager, hub) == 1  # type: ignore[arg-type]
    assert drive.lifecycle is DriveLifecycle.RETIRED
    assert manager.removed == ["drv_iso1"]
    assert db.rows["jobs"][0].status is JobStatus.RIPPED
    assert hub.events == []
    assert db.committed == 1


@pytest.mark.asyncio
async def test_sweep_retires_exited_with_no_job() -> None:
    """The scan failed before a job existed: the ripper exited, nothing to fail."""
    db = FakeSession()
    drive = _virtual()
    db.rows["drives"] = [drive]
    manager, hub = _Manager({"drv_iso1": "exited"}), _Hub()
    assert await virtual_drive_lifecycle.sweep_virtual_drives(db, manager, hub) == 1  # type: ignore[arg-type]
    assert drive.lifecycle is DriveLifecycle.RETIRED and manager.removed == ["drv_iso1"]
    assert hub.events == []


@pytest.fixture(autouse=True)
def _forget_respawns() -> None:
    virtual_drive_lifecycle._respawned.clear()


@pytest.mark.asyncio
@pytest.mark.parametrize("status", sorted(PRE_RIP_JOB_STATUSES, key=lambda s: s.value))
async def test_sweep_starts_the_ripper_again_for_a_parked_job(
    status: JobStatus, caplog: pytest.LogCaptureFixture
) -> None:
    # A backend restart takes every spawned ripper with it. A rip parked at a
    # review gate was only heartbeating, so its job must survive: the ripper
    # is started again and re-identifies into the same job.
    db = FakeSession()
    drive = _virtual()
    db.rows["drives"] = [drive]
    job = _job("job_1", "drv_iso1", status)
    db.rows["jobs"] = [job]
    manager, hub = _Manager(), _Hub()  # no container at all -> "missing"
    with caplog.at_level(logging.INFO, logger="arm_backend.virtual_drive_lifecycle"):
        assert await virtual_drive_lifecycle.sweep_virtual_drives(db, manager, hub) == 0  # type: ignore[arg-type]
    assert manager.started == ["drv_iso1"]
    assert job.status is status
    assert drive.lifecycle is DriveLifecycle.ENROLLED and manager.removed == []
    assert hub.events == []
    assert db.committed == 1  # the row lock is released
    assert any("started again for parked job_id=job_1" in r.message for r in caplog.records)


@pytest.mark.asyncio
async def test_sweep_fails_a_parked_job_whose_ripper_crash_loops(monkeypatch: pytest.MonkeyPatch) -> None:
    now = {"t": 1000.0}
    monkeypatch.setattr(virtual_drive_lifecycle.time, "monotonic", lambda: now["t"])
    db = FakeSession()
    drive = _virtual()
    db.rows["drives"] = [drive]
    job = _job("job_1", "drv_iso1", JobStatus.AWAITING_REVIEW)
    db.rows["jobs"] = [job]
    manager, hub = _Manager(), _Hub()
    assert await virtual_drive_lifecycle.sweep_virtual_drives(db, manager, hub) == 0  # type: ignore[arg-type]
    assert manager.started == ["drv_iso1"]
    # Missing again within the cooldown: crash-looping, not started a second time.
    now["t"] += virtual_drive_lifecycle.CRASH_LOOP_WINDOW_SECONDS - 1
    assert await virtual_drive_lifecycle.sweep_virtual_drives(db, manager, hub) == 1  # type: ignore[arg-type]
    assert manager.started == ["drv_iso1"]
    assert job.status is JobStatus.FAILED
    assert drive.lifecycle is DriveLifecycle.RETIRED and manager.removed == ["drv_iso1"]
    assert [e["event_type"] for e in hub.events] == ["rip.failed"]


@pytest.mark.asyncio
async def test_sweep_starts_a_parked_jobs_ripper_again_after_the_window(monkeypatch: pytest.MonkeyPatch) -> None:
    # The next backend restart, minutes later, is a new incident: a drive
    # whose ripper ran past the crash-loop window before dying must not be
    # failed for it.
    now = {"t": 1000.0}
    monkeypatch.setattr(virtual_drive_lifecycle.time, "monotonic", lambda: now["t"])
    db = FakeSession()
    drive = _virtual()
    db.rows["drives"] = [drive]
    job = _job("job_1", "drv_iso1", JobStatus.AWAITING_REVIEW)
    db.rows["jobs"] = [job]
    manager, hub = _Manager(), _Hub()
    assert await virtual_drive_lifecycle.sweep_virtual_drives(db, manager, hub) == 0  # type: ignore[arg-type]
    now["t"] += virtual_drive_lifecycle.CRASH_LOOP_WINDOW_SECONDS
    assert await virtual_drive_lifecycle.sweep_virtual_drives(db, manager, hub) == 0  # type: ignore[arg-type]
    assert manager.started == ["drv_iso1", "drv_iso1"]
    assert job.status is JobStatus.AWAITING_REVIEW
    assert drive.lifecycle is DriveLifecycle.ENROLLED and hub.events == []


@pytest.mark.asyncio
async def test_sweep_fails_a_parked_job_whose_ripper_keeps_dying_past_the_window(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A ripper that dies every few minutes (a slow scan that then crashes) is
    # crash-looping too: it is started again up to the hourly budget, then failed.
    now = {"t": 1000.0}
    monkeypatch.setattr(virtual_drive_lifecycle.time, "monotonic", lambda: now["t"])
    db = FakeSession()
    drive = _virtual()
    db.rows["drives"] = [drive]
    job = _job("job_1", "drv_iso1", JobStatus.AWAITING_REVIEW)
    db.rows["jobs"] = [job]
    manager, hub = _Manager(), _Hub()
    for _ in range(virtual_drive_lifecycle.RESPAWN_BUDGET):
        assert await virtual_drive_lifecycle.sweep_virtual_drives(db, manager, hub) == 0  # type: ignore[arg-type]
        now["t"] += 180
    assert manager.started == ["drv_iso1"] * virtual_drive_lifecycle.RESPAWN_BUDGET
    assert await virtual_drive_lifecycle.sweep_virtual_drives(db, manager, hub) == 1  # type: ignore[arg-type]
    assert job.status is JobStatus.FAILED
    assert [e["event_type"] for e in hub.events] == ["rip.failed"]


@pytest.mark.asyncio
async def test_sweep_respawn_budget_frees_up_after_the_hour(monkeypatch: pytest.MonkeyPatch) -> None:
    # Starts older than the budget window no longer count: a disc parked for
    # days survives the occasional backend rollout.
    now = {"t": 1000.0}
    monkeypatch.setattr(virtual_drive_lifecycle.time, "monotonic", lambda: now["t"])
    db = FakeSession()
    drive = _virtual()
    db.rows["drives"] = [drive]
    job = _job("job_1", "drv_iso1", JobStatus.AWAITING_REVIEW)
    db.rows["jobs"] = [job]
    manager, hub = _Manager(), _Hub()
    for _ in range(virtual_drive_lifecycle.RESPAWN_BUDGET + 1):
        assert await virtual_drive_lifecycle.sweep_virtual_drives(db, manager, hub) == 0  # type: ignore[arg-type]
        now["t"] += virtual_drive_lifecycle.RESPAWN_BUDGET_WINDOW_SECONDS / virtual_drive_lifecycle.RESPAWN_BUDGET
    assert manager.started == ["drv_iso1"] * (virtual_drive_lifecycle.RESPAWN_BUDGET + 1)
    assert job.status is JobStatus.AWAITING_REVIEW and hub.events == []


@pytest.mark.asyncio
async def test_sweep_fails_a_parked_job_when_the_ripper_cannot_start(caplog: pytest.LogCaptureFixture) -> None:
    db = FakeSession()
    drive = _virtual()
    db.rows["drives"] = [drive]
    job = _job("job_1", "drv_iso1", JobStatus.AWAITING_REVIEW)
    db.rows["jobs"] = [job]
    manager, hub = _Manager(start_raises=RipperManagerError("docker unavailable")), _Hub()
    with caplog.at_level(logging.WARNING, logger="arm_backend.virtual_drive_lifecycle"):
        assert await virtual_drive_lifecycle.sweep_virtual_drives(db, manager, hub) == 1  # type: ignore[arg-type]
    assert manager.started == []
    assert job.status is JobStatus.FAILED
    assert drive.lifecycle is DriveLifecycle.RETIRED
    assert any("could not be started again" in r.message for r in caplog.records)


@pytest.mark.asyncio
async def test_sweep_fails_unfinished_job_and_retires() -> None:
    db = FakeSession()
    drive = _virtual()
    db.rows["drives"] = [drive]
    job = _job("job_1", "drv_iso1", JobStatus.RIPPING)
    db.rows["jobs"] = [job]
    db.rows["tracks"] = [
        Track(job_id="job_1", kind=TrackKind.VIDEO_TITLE, index=0, source_ref="0", status=TrackStatus.DONE),
        Track(job_id="job_1", kind=TrackKind.VIDEO_TITLE, index=1, source_ref="1", status=TrackStatus.FAILED),
        Track(job_id="job_1", kind=TrackKind.VIDEO_TITLE, index=2, source_ref="2", status=TrackStatus.IN_PROGRESS),
        Track(job_id="job_other", kind=TrackKind.VIDEO_TITLE, index=0, source_ref="0", status=TrackStatus.DONE),
    ]
    manager, hub = _Manager(), _Hub()  # no container at all -> "missing"
    assert await virtual_drive_lifecycle.sweep_virtual_drives(db, manager, hub) == 1  # type: ignore[arg-type]
    assert job.status is JobStatus.FAILED
    assert job.failure_reason == "ISO ripper stopped unexpectedly"  # shown on the job page
    assert job.ripped_at is not None  # same as every other rip_complete outcome
    assert drive.lifecycle is DriveLifecycle.RETIRED and manager.removed == ["drv_iso1"]
    assert len(hub.events) == 1
    event = hub.events[0]
    assert event["topic"] == "ripper.events" and event["event_type"] == "rip.failed"
    assert event["job_id"] == "job_1" and event["session"] is db
    assert event["payload"] == {
        "job_id": "job_1",
        "drive_id": "drv_iso1",
        "status": "failed",
        "tracks_done": 1,
        "tracks_failed": 1,
        "tracks_total": 3,
        "reason": "ISO ripper stopped unexpectedly",
    }
    assert db.committed == 1


@pytest.mark.asyncio
async def test_sweep_failure_payload_counts_only_kept_tracks() -> None:
    db = FakeSession()
    db.rows["drives"] = [_virtual()]
    db.rows["jobs"] = [_job("job_1", "drv_iso1", JobStatus.RIPPING)]
    db.rows["tracks"] = [
        Track(
            job_id="job_1", kind=TrackKind.VIDEO_TITLE, index=1, source_ref="1", status=TrackStatus.DONE, excluded=True
        ),
        Track(
            job_id="job_1",
            kind=TrackKind.VIDEO_TITLE,
            index=2,
            source_ref="2",
            status=TrackStatus.FAILED,
            excluded=True,
        ),
        Track(job_id="job_1", kind=TrackKind.VIDEO_TITLE, index=3, source_ref="3", status=TrackStatus.IN_PROGRESS),
    ]
    manager, hub = _Manager(), _Hub()
    assert await virtual_drive_lifecycle.sweep_virtual_drives(db, manager, hub) == 1  # type: ignore[arg-type]
    payload = hub.events[0]["payload"]
    assert (payload["tracks_done"], payload["tracks_failed"], payload["tracks_total"]) == (0, 0, 1)


@pytest.mark.asyncio
async def test_sweep_cancels_the_failed_jobs_parked_applications() -> None:
    """The watchdog's fail path cancels parked applications,
    like every other FAILED or ABANDONED transition."""
    db = FakeSession()
    db.rows["drives"] = [_virtual()]
    db.rows["jobs"] = [_job("job_1", "drv_iso1", JobStatus.RIPPING)]
    parked = SessionApplication(
        id="sap_1",
        session_id="ses_x",
        job_id="job_1",
        status=SessionApplicationStatus.WAITING_IDENTIFY,
        overwrite=False,
    )
    db.rows["session_applications"] = [parked]
    assert await virtual_drive_lifecycle.sweep_virtual_drives(db, _Manager(), _Hub()) == 1  # type: ignore[arg-type]
    assert parked.status is SessionApplicationStatus.CANCELLED and parked.completed_at is not None


@pytest.mark.asyncio
async def test_sweep_judges_the_latest_job() -> None:
    db = FakeSession()
    drive = _virtual()
    db.rows["drives"] = [drive]
    now = datetime.now(UTC)
    old = _job("job_old", "drv_iso1", JobStatus.RIPPING, created_at=now - timedelta(hours=1))
    new = _job("job_new", "drv_iso1", JobStatus.RIPPED, created_at=now)
    db.rows["jobs"] = [new, old]
    hub = _Hub()
    manager = _Manager({"drv_iso1": "exited"})
    assert await virtual_drive_lifecycle.sweep_virtual_drives(db, manager, hub) == 1  # type: ignore[arg-type]
    assert old.status is JobStatus.RIPPING and hub.events == []


@pytest.mark.asyncio
async def test_sweep_fails_a_parked_job_left_behind_a_failed_rescan() -> None:
    """A failed rescan made a newer FAILED job; the older job parked for review must not be stranded when the drive
    is retired."""
    db = FakeSession()
    drive = _virtual()
    db.rows["drives"] = [drive]
    now = datetime.now(UTC)
    parked = _job(
        "job_01JZXR7K3M5Q8N4VWA0000PK01", "drv_iso1", JobStatus.AWAITING_REVIEW, created_at=now - timedelta(hours=1)
    )
    failed = _job("job_failed", "drv_iso1", JobStatus.FAILED, created_at=now)
    failed.failure_reason = "scan timed out"
    db.rows["jobs"] = [failed, parked]
    manager, hub = _Manager(), _Hub()  # no container at all -> "missing"
    assert await virtual_drive_lifecycle.sweep_virtual_drives(db, manager, hub) == 1  # type: ignore[arg-type]
    assert parked.status is JobStatus.FAILED
    assert parked.failure_reason == "The ISO's rescan failed (see job job_failed)"
    assert failed.failure_reason == "scan timed out"
    assert drive.lifecycle is DriveLifecycle.RETIRED and manager.removed == ["drv_iso1"]
    assert [(e["event_type"], e["job_id"]) for e in hub.events] == [("rip.failed", "job_01JZXR7K3M5Q8N4VWA0000PK01")]
    assert hub.events[0]["payload"]["reason"] == "The ISO's rescan failed (see job job_failed)"


@pytest.mark.asyncio
async def test_sweep_fails_the_unfinished_latest_job_and_every_older_parked_one() -> None:
    db = FakeSession()
    db.rows["drives"] = [_virtual()]
    now = datetime.now(UTC)
    oldest = _job("job_a", "drv_iso1", JobStatus.IDENTIFIED, created_at=now - timedelta(hours=2))
    older = _job("job_b", "drv_iso1", JobStatus.RIPPED, created_at=now - timedelta(hours=1))
    latest = _job("job_c", "drv_iso1", JobStatus.RIPPING, created_at=now)
    db.rows["jobs"] = [oldest, latest, older]
    hub = _Hub()
    manager = _Manager({"drv_iso1": "exited"})
    assert await virtual_drive_lifecycle.sweep_virtual_drives(db, manager, hub) == 1  # type: ignore[arg-type]
    assert (oldest.status, older.status, latest.status) == (JobStatus.FAILED, JobStatus.RIPPED, JobStatus.FAILED)
    assert latest.failure_reason == "ISO ripper stopped unexpectedly"  # its ripper really died
    assert oldest.failure_reason == "The ISO was scanned again into a newer job (see job job_c)"
    assert [(e["job_id"], e["payload"]["reason"]) for e in hub.events] == [
        ("job_c", "ISO ripper stopped unexpectedly"),
        ("job_a", "The ISO was scanned again into a newer job (see job job_c)"),
    ]


@pytest.mark.asyncio
async def test_sweep_leaves_older_parked_jobs_while_the_latest_one_respawns() -> None:
    db = FakeSession()
    drive = _virtual()
    db.rows["drives"] = [drive]
    now = datetime.now(UTC)
    older = _job("job_old", "drv_iso1", JobStatus.AWAITING_REVIEW, created_at=now - timedelta(hours=1))
    latest = _job("job_new", "drv_iso1", JobStatus.AWAITING_REVIEW, created_at=now)
    db.rows["jobs"] = [older, latest]
    hub = _Hub()
    manager = _Manager({"drv_iso1": "exited"})
    assert await virtual_drive_lifecycle.sweep_virtual_drives(db, manager, hub) == 0  # type: ignore[arg-type]
    assert older.status is JobStatus.AWAITING_REVIEW and latest.status is JobStatus.AWAITING_REVIEW
    assert drive.lifecycle is DriveLifecycle.ENROLLED and hub.events == []


@pytest.mark.asyncio
async def test_sweep_ignores_optical_and_retired() -> None:
    db = FakeSession()
    optical = _optical()
    retired = _virtual("drv_gone", lifecycle=DriveLifecycle.RETIRED)
    db.rows["drives"] = [optical, retired]
    db.rows["jobs"] = [_job("job_1", "drv_sr0", JobStatus.RIPPING), _job("job_2", "drv_gone", JobStatus.RIPPING)]
    manager = _Manager()
    assert await virtual_drive_lifecycle.sweep_virtual_drives(db, manager, _Hub()) == 0  # type: ignore[arg-type]
    assert optical.lifecycle is DriveLifecycle.ENROLLED and retired.lifecycle is DriveLifecycle.RETIRED
    assert all(j.status is JobStatus.RIPPING for j in db.rows["jobs"])
    assert manager.removed == [] and manager.status_calls == []


@pytest.mark.asyncio
async def test_sweep_skips_a_drive_retired_after_the_listing() -> None:
    """A cancel abandoned the job and retired the drive between the
    sweep's listing and its action. The locked re-read sees that, so the
    abandoned job is not turned into a failure and nothing is removed twice."""
    job = _job("job_1", "drv_iso1", JobStatus.RIPPING)
    drive = _virtual()

    def cancel_committed() -> None:
        job.status = JobStatus.ABANDONED
        drive.lifecycle = DriveLifecycle.RETIRED

    db = _RaceSession({"drives": cancel_committed})
    db.rows["drives"] = [drive]
    db.rows["jobs"] = [job]
    manager, hub = _Manager({"drv_iso1": "exited"}), _Hub()
    assert await virtual_drive_lifecycle.sweep_virtual_drives(db, manager, hub) == 0  # type: ignore[arg-type]
    assert job.status is JobStatus.ABANDONED
    assert hub.events == [] and manager.removed == []
    assert db.locked == ["drives"]
    assert db.committed == 1  # the lock is released


@pytest.mark.asyncio
async def test_sweep_does_not_fail_a_job_that_became_terminal_after_the_listing() -> None:
    """The job went terminal after the listing while the drive is still
    enrolled. The fresh job read wins: retire only, no `rip.failed`."""
    job = _job("job_1", "drv_iso1", JobStatus.RIPPING)
    drive = _virtual()

    def finished() -> None:
        job.status = JobStatus.ABANDONED

    db = _RaceSession({"jobs": finished})
    db.rows["drives"] = [drive]
    db.rows["jobs"] = [job]
    manager, hub = _OrderingManager(db, {"drv_iso1": "exited"}), _Hub()
    assert await virtual_drive_lifecycle.sweep_virtual_drives(db, manager, hub) == 1  # type: ignore[arg-type]
    assert job.status is JobStatus.ABANDONED and hub.events == []
    assert drive.lifecycle is DriveLifecycle.RETIRED
    assert db.locked == ["drives", "jobs"]
    assert db.call_log[-2:] == ["commit", "remove"]


@pytest.mark.asyncio
async def test_sweep_skips_a_drive_deleted_after_the_listing() -> None:
    drive = _virtual()
    db = _RaceSession({"drives": lambda: db.rows["drives"].clear()})
    db.rows["drives"] = [drive]
    manager = _Manager({"drv_iso1": "exited"})
    assert await virtual_drive_lifecycle.sweep_virtual_drives(db, manager, _Hub()) == 0  # type: ignore[arg-type]
    assert manager.removed == []


@pytest.mark.asyncio
async def test_cancel_commits_the_abandon_before_removing_the_container() -> None:
    """Cancel locks the drive, stages abandon + retire, commits, and
    only then removes the container."""
    db = FakeSession()
    drive = _virtual()
    job = _job("job_01JZXR7K3M5Q8N4VWA00000001", "drv_iso1", JobStatus.RIPPING)
    db.rows["drives"] = [drive]
    db.rows["jobs"] = [job]
    manager, hub = _OrderingManager(db), _Hub()
    await iso_rips.cancel_iso_rip(db, manager, hub, "drv_iso1")  # type: ignore[arg-type]
    assert job.status is JobStatus.ABANDONED and drive.lifecycle is DriveLifecycle.RETIRED
    assert db.locked == ["drives", "jobs"]
    assert db.call_log[-2:] == ["commit", "remove"]
    assert manager.committed_at_remove == [1]


@pytest.mark.asyncio
async def test_cancel_abandons_a_parked_job_left_behind_a_failed_rescan() -> None:
    """A Cancel between a failed rescan's FAILED job and the next sweep abandons the older parked job too: the
    sweep skips a retired drive, so nothing else would."""
    db = FakeSession()
    drive = _virtual()
    now = datetime.now(UTC)
    parked = _job(
        "job_01JZXR7K3M5Q8N4VWA0000PK01", "drv_iso1", JobStatus.AWAITING_REVIEW, created_at=now - timedelta(hours=1)
    )
    failed = _job("job_failed", "drv_iso1", JobStatus.FAILED, created_at=now)
    db.rows["drives"] = [drive]
    db.rows["jobs"] = [failed, parked]
    manager, hub = _Manager(), _Hub()
    await iso_rips.cancel_iso_rip(db, manager, hub, "drv_iso1")  # type: ignore[arg-type]
    assert parked.status is JobStatus.ABANDONED and failed.status is JobStatus.FAILED
    assert drive.lifecycle is DriveLifecycle.RETIRED and manager.removed == ["drv_iso1"]
    assert [(e["event_type"], e["job_id"]) for e in hub.events] == [
        ("job.abandoned", "job_01JZXR7K3M5Q8N4VWA0000PK01"),
        ("rip.abandoned", "job_01JZXR7K3M5Q8N4VWA0000PK01"),
    ]


# --- watchdog ----------------------------------------------------------------


@pytest.mark.asyncio
async def test_watchdog_sweeps_logs_failures_and_stops_on_cancel(caplog: pytest.LogCaptureFixture) -> None:
    db = FakeSession()
    drive = _virtual()
    db.rows["drives"] = [drive]
    calls = 0

    def factory() -> FakeSession:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("db down")
        if calls == 3:
            raise asyncio.CancelledError
        return db

    manager = _Manager({"drv_iso1": "exited"})
    with (
        caplog.at_level(logging.INFO, logger="arm_backend.virtual_drive_lifecycle"),
        pytest.raises(asyncio.CancelledError),
    ):
        await virtual_drive_lifecycle.run_virtual_drive_watchdog(
            factory,
            manager,  # type: ignore[arg-type]
            _Hub(),  # type: ignore[arg-type]
            interval=0,
        )
    assert calls == 3
    assert "db down" in caplog.text  # the first pass failed and the loop kept going
    assert drive.lifecycle is DriveLifecycle.RETIRED  # the second pass swept
