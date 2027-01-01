import asyncio
import contextlib
import logging
import subprocess
from functools import partial
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path

import httpx
import uvicorn
from fastapi import FastAPI
from sqlmodel import col, select

from arm_backend.auth import declare_guest_reads
from arm_backend.config import effective_transcode_capable, settings
from arm_backend.crash_recovery import sweep_in_flight_jobs
from arm_backend.db import SessionLocal, StagerSessionLocal
from arm_backend.external_http import build_service_http
from arm_backend.metadata.sources import build_online_sources
from arm_backend.metadata.tvdb_session import TvdbSessions
from arm_backend.gpu_inventory import refresh_gpu_inventory
from arm_backend.gpu_probe_runner import GpuProbeRunner
from arm_backend.handbrake_schema_runner import HandbrakeSchemaRunner
from arm_backend.handbrake_schema_store import SchemaStore
from arm_backend.identity.stage_runner import EpisodeStageRunner, build_providers
from arm_backend import image_cache
from arm_backend.disk_refresh import DiskRefresher
from arm_backend.docker_factory import build_docker_client
from arm_backend.drive_scanner import DriveScanner
from arm_backend.log_tailer import LogTailer
from arm_backend.metadata import MetadataDispatcher
from arm_backend.notification_dispatcher import MessageDispatcher
from arm_backend.notifications.apprise_listener import AppriseListener
from arm_backend.notifications.apprise_notifier import RealAppriseNotifier
from arm_backend.notifications.bash_listener import BashListener
from arm_backend.notifications.inbox_listener import InboxListener
from arm_backend.virtual_drive_lifecycle import run_virtual_drive_watchdog
from arm_backend import release_check
from arm_backend.ripper_manager import RipperManager
from arm_backend.ripper_reconcile import adopted_ripper_starts, reconcile_enrolled_rippers
from arm_backend.routers import (
    gpus as gpus_router,
    encoders as encoders_router,
    handbrake_schema as handbrake_schema_router,
    auth,
    config as config_router,
    diagnostics,
    drives,
    files as files_router,
    health,
    identity as identity_router,
    images as images_router,
    iso as iso_router,
    jobs,
    logs as logs_router,
    metadata as metadata_router,
    naming as naming_router,
    notifications as notifications_router,
    rip_presets,
    ripper,
    session_routes,
    sessions,
    settings as settings_router,
    setup as setup_router,
    system as system_router,
    themes as themes_router,
    transcode_presets,
    transcoder,
    transcodes,
    users as users_router,
)
from arm_backend.constants import CONFIG_SINGLETON_ID
from arm_backend.seeders import run_seeders
from arm_backend.session_drain import redrain_parked_applications
from arm_backend.system_diagnostics import system_roots
from arm_backend.thediscdb_schedule import thediscdb_refresh_loop
from arm_backend.stager import TrackStager, set_active_stager, sweep_track_stages
from arm_backend.transcode_dispatcher import TranscodeDispatcher, set_active_dispatcher
from arm_backend.transcode_log_ingest import IngestCursor
from arm_backend.utils import ensure_roots, default_roots
from arm_backend.ws import WSHub
from arm_backend.ws.router import router as ws_router
from arm_common import Config, ExternalService, configure_service_logging

configure_service_logging("arm-backend", level=settings.ARM_LOG_LEVEL)
logger = logging.getLogger("arm_backend")


# Covers the copy stopping at a chunk boundary; the compose stop_grace_period must outlast it.
STAGER_STOP_TIMEOUT_SECONDS = 20.0


def _run_migrations() -> None:
    backend_dir = Path(__file__).resolve().parent.parent
    logger.info("running alembic upgrade head")
    subprocess.run(
        ["alembic", "upgrade", "head"],
        cwd=str(backend_dir),
        check=True,
    )
    logger.info("migrations applied")


async def _run_seeders() -> None:
    logger.info("running first-boot seeders")
    async with SessionLocal() as session:
        await run_seeders(session)
    logger.info("seeders complete")


async def _startup_sweep(sweep: Callable[[], Awaitable[int]], done: str, failed: str) -> None:
    """Run one boot sweep and log how many rows it touched; a failure is
    logged and never stops startup."""
    try:
        count = await sweep()
        if count:
            logger.info(done, count)
    except Exception as exc:
        logger.exception(failed, exc)


async def _sweep_orphaned_applications(dispatcher: TranscodeDispatcher) -> int:
    """Reconcile session applications a crash left orphaned, on a session of
    their own; returns how many."""
    async with SessionLocal() as db:
        orphaned = await dispatcher.sweeps.sweep_orphaned_applications(db)
        await db.commit()
    return orphaned


async def _sweep_track_stages() -> int:
    """Reconcile stage rows with the disk after a restart, on a session of its own; returns how many it touched."""
    async with SessionLocal() as db:
        touched = await sweep_track_stages(db, settings)
        await db.commit()
    return touched


async def _redrain_parked_applications(hub: WSHub) -> int:
    """Redrain applications parked before this boot (a GPU may have become
    usable, or transcoding been switched on, while the backend was down), on
    a session of their own; returns how many jobs were listed."""
    async with SessionLocal() as db:
        return await redrain_parked_applications(db, hub, trigger="backend startup")


async def _load_signing_key() -> bytes:
    """Read the session signing key the first-boot seeders stored on the
    config row."""
    async with SessionLocal() as session:
        cfg = (await session.execute(select(Config).where(col(Config.id) == CONFIG_SINGLETON_ID))).scalar_one()
        # Defensive only: _run_seeders always populates this.
        if cfg.session_signing_key is None:  # pragma: no cover
            raise RuntimeError("session_signing_key missing — seeders should have populated it")
        return cfg.session_signing_key


class _BackendServices:
    """The backend's long-running services: `start` brings them up in boot
    order and `stop` runs their shutdown steps in order."""

    _thediscdb_refresh_task: asyncio.Task[None]
    _release_check_task: asyncio.Task[None]
    _dispatcher_task: asyncio.Task[None]
    _stager_task: asyncio.Task[None]
    _iso_watchdog_task: asyncio.Task[None] | None
    _notification_task: asyncio.Task[None]
    _log_tailer_task: asyncio.Task[None]
    _drive_scanner_task: asyncio.Task[None]
    _disk_refresher_task: asyncio.Task[None]
    _transcode_dispatcher: TranscodeDispatcher
    _notification_dispatcher: MessageDispatcher
    _log_tailer: LogTailer
    _drive_scanner: DriveScanner
    _disk_refresher: DiskRefresher
    _shutdown_steps: list[tuple[str, Callable[[], Awaitable[None]]]]

    def __init__(self, app: FastAPI) -> None:
        self._app = app
        self._stager: TrackStager | None = None

    async def start(self) -> None:
        _run_migrations()
        await _run_seeders()
        # Rebuild the image-proxy disk-cache index from disk (LRU/TTL). Sync, fast,
        # no DB — safe to run before the session/dispatchers come up.
        image_cache.startup_scan()
        self._app.state.signing_key = await _load_signing_key()
        # Silently create any missing data root (never chown, never raise —
        # the entrypoint's writability guard owns the fatal cases). Diagnostics
        # re-ensures on every read.
        ensure_roots(default_roots())
        self._attach_request_services()

        self._start_thediscdb()

        self._start_release_check()

        # GPU inventory — seed the gpus table from ARM_GPUS only when empty
        # (DB-authoritative thereafter). Runs before the dispatcher starts.
        await refresh_gpu_inventory(self._app.state.ws_hub)

        # The ripper reconcile comes first: it tells which drives' ripper
        # containers are running and since when.
        adopted_rippers = await self._start_ripper_manager()

        # Reset every RIPPING job whose ripper is not still ripping it (gone, or
        # restarted after the rip began): its tracks to queued, and stamp
        # resumed_from_crash. A job whose ripper has run since before the rip
        # began is left alone. Idempotent across boots; no-op when nothing crashed.
        await _startup_sweep(
            lambda: sweep_in_flight_jobs(SessionLocal, adopted_rippers),
            "backend startup: resumed %d crashed rip(s)",
            "startup crash-recovery sweep failed: %s",
        )

        # Episode stage startup sweep (Review Focus 5): schedule the background
        # episode stage once for every TV-candidate job that never got an
        # episode-source entry (e.g. the backend restarted between identify and
        # the runner picking it up).
        await _startup_sweep(
            self._app.state.episode_stage.sweep_startup,
            "backend startup: scheduled episode stage for %d job(s)",
            "startup episode-stage sweep failed: %s",
        )

        await self._load_handbrake_schema_store()
        self._transcode_dispatcher = self._build_transcode_dispatcher()
        # One-shot sweeps run in every mode (they are DB/file-side, not
        # docker-side): a ripper-only deployment still needs orphaned
        # .arm-inprogress markers and crash-orphaned session_applications cleaned
        # up on boot.
        await _startup_sweep(
            lambda: self._transcode_dispatcher.sweeps.sweep_arm_inprogress(Path(settings.MEDIA_ROOT)),
            "backend startup: swept %d .arm-inprogress orphans",
            "startup .arm-inprogress sweep failed: %s",
        )
        await _startup_sweep(
            lambda: _sweep_orphaned_applications(self._transcode_dispatcher),
            "backend startup: reconciled %d orphaned session_application(s)",
            "startup orphaned-application sweep failed: %s",
        )
        await _startup_sweep(
            _sweep_track_stages,
            "backend startup: reconciled %d track stage item(s)",
            "startup track-stage sweep failed: %s",
        )
        # The disk refresher's statvfs helper process must be running before
        # the transcode dispatcher can start staging writes.
        await self._start_disk_refresher()
        self._start_transcode_dispatcher()
        self._start_stager()
        gpu_probe_runner = self._start_gpu_probe_runner()
        # After the probe runner marked never-probed rows as awaiting their
        # boot probe, so a pinned encoder one of them could serve queues; a
        # probe that verifies a codec later redrains again.
        await _startup_sweep(
            lambda: _redrain_parked_applications(self._app.state.ws_hub),
            "backend startup: re-drained parked session applications on %d job(s)",
            "startup re-drain of parked session applications failed: %s",
        )
        handbrake_schema_runner = self._start_handbrake_schema_runner()

        self._start_notifications()

        self._start_log_tailer()

        self._start_drive_scanner()

        self._shutdown_steps = [
            ("thediscdb refresh", self._stop_thediscdb_refresh),
            ("release check", self._stop_release_check),
            ("disk refresher", self._stop_disk_refresher),
            ("log tailer", self._stop_log_tailer),
            ("drive scanner", self._stop_drive_scanner),
            ("iso watchdog", self._stop_iso_watchdog),
            ("notification dispatcher", self._stop_notifications),
            # Cancels the boot pass and any re-probe, waiting briefly so each
            # cancelled probe removes its container.
            ("gpu probe runner", gpu_probe_runner.shutdown),
            ("handbrake schema runner", handbrake_schema_runner.shutdown),
            # Before the dispatcher: the stager stops at a chunk boundary and needs the DB.
            ("track stager", self._stop_stager),
            ("transcode dispatcher", self._stop_transcode_dispatcher),
            ("episode stage runner", self._app.state.episode_stage.shutdown),
            ("metadata dispatcher", self._app.state.dispatcher.aclose),
        ]

    def _attach_request_services(self) -> None:
        """Put the clients the request path shares on app.state."""
        http = httpx.AsyncClient(timeout=httpx.Timeout(connect=5.0, read=10.0, write=10.0, pool=10.0))
        self._app.state.http = http
        self._app.state.started_at = datetime.now(UTC)
        # One handler per external service, shared by the dispatcher and the
        # episode runner: rate limit, cache and backoff state live in it.
        services = build_service_http(http)
        self._app.state.external_http = services
        # One TVDB login per key, shared by the title-search client and the
        # episode provider.
        tvdb_sessions = TvdbSessions(services[ExternalService.TVDB])
        self._app.state.tvdb_sessions = tvdb_sessions
        self._app.state.dispatcher = MetadataDispatcher(http, services, build_online_sources(services, tvdb_sessions))
        self._app.state.ws_hub = WSHub()
        self._app.state.transcode_log_cursor = IngestCursor()
        # Background episode stage runs off the
        # request path, triggered by identify/resolve/PATCH (routers) and the
        # startup sweep below.
        self._app.state.episode_stage = EpisodeStageRunner(
            SessionLocal,
            services,
            self._app.state.ws_hub,
            providers_factory=partial(build_providers, tvdb_sessions=tvdb_sessions),
        )

    def _start_thediscdb(self) -> None:
        """Open the TheDiscDB snapshot and start its daily refresh loop."""
        from arm_backend.identity.sources.thediscdb_snapshot import SnapshotStore

        self._app.state.thediscdb = SnapshotStore(Path(settings.ARM_THEDISCDB_PATH))
        self._thediscdb_refresh_task = asyncio.create_task(thediscdb_refresh_loop(self._app))

    def _start_release_check(self) -> None:
        """Start the six-hourly latest-release check the version endpoint reads."""
        self._release_check_task = asyncio.create_task(
            release_check.release_check_loop(self._app.state.http, release_check.release_repo())
        )

    def _build_transcode_dispatcher(self) -> TranscodeDispatcher:
        """Build the transcode dispatcher, with a docker client only when this
        deployment can transcode."""
        # No-transcode-mode: the dispatcher always runs, even for a
        # ripper-only deployment (ARM_TRANSCODE_CAPABLE=false, no remote docker
        # host), since it still needs it for passthrough tasks and the
        # stale-claim/orphan sweeps. Docker itself stays optional: `capable`
        # gates whether we even try to build a client, and the dispatcher
        # degrades encode to "held" (see TranscodeDispatcher.spawn_pending /
        # .probe) when `self._docker is None`.
        capable = effective_transcode_capable(settings)
        if (
            not settings.ARM_TRANSCODE_CAPABLE and settings.ARM_TRANSCODE_DOCKER_HOST
        ):  # pragma: no cover, contradictory env combo, defensive log only
            logger.warning(
                "ARM_TRANSCODE_CAPABLE=false but ARM_TRANSCODE_DOCKER_HOST is set; "
                "a remote docker host implies capability, treating this deployment as capable"
            )

        def _make_docker_client() -> object | None:
            return build_docker_client(settings.ARM_TRANSCODE_DOCKER_HOST)

        docker_client = _make_docker_client() if capable else None
        if not capable:  # pragma: no cover, needs ARM_TRANSCODE_CAPABLE=false; e2e runs the default-capable path
            logger.info("transcode capability off (ripper-only); dispatcher runs for passthrough and sweeps only")
        return TranscodeDispatcher(
            settings=settings,
            db_factory=SessionLocal,
            docker_client=docker_client,
            hub=self._app.state.ws_hub,
            docker_client_factory=_make_docker_client if capable else None,
            schema_store=self._app.state.handbrake_schema_store,
        )

    def _start_transcode_dispatcher(self) -> None:
        """Start the transcode dispatcher's loop and publish it as the active
        dispatcher."""
        self._dispatcher_task = asyncio.create_task(self._transcode_dispatcher.run())
        self._app.state.transcode_dispatcher = self._transcode_dispatcher
        set_active_dispatcher(self._transcode_dispatcher)

    def _start_stager(self) -> None:
        """Start the track stager and publish its wake hook, when the host paths are configured.

        The staging folder is one of the roots `ensure_roots` created at startup, before a transcoder or GPU
        probe binds it (Docker would create a missing bind source as root)."""
        if not self._transcode_dispatcher.host_paths_set():
            logger.info("staging host paths not set; the track stager is not started")
            return
        stager = TrackStager(settings, self._app.state.ws_hub, StagerSessionLocal)
        self._stager = stager
        self._stager_task = asyncio.create_task(stager.run())
        self._app.state.stager = stager
        set_active_stager(stager)

    async def _load_handbrake_schema_store(self) -> None:
        """Publish the schema store with the newest stored dump loaded, so claim and register have a schema
        before the boot run finishes."""
        store = SchemaStore()
        async with SessionLocal() as db:
            await store.load_latest(db)
        self._app.state.handbrake_schema_store = store

    def _start_handbrake_schema_runner(self) -> HandbrakeSchemaRunner:
        """Start the boot dump of the transcode image's HandBrake schema; returns the runner for shutdown."""
        runner = HandbrakeSchemaRunner(
            settings, SessionLocal, self._transcode_dispatcher, self._app.state.handbrake_schema_store
        )
        self._app.state.handbrake_schema_runner = runner
        runner.start_boot_run()
        return runner

    def _start_gpu_probe_runner(self) -> GpuProbeRunner:
        """Start the boot pass of per-device GPU probes; returns the runner for
        shutdown."""
        # Per-device GPU probes: the boot pass removes orphaned probe containers
        # and verifies every enabled row that was never probed or has no verified
        # encoder, in the background (a no-op without a docker client); the
        # /api/gpus re-probe endpoints schedule through the same runner.
        gpu_probe_runner = GpuProbeRunner(settings, SessionLocal, self._transcode_dispatcher, self._app.state.ws_hub)
        self._app.state.gpu_probe_runner = gpu_probe_runner
        gpu_probe_runner.start_boot_pass()
        return gpu_probe_runner

    async def _start_ripper_manager(self) -> dict[str, datetime | None]:
        """Reconcile the enrolled rippers on the local docker daemon and start
        the ISO watchdog. Returns each drive whose ripper container was
        already running and was adopted, mapped to when that container
        started (empty when there is no reconcile)."""
        # Ripper manager. Always the LOCAL
        # daemon and always its OWN client: the drives are plugged into this
        # host, whatever ARM_TRANSCODE_DOCKER_HOST says about transcoders, and a
        # client isn't safe to share across two independent docker-py callers
        # (each has its own connection pool / lifecycle expectations).
        ripper_manager: RipperManager | None = None
        self._iso_watchdog_task = None
        adopted_rippers: dict[str, datetime | None] = {}
        local_docker = build_docker_client(purpose="ripper manager")
        if local_docker is not None:
            ripper_manager = RipperManager(settings=settings, docker_client=local_docker)
            if not ripper_manager.host_paths_set():
                # Keep the manager on app.state even though it's disabled: the
                # diagnostics endpoint distinguishes "no docker socket" (manager
                # is None) from "docker is fine but ARM_HOST_*_PATH isn't set"
                # (manager present, host_paths_set() False) — see routers/system.py.
                logger.warning("ripper manager disabled: ARM_HOST_*_PATH not set (set them via .env)")
            else:
                # The reconcile runs the virtual-drive (ISO) sweep first, so a
                # finished ISO rip is retired before the enrolled list is loaded
                # and never respawned. The hub exists by now.
                try:
                    summary = await reconcile_enrolled_rippers(ripper_manager, SessionLocal, hub=self._app.state.ws_hub)
                    adopted_rippers = adopted_ripper_starts(summary)
                except Exception as exc:
                    logger.exception("startup ripper reconcile failed: %s", exc)
                # Rip from ISO: retire each virtual drive whose one-shot ripper has exited.
                self._iso_watchdog_task = asyncio.create_task(
                    run_virtual_drive_watchdog(SessionLocal, ripper_manager, self._app.state.ws_hub)
                )
        self._app.state.ripper_manager = ripper_manager
        return adopted_rippers

    def _start_notifications(self) -> None:
        """Start the outbound notification dispatcher (Apprise, bash hooks and
        the inbox)."""
        # Outbound notifications (Apprise + bash hooks). Off out of the box;
        # the dispatcher polls but no-ops until the user enables notifications in
        # the UI and saves at least one valid Apprise URL.
        notifier = RealAppriseNotifier(settings.ARM_NOTIFY_IMAGE_URL)
        self._app.state.notifier = notifier
        self._notification_dispatcher = MessageDispatcher(
            settings=settings,
            db_factory=SessionLocal,
            listeners=[
                AppriseListener(notifier),
                BashListener(
                    scripts_root=settings.ARM_SCRIPTS_ROOT, media_root=settings.MEDIA_ROOT, raw_root=settings.RAW_ROOT
                ),
                InboxListener(),
            ],
        )
        self._notification_task = asyncio.create_task(self._notification_dispatcher.run())
        self._app.state.notification_dispatcher = self._notification_dispatcher

    def _start_log_tailer(self) -> None:
        """Start the singleton tail of the job logs onto their WebSocket
        topics."""
        # Singleton tail of `/logs/*.log` → `logs.{job_id}` WS topic.
        self._log_tailer = LogTailer(self._app.state.ws_hub)
        self._log_tailer_task = asyncio.create_task(self._log_tailer.run())
        self._app.state.log_tailer = self._log_tailer

    def _start_drive_scanner(self) -> None:
        """Start the periodic host drive scan."""
        self._drive_scanner = DriveScanner(
            SessionLocal, sysfs_root=Path(settings.ARM_SYSFS_ROOT), disk_root=Path(settings.ARM_HOST_DISK_ROOT)
        )
        self._drive_scanner_task = asyncio.create_task(self._drive_scanner.run())
        self._app.state.drive_scanner = self._drive_scanner

    async def _start_disk_refresher(self) -> None:
        """Start the statvfs helper and the periodic disk-usage refresh of the data roots."""
        self._disk_refresher = DiskRefresher(list(system_roots(self._app).values()))
        await self._disk_refresher.start()
        self._disk_refresher_task = asyncio.create_task(self._disk_refresher.run())
        self._app.state.disk_refresher = self._disk_refresher

    async def _stop_thediscdb_refresh(self) -> None:
        self._thediscdb_refresh_task.cancel()
        try:
            await asyncio.wait_for(self._thediscdb_refresh_task, timeout=10.0)
        except TimeoutError, asyncio.CancelledError:  # cancellation is the expected path
            pass

    async def _stop_release_check(self) -> None:
        self._release_check_task.cancel()
        try:
            await asyncio.wait_for(self._release_check_task, timeout=10.0)
        except TimeoutError, asyncio.CancelledError:  # cancellation is the expected path
            pass

    async def _stop_disk_refresher(self) -> None:
        self._disk_refresher.stop()
        try:
            await asyncio.wait_for(self._disk_refresher_task, timeout=10.0)
        except TimeoutError, asyncio.CancelledError:
            self._disk_refresher_task.cancel()

    async def _stop_log_tailer(self) -> None:
        self._log_tailer.stop()
        try:
            await asyncio.wait_for(self._log_tailer_task, timeout=10.0)
        except asyncio.TimeoutError:  # pragma: no cover, only if the tailer hangs >10s on shutdown
            self._log_tailer_task.cancel()

    async def _stop_drive_scanner(self) -> None:
        self._drive_scanner_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await self._drive_scanner_task

    async def _stop_iso_watchdog(self) -> None:
        if self._iso_watchdog_task is not None:
            self._iso_watchdog_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._iso_watchdog_task

    async def _stop_notifications(self) -> None:
        self._notification_dispatcher.stop()
        try:
            await asyncio.wait_for(self._notification_task, timeout=10.0)
        except asyncio.TimeoutError:  # pragma: no cover, only if the dispatcher hangs >10s on shutdown
            self._notification_task.cancel()

    async def _stop_stager(self) -> None:
        if self._stager is None:
            return
        set_active_stager(None)
        try:
            await asyncio.wait_for(self._stager.stop(), timeout=STAGER_STOP_TIMEOUT_SECONDS)
        except asyncio.TimeoutError:
            logger.warning("track stager did not stop within %.0f s; cancelling it", STAGER_STOP_TIMEOUT_SECONDS)
            self._stager_task.cancel()

    async def _stop_transcode_dispatcher(self) -> None:
        # transcode_dispatcher/dispatcher_task are unconditionally set above
        # (the dispatcher always runs, docker or not).
        self._transcode_dispatcher.stop()
        try:
            await asyncio.wait_for(self._dispatcher_task, timeout=10.0)
        except asyncio.TimeoutError:  # pragma: no cover, only if the dispatcher hangs >10s on shutdown
            self._dispatcher_task.cancel()
        # After the loop has stopped, so nothing submits a move any more.
        await self._transcode_dispatcher.passthrough.stop()
        await self._transcode_dispatcher.stop_background_cancels()

    async def stop(self) -> None:
        """Run every shutdown step; each runs whatever an earlier one raised."""
        for name, step in self._shutdown_steps:
            try:
                await step()
            except Exception:
                logger.exception("backend shutdown: stopping the %s failed", name)


@asynccontextmanager
async def _lifespan_services(app: FastAPI) -> AsyncIterator[None]:
    services = _BackendServices(app)
    await services.start()
    try:
        yield
    finally:
        await services.stop()


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    # The active-dispatcher holder is cleared however startup or shutdown
    # ends, so a stopped dispatcher never answers gpu_awaiting_probe.
    try:
        async with _lifespan_services(app):
            yield
    finally:
        set_active_dispatcher(None)


app = FastAPI(title="ARM v3 Backend", lifespan=lifespan)
app.include_router(health.router)
app.include_router(auth.router)
app.include_router(ripper.router)
app.include_router(jobs.router)
app.include_router(identity_router.router)
app.include_router(drives.router)
app.include_router(iso_router.router)
app.include_router(sessions.router)
app.include_router(session_routes.router)
app.include_router(rip_presets.router)
app.include_router(transcode_presets.router)
app.include_router(transcoder.router)
app.include_router(transcodes.router)
app.include_router(gpus_router.router)
app.include_router(encoders_router.router)
app.include_router(handbrake_schema_router.router)
app.include_router(config_router.router)
app.include_router(diagnostics.router)
app.include_router(metadata_router.router)
app.include_router(naming_router.router)
app.include_router(notifications_router.router)
app.include_router(logs_router.router)
app.include_router(images_router.router)
app.include_router(themes_router.router)
app.include_router(settings_router.router)
app.include_router(system_router.router)
app.include_router(setup_router.router)
app.include_router(files_router.router)
app.include_router(users_router.router)
app.include_router(ws_router)
declare_guest_reads(app.routes)


def main() -> None:
    uvicorn.run(
        "arm_backend.main:app",
        host=settings.BIND_HOST,
        port=settings.BIND_PORT,
        ssl_certfile=settings.TLS_CERT_PATH,
        ssl_keyfile=settings.TLS_KEY_PATH,
        log_config=None,
    )


if __name__ == "__main__":
    main()
