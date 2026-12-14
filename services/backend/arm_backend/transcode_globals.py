"""The global transcode behaviour settings, read from the config row."""

from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from arm_backend.constants import CONFIG_SINGLETON_ID
from arm_common import Config
from arm_common.transcode_behaviours import GlobalBehaviours


def global_behaviours(cfg: Config | None) -> GlobalBehaviours:
    """The six global behaviour settings; the defaults when there is no config row."""
    if cfg is None:
        return GlobalBehaviours()
    return GlobalBehaviours(
        deinterlace=cfg.transcode_deinterlace,
        hw_decode=cfg.transcode_hw_decode,
        ten_bit=cfg.transcode_ten_bit,
        language_lists=cfg.transcode_language_lists,
        audio_languages=list(cfg.audio_languages or []),
        subtitle_languages=list(cfg.subtitle_languages or []),
    )


async def load_global_behaviours(db: AsyncSession) -> GlobalBehaviours:
    """`global_behaviours` of the config row read through `db`."""
    cfg = (await db.execute(select(Config).where(col(Config.id) == CONFIG_SINGLETON_ID))).scalar_one_or_none()
    return global_behaviours(cfg)
