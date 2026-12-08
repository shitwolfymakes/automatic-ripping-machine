"""The system routes: diagnostics report, stats, resources, version and the TheDiscDB refresh."""

import asyncio
import functools
import importlib.metadata
import logging
import os
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import psutil  # type: ignore[import-untyped]

from arm_backend.disk_usage_cache import get_disk_usage

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, func, select

from arm_backend import release_check
from arm_backend.auth import require_jwt, require_writer
from arm_backend.config import effective_transcode_capable, settings
from arm_backend.db import get_session
from arm_backend.constants import CONFIG_SINGLETON_ID
from arm_backend.identity.sources.thediscdb_refresh import RefreshBusy, refresh as thediscdb_refresh
from arm_backend.identity.sources.thediscdb_refresh import refresh_running as thediscdb_refresh_running
from arm_backend.system_environment import build_env_groups, ripper_container_views, transcode_container_views
from arm_backend.storage_placement import root_placement
from arm_backend.system_diagnostics import collect_diagnostics, online_enrolled_drives, system_roots
from arm_backend.transcode_dispatcher import TranscodeDispatcher
from arm_common import (
    Config,
    Drive,
    Event,
    Gpu,
    Job,
    User,
)
from arm_common.schemas import (
    EnvironmentSummary,
    MemoryInfo,
    StatsResponse,
    StorageRoot,
    SystemDiagnosticsResponse,
    SystemEnvironmentResponse,
    SystemResourcesResponse,
    SystemVersionResponse,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/system", tags=["system"])


@router.get("/diagnostics", response_model=SystemDiagnosticsResponse)
async def diagnostics(
    request: Request,
    _: User = Depends(require_jwt),
    db: AsyncSession = Depends(get_session),
) -> SystemDiagnosticsResponse:
    return await collect_diagnostics(request, db)


@router.get("/stats", response_model=StatsResponse)
async def stats(
    request: Request,
    _: User = Depends(require_jwt),
    db: AsyncSession = Depends(get_session),
) -> StatsResponse:
    started_at = getattr(request.app.state, "started_at", None)
    uptime = int((datetime.now(timezone.utc) - started_at).total_seconds()) if started_at is not None else 0

    by_status: dict[str, int] = {}
    for job_status, n in (await db.execute(select(Job.status, func.count()).group_by(col(Job.status)))).all():
        key = job_status.value if hasattr(job_status, "value") else str(job_status)
        by_status[key] = n

    drives_online = len(await online_enrolled_drives(db))

    events_unsent = (
        await db.execute(select(func.count()).select_from(Event).where(col(Event.notified_at).is_(None)))
    ).scalar_one()

    return StatsResponse(
        uptime_seconds=uptime,
        jobs_by_status=by_status,
        drives_online=drives_online,
        events_unsent=events_unsent,
    )


_GiB = 1073741824
_CPU_TEMP_KEYS = ("coretemp", "cpu_thermal", "k10temp")


def _cpu_temp() -> float:
    try:
        temps = psutil.sensors_temperatures()
    except AttributeError, OSError:
        return 0.0
    for key in _CPU_TEMP_KEYS:
        readings = temps.get(key)
        if readings:
            return float(readings[0].current)
    return 0.0


@router.get("/resources", response_model=SystemResourcesResponse)
async def resources(
    request: Request,
    _: User = Depends(require_jwt),
) -> SystemResourcesResponse:
    cpu_percent = psutil.cpu_percent(interval=None)
    mem = psutil.virtual_memory()
    memory = MemoryInfo(
        total_gb=round(mem.total / _GiB, 1),
        used_gb=round(mem.used / _GiB, 1),
        free_gb=round(mem.available / _GiB, 1),
        percent=mem.percent,
    )
    return SystemResourcesResponse(
        cpu_percent=cpu_percent,
        cpu_temp=_cpu_temp(),
        memory=memory,
        storage=_storage_rows(system_roots(request.app)),
    )


def _storage_rows(roots: dict[str, str]) -> list[StorageRoot]:
    """One row per filesystem, named for every root on it, from the cached readings only.

    A root with no reading yet is left out: its filesystem is unknown until
    the refresher has probed it.
    """
    rows: dict[float, StorageRoot] = {}
    for name, path in roots.items():
        usage = get_disk_usage(path)
        if usage is None:
            continue
        row = rows.get(usage["dev"])
        if row is None:
            rows[usage["dev"]] = StorageRoot(
                names=[name],
                paths=[path],
                total_gb=round(usage["total"] / _GiB, 1),
                used_gb=round(usage["used"] / _GiB, 1),
                free_gb=round(usage["free"] / _GiB, 1),
                percent=usage["percent"],
                placement=root_placement(name, roots, settings),
            )
        else:
            row.names.append(name)
            row.paths.append(path)
    return list(rows.values())


# The canonical release version lives in the repo-root VERSION file, baked
# into the image at /app/VERSION; the workspace member's pyproject pins a
# static 0.0.0, so importlib.metadata is only a last resort. Resolution:
# ARM_VERSION env > VERSION file > package metadata > sentinel.
_VERSION_FILE_CANDIDATES: tuple[Path, ...] = (
    Path("/app/VERSION"),
    Path(__file__).resolve().parents[4] / "VERSION",  # repo root (dev checkout)
)


@functools.cache
def _app_version() -> str:
    env = os.environ.get("ARM_VERSION")
    if env:
        return env.strip()
    for candidate in _VERSION_FILE_CANDIDATES:
        try:
            text = candidate.read_text().strip()
        except OSError:
            continue
        if text:
            return text
    try:
        return importlib.metadata.version("arm_backend")
    except importlib.metadata.PackageNotFoundError:
        return "0.0.0+unknown"


def _app_commit() -> str | None:
    """The commit the image was built from: the ARM_COMMIT build arg, baked into the image's environment; None when
    the build recorded none."""
    return os.environ.get("ARM_COMMIT", "").strip() or None


@router.get("/version", response_model=SystemVersionResponse)
async def system_version(_: User = Depends(require_jwt)) -> SystemVersionResponse:
    running = _app_version()
    release = release_check.cache.release
    # A version that doesn't parse (a dev build's 0.0.0+unknown) can't be compared: version alone.
    repo_url = release_check.repo_url()
    if release is None or release_check.parse_version(running) is None:
        return SystemVersionResponse(version=running, repo_url=repo_url)
    return SystemVersionResponse(
        version=running,
        repo_url=repo_url,
        latest_version=release.tag,
        update_available=release_check.update_available(running, release),
        release_url=release.url,
    )


def _no_variant_present(image: str) -> bool:
    """No transcode dispatcher is running, so no docker host to look on."""
    return False


def _variant_present(request: Request) -> Callable[[str], bool]:
    """The running dispatcher's presence-only image check (never pulls)."""
    dispatcher: TranscodeDispatcher | None = getattr(request.app.state, "transcode_dispatcher", None)
    if dispatcher is None:
        return _no_variant_present
    return dispatcher.images.image_exists


@router.get("/environment", response_model=SystemEnvironmentResponse)
async def environment(
    request: Request,
    _: User = Depends(require_writer),
    session: AsyncSession = Depends(get_session),
) -> SystemEnvironmentResponse:
    cfg = (await session.execute(select(Config).where(col(Config.id) == CONFIG_SINGLETON_ID))).scalar_one_or_none()
    drives = list((await session.execute(select(Drive))).scalars().all())
    gpus = list((await session.execute(select(Gpu))).scalars().all())
    manager = getattr(request.app.state, "ripper_manager", None)
    # The image check may ask the docker host: off the event loop.
    transcode_views = await asyncio.to_thread(transcode_container_views, settings, gpus, _variant_present(request))
    return SystemEnvironmentResponse(
        version=_app_version(),
        commit=_app_commit(),
        summary=EnvironmentSummary(
            host_paths_set=manager.host_paths_set() if manager else None,
            transcode_capable=effective_transcode_capable(settings),
            gpus=[f"{g.vendor.value} {g.device_path}" for g in gpus if g.probed_at is not None],
        ),
        groups=build_env_groups(settings, cfg, len(gpus)),
        containers=[*ripper_container_views(settings, drives), *transcode_views],
    )


@router.post("/thediscdb/refresh", dependencies=[Depends(require_writer)])
async def thediscdb_refresh_now(request: Request, session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    """Rebuild the TheDiscDB snapshot index from GitHub, on demand."""
    if thediscdb_refresh_running():
        raise HTTPException(status_code=409, detail="thediscdb refresh already in progress")
    try:
        count = await thediscdb_refresh(request.app.state.http, Path(settings.ARM_THEDISCDB_PATH))
    except RefreshBusy as e:
        # The daily loop took the lock between the check above and the call.
        raise HTTPException(status_code=409, detail=str(e)) from e
    except Exception as e:  # noqa: BLE001 — network/tar/sqlite: report, keep old index
        raise HTTPException(status_code=502, detail=f"thediscdb refresh failed: {e}") from e
    now = datetime.now(timezone.utc)
    cfg = (await session.execute(select(Config).where(col(Config.id) == CONFIG_SINGLETON_ID))).scalar_one()
    cfg.thediscdb_refreshed_at = now
    session.add(cfg)
    await session.commit()
    return {"discs": count, "refreshed_at": now.isoformat()}
