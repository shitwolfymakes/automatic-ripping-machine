"""The on-demand TheDiscDB snapshot refresh route."""

from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncSession

from arm_backend.auth import require_writer
from arm_backend.db import get_session
from arm_backend.metadata.providers.thediscdb.refresh import RefreshBusy, refresh as thediscdb_refresh
from arm_backend.metadata.providers.thediscdb.refresh import refresh_running as thediscdb_refresh_running
from arm_backend.metadata.providers.thediscdb.settings import snapshot_path
from arm_backend.metadata.providers.thediscdb.stamp import stamp_refreshed

router = APIRouter(prefix="/api/system", tags=["system"])


@router.post("/thediscdb/refresh", dependencies=[Depends(require_writer)])
async def thediscdb_refresh_now(request: Request, session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    """Rebuild the TheDiscDB snapshot index from GitHub, on demand."""
    if thediscdb_refresh_running():
        raise HTTPException(status_code=409, detail="thediscdb refresh already in progress")
    try:
        count = await thediscdb_refresh(request.app.state.http, snapshot_path())
    except RefreshBusy as e:
        # The daily loop took the lock between the check above and the call.
        raise HTTPException(status_code=409, detail=str(e)) from e
    except Exception as e:  # noqa: BLE001 — network/tar/sqlite: report, keep old index
        raise HTTPException(status_code=502, detail=f"thediscdb refresh failed: {e}") from e
    now = datetime.now(timezone.utc)
    await stamp_refreshed(session, now)
    return {"discs": count, "refreshed_at": now.isoformat()}
