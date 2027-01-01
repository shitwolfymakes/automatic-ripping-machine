"""Tests for DELETE /api/jobs/{id} and DELETE /api/jobs.

Covers the real failure modes:
  1. Single delete on a terminal job → 204, row gone.
  2. Raw cleanup: `delete_raw` when sent, else the `remove_raw_on_delete` setting (on by default).
  3. `delete_media=true` → media unlink + empty-dir prune; never without it.
  4. Single delete on a non-terminal job → 409, row preserved.
  5. Bulk delete partitions terminal vs non-terminal correctly.
  6. `remove_job_raw_dir` / `delete_media_outputs` helpers: raw rmtree, per-file media unlink
     (sibling re-rips not clobbered), empty title-dir prune, idempotent over missing files.
"""

from __future__ import annotations

import threading
import secrets
from pathlib import Path
from typing import Any


import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from arm_backend import job_files
from arm_backend.db import get_session
from arm_backend.jwt_utils import issue_access_token
from arm_backend.routers import jobs as jobs_router
from arm_backend import log_reader
from arm_common import (
    Config,
    DiscType,
    Job,
    JobStatus,
    SessionApplication,
    SessionApplicationStatus,
    Track,
    TrackKind,
    TrackStatus,
    TranscodePool,
    TranscodeTask,
    TranscodeTaskStatus,
    User,
)

from tests._fakes import FakeSession


@pytest.fixture
def signing_key() -> bytes:
    return secrets.token_bytes(32)


class _CapturingHub:
    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []

    async def emit(
        self,
        topic: str,
        event_type: str,
        payload: dict[str, Any],
        *,
        persist: bool = True,
        job_id: str | None = None,
        track_id: str | None = None,
        session: Any = None,
    ) -> None:
        self.events.append({"topic": topic, "event_type": event_type, "payload": payload})


def _make_job(job_id: str, *, status: JobStatus, drive_id: str = "drv_x") -> Job:
    return Job(
        id=job_id,
        drive_id=drive_id,
        disc_type=DiscType.DVD,
        title="X",
        year=2000,
        status=status,
        metadata_json={},
    )


def _make_app(signing_key: bytes, db: FakeSession, hub: _CapturingHub) -> tuple[FastAPI, str]:
    app = FastAPI()
    app.state.signing_key = signing_key
    app.state.ws_hub = hub
    app.include_router(jobs_router.router)

    async def _override_session() -> FakeSession:
        return db

    app.dependency_overrides[get_session] = _override_session
    token, _ = issue_access_token("usr_admin", "admin", signing_key)
    return app, token


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _seed_admin(db: FakeSession) -> None:
    db.rows["users"] = [User(id="usr_admin", username="admin", password_hash="x", password_must_change=False)]


@pytest.fixture(autouse=True)
def roots(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    """Raw and media roots under tmp_path, so a delete never reaches the real mounts."""
    raw_root = tmp_path / "roots" / "raw"
    media_root = tmp_path / "roots" / "media"
    raw_root.mkdir(parents=True)
    media_root.mkdir()
    monkeypatch.setattr(jobs_router.settings, "RAW_ROOT", str(raw_root))
    monkeypatch.setattr(jobs_router.settings, "MEDIA_ROOT", str(media_root))
    return raw_root, media_root


def _seed_raw(raw_root: Path, job_id: str) -> Path:
    raw_dir = raw_root / job_id
    raw_dir.mkdir()
    (raw_dir / "title00.mkv").write_bytes(b"x")
    return raw_dir


def _seed_media(media_root: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """One recorded media output for the job, alone in its title dir."""
    title_dir = media_root / "X (2000)"
    title_dir.mkdir()
    output_file = title_dir / "X (2000) - Track 01 - plex-1080p.mkv"
    output_file.write_bytes(b"y")

    async def _fake_resolve(_db: Any, _job_id: str) -> list[Path]:
        return [output_file]

    monkeypatch.setattr(jobs_router, "_resolve_media_outputs", _fake_resolve)
    return output_file


def test_delete_terminal_job_no_raw(signing_key: bytes) -> None:
    db = FakeSession()
    _seed_admin(db)
    db.rows["jobs"] = [_make_job("job_01JZXR7K3M5Q8N4VWA00000002", status=JobStatus.RIPPED)]
    hub = _CapturingHub()
    app, token = _make_app(signing_key, db, hub)
    with TestClient(app) as client:
        r = client.delete("/api/jobs/job_01JZXR7K3M5Q8N4VWA00000002", headers=_auth(token))
    assert r.status_code == 204
    assert db.rows["jobs"] == []
    # No WS emit unless delete_raw=true.
    assert hub.events == []


def test_delete_with_delete_raw_and_media_runs_filesystem_cleanup(
    signing_key: bytes, roots: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    """delete_raw=true&delete_media=true rmtrees raw/<job_id>/ and unlinks
    every recorded transcode output. Runs in-process — no WS, no ripper
    dependency. (The previous WS-hop made deletes silently no-op when the
    owning drive's ripper was offline; this is the regression guard.)"""
    raw_root, media_root = roots
    raw_dir = _seed_raw(raw_root, "job_01JZXR7K3M5Q8N4VWA00000002")
    output_file = _seed_media(media_root, monkeypatch)

    db = FakeSession()
    _seed_admin(db)
    db.rows["jobs"] = [_make_job("job_01JZXR7K3M5Q8N4VWA00000002", status=JobStatus.RIPPED, drive_id="drv_42")]
    hub = _CapturingHub()
    app, token = _make_app(signing_key, db, hub)
    with TestClient(app) as client:
        r = client.delete(
            "/api/jobs/job_01JZXR7K3M5Q8N4VWA00000002?delete_raw=true&delete_media=true", headers=_auth(token)
        )
    assert r.status_code == 204
    assert db.rows["jobs"] == []
    assert not raw_dir.exists()
    assert not output_file.exists()
    # Title dir is the only output's parent and is now empty — should be pruned.
    assert not output_file.parent.exists()
    # No WS dispatched for this path.
    assert hub.events == []


@pytest.mark.parametrize("config_rows", [[], [Config(id=1, remove_raw_on_delete=True)]])
def test_delete_removes_raw_by_default_and_keeps_media(
    signing_key: bytes, roots: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch, config_rows: list[Config]
) -> None:
    """No `delete_raw`: remove_raw_on_delete (on, or no Config row) removes the
    raw dir. Library files stay without `delete_media=true`."""
    raw_root, media_root = roots
    raw_dir = _seed_raw(raw_root, "job_01JZXR7K3M5Q8N4VWA00000002")
    output_file = _seed_media(media_root, monkeypatch)

    db = FakeSession()
    _seed_admin(db)
    db.rows["config"] = config_rows
    db.rows["jobs"] = [_make_job("job_01JZXR7K3M5Q8N4VWA00000002", status=JobStatus.RIPPED)]
    app, token = _make_app(signing_key, db, _CapturingHub())
    with TestClient(app) as client:
        r = client.delete("/api/jobs/job_01JZXR7K3M5Q8N4VWA00000002", headers=_auth(token))
    assert r.status_code == 204
    assert not raw_dir.exists()
    assert output_file.exists()


def test_delete_keeps_raw_when_setting_is_off(signing_key: bytes, roots: tuple[Path, Path]) -> None:
    raw_root, _ = roots
    raw_dir = _seed_raw(raw_root, "job_01JZXR7K3M5Q8N4VWA00000002")

    db = FakeSession()
    _seed_admin(db)
    db.rows["config"] = [Config(id=1, remove_raw_on_delete=False)]
    db.rows["jobs"] = [_make_job("job_01JZXR7K3M5Q8N4VWA00000002", status=JobStatus.RIPPED)]
    app, token = _make_app(signing_key, db, _CapturingHub())
    with TestClient(app) as client:
        r = client.delete("/api/jobs/job_01JZXR7K3M5Q8N4VWA00000002", headers=_auth(token))
    assert r.status_code == 204
    assert db.rows["jobs"] == []
    assert raw_dir.exists()


@pytest.mark.parametrize(
    ("setting", "query", "raw_kept"),
    [(True, "?delete_raw=false", True), (False, "?delete_raw=true", False)],
)
def test_delete_raw_param_overrides_setting(
    signing_key: bytes, roots: tuple[Path, Path], setting: bool, query: str, raw_kept: bool
) -> None:
    raw_root, _ = roots
    raw_dir = _seed_raw(raw_root, "job_01JZXR7K3M5Q8N4VWA00000002")

    db = FakeSession()
    _seed_admin(db)
    db.rows["config"] = [Config(id=1, remove_raw_on_delete=setting)]
    db.rows["jobs"] = [_make_job("job_01JZXR7K3M5Q8N4VWA00000002", status=JobStatus.RIPPED)]
    app, token = _make_app(signing_key, db, _CapturingHub())
    with TestClient(app) as client:
        r = client.delete(f"/api/jobs/job_01JZXR7K3M5Q8N4VWA00000002{query}", headers=_auth(token))
    assert r.status_code == 204
    assert raw_dir.exists() is raw_kept


def test_delete_media_without_raw_keeps_raw(
    signing_key: bytes, roots: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    raw_root, media_root = roots
    raw_dir = _seed_raw(raw_root, "job_01JZXR7K3M5Q8N4VWA00000002")
    output_file = _seed_media(media_root, monkeypatch)

    db = FakeSession()
    _seed_admin(db)
    db.rows["jobs"] = [_make_job("job_01JZXR7K3M5Q8N4VWA00000002", status=JobStatus.RIPPED)]
    app, token = _make_app(signing_key, db, _CapturingHub())
    with TestClient(app) as client:
        r = client.delete(
            "/api/jobs/job_01JZXR7K3M5Q8N4VWA00000002?delete_raw=false&delete_media=true", headers=_auth(token)
        )
    assert r.status_code == 204
    assert raw_dir.exists()
    assert not output_file.exists()


@pytest.mark.parametrize(
    "status",
    [
        JobStatus.CREATED,
        JobStatus.AWAITING_USER_ID,
        JobStatus.IDENTIFIED,
        JobStatus.RIPPING,
    ],
)
def test_delete_non_terminal_returns_409(signing_key: bytes, status: JobStatus) -> None:
    db = FakeSession()
    _seed_admin(db)
    db.rows["jobs"] = [_make_job("job_01JZXR7K3M5Q8N4VWA00000002", status=status)]
    hub = _CapturingHub()
    app, token = _make_app(signing_key, db, hub)
    with TestClient(app) as client:
        r = client.delete("/api/jobs/job_01JZXR7K3M5Q8N4VWA00000002?delete_raw=true", headers=_auth(token))
    assert r.status_code == 409
    # Row preserved; WS not fired.
    assert len(db.rows["jobs"]) == 1
    assert hub.events == []


def test_delete_unknown_job_returns_404(signing_key: bytes) -> None:
    db = FakeSession()
    _seed_admin(db)
    db.rows["jobs"] = []
    hub = _CapturingHub()
    app, token = _make_app(signing_key, db, hub)
    with TestClient(app) as client:
        r = client.delete("/api/jobs/job_01JZXR7K3M5Q8N4VWA0000000M", headers=_auth(token))
    assert r.status_code == 404


def test_bulk_delete_partitions_terminal_and_non_terminal(signing_key: bytes) -> None:
    db = FakeSession()
    _seed_admin(db)
    db.rows["jobs"] = [
        _make_job("job_01JZXR7K3M5Q8N4VWA00000007", status=JobStatus.RIPPED),
        _make_job("job_01JZXR7K3M5Q8N4VWA0000000F", status=JobStatus.RIPPED_PARTIAL),
        _make_job("job_01JZXR7K3M5Q8N4VWA0000000G", status=JobStatus.FAILED),
        _make_job("job_01JZXR7K3M5Q8N4VWA0000000H", status=JobStatus.ABANDONED),
        _make_job("job_01JZXR7K3M5Q8N4VWA00000009", status=JobStatus.RIPPING),
        _make_job("job_01JZXR7K3M5Q8N4VWA0000000K", status=JobStatus.AWAITING_USER_ID),
    ]
    hub = _CapturingHub()
    app, token = _make_app(signing_key, db, hub)
    with TestClient(app) as client:
        r = client.delete("/api/jobs", headers=_auth(token))
    assert r.status_code == 200
    body = r.json()
    assert sorted(body["deleted_ids"]) == sorted(
        [
            "job_01JZXR7K3M5Q8N4VWA0000000H",
            "job_01JZXR7K3M5Q8N4VWA00000007",
            "job_01JZXR7K3M5Q8N4VWA0000000G",
            "job_01JZXR7K3M5Q8N4VWA0000000F",
        ]
    )
    assert sorted(body["skipped_non_terminal"]) == sorted(
        ["job_01JZXR7K3M5Q8N4VWA0000000K", "job_01JZXR7K3M5Q8N4VWA00000009"]
    )
    # Survivors are the non-terminal ones.
    surviving_ids = sorted(j.id for j in db.rows["jobs"])
    assert surviving_ids == sorted(["job_01JZXR7K3M5Q8N4VWA0000000K", "job_01JZXR7K3M5Q8N4VWA00000009"])
    # No WS unless delete_raw=true.
    assert hub.events == []


def test_bulk_delete_with_raw_cleans_each_terminal_job(
    signing_key: bytes, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Bulk delete_raw=true runs the synchronous cleanup once per terminal
    job. The in-flight job is skipped and its files are untouched."""
    raw_root = tmp_path / "raw"
    media_root = tmp_path / "media"
    raw_root.mkdir()
    media_root.mkdir()
    for jid in ("job_01JZXR7K3M5Q8N4VWA00000002", "job_01JZXR7K3M5Q8N4VWA00000003", "job_01JZXR7K3M5Q8N4VWA00000008"):
        (raw_root / jid).mkdir()
        (raw_root / jid / "title00.mkv").write_bytes(b"x")

    monkeypatch.setattr(jobs_router.settings, "RAW_ROOT", str(raw_root))
    monkeypatch.setattr(jobs_router.settings, "MEDIA_ROOT", str(media_root))

    async def _fake_resolve(_db: Any, _job_id: str) -> list[Path]:
        return []

    monkeypatch.setattr(jobs_router, "_resolve_media_outputs", _fake_resolve)

    db = FakeSession()
    _seed_admin(db)
    db.rows["jobs"] = [
        _make_job("job_01JZXR7K3M5Q8N4VWA00000002", status=JobStatus.RIPPED, drive_id="drv_1"),
        _make_job("job_01JZXR7K3M5Q8N4VWA00000003", status=JobStatus.FAILED, drive_id="drv_2"),
        _make_job("job_01JZXR7K3M5Q8N4VWA00000008", status=JobStatus.RIPPING, drive_id="drv_3"),
    ]
    hub = _CapturingHub()
    app, token = _make_app(signing_key, db, hub)
    with TestClient(app) as client:
        r = client.delete("/api/jobs?delete_raw=true", headers=_auth(token))
    assert r.status_code == 200
    body = r.json()
    assert sorted(body["deleted_ids"]) == ["job_01JZXR7K3M5Q8N4VWA00000002", "job_01JZXR7K3M5Q8N4VWA00000003"]
    assert body["skipped_non_terminal"] == ["job_01JZXR7K3M5Q8N4VWA00000008"]
    # Terminal jobs' raw dirs are gone; in-flight job's raw dir is untouched.
    assert not (raw_root / "job_01JZXR7K3M5Q8N4VWA00000002").exists()
    assert not (raw_root / "job_01JZXR7K3M5Q8N4VWA00000003").exists()
    assert (raw_root / "job_01JZXR7K3M5Q8N4VWA00000008").exists()
    assert hub.events == []


def test_bulk_delete_keeps_raw_when_setting_is_off(signing_key: bytes, roots: tuple[Path, Path]) -> None:
    raw_root, _ = roots
    raw_dirs = [
        _seed_raw(raw_root, jid) for jid in ("job_01JZXR7K3M5Q8N4VWA00000002", "job_01JZXR7K3M5Q8N4VWA00000003")
    ]

    db = FakeSession()
    _seed_admin(db)
    db.rows["config"] = [Config(id=1, remove_raw_on_delete=False)]
    db.rows["jobs"] = [
        _make_job("job_01JZXR7K3M5Q8N4VWA00000002", status=JobStatus.RIPPED),
        _make_job("job_01JZXR7K3M5Q8N4VWA00000003", status=JobStatus.FAILED),
    ]
    app, token = _make_app(signing_key, db, _CapturingHub())
    with TestClient(app) as client:
        r = client.delete("/api/jobs", headers=_auth(token))
    assert r.status_code == 200
    assert len(r.json()["deleted_ids"]) == 2
    assert all(d.exists() for d in raw_dirs)


def test_bulk_delete_removes_raw_by_default(signing_key: bytes, roots: tuple[Path, Path]) -> None:
    raw_root, _ = roots
    raw_dir = _seed_raw(raw_root, "job_01JZXR7K3M5Q8N4VWA00000002")

    db = FakeSession()
    _seed_admin(db)
    db.rows["jobs"] = [_make_job("job_01JZXR7K3M5Q8N4VWA00000002", status=JobStatus.RIPPED)]
    app, token = _make_app(signing_key, db, _CapturingHub())
    with TestClient(app) as client:
        r = client.delete("/api/jobs", headers=_auth(token))
    assert r.status_code == 200
    assert not raw_dir.exists()


def test_bulk_delete_empty_db_returns_empty_lists(signing_key: bytes) -> None:
    db = FakeSession()
    _seed_admin(db)
    db.rows["jobs"] = []
    hub = _CapturingHub()
    app, token = _make_app(signing_key, db, hub)
    with TestClient(app) as client:
        r = client.delete("/api/jobs", headers=_auth(token))
    assert r.status_code == 200
    assert r.json() == {"deleted_ids": [], "skipped_non_terminal": []}


def test_delete_removes_per_job_log(tmp_path: Any, signing_key: bytes, monkeypatch: pytest.MonkeyPatch) -> None:
    """The per-job aggregated log at `/logs/jobs/<job_id>.log` is removed
    when the Job row is hard-deleted. Cascade is filesystem-side, not
    DB-side — the DB doesn't know the file exists."""
    monkeypatch.setattr(log_reader, "LOG_DIR", tmp_path)
    jobs_dir = tmp_path / "jobs"
    jobs_dir.mkdir()
    log_file = jobs_dir / "job_01JZXR7K3M5Q8N4VWA00000002.log"
    log_file.write_text('{"msg": "rip start"}\n{"msg": "rip done"}\n')

    db = FakeSession()
    _seed_admin(db)
    db.rows["jobs"] = [_make_job("job_01JZXR7K3M5Q8N4VWA00000002", status=JobStatus.RIPPED)]
    hub = _CapturingHub()
    app, token = _make_app(signing_key, db, hub)
    with TestClient(app) as client:
        r = client.delete("/api/jobs/job_01JZXR7K3M5Q8N4VWA00000002", headers=_auth(token))
    assert r.status_code == 204
    assert not log_file.exists()


def test_delete_succeeds_when_per_job_log_missing(
    tmp_path: Any, signing_key: bytes, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Older jobs that ran before the per-job append landed have no log
    file. Delete must still succeed — no error, no 500."""
    monkeypatch.setattr(log_reader, "LOG_DIR", tmp_path)
    # Note: no /jobs/job_01JZXR7K3M5Q8N4VWA00000002.log exists.
    db = FakeSession()
    _seed_admin(db)
    db.rows["jobs"] = [_make_job("job_01JZXR7K3M5Q8N4VWA00000002", status=JobStatus.RIPPED)]
    hub = _CapturingHub()
    app, token = _make_app(signing_key, db, hub)
    with TestClient(app) as client:
        r = client.delete("/api/jobs/job_01JZXR7K3M5Q8N4VWA00000002", headers=_auth(token))
    assert r.status_code == 204


def test_bulk_delete_removes_per_job_logs(tmp_path: Any, signing_key: bytes, monkeypatch: pytest.MonkeyPatch) -> None:
    """Bulk delete removes the per-job log for every job that was actually
    deleted. Skipped (non-terminal) jobs keep their logs."""
    monkeypatch.setattr(log_reader, "LOG_DIR", tmp_path)
    jobs_dir = tmp_path / "jobs"
    jobs_dir.mkdir()
    (jobs_dir / "job_01JZXR7K3M5Q8N4VWA00000002.log").write_text("{}\n")
    (jobs_dir / "job_01JZXR7K3M5Q8N4VWA00000003.log").write_text("{}\n")
    (jobs_dir / "job_01JZXR7K3M5Q8N4VWA00000008.log").write_text("{}\n")

    db = FakeSession()
    _seed_admin(db)
    db.rows["jobs"] = [
        _make_job("job_01JZXR7K3M5Q8N4VWA00000002", status=JobStatus.RIPPED, drive_id="drv_1"),
        _make_job("job_01JZXR7K3M5Q8N4VWA00000003", status=JobStatus.FAILED, drive_id="drv_2"),
        _make_job("job_01JZXR7K3M5Q8N4VWA00000008", status=JobStatus.RIPPING, drive_id="drv_3"),
    ]
    hub = _CapturingHub()
    app, token = _make_app(signing_key, db, hub)
    with TestClient(app) as client:
        r = client.delete("/api/jobs", headers=_auth(token))
    assert r.status_code == 200
    assert not (jobs_dir / "job_01JZXR7K3M5Q8N4VWA00000002.log").exists()
    assert not (jobs_dir / "job_01JZXR7K3M5Q8N4VWA00000003.log").exists()
    # The non-terminal job's log is preserved (job wasn't deleted).
    assert (jobs_dir / "job_01JZXR7K3M5Q8N4VWA00000008.log").exists()


# ---- remove_job_raw_dir / delete_media_outputs helpers ---------------------------------------------


def test_remove_job_raw_dir_rmtrees_raw_dir(tmp_path: Path) -> None:
    raw_root = tmp_path / "raw"
    media_root = tmp_path / "media"
    media_root.mkdir()
    (raw_root / "job_01JZXR7K3M5Q8N4VWA00000002").mkdir(parents=True)
    (raw_root / "job_01JZXR7K3M5Q8N4VWA00000002" / "title00.mkv").write_bytes(b"x")
    (raw_root / "job_01JZXR7K3M5Q8N4VWA00000002" / "manifest.json").write_text("{}")

    assert job_files.remove_job_raw_dir("job_01JZXR7K3M5Q8N4VWA00000002", raw_root) == 1
    assert not (raw_root / "job_01JZXR7K3M5Q8N4VWA00000002").exists()


def test_delete_media_outputs_unlinks_media_files_individually(tmp_path: Path) -> None:
    """Per-file unlink because re-rips of the same disc share `media/<Title>/`.
    Track-A from a deleted job must not take Track-B from a sibling re-rip
    down with it."""
    raw_root = tmp_path / "raw"
    media_root = tmp_path / "media"
    raw_root.mkdir()
    title_dir = media_root / "Sintel (2010)"
    title_dir.mkdir(parents=True)
    job_a_file = title_dir / "Sintel (2010) - Track 01 - plex-1080p.mkv"
    sibling_file = title_dir / "Sintel (2010) - Track 01 - plex-1080p-gpu-preferred.mkv"
    job_a_file.write_bytes(b"a")
    sibling_file.write_bytes(b"b")

    counters = job_files.delete_media_outputs([job_a_file], media_root=media_root)
    assert counters["media_files_removed"] == 1
    assert not job_a_file.exists()
    # Sibling re-rip's output is preserved; title dir is non-empty so survives prune.
    assert sibling_file.exists()
    assert title_dir.exists()
    assert counters["media_dirs_pruned"] == 0


def test_delete_media_outputs_prunes_empty_title_dir(tmp_path: Path) -> None:
    """When the unlink leaves the title dir empty, rmdir it. Stops at
    `media_root` — never removes the root itself."""
    raw_root = tmp_path / "raw"
    media_root = tmp_path / "media"
    raw_root.mkdir()
    title_dir = media_root / "Sintel (2010)"
    title_dir.mkdir(parents=True)
    only_file = title_dir / "Sintel (2010) - Track 01 - plex-1080p.mkv"
    only_file.write_bytes(b"a")

    counters = job_files.delete_media_outputs([only_file], media_root=media_root)
    assert counters["media_dirs_pruned"] >= 1
    assert not title_dir.exists()
    # The media root itself is intact.
    assert media_root.exists()


def test_delete_media_outputs_prunes_nested_dirs(tmp_path: Path) -> None:
    """Shows like `media/<Show>/Season 01/episode.mkv` should prune from
    the leaf upward until a non-empty stem is reached."""
    raw_root = tmp_path / "raw"
    media_root = tmp_path / "media"
    raw_root.mkdir()
    season_dir = media_root / "ShowName" / "Season 01"
    season_dir.mkdir(parents=True)
    ep = season_dir / "S01E01.mkv"
    ep.write_bytes(b"a")

    counters = job_files.delete_media_outputs([ep], media_root=media_root)
    assert counters["media_dirs_pruned"] == 2
    assert not season_dir.exists()
    assert not (media_root / "ShowName").exists()
    assert media_root.exists()


def test_delete_media_outputs_is_idempotent_over_missing_files(tmp_path: Path) -> None:
    """All-missing inputs are a no-op return — same shape, all zeros."""
    raw_root = tmp_path / "raw"
    media_root = tmp_path / "media"
    raw_root.mkdir()
    media_root.mkdir()

    counters = job_files.delete_media_outputs(
        [media_root / "Ghost (1990)" / "Ghost (1990) - Track 01.mkv"], media_root=media_root
    )
    assert counters == {"media_files_removed": 0, "media_dirs_pruned": 0}


def test_prune_empty_dirs_refuses_path_outside_root(tmp_path: Path) -> None:
    """A media output path outside `media_root` must NOT cause a prune walk
    that could ascend into unrelated parts of the filesystem."""
    media_root = tmp_path / "media"
    media_root.mkdir()
    outside = tmp_path / "elsewhere" / "stuff"
    outside.mkdir(parents=True)

    pruned = job_files._prune_empty_dirs(outside, media_root)
    assert pruned == 0
    assert outside.exists()


# ---- bulk-delete filter regression tests ------------------------------------


def test_bulk_delete_status_filter_spares_finished_jobs(signing_key: bytes) -> None:
    """Regression: {status:'failed'} deletes only failed jobs; a finished
    (ripped) job is NOT touched. This is the reported data-loss bug."""
    db = FakeSession()
    _seed_admin(db)
    db.rows["jobs"] = [
        _make_job("job_01JZXR7K3M5Q8N4VWA0000000G", status=JobStatus.FAILED),
        _make_job("job_01JZXR7K3M5Q8N4VWA00000007", status=JobStatus.RIPPED),
    ]
    hub = _CapturingHub()
    app, token = _make_app(signing_key, db, hub)
    with TestClient(app) as client:
        r = client.request("DELETE", "/api/jobs", headers=_auth(token), json={"status": "failed"})
    assert r.status_code == 200
    body = r.json()
    assert body["deleted_ids"] == ["job_01JZXR7K3M5Q8N4VWA0000000G"]
    assert body["skipped_non_terminal"] == []
    surviving = [j.id for j in db.rows["jobs"]]
    assert surviving == ["job_01JZXR7K3M5Q8N4VWA00000007"]


def test_bulk_delete_status_ripped_spares_failed(signing_key: bytes) -> None:
    db = FakeSession()
    _seed_admin(db)
    db.rows["jobs"] = [
        _make_job("job_01JZXR7K3M5Q8N4VWA0000000G", status=JobStatus.FAILED),
        _make_job("job_01JZXR7K3M5Q8N4VWA00000007", status=JobStatus.RIPPED),
    ]
    hub = _CapturingHub()
    app, token = _make_app(signing_key, db, hub)
    with TestClient(app) as client:
        r = client.request("DELETE", "/api/jobs", headers=_auth(token), json={"status": "ripped"})
    assert r.status_code == 200
    assert r.json()["deleted_ids"] == ["job_01JZXR7K3M5Q8N4VWA00000007"]
    assert [j.id for j in db.rows["jobs"]] == ["job_01JZXR7K3M5Q8N4VWA0000000G"]


def test_bulk_delete_job_ids_filter_deletes_only_named(signing_key: bytes) -> None:
    db = FakeSession()
    _seed_admin(db)
    db.rows["jobs"] = [
        _make_job("job_01JZXR7K3M5Q8N4VWA00000007", status=JobStatus.RIPPED),
        _make_job("job_01JZXR7K3M5Q8N4VWA0000000G", status=JobStatus.FAILED),
        _make_job("job_01JZXR7K3M5Q8N4VWA0000000H", status=JobStatus.ABANDONED),
    ]
    hub = _CapturingHub()
    app, token = _make_app(signing_key, db, hub)
    with TestClient(app) as client:
        r = client.request(
            "DELETE",
            "/api/jobs",
            headers=_auth(token),
            json={"job_ids": ["job_01JZXR7K3M5Q8N4VWA00000007", "job_01JZXR7K3M5Q8N4VWA0000000G"]},
        )
    assert r.status_code == 200
    assert sorted(r.json()["deleted_ids"]) == sorted(
        ["job_01JZXR7K3M5Q8N4VWA00000007", "job_01JZXR7K3M5Q8N4VWA0000000G"]
    )
    assert [j.id for j in db.rows["jobs"]] == ["job_01JZXR7K3M5Q8N4VWA0000000H"]


def test_bulk_delete_job_ids_skips_non_terminal(signing_key: bytes) -> None:
    db = FakeSession()
    _seed_admin(db)
    db.rows["jobs"] = [
        _make_job("job_01JZXR7K3M5Q8N4VWA00000009", status=JobStatus.RIPPING),
        _make_job("job_01JZXR7K3M5Q8N4VWA00000007", status=JobStatus.RIPPED),
    ]
    hub = _CapturingHub()
    app, token = _make_app(signing_key, db, hub)
    with TestClient(app) as client:
        r = client.request(
            "DELETE",
            "/api/jobs",
            headers=_auth(token),
            json={"job_ids": ["job_01JZXR7K3M5Q8N4VWA00000009", "job_01JZXR7K3M5Q8N4VWA00000007"]},
        )
    assert r.status_code == 200
    body = r.json()
    assert body["deleted_ids"] == ["job_01JZXR7K3M5Q8N4VWA00000007"]
    assert body["skipped_non_terminal"] == ["job_01JZXR7K3M5Q8N4VWA00000009"]
    assert [j.id for j in db.rows["jobs"]] == ["job_01JZXR7K3M5Q8N4VWA00000009"]


def test_bulk_delete_invalid_status_returns_400(signing_key: bytes) -> None:
    db = FakeSession()
    _seed_admin(db)
    db.rows["jobs"] = [_make_job("job_01JZXR7K3M5Q8N4VWA00000007", status=JobStatus.RIPPED)]
    hub = _CapturingHub()
    app, token = _make_app(signing_key, db, hub)
    with TestClient(app) as client:
        r = client.request("DELETE", "/api/jobs", headers=_auth(token), json={"status": "not_a_status"})
    assert r.status_code == 400
    assert "invalid status" in r.json()["detail"]
    # Nothing deleted.
    assert [j.id for j in db.rows["jobs"]] == ["job_01JZXR7K3M5Q8N4VWA00000007"]


# ---- job_files OSError exception paths -----------------------------


def test_remove_job_raw_dir_logs_rmtree_oserror(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """When shutil.rmtree raises OSError (e.g. permission denied), the
    exception is caught, logged, and the function returns 0.
    That is the `OSError` branch of `remove_job_raw_dir`."""
    raw_root = tmp_path / "raw"
    media_root = tmp_path / "media"
    raw_root.mkdir()
    media_root.mkdir()
    raw_dir = raw_root / "job_01JZXR7K3M5Q8N4VWA00000002"
    raw_dir.mkdir()

    def _boom(path: Any) -> None:
        raise OSError("permission denied")

    monkeypatch.setattr("shutil.rmtree", _boom)

    assert job_files.remove_job_raw_dir("job_01JZXR7K3M5Q8N4VWA00000002", raw_root) == 0
    # Dir still exists because rmtree was blocked.
    assert raw_dir.exists()


def test_delete_media_outputs_logs_unlink_oserror(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """When path.unlink() raises OSError, the exception is caught and logged,
    the file is counted as not removed, and processing continues.
    That is the `OSError` branch of `_remove_media_output`."""
    raw_root = tmp_path / "raw"
    media_root = tmp_path / "media"
    raw_root.mkdir()
    title_dir = media_root / "X (2000)"
    title_dir.mkdir(parents=True)
    output_file = title_dir / "X (2000) - Track 01.mkv"
    output_file.write_bytes(b"y")

    def _boom(self: Any, missing_ok: bool = False) -> None:
        raise OSError("read-only filesystem")

    monkeypatch.setattr(Path, "unlink", _boom)

    counters = job_files.delete_media_outputs([output_file], media_root=media_root)
    assert counters["media_files_removed"] == 0
    # File survived because unlink was blocked.
    assert output_file.exists()


# ---- _resolve_media_outputs direct coverage --------------------------------


async def test_resolve_media_outputs_returns_empty_when_no_tasks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """_resolve_media_outputs with no transcode_task rows returns an empty list.
    Exercises lines 278-287 of the router (the real impl, not the monkeypatched fake)."""
    monkeypatch.setattr(jobs_router.settings, "MEDIA_ROOT", str(tmp_path / "media"))
    db = FakeSession()
    db.rows["transcode_tasks"] = []

    result = await jobs_router._resolve_media_outputs(db, "job_01JZXR7K3M5Q8N4VWA00000002")
    assert result == []


def test_delete_media_outputs_removes_a_disc_backup_folder(tmp_path: Path) -> None:
    raw_root = tmp_path / "raw"
    raw_root.mkdir()
    media_root = tmp_path / "media"
    backup = media_root / "Iron Man (2008)"
    (backup / "BDMV").mkdir(parents=True)
    (backup / "BDMV" / "index.bdmv").write_bytes(b"i")

    counters = job_files.delete_media_outputs([backup], media_root=media_root)
    assert counters["media_files_removed"] == 1
    assert not backup.exists()
    assert media_root.exists()


def test_delete_media_outputs_keeps_a_sibling_jobs_file_in_the_backup_folder(tmp_path: Path) -> None:
    """Movie templates also write into "{title} ({year?})/": deleting the
    backup removes only its BDMV/ and CERTIFICATE/, never a sibling job's
    .mkv, and the folder stays while it still holds something."""
    raw_root = tmp_path / "raw"
    raw_root.mkdir()
    media_root = tmp_path / "media"
    backup = media_root / "Iron Man (2008)"
    (backup / "BDMV").mkdir(parents=True)
    (backup / "BDMV" / "index.bdmv").write_bytes(b"i")
    (backup / "CERTIFICATE").mkdir()
    (backup / "CERTIFICATE" / "id.bdmv").write_bytes(b"c")
    sibling = backup / "Iron Man (2008).mkv"
    sibling.write_bytes(b"m")

    counters = job_files.delete_media_outputs([backup], media_root=media_root)
    assert counters["media_files_removed"] == 1
    assert not (backup / "BDMV").exists()
    assert not (backup / "CERTIFICATE").exists()
    assert sibling.read_bytes() == b"m"
    assert counters["media_dirs_pruned"] == 0


def test_delete_media_outputs_does_not_follow_a_symlinked_bdmv(tmp_path: Path) -> None:
    raw_root = tmp_path / "raw"
    raw_root.mkdir()
    media_root = tmp_path / "media"
    backup = media_root / "Iron Man (2008)"
    backup.mkdir(parents=True)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "index.bdmv").write_bytes(b"i")
    (backup / "BDMV").symlink_to(elsewhere, target_is_directory=True)

    counters = job_files.delete_media_outputs([backup], media_root=media_root)
    assert counters["media_files_removed"] == 0
    assert (elsewhere / "index.bdmv").exists()
    assert (backup / "BDMV").is_symlink()


def test_delete_media_outputs_does_not_follow_a_symlinked_folder(tmp_path: Path) -> None:
    raw_root = tmp_path / "raw"
    raw_root.mkdir()
    media_root = tmp_path / "media"
    media_root.mkdir()
    elsewhere = tmp_path / "elsewhere"
    (elsewhere / "BDMV").mkdir(parents=True)
    (elsewhere / "BDMV" / "index.bdmv").write_bytes(b"i")
    link = media_root / "Iron Man (2008)"
    link.symlink_to(elsewhere, target_is_directory=True)

    counters = job_files.delete_media_outputs([link], media_root=media_root)
    assert counters["media_files_removed"] == 0
    assert (elsewhere / "BDMV" / "index.bdmv").exists()


def test_delete_media_outputs_refuses_a_folder_outside_media_root(tmp_path: Path) -> None:
    raw_root = tmp_path / "raw"
    raw_root.mkdir()
    media_root = tmp_path / "media"
    media_root.mkdir()
    outside = tmp_path / "other" / "Iron Man (2008)"
    (outside / "BDMV").mkdir(parents=True)

    counters = job_files.delete_media_outputs([media_root / ".." / "other" / "Iron Man (2008)"], media_root=media_root)
    assert counters["media_files_removed"] == 0
    assert outside.exists()


@pytest.mark.parametrize("spelling", ["root", "dotdot"])
def test_delete_media_outputs_never_removes_media_root_itself(tmp_path: Path, spelling: str) -> None:
    raw_root = tmp_path / "raw"
    raw_root.mkdir()
    media_root = tmp_path / "media"
    (media_root / "sub").mkdir(parents=True)
    keep = media_root / "keep.mkv"
    keep.write_bytes(b"k")
    target = media_root if spelling == "root" else media_root / "sub" / ".."

    counters = job_files.delete_media_outputs([target], media_root=media_root)
    assert counters["media_files_removed"] == 0
    assert keep.exists()


def test_delete_media_outputs_skips_a_dangling_symlink(tmp_path: Path) -> None:
    raw_root = tmp_path / "raw"
    raw_root.mkdir()
    media_root = tmp_path / "media"
    media_root.mkdir()
    link = media_root / "gone.mkv"
    link.symlink_to(tmp_path / "missing.mkv")

    counters = job_files.delete_media_outputs([link], media_root=media_root)
    assert counters["media_files_removed"] == 0
    assert link.is_symlink()


def test_delete_media_outputs_unlinks_a_symlinked_file_but_keeps_its_target(tmp_path: Path) -> None:
    raw_root = tmp_path / "raw"
    raw_root.mkdir()
    media_root = tmp_path / "media"
    media_root.mkdir()
    target = tmp_path / "real.mkv"
    target.write_bytes(b"r")
    link = media_root / "link.mkv"
    link.symlink_to(target)

    counters = job_files.delete_media_outputs([link], media_root=media_root)
    assert counters["media_files_removed"] == 1
    assert not link.is_symlink()
    assert target.exists()


# --- a job with a running transcode is not deletable -------------------------
# Deleting it would cascade the task out from under the transcoder (its final
# report 404s) and, with delete_raw=true, remove the input it is reading. A
# queued task counts once it is spawned (its pool set, before its /claim);
# one the dispatcher is holding (a full pool, transcoding disabled, no docker,
# image missing) holds nothing.

_TRANSCODING_JOB = "job_01JZXR7K3M5Q8N4VWA0000000T"


def _seed_transcode(
    db: FakeSession, job_id: str, task_status: TranscodeTaskStatus, *, n: int = 1, pool: TranscodePool | None = None
) -> None:
    db.rows.setdefault("session_applications", []).append(
        SessionApplication(
            id=f"sap_{job_id[-4:]}",
            session_id="ses_x",
            job_id=job_id,
            status=SessionApplicationStatus.RUNNING,
            overwrite=False,
        )
    )
    task_id = f"txt_{job_id[-4:]}{n}"
    db.rows.setdefault("transcode_tasks", []).append(
        TranscodeTask(
            id=task_id,
            session_application_id=f"sap_{job_id[-4:]}",
            source_track_id="trk_x",
            status=task_status,
            attempts=0,
            progress_pct=0,
            output_path="X/x.mkv",
            gpu_id=f"gpu_{job_id[-4:]}" if pool == TranscodePool.GPU else None,
            pool=pool,
        )
    )


@pytest.mark.parametrize(
    ("task_status", "pool"),
    [
        (TranscodeTaskStatus.IN_PROGRESS, None),
        (TranscodeTaskStatus.QUEUED, TranscodePool.GPU),
        (TranscodeTaskStatus.QUEUED, TranscodePool.CPU),
        (TranscodeTaskStatus.QUEUED, TranscodePool.AUDIO),
    ],
    ids=["in_progress", "queued_spawned_gpu", "queued_spawned_cpu", "queued_spawned_audio"],
)
def test_delete_refuses_a_job_that_is_transcoding(
    signing_key: bytes,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    task_status: TranscodeTaskStatus,
    pool: TranscodePool | None,
) -> None:
    raw_dir = tmp_path / "raw" / _TRANSCODING_JOB
    raw_dir.mkdir(parents=True)
    monkeypatch.setattr(jobs_router.settings, "RAW_ROOT", str(tmp_path / "raw"))
    monkeypatch.setattr(jobs_router.settings, "MEDIA_ROOT", str(tmp_path / "media"))
    db = FakeSession()
    _seed_admin(db)
    db.rows["jobs"] = [_make_job(_TRANSCODING_JOB, status=JobStatus.RIPPED)]
    _seed_transcode(db, _TRANSCODING_JOB, task_status, pool=pool)
    app, token = _make_app(signing_key, db, _CapturingHub())
    with TestClient(app) as client:
        r = client.delete(f"/api/jobs/{_TRANSCODING_JOB}?delete_raw=true", headers=_auth(token))
    assert r.status_code == 409
    assert "transcod" in r.json()["detail"]
    assert len(db.rows["jobs"]) == 1
    assert len(db.rows["transcode_tasks"]) == 1
    assert raw_dir.exists()


@pytest.mark.parametrize(
    "task_status", [TranscodeTaskStatus.DONE, TranscodeTaskStatus.FAILED, TranscodeTaskStatus.QUEUED]
)
def test_delete_allows_a_job_with_no_running_transcode(signing_key: bytes, task_status: TranscodeTaskStatus) -> None:
    """QUEUED here is a task the dispatcher holds: no container, no pool."""
    db = FakeSession()
    _seed_admin(db)
    db.rows["jobs"] = [_make_job(_TRANSCODING_JOB, status=JobStatus.RIPPED)]
    _seed_transcode(db, _TRANSCODING_JOB, task_status)
    app, token = _make_app(signing_key, db, _CapturingHub())
    with TestClient(app) as client:
        r = client.delete(f"/api/jobs/{_TRANSCODING_JOB}", headers=_auth(token))
    assert r.status_code == 204
    assert db.rows["jobs"] == []


def test_bulk_delete_skips_a_job_that_is_transcoding(signing_key: bytes) -> None:
    """Reported with the other in-flight jobs it refuses, which the UI words as
    "skipped N in-flight job(s)". A job whose queued task is held is deleted."""
    idle = "job_01JZXR7K3M5Q8N4VWA0000000V"
    held = "job_01JZXR7K3M5Q8N4VWA0000000H"
    spawned = "job_01JZXR7K3M5Q8N4VWA0000000S"
    db = FakeSession()
    _seed_admin(db)
    db.rows["jobs"] = [
        _make_job(_TRANSCODING_JOB, status=JobStatus.RIPPED),
        _make_job(idle, status=JobStatus.RIPPED),
        _make_job(held, status=JobStatus.RIPPED),
        _make_job(spawned, status=JobStatus.RIPPED),
    ]
    _seed_transcode(db, _TRANSCODING_JOB, TranscodeTaskStatus.IN_PROGRESS)
    _seed_transcode(db, idle, TranscodeTaskStatus.DONE)
    _seed_transcode(db, held, TranscodeTaskStatus.QUEUED)
    _seed_transcode(db, spawned, TranscodeTaskStatus.QUEUED, pool=TranscodePool.CPU)
    app, token = _make_app(signing_key, db, _CapturingHub())
    with TestClient(app) as client:
        r = client.delete("/api/jobs", headers=_auth(token))
    assert r.status_code == 200
    body = r.json()
    assert sorted(body["deleted_ids"]) == sorted([idle, held])
    assert sorted(body["skipped_non_terminal"]) == sorted([_TRANSCODING_JOB, spawned])
    assert sorted(j.id for j in db.rows["jobs"]) == sorted([_TRANSCODING_JOB, spawned])


@pytest.mark.parametrize("bulk", [False, True], ids=["single", "bulk"])
def test_delete_checks_the_tasks_under_their_row_locks(signing_key: bytes, bulk: bool) -> None:
    """A dispatcher tick spawning the queued task holds its row lock until the
    task's pool commits; the delete check waits for that lock, so it sees the
    spawn and refuses instead of cascading the task away from its transcoder."""
    db = FakeSession()
    _seed_admin(db)
    db.rows["jobs"] = [_make_job(_TRANSCODING_JOB, status=JobStatus.RIPPED)]
    _seed_transcode(db, _TRANSCODING_JOB, TranscodeTaskStatus.QUEUED)
    app, token = _make_app(signing_key, db, _CapturingHub())
    with TestClient(app) as client:
        r = client.delete("/api/jobs" if bulk else f"/api/jobs/{_TRANSCODING_JOB}", headers=_auth(token))
    assert r.status_code == (200 if bulk else 204)
    assert "transcode_tasks" in db.locked


# ---- staging dir cleanup ------------------------------------------


_JOB_A = "job_01JZXR7K3M5Q8N4VWA00000002"
_JOB_B = "job_01JZXR7K3M5Q8N4VWA00000003"


def _stage_file(raw_root: Path, job_id: str) -> Path:
    staged = raw_root / ".staging" / job_id / "title00.mkv"
    staged.parent.mkdir(parents=True)
    staged.write_bytes(b"staged")
    return staged


def test_delete_with_delete_raw_removes_the_staging_dir_and_only_that_jobs(
    signing_key: bytes, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    raw_root = tmp_path / "raw"
    raw_root.mkdir()
    gone = _stage_file(raw_root, _JOB_A)
    other = _stage_file(raw_root, _JOB_B)
    monkeypatch.setattr(jobs_router.settings, "RAW_ROOT", str(raw_root))
    monkeypatch.setattr(jobs_router.settings, "MEDIA_ROOT", str(tmp_path / "media"))

    async def _no_outputs(_db: Any, _job_id: str) -> list[Path]:
        return []

    monkeypatch.setattr(jobs_router, "_resolve_media_outputs", _no_outputs)
    db = FakeSession()
    _seed_admin(db)
    db.rows["jobs"] = [_make_job(_JOB_A, status=JobStatus.RIPPED)]
    app, token = _make_app(signing_key, db, _CapturingHub())
    with TestClient(app) as client:
        r = client.delete(f"/api/jobs/{_JOB_A}?delete_raw=true", headers=_auth(token))
    assert r.status_code == 204
    assert not gone.parent.exists()
    assert other.exists()  # a sibling job's staged copy, and the staging root, stay


def test_delete_without_delete_raw_still_removes_the_staging_dir(
    signing_key: bytes, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Raw and media stay on request; the staged copies are never read again, so they go with the job."""
    raw_root = tmp_path / "raw"
    raw_root.mkdir()
    staged = _stage_file(raw_root, _JOB_A)
    monkeypatch.setattr(jobs_router.settings, "RAW_ROOT", str(raw_root))
    db = FakeSession()
    _seed_admin(db)
    db.rows["jobs"] = [_make_job(_JOB_A, status=JobStatus.RIPPED)]
    app, token = _make_app(signing_key, db, _CapturingHub())
    with TestClient(app) as client:
        assert client.delete(f"/api/jobs/{_JOB_A}", headers=_auth(token)).status_code == 204
    assert not staged.parent.exists()
    assert (raw_root / ".staging").exists()


def test_bulk_delete_without_raw_still_removes_each_terminal_jobs_staging_dir(
    signing_key: bytes, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    raw_root = tmp_path / "raw"
    raw_root.mkdir()
    done = _stage_file(raw_root, _JOB_A)
    running = _stage_file(raw_root, "job_01JZXR7K3M5Q8N4VWA00000008")
    monkeypatch.setattr(jobs_router.settings, "RAW_ROOT", str(raw_root))
    db = FakeSession()
    _seed_admin(db)
    db.rows["jobs"] = [
        _make_job(_JOB_A, status=JobStatus.RIPPED),
        _make_job("job_01JZXR7K3M5Q8N4VWA00000008", status=JobStatus.RIPPING),
    ]
    app, token = _make_app(signing_key, db, _CapturingHub())
    with TestClient(app) as client:
        assert client.delete("/api/jobs", headers=_auth(token)).status_code == 200
    assert not done.parent.exists()
    assert running.exists()


def test_bulk_delete_with_raw_removes_each_terminal_jobs_staging_dir(
    signing_key: bytes, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    raw_root = tmp_path / "raw"
    raw_root.mkdir()
    done = _stage_file(raw_root, _JOB_A)
    running = _stage_file(raw_root, "job_01JZXR7K3M5Q8N4VWA00000008")
    monkeypatch.setattr(jobs_router.settings, "RAW_ROOT", str(raw_root))
    monkeypatch.setattr(jobs_router.settings, "MEDIA_ROOT", str(tmp_path / "media"))

    async def _no_outputs(_db: Any, _job_id: str) -> list[Path]:
        return []

    monkeypatch.setattr(jobs_router, "_resolve_media_outputs", _no_outputs)
    db = FakeSession()
    _seed_admin(db)
    db.rows["jobs"] = [
        _make_job(_JOB_A, status=JobStatus.RIPPED),
        _make_job("job_01JZXR7K3M5Q8N4VWA00000008", status=JobStatus.RIPPING),
    ]
    app, token = _make_app(signing_key, db, _CapturingHub())
    with TestClient(app) as client:
        assert client.delete("/api/jobs?delete_raw=true", headers=_auth(token)).status_code == 200
    assert not done.parent.exists()
    assert running.exists()


def test_remove_staging_dir_removes_the_job_dir_and_is_idempotent(tmp_path: Path) -> None:
    staged = _stage_file(tmp_path, _JOB_A)
    staging_root = tmp_path / ".staging"
    assert job_files.remove_staging_dir(_JOB_A, staging_root) == 1
    assert not staged.parent.exists() and staging_root.exists()
    assert job_files.remove_staging_dir(_JOB_A, staging_root) == 0


def test_remove_staging_dir_logs_an_rmtree_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    staged = _stage_file(tmp_path, _JOB_A)

    def _deny(_path: Any) -> None:
        raise OSError("busy")

    monkeypatch.setattr(job_files.shutil, "rmtree", _deny)
    assert job_files.remove_staging_dir(_JOB_A, tmp_path / ".staging") == 0
    assert staged.exists()
    assert "staging rmtree failed" in caplog.text


class _SpyStager:
    def __init__(self) -> None:
        self.cancelled: list[str] = []

    async def cancel_job(self, job_id: str) -> None:
        self.cancelled.append(job_id)


@pytest.mark.parametrize("query", ["", "?delete_raw=true"])
def test_delete_stops_the_jobs_stage_copy(signing_key: bytes, monkeypatch: pytest.MonkeyPatch, query: str) -> None:
    from arm_backend import stager

    spy = _SpyStager()
    monkeypatch.setattr(stager, "_active_stager", spy)
    db = FakeSession()
    _seed_admin(db)
    db.rows["jobs"] = [_make_job("job_01JZXR7K3M5Q8N4VWA00000002", status=JobStatus.RIPPED)]
    app, token = _make_app(signing_key, db, _CapturingHub())
    with TestClient(app) as client:
        r = client.delete(f"/api/jobs/job_01JZXR7K3M5Q8N4VWA00000002{query}", headers=_auth(token))
    assert r.status_code == 204
    assert spy.cancelled == ["job_01JZXR7K3M5Q8N4VWA00000002"]


def test_bulk_delete_stops_the_stage_copy_of_each_deleted_job_only(
    signing_key: bytes, monkeypatch: pytest.MonkeyPatch
) -> None:
    from arm_backend import stager

    spy = _SpyStager()
    monkeypatch.setattr(stager, "_active_stager", spy)
    db = FakeSession()
    _seed_admin(db)
    db.rows["jobs"] = [
        _make_job("job_01JZXR7K3M5Q8N4VWA00000007", status=JobStatus.RIPPED),
        _make_job("job_01JZXR7K3M5Q8N4VWA00000009", status=JobStatus.RIPPING),
    ]
    app, token = _make_app(signing_key, db, _CapturingHub())
    with TestClient(app) as client:
        r = client.delete("/api/jobs", headers=_auth(token))
    assert r.status_code == 200
    assert spy.cancelled == ["job_01JZXR7K3M5Q8N4VWA00000007"]


async def test_the_staging_folder_is_removed_off_the_event_loop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    threads: list[str] = []

    async def no_stager(_job_id: str) -> None:
        return None

    def remove(_job_id: str, _staging: Path) -> int:
        threads.append(threading.current_thread().name)
        return 1

    monkeypatch.setattr(jobs_router, "cancel_job_staging", no_stager)
    monkeypatch.setattr(jobs_router, "remove_staging_dir", remove)
    assert await jobs_router._drop_job_staging(_JOB_A, tmp_path) == 1
    assert threads and threads[0] != threading.main_thread().name


def _partial_task(task_id: str, track_id: str, status: TranscodeTaskStatus, output_path: str) -> TranscodeTask:
    return TranscodeTask(
        id=task_id, session_application_id="sap_1", source_track_id=track_id, status=status, output_path=output_path
    )


def _track_of(job_id: str, track_id: str = "trk_1") -> Track:
    return Track(
        id=track_id,
        job_id=job_id,
        kind=TrackKind.VIDEO_TITLE,
        index=0,
        source_ref="0",
        status=TrackStatus.DONE,
        attempts=0,
    )


def _job_with_a_partial_output(db: FakeSession, job_id: str, media_root: Path) -> tuple[Path, Path]:
    """A ripped job with one failed task's partial file and one finished output. Returns (partial, finished)."""
    title_dir = media_root / "X (2000)"
    title_dir.mkdir(parents=True, exist_ok=True)
    partial = title_dir / f"{job_id}.mkv.arm-inprogress"
    partial.write_text("half")
    finished = title_dir / f"{job_id}-done.mkv"
    finished.write_text("whole")
    db.rows.setdefault("jobs", []).append(_make_job(job_id, status=JobStatus.RIPPED))
    db.rows.setdefault("tracks", []).append(_track_of(job_id, f"trk_{job_id}"))
    db.rows.setdefault("transcode_tasks", []).extend(
        [
            _partial_task(f"txt_f_{job_id}", f"trk_{job_id}", TranscodeTaskStatus.FAILED, f"X (2000)/{job_id}.mkv"),
            _partial_task(f"txt_d_{job_id}", f"trk_{job_id}", TranscodeTaskStatus.DONE, f"X (2000)/{job_id}-done.mkv"),
        ]
    )
    return partial, finished


def test_delete_removes_the_partial_outputs_of_the_jobs_unfinished_tasks(
    signing_key: bytes, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without delete_raw the outputs stay, but a failed task's half-written file was never the user's."""
    monkeypatch.setattr(jobs_router.settings, "MEDIA_ROOT", str(tmp_path))
    db = FakeSession()
    _seed_admin(db)
    partial, finished = _job_with_a_partial_output(db, "job_01JZXR7K3M5Q8N4VWA00000003", tmp_path)
    app, token = _make_app(signing_key, db, _CapturingHub())
    with TestClient(app) as client:
        r = client.delete("/api/jobs/job_01JZXR7K3M5Q8N4VWA00000003", headers=_auth(token))
    assert r.status_code == 204
    assert not partial.exists()
    assert finished.exists()


def test_bulk_delete_removes_each_jobs_partial_outputs(
    signing_key: bytes, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(jobs_router.settings, "MEDIA_ROOT", str(tmp_path))
    db = FakeSession()
    _seed_admin(db)
    partial_a, finished_a = _job_with_a_partial_output(db, "job_01JZXR7K3M5Q8N4VWA0000000A", tmp_path)
    partial_b, finished_b = _job_with_a_partial_output(db, "job_01JZXR7K3M5Q8N4VWA0000000B", tmp_path)
    app, token = _make_app(signing_key, db, _CapturingHub())
    with TestClient(app) as client:
        r = client.delete("/api/jobs", headers=_auth(token))
    assert r.status_code == 200
    assert sorted(r.json()["deleted_ids"]) == ["job_01JZXR7K3M5Q8N4VWA0000000A", "job_01JZXR7K3M5Q8N4VWA0000000B"]
    assert not partial_a.exists() and not partial_b.exists()
    assert finished_a.exists() and finished_b.exists()


async def test_the_raw_folder_and_media_files_are_removed_off_the_event_loop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Over a slow mount an rmtree takes minutes; on the event loop it would stall every other request."""
    threads: list[str] = []

    def remove_raw(_job_id: str, _raw_root: Path) -> int:
        threads.append(threading.current_thread().name)
        return 1

    def delete_media(_outputs: Any, *, media_root: Path) -> dict[str, int]:
        threads.append(threading.current_thread().name)
        return {"media_files_removed": 1, "media_dirs_pruned": 0}

    async def resolve(_db: Any, _job_id: str) -> list[Path]:
        return [tmp_path / "x.mkv"]

    monkeypatch.setattr(jobs_router, "remove_job_raw_dir", remove_raw)
    monkeypatch.setattr(jobs_router, "delete_media_outputs", delete_media)
    monkeypatch.setattr(jobs_router, "_resolve_media_outputs", resolve)
    counters = await jobs_router._clean_up_job_files(
        FakeSession(), _JOB_A, delete_raw=True, delete_media=True, raw_root=tmp_path, media_root=tmp_path
    )
    assert counters == {"raw_dir_removed": 1, "media_files_removed": 1, "media_dirs_pruned": 0}
    assert len(threads) == 2
    assert threading.main_thread().name not in threads


async def test_the_job_logs_are_removed_off_the_event_loop(monkeypatch: pytest.MonkeyPatch) -> None:
    threads: list[str] = []

    def delete_log(_job_id: str) -> None:
        threads.append(threading.current_thread().name)

    monkeypatch.setattr(jobs_router, "_delete_per_job_log", delete_log)
    await jobs_router._delete_job_logs([_JOB_A, _JOB_A])
    assert len(threads) == 2
    assert threading.main_thread().name not in threads
