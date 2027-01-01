"""Drives: listing and diagnostics, the enroll/ignore/unenroll lifecycle, per-drive tuning, and the cancel-scan command."""

import asyncio
import logging
from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from arm_backend.auth import require_jwt, require_writer
from arm_backend.db import get_session
from arm_backend.drive_health import (
    container_statuses,
    diagnose_drive,
    heartbeat_stale,
    manager_findings,
    scanner_findings,
)
from arm_backend.drive_scanner import PruneUnavailable
from arm_backend.routers._deps import get_hub, require_ripper_manager
from arm_backend.routers._drive_checks import require_ripper_online
from arm_backend.ripper_commands import emit_ripper_command
from arm_backend.ripper_manager import RipperManagerError
from arm_backend.ws import WSHub
from arm_common import Drive, DriveKind, DriveLifecycle, DriveStatus, Job, Session, User
from arm_common.enums import NON_TERMINAL_JOB_STATUSES, TERMINAL_JOB_STATUSES
from arm_common.models._columns import enum_value_str
from arm_common.models.user import ADMIN_ROLE
from arm_common.schemas.drives import DEFAULT_SCAN_TIMEOUT_SECONDS
from arm_common.schemas import (
    DriveDiagnosticResponse,
    DriveCurrentJobView,
    DriveRescanResponse,
    DriveUpdateRequest,
    DriveView,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/drives", tags=["drives"])


def _current_job(jobs_for_drive: list[Job]) -> DriveCurrentJobView | None:
    active = [j for j in jobs_for_drive if j.status not in TERMINAL_JOB_STATUSES]
    if not active:
        return None
    latest = max(active, key=lambda j: j.created_at or datetime.min.replace(tzinfo=timezone.utc))
    return DriveCurrentJobView(id=latest.id, title=latest.title, status=latest.status)


async def _live_job(db: AsyncSession, drive_id: str) -> Job | None:
    """A job on this drive its ripper still owns (any non-terminal status)."""
    return (
        (
            await db.execute(
                select(Job)
                .where(col(Job.drive_id) == drive_id)
                .where(col(Job.status).in_(NON_TERMINAL_JOB_STATUSES))
                .limit(1)
            )
        )
        .scalars()
        .first()
    )


def _connection(by_id_name: str | None) -> Literal["usb", "sata", "other"] | None:
    """USB / SATA chip on the drive cards, from the udev by-id prefix."""
    if not by_id_name:
        return None
    if by_id_name.startswith("usb-"):
        return "usb"
    if by_id_name.startswith("ata-"):
        return "sata"
    return "other"


def _to_view(drive: Drive, jobs_for_drive: list[Job]) -> DriveView:
    view = DriveView.model_validate(drive)
    view.current_job = _current_job(jobs_for_drive)
    view.connection = _connection(drive.by_id_name)
    return view


@router.get("", response_model=list[DriveView])
async def list_drives(
    include_retired: bool = Query(False, description="Include retired (one-shot ISO rip) drive rows."),
    _: User = Depends(require_jwt),
    session: AsyncSession = Depends(get_session),
) -> list[DriveView]:
    result = await session.execute(select(Drive).order_by(col(Drive.created_at).asc()))
    drives = list(result.scalars().all())
    if not include_retired:
        # Filtered in Python, not `col(Drive.lifecycle) != DriveLifecycle.RETIRED` —
        # FakeSession (tier-1 tests) only matches `==`/`in_`/`lt`/`gt` clauses on
        # the statement AST, so a `!=` filter would be misread as equality there.
        drives = [d for d in drives if d.lifecycle is not DriveLifecycle.RETIRED]
    # Fetch all jobs and group in Python — FakeSession cannot evaluate SQL GROUP BY.
    jobs = list((await session.execute(select(Job))).scalars().all())
    jobs_by_drive: dict[str, list[Job]] = {}
    for j in jobs:
        if j.drive_id is None:
            # Drive deleted after the fact (SET NULL) — belongs to no drive's view.
            continue
        jobs_by_drive.setdefault(j.drive_id, []).append(j)
    return [_to_view(d, jobs_by_drive.get(d.id, [])) for d in drives]


async def _load_optical_drives(db: AsyncSession) -> list[Drive]:
    """Every optical drive row, oldest first (virtual ISO rows excluded)."""
    result = await db.execute(
        select(Drive).where(col(Drive.kind) == DriveKind.OPTICAL).order_by(col(Drive.created_at).asc())
    )
    return list(result.scalars().all())


@router.get("/diagnostic", response_model=DriveDiagnosticResponse)
async def drive_diagnostic(
    request: Request,
    _: User = Depends(require_jwt),
    db: AsyncSession = Depends(get_session),
) -> DriveDiagnosticResponse:
    """ "Look for issues": every drive row judged against the lifecycle model,
    plus the health of the parts that make the model work (scanner, ripper
    manager, the host's by-id mount). Never 503s — a missing subsystem is
    itself a finding. Virtual (ISO) drives are excluded entirely: they have
    no scanner/by-id/container health to report, and the lifecycle-else
    branch below ("ignored") assumes only an optical row can be here."""
    drives = await _load_optical_drives(db)
    now = datetime.now(timezone.utc)
    scanner = getattr(request.app.state, "drive_scanner", None)
    manager = getattr(request.app.state, "ripper_manager", None)
    statuses = await container_statuses(manager, drives)
    items = [diagnose_drive(d, now, statuses) for d in drives]
    system = await scanner_findings(scanner, db, now)
    system += await manager_findings(manager)
    return DriveDiagnosticResponse(drives=items, system=system)


@router.post("/rescan", response_model=DriveRescanResponse)
async def rescan_drives(
    request: Request,
    force: bool = Query(False, description="Prune detected drives that are not present right now (admin only)."),
    user: User = Depends(require_jwt),
    db: AsyncSession = Depends(get_session),
) -> DriveRescanResponse:
    """Run the host drive scan now and report the reconciled table.
    Also keeps the heartbeat-freshness counts behind the UI's online/stale
    badge; only enrolled drives are counted, since a detected or ignored
    drive has no ripper to heartbeat. `force` = Force Rescan: the prune window
    is zero, so absent detected rows are removed immediately; enrolled and
    ignored rows are untouched."""
    if force and user.role != ADMIN_ROLE:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="force rescan needs write access")
    scanner = getattr(request.app.state, "drive_scanner", None)
    if scanner is None:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="drive scanner unavailable")
    try:
        summary = await scanner.scan_once(db, prune_now=force)
    except PruneUnavailable as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=f"cannot remove missing drives: {exc}"
        ) from exc
    # Online/stale counts are a heartbeat view of enrolled optical drives; virtual
    # (ISO) rows never heartbeat, and detected / ignored rows have no ripper, so
    # all of those would only ever land in "stale".
    drives = list(
        (
            await db.execute(
                select(Drive)
                .where(col(Drive.kind) == DriveKind.OPTICAL)
                .where(col(Drive.lifecycle) == DriveLifecycle.ENROLLED)
            )
        )
        .scalars()
        .all()
    )
    now = datetime.now(timezone.utc)
    online = 0
    stale = 0
    for d in drives:
        fresh = d.media_status_at is not None and not heartbeat_stale(d.media_status_at, now)
        if fresh and d.status == DriveStatus.ONLINE:
            online += 1
        else:
            stale += 1
    return DriveRescanResponse(
        online=online,
        stale=stale,
        detected=summary.detected,
        ignored=summary.ignored,
        enrolled=summary.enrolled,
        absent=summary.absent,
        pruned=summary.pruned,
    )


@router.patch("/{drive_id}", response_model=DriveView)
async def update_drive(
    drive_id: str,
    req: DriveUpdateRequest,
    _: User = Depends(require_writer),
    db: AsyncSession = Depends(get_session),
) -> DriveView:
    drive = (await db.execute(select(Drive).where(col(Drive.id) == drive_id))).scalar_one_or_none()
    if drive is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"unknown drive_id: {drive_id}")
    _require_optical(drive, "update")

    fields = req.model_dump(exclude_unset=True)

    if "default_session_id" in fields and fields["default_session_id"] is not None:
        target_id = fields["default_session_id"]
        target = (await db.execute(select(Session).where(col(Session.id) == target_id))).scalar_one_or_none()
        if target is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"unknown session_id: {target_id}",
            )

    _require_idle_within_ceiling(drive, fields)

    for key, value in fields.items():
        setattr(drive, key, value)

    db.add(drive)
    await db.commit()
    await db.refresh(drive)
    jobs = list((await db.execute(select(Job).where(col(Job.drive_id) == drive.id))).scalars().all())
    return _to_view(drive, jobs)


def _require_idle_within_ceiling(drive: Drive, fields: dict[str, object]) -> None:
    """422 when the drive would end up with a scan idle limit above its scan ceiling (its override, else the default),
    judging the stored values with the patch applied."""
    idle = fields.get("scan_idle_timeout_seconds", drive.scan_idle_timeout_seconds)
    ceiling = fields.get("prescan_timeout", drive.prescan_timeout)
    if ceiling is None:
        ceiling = DEFAULT_SCAN_TIMEOUT_SECONDS
    if isinstance(idle, int) and isinstance(ceiling, int) and idle > ceiling:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"scan idle limit ({idle} s) cannot exceed the scan time limit ({ceiling} s)",
        )


@router.delete("/{drive_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_drive(
    drive_id: str,
    _: User = Depends(require_writer),
    db: AsyncSession = Depends(get_session),
) -> None:
    drive = (await db.execute(select(Drive).where(col(Drive.id) == drive_id))).scalar_one_or_none()
    if drive is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"unknown drive_id: {drive_id}")
    _require_optical(drive, "delete")
    if drive.lifecycle is DriveLifecycle.ENROLLED:
        # An enrolled row owns a ripper container; deleting it here would
        # silently orphan that container. unenroll (which stops/removes it)
        # is the only legal path off ENROLLED.
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="unenroll the drive first")
    # Refuse to delete a drive with an in-flight job (scanning, identifying,
    # held for review or ripping). A live ripper re-registers the row on its
    # next startup (hostname upsert), so this only guards the live-job case;
    # job history is unaffected either way (jobs.drive_id is SET NULL on
    # delete, and Job.drive_serial keeps a permanent record of the physical
    # drive — see `Job.drive_serial`).
    active = await _live_job(db, drive_id)
    if active is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="cannot delete a drive with an in-flight job",
        )
    await db.delete(drive)
    await db.commit()


async def _load_drive(db: AsyncSession, drive_id: str) -> Drive:
    drive = (await db.execute(select(Drive).where(col(Drive.id) == drive_id))).scalar_one_or_none()
    if drive is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"unknown drive_id: {drive_id}")
    return drive


def _require_optical(drive: Drive, op: str) -> None:
    """Virtual (ISO) drives are a one-shot rip row, not an operator-managed
    piece of hardware: none of the lifecycle/tuning endpoints apply to them."""
    if drive.kind != DriveKind.OPTICAL:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"cannot {op} an ISO rip drive")


def _require_lifecycle(drive: Drive, op: str, *allowed: DriveLifecycle) -> None:
    if drive.lifecycle not in allowed:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"cannot {op} a drive in lifecycle '{drive.lifecycle.value}'",
        )


async def _view_for(db: AsyncSession, drive: Drive) -> DriveView:
    jobs = list((await db.execute(select(Job).where(col(Job.drive_id) == drive.id))).scalars().all())
    return _to_view(drive, jobs)


def _drive_lock(request: Request, drive_id: str) -> asyncio.Lock:
    """One `asyncio.Lock` per drive, lazily created and cached on
    `app.state` for the process lifetime. Guards enroll/unenroll against a
    concurrent request racing the same row (double-POST, or a retried
    client): the loser waits for the winner's docker call + commit to
    finish rather than clobbering it mid-flight."""
    locks: dict[str, asyncio.Lock] = request.app.state.__dict__.setdefault("drive_locks", {})
    return locks.setdefault(drive_id, asyncio.Lock())


@router.post("/{drive_id}/enroll", response_model=DriveView)
async def enroll_drive(
    drive_id: str,
    request: Request,
    _: User = Depends(require_writer),
    db: AsyncSession = Depends(get_session),
) -> DriveView:
    """detected|ignored -> enrolled: the operator says "this is
    ARM's". Creates (or adopts) the ripper container. A docker
    failure reverts the row and surfaces the error in `last_error` + the
    response.

    Serialized per-drive (see `_drive_lock`): a second enroll/unenroll on the
    same drive_id while this one is still running its docker call waits for
    it to finish and commit, instead of reading + clobbering a stale row."""
    async with _drive_lock(request, drive_id):
        drive = await _load_drive(db, drive_id)
        _require_optical(drive, "enroll")
        manager = require_ripper_manager(request)
        _require_lifecycle(drive, "enroll", DriveLifecycle.DETECTED, DriveLifecycle.IGNORED)
        if not drive.present:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT, detail="cannot enroll a drive that is not present"
            )
        previous = drive.lifecycle
        # Flip first so the ripper's register-by-id (which requires `enrolled`)
        # cannot race the container start.
        drive.lifecycle = DriveLifecycle.ENROLLED
        drive.last_error = None
        db.add(drive)
        await db.commit()
        try:
            await asyncio.to_thread(manager.ensure_running, drive)
        except RipperManagerError as exc:
            drive.lifecycle = previous
            drive.last_error = str(exc)
            db.add(drive)
            await db.commit()
            raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc
        # The row was committed before the docker call; register may have
        # rewritten hostname/device_path meanwhile and updated_at is expired.
        await db.refresh(drive)
        return await _view_for(db, drive)


@router.post("/{drive_id}/ignore", response_model=DriveView)
async def ignore_drive(
    drive_id: str,
    _: User = Depends(require_writer),
    db: AsyncSession = Depends(get_session),
) -> DriveView:
    """detected -> ignored: "not ARM's". Persisted so the scanner never re-nags,
    and never pruned."""
    drive = await _load_drive(db, drive_id)
    _require_optical(drive, "ignore")
    _require_lifecycle(drive, "ignore", DriveLifecycle.DETECTED)
    drive.lifecycle = DriveLifecycle.IGNORED
    db.add(drive)
    await db.commit()
    await db.refresh(drive)  # updated_at is server-generated (onupdate) and expired after the flush
    return await _view_for(db, drive)


@router.post("/{drive_id}/unignore", response_model=DriveView)
async def unignore_drive(
    drive_id: str,
    _: User = Depends(require_writer),
    db: AsyncSession = Depends(get_session),
) -> DriveView:
    drive = await _load_drive(db, drive_id)
    _require_optical(drive, "unignore")
    _require_lifecycle(drive, "unignore", DriveLifecycle.IGNORED)
    drive.lifecycle = DriveLifecycle.DETECTED
    db.add(drive)
    await db.commit()
    await db.refresh(drive)  # updated_at is server-generated (onupdate) and expired after the flush
    return await _view_for(db, drive)


@router.post(
    "/{drive_id}/unenroll",
    response_model=DriveView,
    responses={204: {"description": "Drive row deleted (detected-origin drive)"}},
)
async def unenroll_drive(
    drive_id: str,
    request: Request,
    _: User = Depends(require_writer),
    db: AsyncSession = Depends(get_session),
) -> DriveView | Response:
    """enrolled -> detected (still plugged in) or gone (row deleted). Refused
    mid-rip. Stops (or removes) the ripper container before the
    lifecycle changes; a docker failure leaves the row `enrolled`.

    Serialized per-drive (see `_drive_lock`) for the same reason as enroll."""
    async with _drive_lock(request, drive_id):
        drive = await _load_drive(db, drive_id)
        _require_optical(drive, "unenroll")
        manager = require_ripper_manager(request)
        _require_lifecycle(drive, "unenroll", DriveLifecycle.ENROLLED)
        # Removing the ripper kills its pipeline, so any job it still owns
        # (scan, identify, the review countdown, the rip) would be orphaned.
        live = await _live_job(db, drive_id)
        if live is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"cannot unenroll: the drive has a {enum_value_str(live.status)} job; abandon it first",
            )
        try:
            await asyncio.to_thread(manager.remove, drive.id)
        except RipperManagerError as exc:
            drive.last_error = str(exc)
            db.add(drive)
            await db.commit()
            raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc
        if not drive.present:
            await db.delete(drive)
            await db.commit()
            return Response(status_code=status.HTTP_204_NO_CONTENT)
        drive.lifecycle = DriveLifecycle.DETECTED
        db.add(drive)
        await db.commit()
        await db.refresh(drive)  # updated_at is server-generated (onupdate) and expired after the flush
        return await _view_for(db, drive)


@router.post("/{drive_id}/cancel-scan", status_code=status.HTTP_204_NO_CONTENT)
async def cancel_scan(
    drive_id: str,
    _: User = Depends(require_writer),
    db: AsyncSession = Depends(get_session),
    hub: WSHub = Depends(get_hub),
) -> None:
    """Tell the drive's ripper to cancel the scan it is running before a job exists. Refused (409) for an ISO rip
    drive, for an offline ripper (nobody would act on it) and once the drive has a job: that is abandoned from the
    job, not here. The ripper ignores the command when it is not scanning."""
    drive = await _load_drive(db, drive_id)
    _require_optical(drive, "cancel a scan on")
    require_ripper_online(drive)
    if await _live_job(db, drive_id) is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="the drive has a job; abandon the job to stop it"
        )
    await emit_ripper_command(hub, db, drive_id, "scan.cancel", {})
    await db.commit()
    logger.info("scan cancel drive_id=%s", drive_id)
