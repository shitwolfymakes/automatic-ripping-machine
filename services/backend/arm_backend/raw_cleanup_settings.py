"""Read the raw rip cleanup settings (Settings > Ripping > Raw files).

Each setting decides whether one action also removes the job's
`/raw/<job_id>/` folder when the request does not say. A missing Config row
reads as on, the columns' default.
"""

from __future__ import annotations

from typing import Literal

from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from arm_backend.constants import CONFIG_SINGLETON_ID
from arm_common import Config

RawCleanupSetting = Literal["remove_raw_on_abandon", "remove_raw_on_delete"]


async def remove_raw_by_default(db: AsyncSession, setting: RawCleanupSetting) -> bool:
    """Whether `setting` is on in the Config singleton."""
    cfg = (await db.execute(select(Config).where(col(Config.id) == CONFIG_SINGLETON_ID))).scalar_one_or_none()
    return cfg is None or bool(getattr(cfg, setting))


async def resolve_delete_raw(db: AsyncSession, requested: bool | None, setting: RawCleanupSetting) -> bool:
    """The request's own `delete_raw` when it sent one, else `setting`."""
    if requested is not None:
        return requested
    return await remove_raw_by_default(db, setting)
