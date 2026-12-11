"""The daily TheDiscDB check: refresh the local snapshot when it is missing or older than its refresh interval."""

import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
from sqlmodel import col, select

from arm_backend.constants import CONFIG_SINGLETON_ID
from arm_backend.db import SessionLocal
from arm_backend.metadata.providers.thediscdb.refresh import refresh
from arm_backend.metadata.providers.settings_model import settings_for
from arm_backend.metadata.providers.thediscdb.settings import TheDiscDbSettings, thediscdb_enabled
from arm_backend.metadata.providers.thediscdb.stamp import stamp_refreshed
from arm_backend.metadata.providers.thediscdb.snapshot import SnapshotStore
from arm_common import Config

logger = logging.getLogger(__name__)

# How often the snapshot's age is checked.
CHECK_INTERVAL_S = 24 * 3600


async def _stale_snapshot() -> Path | None:
    """The snapshot's folder when the snapshot is enabled and absent or older than its refresh interval; else None."""
    async with SessionLocal() as session:
        cfg = (await session.execute(select(Config).where(col(Config.id) == CONFIG_SINGLETON_ID))).scalar_one_or_none()
    if cfg is None or not thediscdb_enabled(cfg):
        return None
    current = settings_for(cfg, TheDiscDbSettings)
    path = Path(current.path)
    last = current.refreshed_at
    fresh = last is not None and datetime.now(UTC) - last <= timedelta(days=current.refresh_days)
    return None if fresh and SnapshotStore(path).exists() else path


async def refresh_when_stale(http: httpx.AsyncClient) -> None:
    """Refresh the snapshot when it is enabled and absent or older than its refresh interval. A failed refresh
    raises and keeps the previous index. The config is read before the download and again, in its own transaction,
    to record the refresh (`stamp_refreshed`)."""
    path = await _stale_snapshot()
    if path is None:
        return
    count = await refresh(http, path)
    async with SessionLocal() as session:
        await stamp_refreshed(session, datetime.now(UTC))
    logger.info("thediscdb: snapshot refreshed (%d discs)", count)
