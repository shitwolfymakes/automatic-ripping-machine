"""Tests for `TranscodeDispatcher` — spawn loop, stale-claim sweep,
.arm-inprogress orphan sweep, and cancel-running.

Docker-py is mocked end-to-end. Time-sensitive code paths (`asyncio.sleep`
inside `cancel_running`) are short-circuited via monkeypatch where it
matters; otherwise we just test the awaited awaitable directly.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import docker.errors as docker_errors  # type: ignore[import-untyped]
import pytest
from paramiko.ssh_exception import SSHException

from arm_backend import docker_client as docker_client_mod
from arm_backend.config import Settings
from arm_backend.constants import CONFIG_SINGLETON_ID
from arm_backend.docker_client import REBUILD_RETRY_SECONDS
from arm_backend.transcode_dispatcher import TranscodeDispatcher
from arm_backend.ws import WSHub
from arm_common import (
    Config,
    ContainerFormat,
    DiscType,
    Gpu,
    GpuVendor,
    Job,
    JobStatus,
    MediaType,
    Session,
    SessionApplication,
    SessionApplicationStatus,
    Track,
    TrackStatus,
    TranscodePool,
    TranscodePreset,
    TranscodeTask,
    TranscodeTaskStatus,
    TranscodeTool,
)
from arm_common.enums import TrackKind
from tests._fakes import FakeSession
from tests._logs import LineCapture, log_commits
from tests._settle_hooks import assert_both_hooks_ran, record_settle_hooks
from tests._staged_sources import staged_by_default


@pytest.fixture(autouse=True)
def _staged_sources(monkeypatch: pytest.MonkeyPatch) -> None:
    staged_by_default(monkeypatch)


def _settings(**overrides: Any) -> Settings:
    base = {
        "DATABASE_URL": "postgresql://x:x@localhost/x",
        "ARM_SERVICE_TOKEN": "tok-service",
        "MAX_PARALLEL_TRANSCODES": 2,
        "ARM_TRANSCODE_STALE_THRESHOLD_SECONDS": 90,
        "ARM_TRANSCODE_MAX_ATTEMPTS": 3,
        "ARM_TRANSCODE_IMAGE": "arm-transcode:latest",
        "ARM_HOST_RAW_PATH": "/host/raw",
        "ARM_HOST_MEDIA_PATH": "/host/media",
        "ARM_HOST_LOGS_PATH": "/host/logs",
        "ARM_HOST_CERTS_PATH": "/host/certs",
        "ARM_DOCKER_NETWORK": "armv3_default",
        "ARM_TRANSCODE_DISPATCH_INTERVAL_SECONDS": 5,
    }
    base.update(overrides)
    return Settings.model_construct(**base)


def _db_factory(db: FakeSession) -> Any:
    """Stand-in for SessionLocal — yields the same FakeSession every time."""

    class _Factory:
        def __call__(self) -> "_Factory":
            return self

        async def __aenter__(self) -> FakeSession:
            return db

        async def __aexit__(self, *exc: Any) -> None:
            return None

    return _Factory()


def _app_with_one_task(status: TranscodeTaskStatus, *, passthrough: bool = False, **task_kwargs: Any) -> FakeSession:
    """One session_application + one task. Defaults to an ENCODE task (a real
    HANDBRAKE preset resolves via the session), the container-spawn
    path. `passthrough=True` gives the session no
    transcode_preset_id, so `is_passthrough_preset` routes the task through
    `execute_passthrough_task` instead of the container-spawn path.
    """
    db = FakeSession()
    db.rows["session_applications"] = [
        SessionApplication(
            id="sap_x",
            session_id="ses_x",
            job_id="job_01JZXR7K3M5Q8N4VWA00000001",
            status=SessionApplicationStatus.QUEUED,
            overwrite=False,
        )
    ]
    db.rows["sessions"] = [
        Session(
            id="ses_x",
            name="Movie to Plex",
            media_type=MediaType.MOVIE,
            is_builtin=True,
            rip_preset_id="rpr_x",
            transcode_preset_id=None if passthrough else "tpr_x",
            output_path_template="{title}/{title}.mkv",
        )
    ]
    db.rows["transcode_presets"] = (
        []
        if passthrough
        else [
            TranscodePreset(
                id="tpr_x",
                name="Plex 1080p",
                media_type=MediaType.MOVIE,
                is_builtin=True,
                tool=TranscodeTool.HANDBRAKE,
                preset_ref="H.265 MKV 1080p30",
                container=ContainerFormat.MKV,
                encoder="preset",
            )
        ]
    )
    fields: dict[str, Any] = dict(
        id="txt_1",
        session_application_id="sap_x",
        source_track_id="trk_1",
        status=status,
        attempts=0,
        progress_pct=0,
        output_path="Iron Man (2008)/Iron Man.mkv",
    )
    fields.update(task_kwargs)
    db.rows["transcode_tasks"] = [TranscodeTask(**fields)]
    return db


def _passthrough_db(tmp_path: Path, *, output_path: str = "Iron Man (2008)/Iron Man.mkv") -> tuple[FakeSession, Path]:
    """A queued passthrough task (no transcode preset) wired to a real raw
    file on disk, so `execute_passthrough_task`'s file move actually succeeds
    and the task lands DONE. Returns (db, raw_path)."""
    raw = tmp_path / "raw" / "t0.mkv"
    raw.parent.mkdir(parents=True)
    raw.write_bytes(b"data")
    db = _app_with_one_task(
        TranscodeTaskStatus.QUEUED,
        passthrough=True,
        output_path=output_path,
        created_at=datetime.now(UTC),
    )
    db.rows["tracks"] = [
        Track(
            id="trk_1",
            job_id="job_01JZXR7K3M5Q8N4VWA00000001",
            kind=TrackKind.VIDEO_TITLE,
            index=1,
            source_ref="t0",
            output_path=str(raw),
        )
    ]
    return db, raw


async def _spawn_and_settle(disp: TranscodeDispatcher, db: FakeSession, passes: int = 1) -> int:
    """`passes` dispatcher passes, each followed by the wait for the passthrough move it handed to the
    worker (the worker moves one task at a time, so a second queued task takes a second pass)."""
    spawned = 0
    for _ in range(passes):
        spawned += await disp.spawn_pending(db)
        await disp.passthrough.stop()
    return spawned


def _orphan_db(
    app_status: SessionApplicationStatus,
    *,
    created_age_seconds: int,
    task_statuses: list[TranscodeTaskStatus] | None = None,
) -> FakeSession:
    """One session_application plus zero or more tasks, for orphan-sweep tests.

    `created_age_seconds` sets the app's created_at relative to now so tests
    straddle the grace window. `task_statuses=None` => zero tasks (husk).
    """
    db = FakeSession()
    app = SessionApplication(
        id="sap_orphan",
        session_id="ses_x",
        job_id="job_01JZXR7K3M5Q8N4VWA00000001",
        status=app_status,
        overwrite=False,
    )
    app.created_at = datetime.now(UTC) - timedelta(seconds=created_age_seconds)
    db.rows["session_applications"] = [app]
    tasks = []
    for i, ts in enumerate(task_statuses or []):
        tasks.append(
            TranscodeTask(
                id=f"txt_{i}",
                session_application_id="sap_orphan",
                source_track_id=f"trk_{i}",
                status=ts,
                attempts=1,
                progress_pct=100 if ts == TranscodeTaskStatus.DONE else 0,
                output_path=f"Movie/Track {i}.mkv",
            )
        )
    db.rows["transcode_tasks"] = tasks
    return db


# ---- spawn loop --------------------------------------------------------------


async def test_queued_tasks_with_one_created_at_spawn_in_id_order() -> None:
    """Tasks inserted in one transaction share created_at; the id breaks the
    tie, matching the order the job delete check locks tasks in."""
    db = _app_with_one_task(TranscodeTaskStatus.QUEUED)
    created = datetime.now(UTC)
    first = db.rows["transcode_tasks"][0]
    first.created_at = created
    db.rows["transcode_tasks"].insert(
        0, first.model_copy(update={"id": "txt_2", "source_track_id": "trk_2", "created_at": created})
    )
    docker = MagicMock()
    disp = TranscodeDispatcher(_settings(MAX_PARALLEL_TRANSCODES=1), _db_factory(db), docker, WSHub())

    assert await disp.spawn_pending(db) == 1

    assert docker.containers.run.call_args.kwargs["labels"] == {"arm.task_id": "txt_1"}


async def test_spawn_pending_calls_docker_run_with_correct_volumes_and_env() -> None:
    db = _app_with_one_task(TranscodeTaskStatus.QUEUED)
    db.rows["transcode_tasks"][0].created_at = datetime.now(UTC)
    docker = MagicMock()
    hub = WSHub()
    disp = TranscodeDispatcher(_settings(), _db_factory(db), docker, hub)

    spawned = await disp.spawn_pending(db)
    assert spawned == 1

    docker.containers.run.assert_called_once()
    kwargs = docker.containers.run.call_args.kwargs
    assert kwargs["image"] == "arm-transcode:latest"
    assert kwargs["labels"] == {"arm.task_id": "txt_1"}
    assert "/host/raw" not in kwargs["volumes"]
    assert kwargs["volumes"]["/host/raw/.staging"] == {"bind": "/staging", "mode": "ro"}
    assert all(mount["bind"] != "/raw" for mount in kwargs["volumes"].values())
    assert kwargs["volumes"]["/host/media"] == {"bind": "/media", "mode": "rw"}
    assert kwargs["environment"]["ARM_TRANSCODE_TASK_ID"] == "txt_1"
    assert kwargs["environment"]["ARM_SERVICE_TOKEN"] == "tok-service"
    assert kwargs["network"] == "armv3_default"
    assert kwargs["detach"] is True


async def test_spawn_local_keeps_docker_dns_url_and_network() -> None:
    db = _app_with_one_task(TranscodeTaskStatus.QUEUED)
    db.rows["transcode_tasks"][0].created_at = datetime.now(UTC)
    docker = MagicMock()
    disp = TranscodeDispatcher(_settings(), _db_factory(db), docker, WSHub())

    spawned = await disp.spawn_pending(db)
    assert spawned == 1

    kwargs = docker.containers.run.call_args.kwargs
    assert kwargs["environment"]["ARM_BACKEND_URL"] == "https://arm-backend:8443"
    assert kwargs["network"] == "armv3_default"


async def test_spawn_remote_uses_routable_url_and_no_network() -> None:
    db = _app_with_one_task(TranscodeTaskStatus.QUEUED)
    db.rows["transcode_tasks"][0].created_at = datetime.now(UTC)
    docker = MagicMock()
    disp = TranscodeDispatcher(
        _settings(
            ARM_TRANSCODE_DOCKER_HOST="ssh://sam@transcoder-server",
            ARM_TRANSCODE_BACKEND_URL="https://192.168.0.68:8080",
        ),
        _db_factory(db),
        docker,
        WSHub(),
    )
    disp._backend_url_probe = lambda: (True, None)  # type: ignore[assignment]  # reachability is not under test

    spawned = await disp.spawn_pending(db)
    assert spawned == 1

    kwargs = docker.containers.run.call_args.kwargs
    assert kwargs["environment"]["ARM_BACKEND_URL"] == "https://192.168.0.68:8080"
    assert kwargs["network"] is None


async def test_spawn_remote_without_backend_url_warns_and_falls_back(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # A remote docker host with no routable backend URL is a misconfig: the
    # spawned container falls back to the in-network arm-backend:8443 which it
    # cannot resolve. We keep the fallback but warn loudly.
    db = _app_with_one_task(TranscodeTaskStatus.QUEUED)
    db.rows["transcode_tasks"][0].created_at = datetime.now(UTC)
    docker = MagicMock()
    disp = TranscodeDispatcher(
        _settings(ARM_TRANSCODE_DOCKER_HOST="ssh://sam@transcoder-server"),
        _db_factory(db),
        docker,
        WSHub(),
    )

    with caplog.at_level(logging.WARNING, logger="arm_backend.transcode_container_spec"):
        spawned = await disp.spawn_pending(db)
    assert spawned == 1

    kwargs = docker.containers.run.call_args.kwargs
    assert kwargs["environment"]["ARM_BACKEND_URL"] == "https://arm-backend:8443"
    assert kwargs["network"] is None
    assert any("ARM_TRANSCODE_BACKEND_URL empty" in r.message for r in caplog.records)


async def test_spawn_injects_transcode_puid_pgid_when_configured() -> None:
    # ARM_TRANSCODE_PUID/PGID override the drop uid/gid so the (possibly
    # remote) transcoder writes /media as the owner of the shared export.
    db = _app_with_one_task(TranscodeTaskStatus.QUEUED)
    db.rows["transcode_tasks"][0].created_at = datetime.now(UTC)
    docker = MagicMock()
    disp = TranscodeDispatcher(
        _settings(ARM_TRANSCODE_PUID="1001", ARM_TRANSCODE_PGID="1000"),
        _db_factory(db),
        docker,
        WSHub(),
    )

    spawned = await disp.spawn_pending(db)
    assert spawned == 1

    kwargs = docker.containers.run.call_args.kwargs
    assert kwargs["environment"]["PUID"] == "1001"
    assert kwargs["environment"]["PGID"] == "1000"


async def test_spawn_uses_the_stack_puid_pgid_when_no_override() -> None:
    # Empty ARM_TRANSCODE_PUID/PGID: the transcoder drops to the stack's
    # PUID/PGID like every other service, not the image's default uid.
    db = _app_with_one_task(TranscodeTaskStatus.QUEUED)
    db.rows["transcode_tasks"][0].created_at = datetime.now(UTC)
    docker = MagicMock()
    disp = TranscodeDispatcher(_settings(PUID="1001", PGID="1001"), _db_factory(db), docker, WSHub())

    spawned = await disp.spawn_pending(db)
    assert spawned == 1

    kwargs = docker.containers.run.call_args.kwargs
    assert kwargs["environment"]["PUID"] == "1001"
    assert kwargs["environment"]["PGID"] == "1001"


async def test_spawn_caps_at_max_parallel() -> None:
    db = FakeSession()
    db.rows["session_applications"] = [
        SessionApplication(
            id="sap_x",
            session_id="ses_x",
            job_id="job_01JZXR7K3M5Q8N4VWA00000001",
            status=SessionApplicationStatus.RUNNING,
            overwrite=False,
        )
    ]
    db.rows["sessions"] = [
        Session(
            id="ses_x",
            name="Movie to Plex",
            media_type=MediaType.MOVIE,
            is_builtin=True,
            rip_preset_id="rpr_x",
            transcode_preset_id="tpr_x",
            output_path_template="{title}/{title}.mkv",
        )
    ]
    db.rows["transcode_presets"] = [
        TranscodePreset(
            id="tpr_x",
            name="Plex 1080p",
            media_type=MediaType.MOVIE,
            is_builtin=True,
            tool=TranscodeTool.HANDBRAKE,
            preset_ref="H.265 MKV 1080p30",
            container=ContainerFormat.MKV,
            encoder="preset",
        )
    ]
    # 1 already in_progress + 2 queued (both encode); MAX_PARALLEL=2 → 1 spawn slot.
    db.rows["transcode_tasks"] = [
        TranscodeTask(
            id="txt_running",
            session_application_id="sap_x",
            source_track_id="trk_a",
            status=TranscodeTaskStatus.IN_PROGRESS,
            attempts=1,
            progress_pct=50,
            claimed_by="other-host",
            claim_heartbeat_at=datetime.now(UTC),
            output_path="other.mkv",
        ),
        TranscodeTask(
            id="txt_queued1",
            session_application_id="sap_x",
            source_track_id="trk_b",
            status=TranscodeTaskStatus.QUEUED,
            attempts=0,
            progress_pct=0,
            output_path="q1.mkv",
            created_at=datetime.now(UTC),
        ),
        TranscodeTask(
            id="txt_queued2",
            session_application_id="sap_x",
            source_track_id="trk_c",
            status=TranscodeTaskStatus.QUEUED,
            attempts=0,
            progress_pct=0,
            output_path="q2.mkv",
            created_at=datetime.now(UTC) + timedelta(seconds=1),
        ),
    ]
    docker = MagicMock()
    disp = TranscodeDispatcher(_settings(MAX_PARALLEL_TRANSCODES=2), _db_factory(db), docker, WSHub())
    spawned = await disp.spawn_pending(db)
    assert spawned == 1
    docker.containers.run.assert_called_once()


async def test_spawn_holds_encode_when_host_paths_unset() -> None:
    # No-transcode-mode contract: unset ARM_HOST_*_PATH does not disable the
    # whole dispatcher tick; it only holds ENCODE tasks (which need the
    # container volume mounts) in QUEUED for a later tick.
    db = _app_with_one_task(TranscodeTaskStatus.QUEUED, created_at=datetime.now(UTC))
    docker = MagicMock()
    disp = TranscodeDispatcher(_settings(ARM_HOST_RAW_PATH=""), _db_factory(db), docker, WSHub())
    spawned = await disp.spawn_pending(db)
    assert spawned == 0
    docker.containers.run.assert_not_called()
    assert db.rows["transcode_tasks"][0].status == TranscodeTaskStatus.QUEUED


async def test_spawn_continues_after_one_failure() -> None:
    db = FakeSession()
    db.rows["session_applications"] = [
        SessionApplication(
            id="sap_x",
            session_id="ses_x",
            job_id="job_01JZXR7K3M5Q8N4VWA00000001",
            status=SessionApplicationStatus.QUEUED,
            overwrite=False,
        )
    ]
    db.rows["sessions"] = [
        Session(
            id="ses_x",
            name="Movie to Plex",
            media_type=MediaType.MOVIE,
            is_builtin=True,
            rip_preset_id="rpr_x",
            transcode_preset_id="tpr_x",
            output_path_template="{title}/{title}.mkv",
        )
    ]
    db.rows["transcode_presets"] = [
        TranscodePreset(
            id="tpr_x",
            name="Plex 1080p",
            media_type=MediaType.MOVIE,
            is_builtin=True,
            tool=TranscodeTool.HANDBRAKE,
            preset_ref="H.265 MKV 1080p30",
            container=ContainerFormat.MKV,
            encoder="preset",
        )
    ]
    now = datetime.now(UTC)
    db.rows["transcode_tasks"] = [
        TranscodeTask(
            id=f"txt_{i}",
            session_application_id="sap_x",
            source_track_id=f"trk_{i}",
            status=TranscodeTaskStatus.QUEUED,
            attempts=0,
            progress_pct=0,
            output_path=f"q{i}.mkv",
            created_at=now + timedelta(seconds=i),
        )
        for i in range(2)
    ]
    docker = MagicMock()
    docker.containers.run.side_effect = [RuntimeError("docker daemon unreachable"), MagicMock()]
    disp = TranscodeDispatcher(_settings(MAX_PARALLEL_TRANSCODES=2), _db_factory(db), docker, WSHub())
    spawned = await disp.spawn_pending(db)
    assert spawned == 1  # second task succeeded; first logged + skipped
    assert docker.containers.run.call_count == 2


async def test_spawn_pending_runs_spawn_container_via_to_thread(monkeypatch: pytest.MonkeyPatch) -> None:
    """`_spawn_container` does a blocking docker call (and, on the
    SSH-rebuild path, a blocking TCP+SSH handshake that can take tens of
    seconds against a black-holed host) — it must run off the event loop via
    `asyncio.to_thread`, not synchronously inline in `spawn_pending`. Pin the
    mechanism with a pass-through recorder standing in for `to_thread`:
    running the loop under pytest-asyncio makes `to_thread` transparent, so
    this only proves the call site is used, not concurrency itself."""
    import asyncio

    db = _app_with_one_task(TranscodeTaskStatus.QUEUED)
    db.rows["transcode_tasks"][0].created_at = datetime.now(UTC)
    docker = MagicMock()
    disp = TranscodeDispatcher(_settings(), _db_factory(db), docker, WSHub())

    calls: list[tuple[Any, ...]] = []
    real_to_thread = asyncio.to_thread

    async def _recording_to_thread(func: Any, *args: Any, **kwargs: Any) -> Any:
        calls.append((func, args, kwargs))
        return await real_to_thread(func, *args, **kwargs)

    monkeypatch.setattr(asyncio, "to_thread", _recording_to_thread)

    spawned = await disp.spawn_pending(db)

    assert spawned == 1
    # The other off-loop call is the tick's cached host probe.
    assert [c[0] for c in calls] == [disp._probe_pulling_base_image, disp._spawn_container]


async def test_spawn_rebuilds_docker_client_on_dead_ssh_transport(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # First containers.run raises paramiko SSHException("SSH session not
    # active"); the dispatcher must rebuild via the factory and retry once,
    # and the retry (on the freshly-built client) succeeds.
    db = _app_with_one_task(TranscodeTaskStatus.QUEUED)
    db.rows["transcode_tasks"][0].created_at = datetime.now(UTC)
    dead = MagicMock()
    dead.containers.run.side_effect = SSHException("SSH session not active")
    fresh = MagicMock()
    factory_calls: list[int] = []

    def factory() -> MagicMock:
        factory_calls.append(1)
        return fresh

    disp = TranscodeDispatcher(_settings(), _db_factory(db), dead, WSHub(), docker_client_factory=factory)

    with caplog.at_level(logging.WARNING, logger="arm_backend.docker_client"):
        spawned = await disp.spawn_pending(db)

    assert factory_calls == [1]
    dead.containers.run.assert_called_once()
    fresh.containers.run.assert_called_once()  # retry happened on the fresh client
    assert spawned == 1  # task ended up spawned, not failed
    assert disp._docker is fresh
    task = db.rows["transcode_tasks"][0]
    assert task.status == TranscodeTaskStatus.QUEUED  # spawn_pending doesn't flip status itself
    assert any("transport dead" in r.message for r in caplog.records)


async def test_spawn_retry_does_not_loop() -> None:
    # If the rebuilt client ALSO fails, the task follows the existing
    # failure path (no infinite retry): exactly one rebuild attempt, and
    # containers.run is called exactly twice total (original + one retry).
    db = _app_with_one_task(TranscodeTaskStatus.QUEUED)
    db.rows["transcode_tasks"][0].created_at = datetime.now(UTC)
    dead = MagicMock()
    dead.containers.run.side_effect = SSHException("SSH session not active")
    still_dead = MagicMock()
    still_dead.containers.run.side_effect = SSHException("SSH session not active")
    factory_calls: list[int] = []

    def factory() -> MagicMock:
        factory_calls.append(1)
        return still_dead

    disp = TranscodeDispatcher(_settings(), _db_factory(db), dead, WSHub(), docker_client_factory=factory)

    spawned = await disp.spawn_pending(db)

    assert factory_calls == [1]  # rebuilt exactly once, no infinite retry
    dead.containers.run.assert_called_once()
    still_dead.containers.run.assert_called_once()
    assert spawned == 0  # second failure follows the existing failure path
    assert disp._docker is still_dead


async def test_spawn_no_retry_without_factory() -> None:
    # No docker_client_factory configured (local-socket deployments) —
    # a transport-death-shaped error still just follows the plain failure
    # path; no rebuild is attempted.
    db = _app_with_one_task(TranscodeTaskStatus.QUEUED)
    db.rows["transcode_tasks"][0].created_at = datetime.now(UTC)
    docker = MagicMock()
    docker.containers.run.side_effect = SSHException("SSH session not active")
    disp = TranscodeDispatcher(_settings(), _db_factory(db), docker, WSHub())

    spawned = await disp.spawn_pending(db)

    assert spawned == 0
    docker.containers.run.assert_called_once()
    assert disp._docker is docker


async def test_spawn_factory_returns_none_keeps_old_client(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`docker_factory.build_docker_client` returns None on any factory
    failure, not an exception. Assigning `self._docker = None` would make
    every LATER spawn raise AttributeError instead of following the
    transport-death path — permanently wedging the dispatcher. The old
    (dead) client must be kept instead, this tick's task follows the normal
    failure path, and a LATER spawn attempt must trigger another rebuild
    (proving the dispatcher isn't wedged) once the rebuild backoff ends."""
    db = _app_with_one_task(TranscodeTaskStatus.QUEUED)
    db.rows["transcode_tasks"][0].created_at = datetime.now(UTC)
    dead = MagicMock()
    dead.containers.run.side_effect = SSHException("SSH session not active")
    factory_calls: list[int] = []

    def factory() -> None:
        factory_calls.append(1)
        return None

    now = {"t": 1000.0}
    monkeypatch.setattr(docker_client_mod.time, "monotonic", lambda: now["t"])
    disp = TranscodeDispatcher(_settings(), _db_factory(db), dead, WSHub(), docker_client_factory=factory)

    with caplog.at_level(logging.WARNING, logger="arm_backend.docker_client"):
        spawned = await disp.spawn_pending(db)

    assert spawned == 0  # task follows the existing failure path
    assert disp._docker is dead  # old client kept, not wedged to None
    assert factory_calls == [1]
    assert any("returned no client" in r.message for r in caplog.records)
    now["t"] += REBUILD_RETRY_SECONDS + 1.0

    # A LATER spawn attempt (e.g. next dispatcher tick) still detects
    # transport death and re-attempts the rebuild — proving the dispatcher
    # was not permanently wedged.
    db.rows["transcode_tasks"][0].status = TranscodeTaskStatus.QUEUED
    db.rows["transcode_tasks"][0].claimed_by = None
    spawned_again = await disp.spawn_pending(db)
    assert spawned_again == 0
    assert factory_calls == [1, 1]


async def test_spawn_successful_rebuild_closes_old_client(monkeypatch: pytest.MonkeyPatch) -> None:
    """When the factory returns a working client, the old (dead) client
    is best-effort closed so its resources (e.g. the SSH transport) don't
    leak (here at once; in production after RETIRED_CLIENT_CLOSE_DELAY_SECONDS)."""
    monkeypatch.setattr(docker_client_mod, "RETIRED_CLIENT_CLOSE_DELAY_SECONDS", 0.0)
    db = _app_with_one_task(TranscodeTaskStatus.QUEUED)
    db.rows["transcode_tasks"][0].created_at = datetime.now(UTC)
    dead = MagicMock()
    dead.containers.run.side_effect = SSHException("SSH session not active")
    fresh = MagicMock()

    disp = TranscodeDispatcher(_settings(), _db_factory(db), dead, WSHub(), docker_client_factory=lambda: fresh)

    spawned = await disp.spawn_pending(db)

    assert spawned == 1
    assert disp._docker is fresh
    dead.close.assert_called_once()


# ---- probe-path transport recovery ------------------------------------------


async def test_probe_rebuilds_docker_client_on_dead_ssh_transport(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A docker-over-SSH transport that died while idle fails `ping`, so the
    probe (diagnostics, the Settings test, the spawn gate) must rebuild the
    client exactly like the spawn path does, instead of reporting the dead
    session until the backend restarts."""
    monkeypatch.setattr(docker_client_mod, "RETIRED_CLIENT_CLOSE_DELAY_SECONDS", 0.0)
    dead = MagicMock()
    dead.ping.side_effect = SSHException("SSH session not active")
    fresh = MagicMock()
    factory_calls: list[int] = []

    def factory() -> MagicMock:
        factory_calls.append(1)
        return fresh

    disp = TranscodeDispatcher(_settings(), _db_factory(FakeSession()), dead, WSHub(), docker_client_factory=factory)

    with caplog.at_level(logging.WARNING, logger="arm_backend.docker_client"):
        assert disp.probe() == (True, None)

    assert factory_calls == [1]
    assert disp._docker is fresh
    dead.close.assert_called_once()
    fresh.ping.assert_called_once()
    assert any("transport dead" in r.message and "retrying ping" in r.message for r in caplog.records)


async def test_probe_keeps_client_on_non_transport_error() -> None:
    # A plain refusal is not a dead session: no rebuild, the detail stands.
    docker = MagicMock()
    docker.ping.side_effect = docker_errors.DockerException("connect refused")
    factory_calls: list[int] = []

    def factory() -> MagicMock:
        factory_calls.append(1)
        return MagicMock()

    disp = TranscodeDispatcher(_settings(), _db_factory(FakeSession()), docker, WSHub(), docker_client_factory=factory)

    assert disp.probe() == (False, "docker host unreachable: connect refused")
    assert factory_calls == []
    assert disp._docker is docker


async def test_probe_without_factory_reports_dead_transport() -> None:
    docker = MagicMock()
    docker.ping.side_effect = SSHException("SSH session not active")
    disp = TranscodeDispatcher(_settings(), _db_factory(FakeSession()), docker, WSHub())

    assert disp.probe() == (False, "docker host unreachable: SSH session not active")
    assert disp._docker is docker


async def test_spawn_pending_recovers_when_the_probe_gate_hits_a_dead_transport() -> None:
    """The wedge seen on a live host: the spawn gate probes first, the dead
    client fails `ping`, every encode task is held, and `containers.run` (the
    only other place that rebuilds) is never reached. The probe's own
    recovery must let the same tick spawn on the fresh client."""
    db = _app_with_one_task(TranscodeTaskStatus.QUEUED)
    db.rows["transcode_tasks"][0].created_at = datetime.now(UTC)
    dead = MagicMock()
    dead.ping.side_effect = SSHException("SSH session not active")
    fresh = MagicMock()
    factory_calls: list[int] = []

    def factory() -> MagicMock:
        factory_calls.append(1)
        return fresh

    disp = TranscodeDispatcher(_settings(), _db_factory(db), dead, WSHub(), docker_client_factory=factory)

    spawned = await disp.spawn_pending(db)

    assert spawned == 1
    assert factory_calls == [1]
    dead.containers.run.assert_not_called()
    fresh.containers.run.assert_called_once()
    assert disp._docker is fresh


def test_image_exists_rebuilds_docker_client_on_dead_ssh_transport() -> None:
    dead = MagicMock()
    dead.ping.side_effect = SSHException("SSH session not active")
    fresh = MagicMock()
    disp = TranscodeDispatcher(
        _settings(), _db_factory(FakeSession()), dead, WSHub(), docker_client_factory=lambda: fresh
    )

    assert disp.images.image_exists("arm-transcode:variant") is True
    assert disp._docker is fresh
    fresh.images.get.assert_called_once_with("arm-transcode:variant")


def test_rebuild_invalidates_every_cached_probe(monkeypatch: pytest.MonkeyPatch) -> None:
    """A rebuild made by one probe must not leave the others answering from
    the dead client for the rest of their TTL: the base-image probe and one
    variant check cached "unreachable", and a later variant check's rebuild
    clears both."""
    now = {"t": 1000.0}
    monkeypatch.setattr(docker_client_mod.time, "monotonic", lambda: now["t"])
    dead = MagicMock()
    dead.ping.side_effect = SSHException("SSH session not active")
    fresh = MagicMock()
    builds = iter([SSHException("Error reading SSH protocol banner"), fresh])

    def factory() -> MagicMock:
        built = next(builds)
        if isinstance(built, Exception):
            raise built
        return built

    disp = TranscodeDispatcher(_settings(), _db_factory(FakeSession()), dead, WSHub(), docker_client_factory=factory)
    assert disp.probe()[0] is False
    assert disp.images.image_exists("arm-transcode:variant") is False
    now["t"] += REBUILD_RETRY_SECONDS + 1.0

    assert disp.images.image_exists("arm-transcode:other") is True  # this check rebuilds

    assert disp._docker is fresh
    assert disp.probe() == (True, None)
    assert disp.images.image_exists("arm-transcode:variant") is True


async def test_spawn_failure_reports_why_the_rebuild_failed() -> None:
    """When the transport is dead and the rebuild itself fails, the operator
    sees the rebuild's reason (here a changed host key), not only the stale
    "SSH session not active" from the dead client."""
    db = _app_with_one_task(TranscodeTaskStatus.QUEUED)
    db.rows["transcode_tasks"][0].created_at = datetime.now(UTC)
    dead = MagicMock()
    dead.containers.run.side_effect = SSHException("SSH session not active")

    def factory() -> MagicMock:
        raise SSHException("Bad host key")

    disp = TranscodeDispatcher(_settings(), _db_factory(db), dead, WSHub(), docker_client_factory=factory)

    assert await disp.spawn_pending(db) == 0
    assert disp.last_spawn_error is not None
    assert "SSH session not active" in disp.last_spawn_error
    assert "Bad host key" in disp.last_spawn_error


def test_one_tick_rebuilds_at_most_once_against_a_host_that_stays_down() -> None:
    """The spawn gate's probe, its base-image presence check and the pull
    each meet the dead transport; only the first may start an SSH handshake
    (each one can stall for docker-py's whole timeout)."""
    dead = MagicMock()
    dead.ping.side_effect = SSHException("SSH session not active")
    dead.images.pull.side_effect = SSHException("SSH session not active")
    factory_calls: list[int] = []

    def factory() -> MagicMock:
        factory_calls.append(1)
        raise SSHException("Error reading SSH protocol banner")

    disp = TranscodeDispatcher(_settings(), _db_factory(FakeSession()), dead, WSHub(), docker_client_factory=factory)

    ok, detail = disp._probe_pulling_base_image()

    assert ok is False
    assert detail is not None and "protocol banner" in detail
    assert factory_calls == [1]
    assert disp._docker is dead


async def test_docker_client_property_heals_for_other_callers() -> None:
    """The GPU probe runner (and anything else) holds `docker_client`; its
    calls reopen a dead transport too, instead of failing until a probe or a
    spawn happens to rebuild."""
    dead = MagicMock()
    dead.containers.list.side_effect = SSHException("SSH session not active")
    fresh = MagicMock()
    fresh.containers.list.return_value = ["probe-container"]
    disp = TranscodeDispatcher(
        _settings(), _db_factory(FakeSession()), dead, WSHub(), docker_client_factory=lambda: fresh
    )
    held = disp.docker_client
    assert held is not None

    assert held.containers.list(all=True) == ["probe-container"]
    assert disp._docker is fresh
    assert disp.docker_client is held  # the same wrapper before and after


# ---- no-transcode-mode routing -----------------------------------------------


async def test_passthrough_task_executes_in_process_no_docker_call(tmp_path: Path) -> None:
    db, raw = _passthrough_db(tmp_path)
    docker = MagicMock()
    disp = TranscodeDispatcher(_settings(MEDIA_ROOT=str(tmp_path / "media")), _db_factory(db), docker, WSHub())

    spawned = await _spawn_and_settle(disp, db)

    assert spawned == 0  # passthrough never counts as a container spawn
    docker.containers.run.assert_not_called()
    task = db.rows["transcode_tasks"][0]
    assert task.status == TranscodeTaskStatus.DONE
    assert not raw.exists()


async def test_passthrough_runs_even_with_zero_encode_slots(tmp_path: Path) -> None:
    # One IN_PROGRESS encode task holds a CPU slot and fills the ceiling
    # (MAX_PARALLEL_TRANSCODES=1); the queued passthrough task must still
    # execute: a file move takes no pool slot and is never held by the ceiling.
    db, _raw = _passthrough_db(tmp_path)
    db.rows["session_applications"].append(
        SessionApplication(
            id="sap_enc",
            session_id="ses_enc",
            job_id="job_01JZXR7K3M5Q8N4VWA00000002",
            status=SessionApplicationStatus.RUNNING,
            overwrite=False,
        )
    )
    db.rows["transcode_tasks"].append(
        TranscodeTask(
            id="txt_running",
            session_application_id="sap_enc",
            source_track_id="trk_running",
            status=TranscodeTaskStatus.IN_PROGRESS,
            attempts=1,
            progress_pct=50,
            claimed_by="other-host",
            claim_heartbeat_at=datetime.now(UTC),
            output_path="other.mkv",
            pool=TranscodePool.CPU,
        )
    )
    docker = MagicMock()
    disp = TranscodeDispatcher(
        _settings(MAX_PARALLEL_TRANSCODES=1, MEDIA_ROOT=str(tmp_path / "media")), _db_factory(db), docker, WSHub()
    )

    spawned = await _spawn_and_settle(disp, db)

    assert spawned == 0
    docker.containers.run.assert_not_called()
    passthrough_task = next(t for t in db.rows["transcode_tasks"] if t.id == "txt_1")
    assert passthrough_task.status == TranscodeTaskStatus.DONE


async def test_encode_tasks_held_when_disabled() -> None:
    db = _app_with_one_task(TranscodeTaskStatus.QUEUED, created_at=datetime.now(UTC))
    db.rows["config"] = [Config(id=1, transcode_enabled=False)]
    docker = MagicMock()
    disp = TranscodeDispatcher(_settings(), _db_factory(db), docker, WSHub())

    spawned = await disp.spawn_pending(db)

    assert spawned == 0
    docker.containers.run.assert_not_called()
    assert db.rows["transcode_tasks"][0].status == TranscodeTaskStatus.QUEUED


async def test_mixed_queue_disable_drain(tmp_path: Path) -> None:
    # FIFO queue [encode, passthrough]; transcode_enabled=False must hold the
    # encode task but still drain the passthrough task behind it.
    db, _raw = _passthrough_db(tmp_path, output_path="Docs/movie.iso")
    db.rows["transcode_tasks"][0].id = "txt_pt"
    db.rows["transcode_tasks"][0].created_at = datetime.now(UTC) + timedelta(seconds=1)
    db.rows["session_applications"].append(
        SessionApplication(
            id="sap_enc",
            session_id="ses_enc",
            job_id="job_01JZXR7K3M5Q8N4VWA00000002",
            status=SessionApplicationStatus.QUEUED,
            overwrite=False,
        )
    )
    db.rows["sessions"].append(
        Session(
            id="ses_enc",
            name="Movie to Plex",
            media_type=MediaType.MOVIE,
            is_builtin=True,
            rip_preset_id="rpr_x",
            transcode_preset_id="tpr_x",
            output_path_template="{title}/{title}.mkv",
        )
    )
    db.rows["transcode_presets"] = [
        TranscodePreset(
            id="tpr_x",
            name="Plex 1080p",
            media_type=MediaType.MOVIE,
            is_builtin=True,
            tool=TranscodeTool.HANDBRAKE,
            preset_ref="H.265 MKV 1080p30",
            container=ContainerFormat.MKV,
            encoder="preset",
        )
    ]
    db.rows["transcode_tasks"].insert(
        0,
        TranscodeTask(
            id="txt_enc",
            session_application_id="sap_enc",
            source_track_id="trk_enc",
            status=TranscodeTaskStatus.QUEUED,
            attempts=0,
            progress_pct=0,
            output_path="Iron Man (2008)/Iron Man.mkv",
            created_at=datetime.now(UTC),
        ),
    )
    db.rows["config"] = [Config(id=1, transcode_enabled=False)]
    docker = MagicMock()
    disp = TranscodeDispatcher(_settings(MEDIA_ROOT=str(tmp_path / "media")), _db_factory(db), docker, WSHub())

    spawned = await _spawn_and_settle(disp, db)

    assert spawned == 0
    docker.containers.run.assert_not_called()
    by_id = {t.id: t for t in db.rows["transcode_tasks"]}
    assert by_id["txt_enc"].status == TranscodeTaskStatus.QUEUED
    assert by_id["txt_pt"].status == TranscodeTaskStatus.DONE


async def test_reenable_resumes_on_next_tick() -> None:
    db = _app_with_one_task(TranscodeTaskStatus.QUEUED, created_at=datetime.now(UTC))
    db.rows["config"] = [Config(id=1, transcode_enabled=False)]
    docker = MagicMock()
    disp = TranscodeDispatcher(_settings(), _db_factory(db), docker, WSHub())

    spawned = await disp.spawn_pending(db)
    assert spawned == 0
    assert db.rows["transcode_tasks"][0].status == TranscodeTaskStatus.QUEUED

    db.rows["config"][0].transcode_enabled = True
    spawned_again = await disp.spawn_pending(db)

    assert spawned_again == 1
    docker.containers.run.assert_called_once()


async def test_docker_none_holds_encode_and_runs_passthrough(tmp_path: Path) -> None:
    # Ripper-only deployment: dispatcher constructed with docker_client=None.
    db, _raw = _passthrough_db(tmp_path, output_path="Docs/movie.iso")
    db.rows["transcode_tasks"][0].id = "txt_pt"
    db.rows["transcode_tasks"][0].created_at = datetime.now(UTC) + timedelta(seconds=1)
    db.rows["session_applications"].append(
        SessionApplication(
            id="sap_enc",
            session_id="ses_enc",
            job_id="job_01JZXR7K3M5Q8N4VWA00000002",
            status=SessionApplicationStatus.QUEUED,
            overwrite=False,
        )
    )
    db.rows["sessions"].append(
        Session(
            id="ses_enc",
            name="Movie to Plex",
            media_type=MediaType.MOVIE,
            is_builtin=True,
            rip_preset_id="rpr_x",
            transcode_preset_id="tpr_x",
            output_path_template="{title}/{title}.mkv",
        )
    )
    db.rows["transcode_presets"] = [
        TranscodePreset(
            id="tpr_x",
            name="Plex 1080p",
            media_type=MediaType.MOVIE,
            is_builtin=True,
            tool=TranscodeTool.HANDBRAKE,
            preset_ref="H.265 MKV 1080p30",
            container=ContainerFormat.MKV,
            encoder="preset",
        )
    ]
    db.rows["transcode_tasks"].insert(
        0,
        TranscodeTask(
            id="txt_enc",
            session_application_id="sap_enc",
            source_track_id="trk_enc",
            status=TranscodeTaskStatus.QUEUED,
            attempts=0,
            progress_pct=0,
            output_path="Iron Man (2008)/Iron Man.mkv",
            created_at=datetime.now(UTC),
        ),
    )
    disp = TranscodeDispatcher(_settings(MEDIA_ROOT=str(tmp_path / "media")), _db_factory(db), None, WSHub())

    spawned = await _spawn_and_settle(disp, db)

    assert spawned == 0
    by_id = {t.id: t for t in db.rows["transcode_tasks"]}
    assert by_id["txt_enc"].status == TranscodeTaskStatus.QUEUED
    assert by_id["txt_pt"].status == TranscodeTaskStatus.DONE


async def test_host_paths_unset_no_longer_blocks_passthrough(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    # Encode is held (no per-tick WARN storm; a debug summary line instead),
    # but the passthrough task in the same tick still runs to completion.
    db, _raw = _passthrough_db(tmp_path, output_path="Docs/movie.iso")
    db.rows["transcode_tasks"][0].id = "txt_pt"
    db.rows["transcode_tasks"][0].created_at = datetime.now(UTC) + timedelta(seconds=1)
    db.rows["session_applications"].append(
        SessionApplication(
            id="sap_enc",
            session_id="ses_enc",
            job_id="job_01JZXR7K3M5Q8N4VWA00000002",
            status=SessionApplicationStatus.QUEUED,
            overwrite=False,
        )
    )
    db.rows["sessions"].append(
        Session(
            id="ses_enc",
            name="Movie to Plex",
            media_type=MediaType.MOVIE,
            is_builtin=True,
            rip_preset_id="rpr_x",
            transcode_preset_id="tpr_x",
            output_path_template="{title}/{title}.mkv",
        )
    )
    db.rows["transcode_presets"] = [
        TranscodePreset(
            id="tpr_x",
            name="Plex 1080p",
            media_type=MediaType.MOVIE,
            is_builtin=True,
            tool=TranscodeTool.HANDBRAKE,
            preset_ref="H.265 MKV 1080p30",
            container=ContainerFormat.MKV,
            encoder="preset",
        )
    ]
    db.rows["transcode_tasks"].insert(
        0,
        TranscodeTask(
            id="txt_enc",
            session_application_id="sap_enc",
            source_track_id="trk_enc",
            status=TranscodeTaskStatus.QUEUED,
            attempts=0,
            progress_pct=0,
            output_path="Iron Man (2008)/Iron Man.mkv",
            created_at=datetime.now(UTC),
        ),
    )
    docker = MagicMock()
    disp = TranscodeDispatcher(
        _settings(ARM_HOST_RAW_PATH="", MEDIA_ROOT=str(tmp_path / "media")), _db_factory(db), docker, WSHub()
    )

    with caplog.at_level(logging.WARNING, logger="arm_backend.transcode_dispatcher"):
        spawned = await _spawn_and_settle(disp, db)

    assert spawned == 0
    docker.containers.run.assert_not_called()
    by_id = {t.id: t for t in db.rows["transcode_tasks"]}
    assert by_id["txt_enc"].status == TranscodeTaskStatus.QUEUED
    assert by_id["txt_pt"].status == TranscodeTaskStatus.DONE
    # No per-tick WARN storm for the held encode task.
    assert not any("ARM_HOST_*_PATH not set" in r.message for r in caplog.records)


def test_probe_reports_not_capable_when_docker_none() -> None:
    disp = TranscodeDispatcher(_settings(), _db_factory(FakeSession()), None, WSHub())
    ok, detail = disp.probe()
    assert ok is False
    assert "ripper-only" in (detail or "")


async def test_passthrough_runs_after_encode_held_by_slot_exhaustion(tmp_path: Path) -> None:
    """An encode task blocked ONLY by a full ceiling (enabled=True,
    docker present, host paths set) must not stop a later-queued passthrough
    task from running. This pins the skip at the ceiling check in
    `_SpawnPass._admit_encode` (`SlotBudget.has_room`): stopping the pass
    there would end the loop at the second (held) encode task and never
    reach the passthrough task behind it.
    """
    db, _raw = _passthrough_db(tmp_path, output_path="Docs/movie.iso")
    db.rows["transcode_tasks"][0].id = "txt_pt"
    db.rows["transcode_tasks"][0].created_at = datetime.now(UTC) + timedelta(seconds=2)
    db.rows["session_applications"].append(
        SessionApplication(
            id="sap_enc",
            session_id="ses_enc",
            job_id="job_01JZXR7K3M5Q8N4VWA00000002",
            status=SessionApplicationStatus.QUEUED,
            overwrite=False,
        )
    )
    db.rows["sessions"].append(
        Session(
            id="ses_enc",
            name="Movie to Plex",
            media_type=MediaType.MOVIE,
            is_builtin=True,
            rip_preset_id="rpr_x",
            transcode_preset_id="tpr_x",
            output_path_template="{title}/{title}.mkv",
        )
    )
    db.rows["transcode_presets"] = [
        TranscodePreset(
            id="tpr_x",
            name="Plex 1080p",
            media_type=MediaType.MOVIE,
            is_builtin=True,
            tool=TranscodeTool.HANDBRAKE,
            preset_ref="H.265 MKV 1080p30",
            container=ContainerFormat.MKV,
            encoder="preset",
        )
    ]
    # Two QUEUED encode tasks ahead of the passthrough task, FIFO: the first
    # spawns (consuming the sole slot), the second is held purely by slot
    # exhaustion (enabled=True, docker present, host paths set).
    db.rows["transcode_tasks"].insert(
        0,
        TranscodeTask(
            id="txt_enc_b",
            session_application_id="sap_enc",
            source_track_id="trk_enc_b",
            status=TranscodeTaskStatus.QUEUED,
            attempts=0,
            progress_pct=0,
            output_path="Movie B/Movie B.mkv",
            created_at=datetime.now(UTC) + timedelta(seconds=1),
        ),
    )
    db.rows["transcode_tasks"].insert(
        0,
        TranscodeTask(
            id="txt_enc_a",
            session_application_id="sap_enc",
            source_track_id="trk_enc_a",
            status=TranscodeTaskStatus.QUEUED,
            attempts=0,
            progress_pct=0,
            output_path="Movie A/Movie A.mkv",
            created_at=datetime.now(UTC),
        ),
    )
    docker = MagicMock()
    disp = TranscodeDispatcher(
        _settings(MAX_PARALLEL_TRANSCODES=1, MEDIA_ROOT=str(tmp_path / "media")), _db_factory(db), docker, WSHub()
    )

    spawned = await _spawn_and_settle(disp, db)

    assert spawned == 1
    docker.containers.run.assert_called_once()
    by_id = {t.id: t for t in db.rows["transcode_tasks"]}
    # spawn_pending doesn't flip status itself (the container's own /claim
    # call does that) so both encode tasks stay QUEUED either way; the
    # signal that the second was actually reached (not skipped by a
    # premature `break`) is the passthrough task behind it completing.
    assert by_id["txt_enc_a"].status == TranscodeTaskStatus.QUEUED
    assert by_id["txt_enc_b"].status == TranscodeTaskStatus.QUEUED
    assert by_id["txt_pt"].status == TranscodeTaskStatus.DONE


async def test_encode_scan_cap_examines_at_most_fifty() -> None:
    """`_QUEUE_SCAN_LIMIT` caps only the ENCODE subset of the per-tick
    scan (the queued select itself is unbounded so passthrough tasks can
    never be crowded out). With 51 queued encode tasks and enough parallel
    slots for all of them, only the first 50 are examined/spawned."""
    db = FakeSession()
    db.rows["session_applications"] = [
        SessionApplication(
            id="sap_enc",
            session_id="ses_enc",
            job_id="job_01JZXR7K3M5Q8N4VWA00000001",
            status=SessionApplicationStatus.QUEUED,
            overwrite=False,
        )
    ]
    db.rows["sessions"] = [
        Session(
            id="ses_enc",
            name="Movie to Plex",
            media_type=MediaType.MOVIE,
            is_builtin=True,
            rip_preset_id="rpr_x",
            transcode_preset_id="tpr_x",
            output_path_template="{title}/{title}.mkv",
        )
    ]
    db.rows["transcode_presets"] = [
        TranscodePreset(
            id="tpr_x",
            name="Plex 1080p",
            media_type=MediaType.MOVIE,
            is_builtin=True,
            tool=TranscodeTool.HANDBRAKE,
            preset_ref="H.265 MKV 1080p30",
            container=ContainerFormat.MKV,
            encoder="preset",
        )
    ]
    now = datetime.now(UTC)
    db.rows["transcode_tasks"] = [
        TranscodeTask(
            id=f"txt_{i}",
            session_application_id="sap_enc",
            source_track_id=f"trk_{i}",
            status=TranscodeTaskStatus.QUEUED,
            attempts=0,
            progress_pct=0,
            output_path=f"m{i}.mkv",
            created_at=now + timedelta(seconds=i),
        )
        for i in range(51)
    ]
    db.rows["config"] = [Config(id=CONFIG_SINGLETON_ID, max_parallel_transcodes=100, max_parallel_cpu_transcodes=100)]
    docker = MagicMock()
    disp = TranscodeDispatcher(_settings(), _db_factory(db), docker, WSHub())

    spawned = await disp.spawn_pending(db)

    assert spawned == 50
    assert docker.containers.run.call_count == 50


async def test_passthrough_exception_does_not_abort_tick(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A non-OSError exception raised from execute_passthrough_task
    (e.g. hub.emit or aggregate_session_application blowing up) must not
    propagate out of spawn_pending: it's caught, logged, and the loop moves
    on to the next queued task."""
    db, _raw_a = _passthrough_db(tmp_path, output_path="Docs/a.iso")
    db.rows["transcode_tasks"][0].id = "txt_pt_a"
    db.rows["transcode_tasks"][0].created_at = datetime.now(UTC)

    raw_b = tmp_path / "raw" / "t1.mkv"
    raw_b.parent.mkdir(parents=True, exist_ok=True)
    raw_b.write_bytes(b"data-b")
    db.rows["tracks"].append(
        Track(
            id="trk_2",
            job_id="job_01JZXR7K3M5Q8N4VWA00000001",
            kind=TrackKind.VIDEO_TITLE,
            index=2,
            source_ref="t1",
            output_path=str(raw_b),
        )
    )
    db.rows["transcode_tasks"].append(
        TranscodeTask(
            id="txt_pt_b",
            session_application_id="sap_x",
            source_track_id="trk_2",
            status=TranscodeTaskStatus.QUEUED,
            attempts=0,
            progress_pct=0,
            output_path="Docs/b.iso",
            created_at=datetime.now(UTC) + timedelta(seconds=1),
        )
    )
    docker = MagicMock()
    disp = TranscodeDispatcher(_settings(MEDIA_ROOT=str(tmp_path / "media")), _db_factory(db), docker, WSHub())

    import arm_backend.passthrough_executor as pt_mod

    real_execute = pt_mod.execute_passthrough_task

    boomed: list[str] = []

    async def _boom_for_a_once_else_real(db_: Any, task: Any, hub: Any, settings_: Any) -> bool:
        if task.id == "txt_pt_a" and not boomed:
            boomed.append(task.id)
            raise RuntimeError("boom from hub.emit")
        return await real_execute(db_, task, hub, settings_)

    monkeypatch.setattr(pt_mod, "execute_passthrough_task", _boom_for_a_once_else_real)

    spawned = await _spawn_and_settle(disp, db)  # must not raise

    assert spawned == 0
    by_id = {t.id: t for t in db.rows["transcode_tasks"]}
    # The raising task never got past its stub; status untouched.
    assert by_id["txt_pt_a"].status == TranscodeTaskStatus.QUEUED
    assert by_id["txt_pt_b"].status == TranscodeTaskStatus.QUEUED  # the worker was busy with txt_pt_a
    # Later passes carry on: the failed task is retried, then the second one runs.
    await _spawn_and_settle(disp, db, passes=2)
    assert by_id["txt_pt_a"].status == TranscodeTaskStatus.DONE
    assert by_id["txt_pt_b"].status == TranscodeTaskStatus.DONE


async def test_a_failed_lock_release_after_submit_does_not_abort_the_tick(tmp_path: Path) -> None:
    db, _raw = _passthrough_db(tmp_path)
    disp = TranscodeDispatcher(_settings(MEDIA_ROOT=str(tmp_path / "media")), _db_factory(db), MagicMock(), WSHub())
    real_commit = db.commit
    failed: list[int] = []

    async def _commit_boom_once() -> None:
        if not failed:
            failed.append(1)
            raise RuntimeError("db gone")
        await real_commit()

    db.commit = _commit_boom_once  # type: ignore[method-assign]

    await _spawn_and_settle(disp, db)  # must not raise

    assert failed == [1]
    assert db.rows["transcode_tasks"][0].status == TranscodeTaskStatus.DONE


async def test_passthrough_row_deleted_before_its_turn_skips_cleanly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A queued passthrough row can be deleted by a concurrent
    writer (DELETE /api/transcodes/{id}, an overwrite eviction, a job-delete
    cascade) after the tick's initial select grabbed it but before its turn
    in the loop -- the FOR UPDATE lock protecting it was released the
    moment an EARLIER passthrough task in this same tick committed its
    claim (COMMIT is transaction-scoped). The loop must skip the now-gone
    row cleanly, without raising, and keep going: a still-later queued
    passthrough task must still run."""
    db, _raw_a = _passthrough_db(tmp_path, output_path="Docs/a.iso")
    db.rows["transcode_tasks"][0].id = "txt_pt_a"
    db.rows["transcode_tasks"][0].created_at = datetime.now(UTC)

    raw_c = tmp_path / "raw" / "t2.mkv"
    raw_c.parent.mkdir(parents=True, exist_ok=True)
    raw_c.write_bytes(b"data-c")
    db.rows["tracks"].append(
        Track(
            id="trk_c",
            job_id="job_01JZXR7K3M5Q8N4VWA00000001",
            kind=TrackKind.VIDEO_TITLE,
            index=3,
            source_ref="t2",
            output_path=str(raw_c),
        )
    )
    db.rows["transcode_tasks"].append(
        TranscodeTask(
            id="txt_pt_b",
            session_application_id="sap_x",
            source_track_id="trk_b_missing",
            status=TranscodeTaskStatus.QUEUED,
            attempts=0,
            progress_pct=0,
            output_path="Docs/b.iso",
            created_at=datetime.now(UTC) + timedelta(seconds=1),
        )
    )
    db.rows["transcode_tasks"].append(
        TranscodeTask(
            id="txt_pt_c",
            session_application_id="sap_x",
            source_track_id="trk_c",
            status=TranscodeTaskStatus.QUEUED,
            attempts=0,
            progress_pct=0,
            output_path="Docs/c.iso",
            created_at=datetime.now(UTC) + timedelta(seconds=2),
        )
    )
    docker = MagicMock()
    disp = TranscodeDispatcher(_settings(MEDIA_ROOT=str(tmp_path / "media")), _db_factory(db), docker, WSHub())

    import arm_backend.passthrough_executor as pt_mod

    real_transcode_none = pt_mod.transcode_none

    def _delete_b_then_move(input_path: Path, output_path: Path, **kwargs: Any) -> int:
        # Simulate a concurrent delete of txt_pt_b (a different session)
        # while txt_pt_a's move is in flight.
        db.rows["transcode_tasks"] = [t for t in db.rows["transcode_tasks"] if t.id != "txt_pt_b"]
        return real_transcode_none(input_path, output_path, **kwargs)

    monkeypatch.setattr(pt_mod, "transcode_none", _delete_b_then_move)

    spawned = await _spawn_and_settle(disp, db, passes=2)  # must not raise

    assert spawned == 0
    by_id = {t.id: t for t in db.rows["transcode_tasks"]}
    assert by_id["txt_pt_a"].status == TranscodeTaskStatus.DONE
    assert "txt_pt_b" not in by_id  # deleted, never resurrected
    assert by_id["txt_pt_c"].status == TranscodeTaskStatus.DONE


async def test_passthrough_session_poisoning_recovers_via_rollback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A DB-level raise from inside execute_passthrough_task's
    own commit (StaleDataError, a dropped connection, ...) leaves the
    session in "pending rollback" state; without an explicit rollback the
    NEXT statement this function issues would raise PendingRollbackError
    outside any try/except and abort the move. The passthrough worker's except
    block must roll back so the next queued task still runs."""
    db, _raw_a = _passthrough_db(tmp_path, output_path="Docs/a.iso")
    db.rows["transcode_tasks"][0].id = "txt_pt_a"
    db.rows["transcode_tasks"][0].created_at = datetime.now(UTC)

    raw_b = tmp_path / "raw" / "t1.mkv"
    raw_b.parent.mkdir(parents=True, exist_ok=True)
    raw_b.write_bytes(b"data-b")
    db.rows["tracks"].append(
        Track(
            id="trk_2",
            job_id="job_01JZXR7K3M5Q8N4VWA00000001",
            kind=TrackKind.VIDEO_TITLE,
            index=2,
            source_ref="t1",
            output_path=str(raw_b),
        )
    )
    db.rows["transcode_tasks"].append(
        TranscodeTask(
            id="txt_pt_b",
            session_application_id="sap_x",
            source_track_id="trk_2",
            status=TranscodeTaskStatus.QUEUED,
            attempts=0,
            progress_pct=0,
            output_path="Docs/b.iso",
            created_at=datetime.now(UTC) + timedelta(seconds=1),
        )
    )
    docker = MagicMock()
    disp = TranscodeDispatcher(_settings(MEDIA_ROOT=str(tmp_path / "media")), _db_factory(db), docker, WSHub())

    real_commit = db.commit
    calls = {"n": 0}

    async def _commit_boom_once() -> None:
        calls["n"] += 1
        # The first commit is the dispatcher's, after it submits txt_pt_a; the
        # second is the worker's claim of txt_pt_a.
        if calls["n"] == 2:
            raise RuntimeError("db gone")
        await real_commit()

    db.commit = _commit_boom_once  # type: ignore[method-assign]

    rollback_calls: list[int] = []
    real_rollback = db.rollback

    async def _spy_rollback() -> None:
        rollback_calls.append(1)
        await real_rollback()

    db.rollback = _spy_rollback  # type: ignore[method-assign]

    spawned = await _spawn_and_settle(disp, db, passes=3)  # must not raise

    assert spawned == 0
    assert rollback_calls == [1]
    by_id = {t.id: t for t in db.rows["transcode_tasks"]}
    # txt_pt_a's claim commit was the one that raised; txt_pt_b's own claim
    # + terminal commits both succeed afterward, proving the session
    # recovered.
    assert by_id["txt_pt_b"].status == TranscodeTaskStatus.DONE
    # txt_pt_a is not lost either way: a real session's rollback reverts its
    # claim and a later pass moves it (the fake's rollback reverts nothing, so
    # the move carries on). Three passes cover the retry.
    assert by_id["txt_pt_a"].status == TranscodeTaskStatus.DONE


async def test_encode_row_deleted_before_its_turn_skips_cleanly() -> None:
    """Encode analog of the passthrough pre-claim re-verify: a concurrent delete of a queued encode
    task between the tick's initial select and this task's turn in the
    loop must be caught by the encode-side re-verify instead of writing a
    device claim onto a row that's gone or spawning a container for a task
    nobody can claim any more."""
    db = FakeSession()
    db.rows["session_applications"] = [
        SessionApplication(
            id="sap_enc",
            session_id="ses_enc",
            job_id="job_01JZXR7K3M5Q8N4VWA00000001",
            status=SessionApplicationStatus.QUEUED,
            overwrite=False,
        )
    ]
    db.rows["sessions"] = [
        Session(
            id="ses_enc",
            name="Movie to Plex",
            media_type=MediaType.MOVIE,
            is_builtin=True,
            rip_preset_id="rpr_x",
            transcode_preset_id="tpr_x",
            output_path_template="{title}/{title}.mkv",
        )
    ]
    db.rows["transcode_presets"] = [
        TranscodePreset(
            id="tpr_x",
            name="Plex 1080p",
            media_type=MediaType.MOVIE,
            is_builtin=True,
            tool=TranscodeTool.HANDBRAKE,
            preset_ref="H.265 MKV 1080p30",
            container=ContainerFormat.MKV,
            encoder="preset",
        )
    ]
    now = datetime.now(UTC)
    db.rows["transcode_tasks"] = [
        TranscodeTask(
            id="txt_enc_a",
            session_application_id="sap_enc",
            source_track_id="trk_a",
            status=TranscodeTaskStatus.QUEUED,
            attempts=0,
            progress_pct=0,
            output_path="a.mkv",
            created_at=now,
        ),
        TranscodeTask(
            id="txt_enc_b",
            session_application_id="sap_enc",
            source_track_id="trk_b",
            status=TranscodeTaskStatus.QUEUED,
            attempts=0,
            progress_pct=0,
            output_path="b.mkv",
            created_at=now + timedelta(seconds=1),
        ),
    ]
    docker = MagicMock()

    def _spawn_side_effect(**kwargs: Any) -> Any:
        # Simulate a concurrent delete of txt_enc_b (a different session)
        # while txt_enc_a's container is being created.
        if kwargs.get("labels", {}).get("arm.task_id") == "txt_enc_a":
            db.rows["transcode_tasks"] = [t for t in db.rows["transcode_tasks"] if t.id != "txt_enc_b"]
        return MagicMock()

    docker.containers.run.side_effect = _spawn_side_effect

    disp = TranscodeDispatcher(_settings(MAX_PARALLEL_TRANSCODES=2), _db_factory(db), docker, WSHub())
    spawned = await disp.spawn_pending(db)  # must not raise

    assert spawned == 1  # only txt_enc_a spawned
    docker.containers.run.assert_called_once()
    by_id = {t.id: t for t in db.rows["transcode_tasks"]}
    assert "txt_enc_b" not in by_id  # deleted, never resurrected, no crash


async def test_encode_claim_commit_raises_once_rolls_back_and_keeps_the_claim() -> None:
    """The encode success path's
    own prompt commit (`await db.commit()` right after a successful
    container spawn) can itself raise -- the container IS running, but the
    GPU-claim commit failed. That must not poison the session for the next
    queued task (mirrors the passthrough except block's rollback), and the
    running container must keep its device and pool, written again after
    the rollback, so the next task waits for the device instead of
    over-claiming it.
    """
    db = FakeSession()
    db.rows["session_applications"] = [
        SessionApplication(
            id="sap_enc",
            session_id="ses_enc",
            job_id="job_01JZXR7K3M5Q8N4VWA00000001",
            status=SessionApplicationStatus.QUEUED,
            overwrite=False,
        )
    ]
    db.rows["sessions"] = [
        Session(
            id="ses_enc",
            name="Movie to Plex",
            media_type=MediaType.MOVIE,
            is_builtin=True,
            rip_preset_id="rpr_x",
            transcode_preset_id="tpr_x",
            output_path_template="{title}/{title}.mkv",
        )
    ]
    db.rows["transcode_presets"] = [
        TranscodePreset(
            id="tpr_x",
            name="Plex 1080p",
            media_type=MediaType.MOVIE,
            is_builtin=True,
            tool=TranscodeTool.HANDBRAKE,
            preset_ref="H.265 MKV 1080p30",
            container=ContainerFormat.MKV,
            encoder="any_h265",
        )
    ]
    db.rows["gpus"] = [
        Gpu(
            id="gpu_1",
            vendor=GpuVendor.VAAPI,
            device_path="/dev/dri/renderD128",
            encoder_kinds=["h265"],
            probed_at=datetime.now(UTC),
        )
    ]
    now = datetime.now(UTC)
    db.rows["transcode_tasks"] = [
        TranscodeTask(
            id="txt_enc_a",
            session_application_id="sap_enc",
            source_track_id="trk_a",
            status=TranscodeTaskStatus.QUEUED,
            attempts=0,
            progress_pct=0,
            output_path="a.mkv",
            created_at=now,
        ),
        TranscodeTask(
            id="txt_enc_b",
            session_application_id="sap_enc",
            source_track_id="trk_b",
            status=TranscodeTaskStatus.QUEUED,
            attempts=0,
            progress_pct=0,
            output_path="b.mkv",
            created_at=now + timedelta(seconds=1),
        ),
    ]
    docker = MagicMock()
    disp = TranscodeDispatcher(_settings(MAX_PARALLEL_TRANSCODES=2), _db_factory(db), docker, WSHub())

    real_commit = db.commit
    calls = {"n": 0}

    async def _commit_boom_once() -> None:
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("db gone")
        await real_commit()

    db.commit = _commit_boom_once  # type: ignore[method-assign]

    rollback_calls: list[int] = []
    real_rollback = db.rollback

    async def _spy_rollback() -> None:
        rollback_calls.append(1)
        await real_rollback()

    db.rollback = _spy_rollback  # type: ignore[method-assign]

    spawned = await disp.spawn_pending(db)  # must not raise

    # txt_enc_a's container really did start (docker.containers.run was
    # called for it) even though its GPU-claim commit failed -- spawned
    # still counts it. txt_enc_b's claim then sees the device full and
    # waits, proving the session recovered and the claim was kept.
    assert spawned == 1
    assert docker.containers.run.call_count == 1
    assert rollback_calls == [1]

    by_id = {t.id: t for t in db.rows["transcode_tasks"]}
    assert (by_id["txt_enc_a"].gpu_id, by_id["txt_enc_a"].pool) == ("gpu_1", TranscodePool.GPU)
    assert (by_id["txt_enc_b"].gpu_id, by_id["txt_enc_b"].pool) == (None, None)


# ---- stale-claim sweep -------------------------------------------------------


async def test_stale_claim_resets_to_queued() -> None:
    db = _app_with_one_task(
        TranscodeTaskStatus.IN_PROGRESS,
        claimed_by="dead-host",
        claim_heartbeat_at=datetime.now(UTC) - timedelta(seconds=200),
        attempts=1,
    )
    docker = MagicMock()
    disp = TranscodeDispatcher(_settings(), _db_factory(db), docker, WSHub())
    touched = await disp.sweeps.sweep_stale_claims(db)
    assert touched == 1
    task = db.rows["transcode_tasks"][0]
    assert task.status == TranscodeTaskStatus.QUEUED
    assert task.claimed_by is None
    assert task.claim_heartbeat_at is None


async def test_stale_claim_hard_fails_after_max_attempts() -> None:
    db = _app_with_one_task(
        TranscodeTaskStatus.IN_PROGRESS,
        claimed_by="dead-host",
        claim_heartbeat_at=datetime.now(UTC) - timedelta(seconds=200),
        attempts=3,
    )
    docker = MagicMock()
    disp = TranscodeDispatcher(_settings(ARM_TRANSCODE_MAX_ATTEMPTS=3), _db_factory(db), docker, WSHub())
    await disp.sweeps.sweep_stale_claims(db)
    task = db.rows["transcode_tasks"][0]
    assert task.status == TranscodeTaskStatus.FAILED
    assert "exceeded retry limit" in (task.last_error or "")
    assert db.rows["session_applications"][0].status == SessionApplicationStatus.FAILED


async def test_stale_hard_fail_keeps_application_open_while_a_sibling_task_is_live() -> None:
    """A hard-failed stale task emits `task.failed` but no `session.*` while a sibling still runs."""
    db = _app_with_one_task(
        TranscodeTaskStatus.IN_PROGRESS,
        claimed_by="dead-host",
        claim_heartbeat_at=datetime.now(UTC) - timedelta(seconds=200),
        attempts=3,
    )
    db.rows["transcode_tasks"].append(
        TranscodeTask(
            id="txt_2",
            session_application_id="sap_x",
            source_track_id="trk_2",
            status=TranscodeTaskStatus.IN_PROGRESS,
            claimed_by="live-host",
            claim_heartbeat_at=datetime.now(UTC) - timedelta(seconds=10),
            attempts=1,
            progress_pct=10,
            output_path="Iron Man (2008)/Extras.mkv",
        )
    )
    hub = WSHub()
    sent: list[dict[str, Any]] = []

    async def _capture(**kwargs: Any) -> None:
        sent.append(kwargs)

    hub.emit = _capture  # type: ignore[method-assign]
    disp = TranscodeDispatcher(_settings(ARM_TRANSCODE_MAX_ATTEMPTS=3), _db_factory(db), MagicMock(), hub)
    assert await disp.sweeps.sweep_stale_claims(db) == 1
    failed, sibling = db.rows["transcode_tasks"]
    assert failed.status == TranscodeTaskStatus.FAILED
    assert "exceeded retry limit" in (failed.last_error or "")
    assert sibling.status == TranscodeTaskStatus.IN_PROGRESS
    application = db.rows["session_applications"][0]
    assert application.status == SessionApplicationStatus.QUEUED
    assert application.completed_at is None
    event_types = [e["event_type"] for e in sent]
    assert event_types.count("task.failed") == 1
    assert not [t for t in event_types if t.startswith("session.")]


async def test_stale_sweep_no_op_when_heartbeat_recent() -> None:
    db = _app_with_one_task(
        TranscodeTaskStatus.IN_PROGRESS,
        claimed_by="alive-host",
        claim_heartbeat_at=datetime.now(UTC) - timedelta(seconds=10),
        attempts=1,
    )
    docker = MagicMock()
    disp = TranscodeDispatcher(_settings(), _db_factory(db), docker, WSHub())
    touched = await disp.sweeps.sweep_stale_claims(db)
    assert touched == 0


# ---- .arm-inprogress sweep ---------------------------------------------------


def _media_task(output_path: str | None, status: TranscodeTaskStatus, task_id: str = "txt_x") -> TranscodeTask:
    return TranscodeTask(
        id=task_id,
        session_application_id="sap_x",
        source_track_id="trk_x",
        status=status,
        output_path=output_path,
        attempts=1,
        progress_pct=50,
    )


async def _sweep(media: Path, *tasks: TranscodeTask) -> int:
    db = FakeSession()
    db.rows["transcode_tasks"] = list(tasks)
    disp = TranscodeDispatcher(_settings(), _db_factory(db), MagicMock(), WSHub())
    return await disp.sweeps.sweep_arm_inprogress(media)


async def test_arm_inprogress_sweep_deletes_orphans(tmp_path: Path) -> None:
    media = tmp_path / "media"
    orphan = media / "Iron Man (2008)" / "Iron Man.mkv.arm-inprogress"
    live_marker = media / "Live Movie (2024)" / "Live Movie.mkv.arm-inprogress"
    for marker in (orphan, live_marker):
        marker.parent.mkdir(parents=True)
        marker.write_text("partial")

    deleted = await _sweep(
        media,
        _media_task("Iron Man (2008)/Iron Man.mkv", TranscodeTaskStatus.FAILED, "txt_orphan"),
        _media_task("Live Movie (2024)/Live Movie.mkv", TranscodeTaskStatus.IN_PROGRESS, "txt_live"),
        _media_task(None, TranscodeTaskStatus.QUEUED, "txt_unplaced"),
    )

    assert deleted == 1
    assert not orphan.exists()
    assert live_marker.exists()


async def test_arm_inprogress_sweep_keeps_what_another_arm_is_writing(tmp_path: Path) -> None:
    """Two ARMs can share one media folder; a file this ARM has no task for is not its to delete."""
    foreign = tmp_path / "Movies" / "Other (2021).mkv.arm-inprogress"
    foreign.parent.mkdir()
    foreign.write_text("the other ARM's encode")

    assert await _sweep(tmp_path, _media_task("Movies/Mine (2020).mkv", TranscodeTaskStatus.FAILED)) == 0
    assert foreign.exists()


async def test_arm_inprogress_sweep_keeps_a_new_encode_of_a_finished_title(tmp_path: Path) -> None:
    """A done task renamed its partial file away, so one beside its output came from elsewhere."""
    foreign = tmp_path / "Done (2020).mkv.arm-inprogress"
    foreign.write_text("the other ARM's encode")

    assert await _sweep(tmp_path, _media_task("Done (2020).mkv", TranscodeTaskStatus.DONE)) == 0
    assert foreign.exists()


async def test_arm_inprogress_sweep_keeps_a_path_another_task_is_writing(tmp_path: Path) -> None:
    marker = tmp_path / "Again (2020).mkv.arm-inprogress"
    marker.write_text("live")

    deleted = await _sweep(
        tmp_path,
        _media_task("Again (2020).mkv", TranscodeTaskStatus.FAILED, "txt_old"),
        _media_task("Again (2020).mkv", TranscodeTaskStatus.IN_PROGRESS, "txt_new"),
    )

    assert deleted == 0
    assert marker.exists()


async def test_arm_inprogress_sweep_never_leaves_the_media_folder(tmp_path: Path) -> None:
    media = tmp_path / "media"
    media.mkdir()
    outside = tmp_path / "x.mkv.arm-inprogress"
    outside.write_text("not media")

    assert await _sweep(media, _media_task("../x.mkv", TranscodeTaskStatus.FAILED)) == 0
    assert outside.exists()


async def test_arm_inprogress_sweep_skips_when_media_root_missing(tmp_path: Path) -> None:
    assert await _sweep(tmp_path / "does-not-exist", _media_task("x.mkv", TranscodeTaskStatus.FAILED)) == 0


async def test_arm_inprogress_sweep_removes_an_orphaned_backup_staging_folder(tmp_path: Path) -> None:
    """A disc backup copied across filesystems is staged as a folder,
    `<Title>.arm-inprogress`; one left by a crash is half a disc, and a live
    backup task's staging folder is kept."""
    orphan = tmp_path / "Iron Man (2008).arm-inprogress"
    live = tmp_path / "Live Movie (2024).arm-inprogress"
    for folder in (orphan, live):
        (folder / "BDMV").mkdir(parents=True)
    (orphan / "BDMV" / "index.bdmv").write_bytes(b"half")

    deleted = await _sweep(
        tmp_path,
        _media_task("Iron Man (2008)", TranscodeTaskStatus.QUEUED, "txt_orphan"),
        _media_task("Live Movie (2024)", TranscodeTaskStatus.IN_PROGRESS, "txt_live"),
    )

    assert deleted == 1
    assert not orphan.exists()
    assert live.exists()


# ---- cancel running ----------------------------------------------------------


async def test_cancel_running_emits_ws_then_docker_stop_fallback_then_deletes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db = _app_with_one_task(
        TranscodeTaskStatus.IN_PROGRESS,
        claimed_by="zombie-host",
        claim_heartbeat_at=datetime.now(UTC),
        attempts=1,
    )
    container = MagicMock()
    docker = MagicMock()
    docker.containers.list.return_value = [container]

    # Skip the 10s sleep so the test is fast.
    import arm_backend.transcode_dispatcher as dispatcher_mod

    async def _fast_sleep(_t: float) -> None:
        return None

    monkeypatch.setattr(dispatcher_mod.asyncio, "sleep", _fast_sleep)

    disp = TranscodeDispatcher(_settings(), _db_factory(db), docker, WSHub())
    await disp.cancel_running("txt_1")

    docker.containers.list.assert_called_once_with(filters={"label": "arm.task_id=txt_1"})
    container.stop.assert_called_once()
    # New semantics: row is gone, not marked FAILED.
    assert db.rows["transcode_tasks"] == []


async def test_cancel_running_releases_the_tasks_gpu(monkeypatch: pytest.MonkeyPatch) -> None:
    """A docker-stopped transcoder never calls /fail; the delete removes
    the task row, and its device claim with it."""
    db = _app_with_one_task(TranscodeTaskStatus.IN_PROGRESS, claimed_by="host", attempts=1)
    db.rows["gpus"] = [
        Gpu(
            id="gpu_1",
            vendor=GpuVendor.VAAPI,
            device_path="/dev/dri/renderD128",
            encoder_kinds=["h265"],
            probed_at=datetime.now(UTC),
        )
    ]
    db.rows["transcode_tasks"][0].gpu_id = "gpu_1"
    db.rows["transcode_tasks"][0].pool = TranscodePool.GPU
    docker = MagicMock()
    docker.containers.list.return_value = [MagicMock()]
    import arm_backend.transcode_dispatcher as dispatcher_mod

    async def _fast_sleep(_t: float) -> None:
        return None

    monkeypatch.setattr(dispatcher_mod.asyncio, "sleep", _fast_sleep)
    await TranscodeDispatcher(_settings(), _db_factory(db), docker, WSHub()).cancel_running("txt_1")
    assert db.rows["transcode_tasks"] == []


async def test_background_cancel_is_tracked_until_it_ends(monkeypatch: pytest.MonkeyPatch) -> None:
    """The delete route returns before the cancel finishes; the dispatcher
    keeps the task referenced so it cannot be collected mid-cancel."""
    disp = TranscodeDispatcher(_settings(), _db_factory(FakeSession()), MagicMock(), WSHub())
    release = asyncio.Event()
    cancelled: list[str] = []

    async def _cancel(task_id: str) -> None:
        await release.wait()
        cancelled.append(task_id)

    monkeypatch.setattr(disp, "cancel_running", _cancel)
    disp.cancel_in_background("txt_1")
    (task,) = disp.background_cancels.pending()

    release.set()
    await task
    await asyncio.sleep(0)  # let the done-callback drop it
    assert cancelled == ["txt_1"]
    assert len(disp.background_cancels) == 0


async def test_a_failed_background_cancel_is_logged(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    disp = TranscodeDispatcher(_settings(), _db_factory(FakeSession()), MagicMock(), WSHub())

    async def _cancel(_task_id: str) -> None:
        raise RuntimeError("docker gone")

    monkeypatch.setattr(disp, "cancel_running", _cancel)
    disp.cancel_in_background("txt_1")
    (task,) = disp.background_cancels.pending()
    await asyncio.gather(task, return_exceptions=True)
    await asyncio.sleep(0)

    (record,) = [r for r in caplog.records if "background cancel" in r.getMessage()]
    assert record.levelname == "ERROR"
    assert "task_id=txt_1" in record.getMessage()
    assert record.exc_info is not None and str(record.exc_info[1]) == "docker gone"


async def test_stopping_cancels_ends_a_cancel_still_running(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    disp = TranscodeDispatcher(_settings(), _db_factory(FakeSession()), MagicMock(), WSHub())

    async def _cancel(_task_id: str) -> None:
        await asyncio.Event().wait()

    monkeypatch.setattr(disp, "cancel_running", _cancel)
    disp.cancel_in_background("txt_1")
    (task,) = disp.background_cancels.pending()

    await disp.stop_background_cancels()

    assert task.cancelled()
    await asyncio.sleep(0)
    assert len(disp.background_cancels) == 0
    assert "background cancel of task_id=txt_1 was cut off at shutdown" in caplog.text


async def test_cancel_running_stops_an_in_process_passthrough_copy(monkeypatch: pytest.MonkeyPatch) -> None:
    """An in-process passthrough has no container; cancel_running
    sets its copy's cancel event."""
    import threading

    import arm_backend.passthrough_executor as pt_mod
    import arm_backend.transcode_dispatcher as dispatcher_mod

    db = _app_with_one_task(TranscodeTaskStatus.IN_PROGRESS, claimed_by="backend-inprocess", attempts=1)
    event = threading.Event()
    monkeypatch.setitem(pt_mod._cancel_events, "txt_1", event)

    async def _fast_sleep(_t: float) -> None:
        return None

    monkeypatch.setattr(dispatcher_mod.asyncio, "sleep", _fast_sleep)
    await TranscodeDispatcher(_settings(), _db_factory(db), MagicMock(), WSHub()).cancel_running("txt_1")
    assert event.is_set()


async def test_cancel_running_skips_docker_stop_but_still_deletes_when_terminal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Transcoder honoured the WS cancel during the grace window: row is
    already terminal (DONE/FAILED) so docker-stop is unnecessary, but the
    user's intent was to remove it — delete the row anyway."""
    db = _app_with_one_task(TranscodeTaskStatus.DONE)
    docker = MagicMock()

    import arm_backend.transcode_dispatcher as dispatcher_mod

    async def _fast_sleep(_t: float) -> None:
        return None

    monkeypatch.setattr(dispatcher_mod.asyncio, "sleep", _fast_sleep)

    disp = TranscodeDispatcher(_settings(), _db_factory(db), docker, WSHub())
    await disp.cancel_running("txt_1")
    docker.containers.list.assert_not_called()
    assert db.rows["transcode_tasks"] == []


# ---- orphaned application sweep ----------------------------------------------


async def test_orphan_sweep_fails_husk_running_app() -> None:
    db = _orphan_db(SessionApplicationStatus.RUNNING, created_age_seconds=3600)
    disp = TranscodeDispatcher(_settings(), _db_factory(db), MagicMock(), WSHub())
    n = await disp.sweeps.sweep_orphaned_applications(db)
    app = db.rows["session_applications"][0]
    assert n == 1
    assert app.status == SessionApplicationStatus.FAILED
    assert app.completed_at is not None


async def test_orphan_sweep_fails_husk_queued_app() -> None:
    db = _orphan_db(SessionApplicationStatus.QUEUED, created_age_seconds=3600)
    disp = TranscodeDispatcher(_settings(), _db_factory(db), MagicMock(), WSHub())
    n = await disp.sweeps.sweep_orphaned_applications(db)
    assert n == 1
    assert db.rows["session_applications"][0].status == SessionApplicationStatus.FAILED


async def test_orphan_sweep_skips_fresh_app_within_grace() -> None:
    db = _orphan_db(SessionApplicationStatus.RUNNING, created_age_seconds=5)
    disp = TranscodeDispatcher(_settings(), _db_factory(db), MagicMock(), WSHub())
    n = await disp.sweeps.sweep_orphaned_applications(db)
    assert n == 0
    assert db.rows["session_applications"][0].status == SessionApplicationStatus.RUNNING


async def test_orphan_sweep_skips_waiting_identify() -> None:
    db = _orphan_db(SessionApplicationStatus.WAITING_IDENTIFY, created_age_seconds=3600)
    disp = TranscodeDispatcher(_settings(), _db_factory(db), MagicMock(), WSHub())
    n = await disp.sweeps.sweep_orphaned_applications(db)
    assert n == 0
    assert db.rows["session_applications"][0].status == SessionApplicationStatus.WAITING_IDENTIFY


async def test_orphan_sweep_skips_app_with_live_task() -> None:
    db = _orphan_db(
        SessionApplicationStatus.RUNNING,
        created_age_seconds=3600,
        task_statuses=[TranscodeTaskStatus.IN_PROGRESS],
    )
    disp = TranscodeDispatcher(_settings(), _db_factory(db), MagicMock(), WSHub())
    n = await disp.sweeps.sweep_orphaned_applications(db)
    assert n == 0
    assert db.rows["session_applications"][0].status == SessionApplicationStatus.RUNNING


async def test_orphan_sweep_settles_all_done_app() -> None:
    db = _orphan_db(
        SessionApplicationStatus.RUNNING,
        created_age_seconds=3600,
        task_statuses=[TranscodeTaskStatus.DONE, TranscodeTaskStatus.DONE],
    )
    disp = TranscodeDispatcher(_settings(), _db_factory(db), MagicMock(), WSHub())
    n = await disp.sweeps.sweep_orphaned_applications(db)
    app = db.rows["session_applications"][0]
    assert n == 1
    assert app.status == SessionApplicationStatus.DONE
    assert app.completed_at is not None


async def test_orphan_sweep_settles_mixed_terminal_to_partial() -> None:
    db = _orphan_db(
        SessionApplicationStatus.RUNNING,
        created_age_seconds=3600,
        task_statuses=[TranscodeTaskStatus.DONE, TranscodeTaskStatus.FAILED],
    )
    disp = TranscodeDispatcher(_settings(), _db_factory(db), MagicMock(), WSHub())
    n = await disp.sweeps.sweep_orphaned_applications(db)
    assert db.rows["session_applications"][0].status == SessionApplicationStatus.DONE_PARTIAL
    assert n == 1


async def test_orphan_sweep_emits_ws_event_for_husk() -> None:
    db = _orphan_db(SessionApplicationStatus.RUNNING, created_age_seconds=3600)
    hub = WSHub()
    sent: list[dict[str, Any]] = []

    async def _capture(**kwargs: Any) -> None:
        sent.append(kwargs)

    hub.emit = _capture  # type: ignore[method-assign]
    disp = TranscodeDispatcher(_settings(), _db_factory(db), MagicMock(), hub)
    await disp.sweeps.sweep_orphaned_applications(db)
    assert len(sent) == 1
    assert sent[0]["event_type"] == "session.failed"
    assert sent[0]["payload"]["session_application_id"] == "sap_orphan"
    assert sent[0]["payload"]["status"] == "failed"


async def test_orphan_sweep_survives_emit_failure() -> None:
    db = _orphan_db(SessionApplicationStatus.RUNNING, created_age_seconds=3600)
    hub = WSHub()

    async def _boom(**_kwargs: Any) -> None:
        raise RuntimeError("ws down")

    hub.emit = _boom  # type: ignore[method-assign]
    disp = TranscodeDispatcher(_settings(), _db_factory(db), MagicMock(), hub)
    n = await disp.sweeps.sweep_orphaned_applications(db)
    # Status transition still commits even though the emit failed.
    assert n == 1
    assert db.rows["session_applications"][0].status == SessionApplicationStatus.FAILED


async def test_tick_runs_orphan_sweep_after_stale_sweep(monkeypatch: pytest.MonkeyPatch) -> None:
    db = FakeSession()
    disp = TranscodeDispatcher(_settings(), _db_factory(db), MagicMock(), WSHub())
    calls: list[str] = []

    async def _stale(_db: Any) -> int:
        calls.append("stale")
        return 0

    async def _orphan(_db: Any) -> int:
        calls.append("orphan")
        return 0

    async def _spawn(_db: Any) -> int:
        calls.append("spawn")
        return 0

    monkeypatch.setattr(disp.sweeps, "sweep_stale_claims", _stale)
    monkeypatch.setattr(disp.sweeps, "sweep_orphaned_applications", _orphan)
    monkeypatch.setattr(disp, "spawn_pending", _spawn)
    await disp._tick()
    assert calls == ["stale", "orphan", "spawn"]


async def test_spawn_factory_exception_keeps_old_client(caplog: pytest.LogCaptureFixture) -> None:
    """A docker_client_factory that RAISES (rather than returning None) must
    not wedge the dispatcher either: the old client is kept, the error is
    logged, and the task follows the normal failure path."""
    db = _app_with_one_task(TranscodeTaskStatus.QUEUED)
    db.rows["transcode_tasks"][0].created_at = datetime.now(UTC)
    dead = MagicMock()
    dead.containers.run.side_effect = SSHException("SSH session not active")

    def factory() -> MagicMock:
        raise RuntimeError("ssh host unreachable")

    disp = TranscodeDispatcher(_settings(), _db_factory(db), dead, WSHub(), docker_client_factory=factory)

    with caplog.at_level(logging.WARNING, logger="arm_backend.docker_client"):
        spawned = await disp.spawn_pending(db)

    assert spawned == 0
    assert disp._docker is dead
    dead.containers.run.assert_called_once()
    assert any("rebuilding the docker client failed" in r.message for r in caplog.records)


async def test_spawn_rebuild_tolerates_old_client_close_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    """Closing the dead client is best-effort: a close() that raises must not
    abort the retry on the freshly built client."""
    monkeypatch.setattr(docker_client_mod, "RETIRED_CLIENT_CLOSE_DELAY_SECONDS", 0.0)
    db = _app_with_one_task(TranscodeTaskStatus.QUEUED)
    db.rows["transcode_tasks"][0].created_at = datetime.now(UTC)
    dead = MagicMock()
    dead.containers.run.side_effect = SSHException("SSH session not active")
    dead.close.side_effect = RuntimeError("transport already torn down")
    fresh = MagicMock()

    disp = TranscodeDispatcher(_settings(), _db_factory(db), dead, WSHub(), docker_client_factory=lambda: fresh)

    spawned = await disp.spawn_pending(db)

    assert spawned == 1
    assert disp._docker is fresh
    dead.close.assert_called_once()
    fresh.containers.run.assert_called_once()


# ---- job log of a task failed by the dispatcher or the sweep ---------------


def _with_job_and_track(db: FakeSession) -> FakeSession:
    db.rows["jobs"] = [
        Job(
            id="job_01JZXR7K3M5Q8N4VWA00000001",
            drive_id="drv_x",
            disc_type=DiscType.DVD,
            title="Iron Man",
            year=2008,
            status=JobStatus.RIPPED,
            metadata_json={},
        )
    ]
    db.rows["tracks"] = [
        Track(
            id="trk_1",
            job_id="job_01JZXR7K3M5Q8N4VWA00000001",
            kind=TrackKind.VIDEO_TITLE,
            index=1,
            source_ref="1",
            status=TrackStatus.DONE,
            attempts=0,
        )
    ]
    log_commits(db)
    return db


_FAILURE_ORDER = ("commit", "transcode.failed", "session.completed")


async def test_a_task_failed_before_spawn_logs_its_failure_then_the_session(job_log: LineCapture) -> None:
    db = _with_job_and_track(_app_with_one_task(TranscodeTaskStatus.QUEUED))
    disp = TranscodeDispatcher(_settings(), _db_factory(db), MagicMock(), WSHub())

    await disp._fail_queued_task(db, db.rows["transcode_tasks"][0], "no GPU can encode av1")

    assert job_log.events(*_FAILURE_ORDER) == ["commit", "transcode.failed", "session.completed"]
    (failed,) = job_log.lines(event="transcode.failed")
    assert failed["msg"] == "track 1/1 transcode failed: no GPU can encode av1"
    assert failed["job_id"] == "job_01JZXR7K3M5Q8N4VWA00000001" and failed["track_id"] == "trk_1"


async def test_a_task_failed_before_spawn_survives_a_failed_milestone_log(
    job_log: LineCapture, monkeypatch: pytest.MonkeyPatch
) -> None:
    from arm_backend import transcode_dispatcher

    async def _broken(*_args: Any) -> None:
        raise RuntimeError("log bug")

    monkeypatch.setattr(transcode_dispatcher, "announce_failed", _broken)
    db = _with_job_and_track(_app_with_one_task(TranscodeTaskStatus.QUEUED))
    disp = TranscodeDispatcher(_settings(), _db_factory(db), MagicMock(), WSHub())

    await disp._fail_queued_task(db, db.rows["transcode_tasks"][0], "no GPU can encode av1")

    assert db.rows["transcode_tasks"][0].status == TranscodeTaskStatus.FAILED
    assert job_log.events(*_FAILURE_ORDER) == ["commit", "session.completed"]
    assert job_log.lines(level="error")[-1]["msg"] == "could not log the transcode.failed milestone"


async def test_a_stale_hard_fail_logs_its_failure_then_the_session(job_log: LineCapture) -> None:
    db = _with_job_and_track(
        _app_with_one_task(
            TranscodeTaskStatus.IN_PROGRESS,
            claimed_by="dead-host",
            claim_heartbeat_at=datetime.now(UTC) - timedelta(seconds=200),
            attempts=3,
        )
    )
    disp = TranscodeDispatcher(_settings(ARM_TRANSCODE_MAX_ATTEMPTS=3), _db_factory(db), MagicMock(), WSHub())

    assert await disp.sweeps.sweep_stale_claims(db) == 1

    assert job_log.events(*_FAILURE_ORDER) == ["commit", "transcode.failed", "session.completed"]
    (failed,) = job_log.lines(event="transcode.failed")
    assert failed["msg"] == "track 1/1 transcode failed: exceeded retry limit after stale claim (attempts=3)"
    (session_done,) = job_log.lines(event="session.completed")
    assert session_done["msg"] == "transcode failed: 0/1"


async def test_a_task_failed_before_spawn_runs_both_settle_hooks(monkeypatch: pytest.MonkeyPatch) -> None:
    from arm_backend import transcode_apply, transcode_dispatcher

    calls = record_settle_hooks(monkeypatch, transcode_apply, transcode_dispatcher)
    db = _with_job_and_track(_app_with_one_task(TranscodeTaskStatus.QUEUED))
    disp = TranscodeDispatcher(_settings(), _db_factory(db), MagicMock(), WSHub())

    await disp._fail_queued_task(db, db.rows["transcode_tasks"][0], "no GPU can encode av1")

    assert_both_hooks_ran(calls, "sap_x")


async def test_a_stale_hard_fail_runs_both_settle_hooks(monkeypatch: pytest.MonkeyPatch) -> None:
    from arm_backend import transcode_apply, transcode_sweeps

    calls = record_settle_hooks(monkeypatch, transcode_apply, transcode_sweeps)
    db = _with_job_and_track(
        _app_with_one_task(
            TranscodeTaskStatus.IN_PROGRESS,
            claimed_by="dead-host",
            claim_heartbeat_at=datetime.now(UTC) - timedelta(seconds=200),
            attempts=3,
        )
    )
    disp = TranscodeDispatcher(_settings(ARM_TRANSCODE_MAX_ATTEMPTS=3), _db_factory(db), MagicMock(), WSHub())

    assert await disp.sweeps.sweep_stale_claims(db) == 1

    assert_both_hooks_ran(calls, "sap_x")


async def test_a_stale_reset_logs_no_failure(job_log: LineCapture) -> None:
    db = _with_job_and_track(
        _app_with_one_task(
            TranscodeTaskStatus.IN_PROGRESS,
            claimed_by="dead-host",
            claim_heartbeat_at=datetime.now(UTC) - timedelta(seconds=200),
            attempts=1,
        )
    )
    disp = TranscodeDispatcher(_settings(), _db_factory(db), MagicMock(), WSHub())

    assert await disp.sweeps.sweep_stale_claims(db) == 1

    assert job_log.events(*_FAILURE_ORDER) == ["commit"]


async def test_cancel_running_removes_the_tasks_partial_output(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The stopped transcoder leaves `<out>.arm-inprogress` behind; once the row is gone nothing else would."""
    db = _app_with_one_task(
        TranscodeTaskStatus.IN_PROGRESS, claimed_by="host", attempts=1, output_path="Movie (2020)/Movie.mkv"
    )
    partial = tmp_path / "Movie (2020)" / "Movie.mkv.arm-inprogress"
    partial.parent.mkdir()
    partial.write_text("half")
    docker = MagicMock()
    docker.containers.list.return_value = []
    import arm_backend.transcode_dispatcher as dispatcher_mod

    async def _fast_sleep(_t: float) -> None:
        return None

    monkeypatch.setattr(dispatcher_mod.asyncio, "sleep", _fast_sleep)
    disp = TranscodeDispatcher(_settings(MEDIA_ROOT=str(tmp_path)), _db_factory(db), docker, WSHub())
    await disp.cancel_running("txt_1")

    assert db.rows["transcode_tasks"] == []
    assert not partial.exists()
