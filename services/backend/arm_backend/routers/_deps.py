"""Shared FastAPI dependencies that hand a router the app's WS hub, identification and other app-state services."""

from __future__ import annotations

from fastapi import HTTPException, Request, status

from arm_backend.handbrake_schema_runner import HandbrakeSchemaRunner
from arm_backend.identify.orchestrator import IdentifyOrchestrator
from arm_backend.identify.place.runner import PlacementRunner
from arm_backend.ripper_manager import RipperManager
from arm_backend.transcode_dispatcher import TranscodeDispatcher
from arm_backend.transcode_log_ingest import IngestCursor
from arm_backend.ws import WSHub


def get_hub(request: Request) -> WSHub:
    hub: WSHub = request.app.state.ws_hub
    return hub


def get_log_cursor(request: Request) -> IngestCursor:
    cursor: IngestCursor = request.app.state.transcode_log_cursor
    return cursor


def get_identify(request: Request) -> IdentifyOrchestrator:
    orchestrator: IdentifyOrchestrator = request.app.state.identify
    return orchestrator


def get_placement(request: Request) -> PlacementRunner | None:
    """None when `app.state` carries no runner (e.g. a narrow router test that never set one up): callers then
    skip scheduling."""
    return getattr(request.app.state, "placement", None)


def get_schema_runner(request: Request) -> HandbrakeSchemaRunner | None:
    """None when `app.state` carries no runner (e.g. a narrow router test) — callers then skip the refresh."""
    return getattr(request.app.state, "handbrake_schema_runner", None)


def require_ripper_manager(request: Request) -> RipperManager:
    """The app's ripper manager, or a 503 when it is missing or disabled."""
    manager: RipperManager | None = getattr(request.app.state, "ripper_manager", None)
    if manager is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="ripper manager unavailable: docker socket not available",
        )
    if not manager.host_paths_set():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="ripper manager disabled: ARM_HOST_*_PATH not set",
        )
    return manager


def require_transcode_dispatcher(request: Request) -> TranscodeDispatcher:
    """The app's transcode dispatcher, which stops running tasks; 503 when the backend runs without one."""
    dispatcher: TranscodeDispatcher | None = getattr(request.app.state, "transcode_dispatcher", None)
    if dispatcher is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="transcode dispatcher unavailable; cannot stop a running task",
        )
    return dispatcher
