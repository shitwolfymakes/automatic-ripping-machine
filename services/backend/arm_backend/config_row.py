"""Reads the config singleton row: the one query every reader shares, and its locked form for writers that merge
into the row."""

from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from arm_backend.constants import CONFIG_SINGLETON_ID
from arm_common import Config


async def load_config_or_none(db: AsyncSession) -> Config | None:
    """The config singleton, or None before the seeder has written it."""
    return (await db.execute(select(Config).where(col(Config.id) == CONFIG_SINGLETON_ID))).scalar_one_or_none()


async def load_config_for_update(db: AsyncSession) -> Config | None:
    """The config singleton read afresh and locked until this transaction ends, or None before the seeder has
    written it. A writer that merges into the row (the provider settings JSON, where each provider and field is one
    key of one column) reads it here: it sees every change committed before it, and the next such writer waits for
    its commit, so concurrent saves of different settings all survive."""
    query = (
        select(Config)
        .where(col(Config.id) == CONFIG_SINGLETON_ID)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    return (await db.execute(query)).scalar_one_or_none()
