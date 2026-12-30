"""Pre-checks a router runs before it commands a drive's ripper."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi import HTTPException, status

from arm_common import Drive

# The ripper posts a heartbeat every HEARTBEAT_INTERVAL_SECONDS (currently 30s); a 90s window forgives
# heartbeats delayed by transient network blips while still catching a ripper that stopped beating. A
# command sent past it would reach nobody, so it is refused instead. `drive_health._STALE_AFTER` is the
# looser, operator-facing counterpart.
MEDIA_STATUS_FRESHNESS = timedelta(seconds=90)


def require_ripper_online(drive: Drive) -> None:
    """409 unless the drive is connected and its ripper's heartbeat is fresh enough to act on a command."""
    if not drive.present:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="the drive is not connected")
    if drive.media_status_at is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="the drive's ripper is offline (no heartbeat yet)",
        )
    age = datetime.now(timezone.utc) - drive.media_status_at
    if age >= MEDIA_STATUS_FRESHNESS:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"the drive's ripper is offline (last heartbeat {int(age.total_seconds())}s ago)",
        )
