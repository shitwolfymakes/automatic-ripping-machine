"""Record a finished snapshot refresh in TheDiscDB's settings."""

from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession

from arm_backend.config_row import load_config_for_update
from arm_backend.metadata.providers.settings_model import write_settings
from arm_backend.metadata.providers.thediscdb.settings import TheDiscDbSettings


async def stamp_refreshed(session: AsyncSession, at: datetime) -> None:
    """Write `refreshed_at` into the config row as it is now, and commit. The row is read here, locked, after the
    download: a settings save made while the snapshot downloaded (another provider's key, a switch) is kept, and
    only this one value changes. Does nothing without a config row."""
    cfg = await load_config_for_update(session)
    if cfg is None:
        return
    write_settings(cfg, TheDiscDbSettings, refreshed_at=at)
    session.add(cfg)
    await session.commit()
