"""Unit coverage for the backend entrypoint's helpers — _run_migrations,
docker_factory.build_docker_client (both branches), and main() — without
booting the app (the lifespan itself is exercised by the e2e harness).
"""

from __future__ import annotations

import logging
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import uvicorn
from arm_backend import docker_factory, gpu_inventory, thediscdb_schedule
from arm_backend import main as main_mod
from arm_backend.ripper_manager import ReconcileSummary, RipperManager
from arm_backend.system_diagnostics import system_roots
from arm_common import Config, configure_service_logging


def test_run_migrations_invokes_alembic(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[dict[str, object]] = []

    def _fake_run(cmd: list[str], **kw: object) -> None:
        calls.append({"cmd": cmd, "kw": kw})

    monkeypatch.setattr(main_mod.subprocess, "run", _fake_run)
    main_mod._run_migrations()
    assert calls[0]["cmd"] == ["alembic", "upgrade", "head"]
    assert calls[0]["kw"]["check"] is True


def test_run_migrations_propagates_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    def _boom(*_a: object, **_k: object) -> None:
        raise subprocess.CalledProcessError(1, "alembic")

    monkeypatch.setattr(main_mod.subprocess, "run", _boom)
    with pytest.raises(subprocess.CalledProcessError):
        main_mod._run_migrations()


def test_build_docker_client_returns_client(monkeypatch: pytest.MonkeyPatch) -> None:
    sentinel = object()
    fake_docker = type("D", (), {"from_env": staticmethod(lambda: sentinel)})
    monkeypatch.setitem(__import__("sys").modules, "docker", fake_docker)
    assert docker_factory.build_docker_client() is sentinel


def test_build_docker_client_returns_none_on_error(monkeypatch: pytest.MonkeyPatch) -> None:
    def _raise() -> object:
        raise RuntimeError("no socket")

    fake_docker = type("D", (), {"from_env": staticmethod(_raise)})
    monkeypatch.setitem(__import__("sys").modules, "docker", fake_docker)
    assert docker_factory.build_docker_client() is None


def test_build_docker_client_remote_uses_base_url(monkeypatch: pytest.MonkeyPatch) -> None:
    sentinel = object()
    captured: dict[str, str] = {}

    def _docker_client(*, base_url: str) -> object:
        captured["base_url"] = base_url
        return sentinel

    fake_docker = type("D", (), {"DockerClient": staticmethod(_docker_client)})
    monkeypatch.setitem(__import__("sys").modules, "docker", fake_docker)
    assert docker_factory.build_docker_client("ssh://sam@transcoder-server") is sentinel
    assert captured["base_url"] == "ssh://sam@transcoder-server"


def test_build_docker_client_default_purpose_is_transcode_dispatcher(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def _raise() -> object:
        raise RuntimeError("no socket")

    fake_docker = type("D", (), {"from_env": staticmethod(_raise)})
    monkeypatch.setitem(__import__("sys").modules, "docker", fake_docker)
    with caplog.at_level("WARNING", logger="arm_backend"):
        assert docker_factory.build_docker_client() is None
    assert "transcode dispatcher disabled" in caplog.text


def test_build_docker_client_purpose_is_used_in_the_warning(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """The warning names whichever docker-backed feature failed to
    build a client, not always "transcode dispatcher"."""

    def _raise() -> object:
        raise RuntimeError("no socket")

    fake_docker = type("D", (), {"from_env": staticmethod(_raise)})
    monkeypatch.setitem(__import__("sys").modules, "docker", fake_docker)
    with caplog.at_level("WARNING", logger="arm_backend"):
        assert docker_factory.build_docker_client(purpose="ripper manager") is None
    assert "ripper manager disabled" in caplog.text
    assert "transcode dispatcher" not in caplog.text


def test_main_invokes_uvicorn(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, object] = {}

    def _fake_uvicorn_run(app: str, **kw: object) -> None:
        captured["app"] = app
        captured.update(kw)

    monkeypatch.setattr(main_mod.uvicorn, "run", _fake_uvicorn_run)
    main_mod.main()
    assert captured["app"] == "arm_backend.main:app"
    assert "host" in captured and "port" in captured


def test_uvicorn_uses_the_root_handlers(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, object] = {}
    monkeypatch.setattr(main_mod.uvicorn, "run", lambda app, **kw: captured.update(kw))
    main_mod.main()
    assert captured["log_config"] is None
    assert "log_level" not in captured


def test_uvicorn_keeps_the_quiet_access_and_connection_loggers(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Request lines (uvicorn.access) and WebSocket open/close lines (uvicorn.error) stay below info."""
    configure_service_logging("arm-backend", log_dir=str(tmp_path), level="info")

    def _build_config(app: str, **kw: Any) -> None:
        uvicorn.Config(app, **kw).configure_logging()

    monkeypatch.setattr(main_mod.uvicorn, "run", _build_config)
    main_mod.main()
    assert logging.getLogger("uvicorn.access").level == logging.WARNING
    assert logging.getLogger("uvicorn.error").level == logging.WARNING


# --- refresh_gpu_inventory (both populated + empty branches) ----------------


class _SessionCtx:
    def __init__(self, db: object) -> None:
        self._db = db

    async def __aenter__(self) -> object:
        return self._db

    async def __aexit__(self, *_exc: object) -> bool:
        return False


class _Hub:
    def __init__(self) -> None:
        self.events: list[str] = []

    async def emit(self, *, topic: str, event_type: str, payload: object, session: object) -> None:
        self.events.append(event_type)


async def test_refresh_gpu_inventory_populates(monkeypatch: pytest.MonkeyPatch) -> None:
    from arm_backend.gpu_probe import ProbedGpu
    from arm_common.enums import GpuVendor
    from tests._fakes import FakeSession

    db = FakeSession()
    monkeypatch.setattr(gpu_inventory, "SessionLocal", lambda: _SessionCtx(db))
    monkeypatch.setattr(
        gpu_inventory,
        "load_configured_gpus",
        lambda _raw: [ProbedGpu(vendor=GpuVendor.QSV, device_path="/dev/dri/renderD128", encoder_kinds=["h264"])],
    )
    hub = _Hub()
    await gpu_inventory.refresh_gpu_inventory(hub)
    added = [r for r in db.added if type(r).__name__ == "Gpu"]
    assert len(added) == 1
    # The descriptor's encoder_kinds are hints only: a seeded row is unprobed
    # and claims nothing until the backend's own device probe verifies it.
    assert added[0].encoder_kinds == []
    assert added[0].probed_at is None
    assert hub.events == []  # GPU present → no hw_unavailable


async def test_refresh_gpu_inventory_empty_emits_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    from tests._fakes import FakeSession

    db = FakeSession()
    monkeypatch.setattr(gpu_inventory, "SessionLocal", lambda: _SessionCtx(db))
    monkeypatch.setattr(gpu_inventory, "load_configured_gpus", lambda _raw: [])
    hub = _Hub()
    await gpu_inventory.refresh_gpu_inventory(hub)
    assert hub.events == ["transcode.hw_unavailable"]


async def test_refresh_gpu_inventory_respects_existing_rows(monkeypatch: pytest.MonkeyPatch) -> None:
    """DB-authoritative: an already-populated gpus table is left untouched
    and ARM_GPUS is not even parsed (operator edits must survive restarts)."""
    from arm_common import Gpu
    from arm_common.enums import GpuVendor
    from tests._fakes import FakeSession

    db = FakeSession()
    db.rows["gpus"] = [Gpu(vendor=GpuVendor.NVENC, device_path="nvidia://0", encoder_kinds=["h265"], enabled=False)]
    monkeypatch.setattr(gpu_inventory, "SessionLocal", lambda: _SessionCtx(db))

    def _boom(_raw: object) -> list:
        raise AssertionError("ARM_GPUS must not be consulted when rows exist")

    monkeypatch.setattr(gpu_inventory, "load_configured_gpus", _boom)
    hub = _Hub()
    await gpu_inventory.refresh_gpu_inventory(hub)
    assert [r for r in db.added if type(r).__name__ == "Gpu"] == []
    assert db.rows["gpus"][0].enabled is False  # operator switch untouched
    assert hub.events == []


async def test_thediscdb_refresh_loop_persists_refreshed_at(monkeypatch: pytest.MonkeyPatch, tmp_path: object) -> None:
    """With the feature enabled and no local index, the loop refreshes once,
    stamps thediscdb_refreshed_at on the singleton Config, commits, then
    parks on its daily sleep."""
    import asyncio
    from pathlib import Path

    from arm_backend.constants import CONFIG_SINGLETON_ID
    from arm_backend.identity.sources import thediscdb_refresh
    from arm_backend.identity.sources import thediscdb_snapshot as snap
    from arm_common import Config, RetentionPolicy
    from fastapi import FastAPI
    from tests._fakes import FakeSession

    cfg = Config(
        id=CONFIG_SINGLETON_ID,
        auto_transcode_on_idle=False,
        auto_rip_on_insert=True,
        block_on_miss=True,
        community_keydb_enabled=True,
        makemkv_sdf_enabled=True,
        hold_for_review=False,
        ripping_paused=False,
        thediscdb_enabled=True,
        thediscdb_refresh_days=7,
        thediscdb_refreshed_at=None,
        manual_wait_seconds=60,
        default_retention_policy=RetentionPolicy.PRUNE_AFTER_SESSION,
    )
    db = FakeSession()
    db.rows["config"] = [cfg]
    monkeypatch.setattr(thediscdb_schedule, "SessionLocal", lambda: _SessionCtx(db))
    monkeypatch.setattr(thediscdb_schedule.settings, "ARM_THEDISCDB_PATH", str(tmp_path))

    calls: list[tuple[object, Path]] = []

    async def _fake_refresh(http: object, path: Path) -> int:
        calls.append((http, path))
        return 3

    monkeypatch.setattr(thediscdb_refresh, "refresh", _fake_refresh)

    real_sleep = asyncio.sleep

    async def _sleep(delay: float, *a: object, **k: object) -> None:
        if delay >= 24 * 3600:  # the loop's daily park: end the test here
            raise asyncio.CancelledError
        await real_sleep(delay, *a, **k)

    monkeypatch.setattr(asyncio, "sleep", _sleep)

    app = FastAPI()
    app.state.http = object()
    app.state.thediscdb = snap.SnapshotStore(Path(str(tmp_path)))  # no index on disk → stale

    with pytest.raises(asyncio.CancelledError):
        await thediscdb_schedule.thediscdb_refresh_loop(app)

    assert calls == [(app.state.http, Path(str(tmp_path)))]
    assert cfg.thediscdb_refreshed_at is not None
    assert cfg in db.added


async def test_thediscdb_refresh_loop_skips_when_disabled(monkeypatch: pytest.MonkeyPatch, tmp_path: object) -> None:
    """With the feature disabled the loop skips the refresh and parks on its
    daily sleep."""
    import asyncio
    from pathlib import Path

    from arm_backend.constants import CONFIG_SINGLETON_ID
    from arm_backend.identity.sources import thediscdb_refresh
    from arm_backend.identity.sources import thediscdb_snapshot as snap
    from arm_common import Config, RetentionPolicy
    from fastapi import FastAPI
    from tests._fakes import FakeSession

    cfg = Config(
        id=CONFIG_SINGLETON_ID,
        auto_transcode_on_idle=False,
        auto_rip_on_insert=True,
        block_on_miss=True,
        community_keydb_enabled=True,
        makemkv_sdf_enabled=True,
        hold_for_review=False,
        ripping_paused=False,
        thediscdb_enabled=False,
        thediscdb_refresh_days=7,
        thediscdb_refreshed_at=None,
        manual_wait_seconds=60,
        default_retention_policy=RetentionPolicy.PRUNE_AFTER_SESSION,
    )
    db = FakeSession()
    db.rows["config"] = [cfg]
    monkeypatch.setattr(thediscdb_schedule, "SessionLocal", lambda: _SessionCtx(db))
    monkeypatch.setattr(thediscdb_schedule.settings, "ARM_THEDISCDB_PATH", str(tmp_path))

    calls: list[tuple[object, Path]] = []

    async def _fake_refresh(http: object, path: Path) -> int:
        calls.append((http, path))
        return 3

    monkeypatch.setattr(thediscdb_refresh, "refresh", _fake_refresh)

    real_sleep = asyncio.sleep

    async def _sleep(delay: float, *a: object, **k: object) -> None:
        if delay >= 24 * 3600:  # the loop's daily park: end the test here
            raise asyncio.CancelledError
        await real_sleep(delay, *a, **k)

    monkeypatch.setattr(asyncio, "sleep", _sleep)

    app = FastAPI()
    app.state.http = object()
    app.state.thediscdb = snap.SnapshotStore(Path(str(tmp_path)))

    with pytest.raises(asyncio.CancelledError):
        await thediscdb_schedule.thediscdb_refresh_loop(app)

    assert calls == []
    assert cfg.thediscdb_refreshed_at is None
    assert cfg not in db.added


async def test_thediscdb_refresh_loop_skips_a_fresh_index(monkeypatch: pytest.MonkeyPatch, tmp_path: object) -> None:
    """An enabled feature with an index on disk refreshed an hour ago is not
    stale, so the loop just sleeps."""
    import asyncio
    import types
    from datetime import UTC, datetime, timedelta

    from arm_backend.constants import CONFIG_SINGLETON_ID
    from arm_backend.identity.sources import thediscdb_refresh
    from arm_common import Config, RetentionPolicy
    from fastapi import FastAPI
    from tests._fakes import FakeSession

    refreshed_at = datetime.now(UTC) - timedelta(hours=1)
    cfg = Config(
        id=CONFIG_SINGLETON_ID,
        auto_transcode_on_idle=False,
        auto_rip_on_insert=True,
        block_on_miss=True,
        community_keydb_enabled=True,
        makemkv_sdf_enabled=True,
        hold_for_review=False,
        ripping_paused=False,
        thediscdb_enabled=True,
        thediscdb_refresh_days=7,
        thediscdb_refreshed_at=refreshed_at,
        manual_wait_seconds=60,
        default_retention_policy=RetentionPolicy.PRUNE_AFTER_SESSION,
    )
    db = FakeSession()
    db.rows["config"] = [cfg]
    monkeypatch.setattr(thediscdb_schedule, "SessionLocal", lambda: _SessionCtx(db))
    monkeypatch.setattr(thediscdb_schedule.settings, "ARM_THEDISCDB_PATH", str(tmp_path))

    calls: list[tuple[object, Path]] = []

    async def _fake_refresh(http: object, path: Path) -> int:
        calls.append((http, path))
        return 3

    monkeypatch.setattr(thediscdb_refresh, "refresh", _fake_refresh)

    real_sleep = asyncio.sleep

    async def _sleep(delay: float, *a: object, **k: object) -> None:
        if delay >= 24 * 3600:  # the loop's daily park: end the test here
            raise asyncio.CancelledError
        await real_sleep(delay, *a, **k)

    monkeypatch.setattr(asyncio, "sleep", _sleep)

    app = FastAPI()
    app.state.http = object()
    app.state.thediscdb = types.SimpleNamespace(exists=lambda: True)

    with pytest.raises(asyncio.CancelledError):
        await thediscdb_schedule.thediscdb_refresh_loop(app)

    assert calls == []
    assert cfg.thediscdb_refreshed_at == refreshed_at
    assert cfg not in db.added


async def test_thediscdb_refresh_loop_survives_an_error(monkeypatch: pytest.MonkeyPatch, caplog) -> None:
    """A failing pass is logged and the loop sleeps until the next one. Pinned
    here because the e2e boot only reaches this line when its refresh happens
    to fail (no network), which made coverage environment-dependent."""
    import asyncio

    def _broken_session() -> object:
        raise RuntimeError("db down")

    async def _stop(_seconds: float) -> None:
        raise asyncio.CancelledError

    monkeypatch.setattr(thediscdb_schedule, "SessionLocal", _broken_session)
    monkeypatch.setattr(thediscdb_schedule.asyncio, "sleep", _stop)
    with pytest.raises(asyncio.CancelledError):
        await thediscdb_schedule.thediscdb_refresh_loop(object())  # type: ignore[arg-type]
    assert "thediscdb: refresh loop error: db down" in caplog.text


def test_ensure_roots_never_raises(tmp_path, caplog) -> None:
    """A root that cannot be created (here: under a regular file) is logged,
    not raised, so a broken mount never crash-loops the API."""
    from arm_backend.utils import ensure_roots

    blocker = tmp_path / "file"
    blocker.write_text("")
    ensure_roots({"media": str(blocker / "media"), "raw": str(tmp_path / "raw")})
    assert (tmp_path / "raw").is_dir()
    assert "cannot create media" in caplog.text


# --- _startup_sweep ---------------------------------------------------------


async def test_startup_sweep_logs_the_count_when_rows_were_touched(caplog) -> None:
    async def _sweep() -> int:
        return 3

    with caplog.at_level("INFO", logger="arm_backend"):
        await main_mod._startup_sweep(_sweep, "swept %d rows", "sweep failed: %s")
    assert [(r.levelname, r.getMessage()) for r in caplog.records if r.name == "arm_backend"] == [
        ("INFO", "swept 3 rows")
    ]


async def test_startup_sweep_logs_nothing_when_no_rows_were_touched(caplog) -> None:
    async def _sweep() -> int:
        return 0

    with caplog.at_level("INFO", logger="arm_backend"):
        await main_mod._startup_sweep(_sweep, "swept %d rows", "sweep failed: %s")
    assert [r for r in caplog.records if r.name == "arm_backend"] == []


async def test_startup_sweep_swallows_a_failure_and_logs_it(caplog) -> None:
    async def _sweep() -> int:
        raise RuntimeError("boom")

    with caplog.at_level("INFO", logger="arm_backend"):
        await main_mod._startup_sweep(_sweep, "swept %d rows", "sweep failed: %s")
    records = [r for r in caplog.records if r.name == "arm_backend"]
    assert [(r.levelname, r.getMessage()) for r in records] == [("ERROR", "sweep failed: boom")]


# --- ripper manager startup and the crash sweep it feeds ---------------------

_CONTAINER_STARTED = datetime(2026, 11, 27, 8, 0, tzinfo=UTC)


def _ripper_services() -> main_mod._BackendServices:
    return main_mod._BackendServices(SimpleNamespace(state=SimpleNamespace(ws_hub=object())))  # type: ignore[arg-type]


def _local_docker(monkeypatch: pytest.MonkeyPatch, *, host_paths_set: bool = True) -> None:
    """A local docker client, the given host-path state, and a watchdog that
    returns at once."""

    async def _watchdog(*_a: object) -> None:
        return None

    monkeypatch.setattr(main_mod, "build_docker_client", lambda **_k: object())
    monkeypatch.setattr(RipperManager, "host_paths_set", lambda _self: host_paths_set)
    monkeypatch.setattr(main_mod, "run_virtual_drive_watchdog", _watchdog)


def _reconcile_returning(summary: ReconcileSummary, seen: list[object]) -> Any:
    async def _reconcile(manager: object, _factory: object, *, hub: object) -> ReconcileSummary:
        seen.append(manager)
        return summary

    return _reconcile


async def test_start_ripper_manager_returns_the_adopted_rippers_start_times(monkeypatch: pytest.MonkeyPatch) -> None:
    _local_docker(monkeypatch)
    seen: list[object] = []
    summary = ReconcileSummary(adopted={"drv_a": _CONTAINER_STARTED}, restarted=["drv_b"])
    monkeypatch.setattr(main_mod, "reconcile_enrolled_rippers", _reconcile_returning(summary, seen))
    services = _ripper_services()

    adopted = await services._start_ripper_manager()

    assert adopted == {"drv_a": _CONTAINER_STARTED}
    manager = services._app.state.ripper_manager
    assert isinstance(manager, RipperManager) and seen == [manager]
    assert services._iso_watchdog_task is not None
    await services._stop_iso_watchdog()
    assert services._iso_watchdog_task.done()


async def test_start_ripper_manager_returns_nothing_when_the_reconcile_raises(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    _local_docker(monkeypatch)

    async def _boom(*_a: object, **_k: object) -> ReconcileSummary:
        raise RuntimeError("db down")

    monkeypatch.setattr(main_mod, "reconcile_enrolled_rippers", _boom)
    services = _ripper_services()

    with caplog.at_level("ERROR", logger="arm_backend"):
        adopted = await services._start_ripper_manager()

    assert adopted == {}
    assert "startup ripper reconcile failed: db down" in caplog.text
    assert services._iso_watchdog_task is not None
    await services._stop_iso_watchdog()


async def test_start_ripper_manager_skips_the_reconcile_without_host_paths(monkeypatch: pytest.MonkeyPatch) -> None:
    _local_docker(monkeypatch, host_paths_set=False)
    seen: list[object] = []
    monkeypatch.setattr(
        main_mod, "reconcile_enrolled_rippers", _reconcile_returning(ReconcileSummary(adopted={"drv_a": None}), seen)
    )
    services = _ripper_services()

    assert await services._start_ripper_manager() == {}
    assert seen == []
    assert isinstance(services._app.state.ripper_manager, RipperManager)
    assert services._iso_watchdog_task is None


async def test_start_ripper_manager_without_docker_has_no_manager(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(main_mod, "build_docker_client", lambda **_k: None)
    services = _ripper_services()

    assert await services._start_ripper_manager() == {}
    assert services._app.state.ripper_manager is None
    await services._stop_iso_watchdog()  # nothing to stop
    assert services._iso_watchdog_task is None


def _stub_boot_except_ripper_and_crash_sweep(
    monkeypatch: pytest.MonkeyPatch, services: main_mod._BackendServices
) -> None:
    """Every `start` step but the ripper manager and the crash sweep becomes a no-op."""

    async def _async_zero(*_a: object, **_k: object) -> int:
        return 0

    def _noop(*_a: object, **_k: object) -> None:
        return None

    runner = SimpleNamespace(shutdown=_async_zero)
    dispatcher = SimpleNamespace(sweeps=SimpleNamespace(sweep_arm_inprogress=_async_zero))

    def _attach() -> None:
        services._app.state.episode_stage = SimpleNamespace(sweep_startup=_async_zero, shutdown=_async_zero)
        services._app.state.dispatcher = SimpleNamespace(aclose=_async_zero)
        services._app.state.ws_hub = object()

    for name in ("_run_migrations", "ensure_roots", "default_roots"):
        monkeypatch.setattr(main_mod, name, _noop)
    for name in (
        "_run_seeders",
        "_load_signing_key",
        "refresh_gpu_inventory",
        "_sweep_orphaned_applications",
        "_redrain_parked_applications",
    ):
        monkeypatch.setattr(main_mod, name, _async_zero)
    monkeypatch.setattr(main_mod.image_cache, "startup_scan", _noop)
    monkeypatch.setattr(services, "_attach_request_services", _attach)
    for name in (
        "_start_thediscdb",
        "_start_release_check",
        "_start_transcode_dispatcher",
        "_start_stager",
        "_start_notifications",
        "_start_log_tailer",
        "_start_drive_scanner",
    ):
        monkeypatch.setattr(services, name, _noop)
    monkeypatch.setattr(services, "_start_disk_refresher", _async_zero)
    monkeypatch.setattr(services, "_load_handbrake_schema_store", _async_zero)
    monkeypatch.setattr(services, "_build_transcode_dispatcher", lambda: dispatcher)
    monkeypatch.setattr(services, "_start_gpu_probe_runner", lambda: runner)
    monkeypatch.setattr(services, "_start_handbrake_schema_runner", lambda: runner)


async def test_start_reconciles_the_rippers_before_the_crash_sweep_and_hands_it_the_adopted_rippers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    services = main_mod._BackendServices(SimpleNamespace(state=SimpleNamespace()))  # type: ignore[arg-type]
    _stub_boot_except_ripper_and_crash_sweep(monkeypatch, services)
    adopted = {"drv_a": _CONTAINER_STARTED}
    events: list[object] = []

    async def _start_ripper_manager() -> dict[str, datetime | None]:
        events.append("ripper reconcile")
        return adopted

    async def _crash_sweep(factory: object, adopted_rippers: object) -> int:
        events.append(("crash sweep", factory, adopted_rippers))
        return 0

    monkeypatch.setattr(services, "_start_ripper_manager", _start_ripper_manager)
    monkeypatch.setattr(main_mod, "sweep_in_flight_jobs", _crash_sweep)

    await services.start()

    assert events == ["ripper reconcile", ("crash sweep", main_mod.SessionLocal, adopted)]


async def test_dispatcher_and_episode_runner_share_one_handler_per_service() -> None:
    from arm_backend.external_http import SERVICE_POLICIES

    app = SimpleNamespace(state=SimpleNamespace())
    main_mod._BackendServices(app)._attach_request_services()  # type: ignore[arg-type]
    try:
        services = app.state.external_http
        assert set(services) == set(SERVICE_POLICIES)
        assert app.state.episode_stage._services is services
        assert app.state.dispatcher.sources["tmdb"]._service is services["tmdb"]
        assert app.state.dispatcher.sources["musicbrainz"]._service is services["musicbrainz"]
        # One TVDB session holder feeds both the title-search source and the
        # episode provider, so the two share a login.
        sessions = app.state.tvdb_sessions
        assert app.state.dispatcher.sources["tvdb"]._sessions is sessions
        runner_tvdb = next(
            p
            for p in app.state.episode_stage._providers_for(Config(id=1, tvdb_api_key="k"))
            if p.source_id == "episodes_tvdb"
        )
        assert runner_tvdb._session is sessions.for_key("k")
    finally:
        await app.state.http.aclose()


async def test_start_runs_the_disk_refresher_before_the_transcode_dispatcher(monkeypatch: pytest.MonkeyPatch) -> None:
    """The statvfs helper must be spawned before staging writes can hold open NFS files."""
    services = main_mod._BackendServices(SimpleNamespace(state=SimpleNamespace()))  # type: ignore[arg-type]
    _stub_boot_except_ripper_and_crash_sweep(monkeypatch, services)
    events: list[str] = []

    async def _no_rippers() -> dict[str, datetime | None]:
        return {}

    async def _start_disk_refresher() -> None:
        events.append("disk refresher")

    async def _no_crash_sweep(*_a: object) -> int:
        return 0

    monkeypatch.setattr(services, "_start_ripper_manager", _no_rippers)
    monkeypatch.setattr(main_mod, "sweep_in_flight_jobs", _no_crash_sweep)
    monkeypatch.setattr(services, "_start_disk_refresher", _start_disk_refresher)
    monkeypatch.setattr(services, "_start_transcode_dispatcher", lambda: events.append("transcode dispatcher"))

    await services.start()

    assert events == ["disk refresher", "transcode dispatcher"]


class _RecordingRefresher:
    """Stands in for DiskRefresher: records the paths it was given, runs nothing."""

    paths: list[str] = []

    def __init__(self, paths: list[str]) -> None:
        _RecordingRefresher.paths = paths

    async def start(self) -> None:
        return None

    async def run(self) -> None:
        return None


@pytest.mark.parametrize(
    "state",
    [
        pytest.param(SimpleNamespace(), id="settings roots"),
        pytest.param(SimpleNamespace(system_paths={"MEDIA_ROOT": "/m", "EXTRA_ROOT": "/x"}), id="injected roots"),
    ],
)
async def test_disk_refresher_probes_exactly_the_roots_the_stats_show(
    monkeypatch: pytest.MonkeyPatch, state: SimpleNamespace
) -> None:
    """One root list: a root the stats show is probed, and nothing else is."""
    app = SimpleNamespace(state=state)
    services = main_mod._BackendServices(app)  # type: ignore[arg-type]
    monkeypatch.setattr(main_mod, "DiskRefresher", _RecordingRefresher)

    await services._start_disk_refresher()
    await services._disk_refresher_task

    assert _RecordingRefresher.paths == list(system_roots(app).values())  # type: ignore[arg-type]


# --- boot redrain of parked applications (#673) ------------------------------


async def test_start_redrains_parked_applications_once_after_the_gpu_probe_runner_starts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A rip parked for a GPU that became usable while the backend was down
    is redrained at boot, after the probe runner has marked never-probed rows
    as awaiting their boot probe."""
    services = main_mod._BackendServices(SimpleNamespace(state=SimpleNamespace()))  # type: ignore[arg-type]
    _stub_boot_except_ripper_and_crash_sweep(monkeypatch, services)
    events: list[object] = []

    async def _start_ripper_manager() -> dict[str, datetime | None]:
        return {}

    async def _crash_sweep(*_a: object) -> int:
        return 0

    runner = SimpleNamespace(shutdown=lambda *_a: None)

    def _start_gpu_probe_runner() -> object:
        events.append("gpu probe runner")
        return runner

    async def _redrain(hub: object) -> int:
        events.append(("redrain", hub))
        return 0

    monkeypatch.setattr(services, "_start_ripper_manager", _start_ripper_manager)
    monkeypatch.setattr(main_mod, "sweep_in_flight_jobs", _crash_sweep)
    monkeypatch.setattr(services, "_start_gpu_probe_runner", _start_gpu_probe_runner)
    monkeypatch.setattr(main_mod, "_redrain_parked_applications", _redrain)

    await services.start()

    assert events == ["gpu probe runner", ("redrain", services._app.state.ws_hub)]


async def test_boot_redrain_runs_on_its_own_session(monkeypatch: pytest.MonkeyPatch) -> None:
    db = object()
    hub = object()
    calls: list[tuple[object, object, str]] = []

    async def _redrain(session: object, ws_hub: object, *, trigger: str) -> int:
        calls.append((session, ws_hub, trigger))
        return 2

    monkeypatch.setattr(main_mod, "SessionLocal", lambda: _SessionCtx(db))
    monkeypatch.setattr(main_mod, "redrain_parked_applications", _redrain)

    assert await main_mod._redrain_parked_applications(hub) == 2  # type: ignore[arg-type]
    assert calls == [(db, hub, "backend startup")]
