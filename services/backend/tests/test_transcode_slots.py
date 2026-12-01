"""The transcode limits read and the per-pool slot budget."""

from __future__ import annotations

from arm_backend.constants import CONFIG_SINGLETON_ID
from arm_backend.transcode_queue import PoolLimits, pool_limits
from arm_common import Config
from tests._fakes import FakeSession


async def test_pool_limits_reads_config_and_env_seed() -> None:
    db = FakeSession()
    db.rows["config"] = [
        Config(
            id=CONFIG_SINGLETON_ID,
            max_parallel_transcodes=3,
            max_parallel_cpu_transcodes=2,
            max_parallel_audio_transcodes=4,
        )
    ]
    assert await pool_limits(db, default_total=9) == PoolLimits(total=3, cpu=2, audio=4)  # type: ignore[arg-type]

    db.rows["config"][0].max_parallel_transcodes = None
    assert (await pool_limits(db, default_total=9)).total == 9  # type: ignore[arg-type]


async def test_pool_limits_without_a_config_row_uses_the_defaults() -> None:
    from arm_backend.config import settings

    limits = await pool_limits(FakeSession())  # type: ignore[arg-type]
    assert limits == PoolLimits(total=settings.MAX_PARALLEL_TRANSCODES, cpu=1, audio=8)
