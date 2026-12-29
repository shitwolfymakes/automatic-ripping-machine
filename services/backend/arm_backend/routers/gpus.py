"""GPU inventory management — /api/gpus.

The `gpus` table is DB-authoritative (ARM_GPUS only seeds an empty table at
boot; see `gpu_inventory.refresh_gpu_inventory`), so this router is where
operators manage the inventory: list devices with the live tasks holding
each one, flip the enabled switch, set a device's task limit, delete a row.
Enabling a row redrains rips parked because no GPU could run their pinned
encoder (`redrain_parked_applications`).
Deleting every row and restarting the backend re-seeds from the env
descriptor — the Settings > Transcoding > Transcode GPUs card documents that path.

Re-probing (`POST /api/gpus/{id}/probe`, `POST /api/gpus/probe`) schedules
the backend-spawned device probe (`gpu_probe_runner`) in the background and
returns 202; the row updates when `gpu.probed` arrives on `transcode.events`.

Reads need a session (any authenticated principal — the preset form's
inventory hint uses it); writes require the writer role like the rest of
the config surface.
"""

from collections.abc import Mapping
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from arm_backend.auth import require_jwt, require_writer
from arm_backend.db import get_session
from arm_backend.live_slots import claims_per_gpu, task_ids_per_gpu
from arm_backend.session_drain import redrain_parked_applications
from arm_backend.transcode_dispatcher import NO_DOCKER_CLIENT_DETAIL
from arm_backend.transcode_queue import live_slots
from arm_common import Gpu, User
from arm_common.schemas import GpuProbeAllScheduled, GpuProbeScheduled, GpuUpdateRequest, GpuView

router = APIRouter(prefix="/api/gpus", tags=["gpus"])

_IN_USE_DETAIL = "gpu is in use by a running transcode"
_NOT_FOUND_DETAIL = "gpu not found"


def _capable_runner(request: Request) -> Any:
    """The app's GpuProbeRunner, or 409 when probes can't run here (no
    runner, or a deployment without a docker client for transcodes)."""
    runner = getattr(request.app.state, "gpu_probe_runner", None)
    if runner is None or not runner.capable():
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=NO_DOCKER_CLIENT_DETAIL)
    return runner


def _in_use(request: Request, gpu: Gpu, live_claims: Mapping[str, int]) -> bool:
    """Whether a live task holds the device (`live_claims`: `claims_per_gpu`)
    or, through the app's GpuProbeRunner, this process has claimed it for a
    spawn whose claim is not committed yet."""
    runner = getattr(request.app.state, "gpu_probe_runner", None)
    if runner is None:
        return live_claims.get(gpu.id, 0) > 0
    return bool(runner.gpu_in_use(gpu, live_claims))


def _view(gpu: Gpu, task_ids: dict[str, list[str]]) -> GpuView:
    """The row as the API shows it, with the live tasks holding it (`task_ids`: `task_ids_per_gpu`)."""
    view = GpuView.model_validate(gpu, from_attributes=True)
    view.active_task_ids = task_ids.get(gpu.id, [])
    return view


def _apply_update(gpu: Gpu, body: GpuUpdateRequest) -> None:
    """Write the fields the PATCH body sets; an absent field keeps the row's value."""
    if body.enabled is not None:
        gpu.enabled = body.enabled
    if body.max_concurrent_tasks is not None:
        gpu.max_concurrent_tasks = body.max_concurrent_tasks


@router.get("", response_model=list[GpuView])
async def list_gpus(
    _: User = Depends(require_jwt),
    db: AsyncSession = Depends(get_session),
) -> list[GpuView]:
    gpus = (await db.execute(select(Gpu).order_by(col(Gpu.vendor), col(Gpu.device_path)))).scalars().all()
    task_ids = task_ids_per_gpu(await live_slots(db))
    return [_view(g, task_ids) for g in gpus]


@router.patch("/{gpu_id}", response_model=GpuView)
async def update_gpu(
    gpu_id: str,
    body: GpuUpdateRequest,
    request: Request,
    _: User = Depends(require_writer),
    db: AsyncSession = Depends(get_session),
) -> GpuView:
    # Enabling a never-probed row also schedules its probe. When a probe can't
    # start (a live task holds the device, it is already being probed, or this
    # host can't run probes) the update still succeeds and the row stays
    # unprobed. Disabling or lowering the limit leaves running tasks alone; it
    # only stops new claims. Either way parked rips are redrained: an enabled
    # device may be what one waits for (after the probe is reserved, so a pinned
    # encoder awaiting it queues), and with the last 8-bit device disabled an
    # `any_*` encode held by Require 10-bit falls back to the CPU. The task
    # limit is at least 1, so changing it never makes an encoder usable.
    gpu = (await db.execute(select(Gpu).where(col(Gpu.id) == gpu_id))).scalar_one_or_none()
    if gpu is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=_NOT_FOUND_DETAIL)
    was_enabled = gpu.enabled
    _apply_update(gpu, body)
    db.add(gpu)
    await db.commit()
    await db.refresh(gpu)
    slots = await live_slots(db)
    toggled = gpu.enabled != was_enabled
    if toggled and gpu.enabled and gpu.probed_at is None:
        runner = getattr(request.app.state, "gpu_probe_runner", None)
        if runner is not None and runner.capable() and not runner.gpu_in_use(gpu, claims_per_gpu(slots)):
            runner.start_probe(gpu_id)
    view = _view(gpu, task_ids_per_gpu(slots))
    if toggled:
        trigger = "gpu enabled" if gpu.enabled else "gpu disabled"
        await redrain_parked_applications(db, getattr(request.app.state, "ws_hub", None), trigger=trigger)
    return view


@router.delete("/{gpu_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_gpu(
    gpu_id: str,
    request: Request,
    _: User = Depends(require_writer),
    db: AsyncSession = Depends(get_session),
) -> None:
    gpu = (await db.execute(select(Gpu).where(col(Gpu.id) == gpu_id))).scalar_one_or_none()
    if gpu is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=_NOT_FOUND_DETAIL)
    if _in_use(request, gpu, claims_per_gpu(await live_slots(db))):
        # A transcode holds this device: spawning (claim not committed yet),
        # spawned or running. Deleting the row would break the task's claim
        # on it. Disable it instead, or wait.
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=_IN_USE_DETAIL,
        )
    await db.delete(gpu)
    await db.commit()
    await redrain_parked_applications(db, getattr(request.app.state, "ws_hub", None), trigger="gpu deleted")


@router.post("/probe", status_code=status.HTTP_202_ACCEPTED, response_model=GpuProbeAllScheduled)
async def probe_all_gpus(
    request: Request,
    _: User = Depends(require_writer),
    db: AsyncSession = Depends(get_session),
) -> GpuProbeAllScheduled:
    """Re-probe every enabled row that isn't running a transcode. Rows already
    being probed are left to that probe and not listed."""
    runner = _capable_runner(request)
    gpus = (await db.execute(select(Gpu).order_by(col(Gpu.vendor), col(Gpu.device_path)))).scalars().all()
    live_claims = claims_per_gpu(await live_slots(db))
    scheduled = [g.id for g in gpus if g.enabled and not runner.gpu_in_use(g, live_claims) and runner.start_probe(g.id)]
    return GpuProbeAllScheduled(scheduled=scheduled)


@router.post("/{gpu_id}/probe", status_code=status.HTTP_202_ACCEPTED, response_model=GpuProbeScheduled)
async def probe_gpu(
    gpu_id: str,
    request: Request,
    _: User = Depends(require_writer),
    db: AsyncSession = Depends(get_session),
) -> GpuProbeScheduled:
    """Re-probe one row (enabled or not: a disabled row may be re-probed
    before an operator turns it back on)."""
    gpu = (await db.execute(select(Gpu).where(col(Gpu.id) == gpu_id))).scalar_one_or_none()
    if gpu is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=_NOT_FOUND_DETAIL)
    runner = _capable_runner(request)
    if runner.gpu_in_use(gpu, claims_per_gpu(await live_slots(db))):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=_IN_USE_DETAIL)
    if not runner.start_probe(gpu_id):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="gpu probe already running")
    return GpuProbeScheduled(scheduled=True)
