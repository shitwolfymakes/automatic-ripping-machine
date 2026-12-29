"""Real-session (aiosqlite) test for the apply path of `POST /api/jobs/{id}/identity/match`.

The apply path expires the session before re-reading the job locked, so the write never diffs against a copy
loaded before the provider round-trip. `tests._fakes.FakeSession` only counts that expiry; on a real session any
attribute read off the expired `job` is a synchronous reload inside async code, which fails. Pinned here against
a real engine.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlmodel import SQLModel

import arm_common.models  # noqa: F401  (populate SQLModel.metadata)
from arm_backend.routers import identity as identity_router
from arm_common import DiscType, Job, JobStatus
from arm_common.schemas.identity_api import MatchRequest
from tests.e2e.test_dispatcher_real_session import (
    _restore_column_types,
    _retype_pg_columns_to_json,
)

_JOB = "job_01JZXR7K3M5Q8N4VWA00000003"


class _Orchestrator:
    def __init__(self) -> None:
        self.settled: list[str] = []

    async def settle(self, _db: AsyncSession, job: Job, _reason: str) -> None:
        self.settled.append(job.id)


async def test_applying_a_match_re_reads_the_job_after_expiring_the_session(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def _no_results(*_args: Any) -> tuple[tuple[()], dict[str, str]]:
        return (), {}

    monkeypatch.setattr(identity_router, "_run_match", _no_results)
    saved_types = _retype_pg_columns_to_json()
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/x.db")
    try:
        async with engine.begin() as conn:
            await conn.run_sync(SQLModel.metadata.create_all)
        factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
        async with factory() as db:
            db.add(
                Job(
                    id=_JOB,
                    drive_id="drv_x",
                    disc_type=DiscType.BLURAY,
                    title="Kolchak",
                    status=JobStatus.RIPPED,
                    metadata_json={},
                )
            )
            await db.commit()

        orchestrator = _Orchestrator()
        async with factory() as db:
            job = await db.get(Job, _JOB)
            assert job is not None
            preview = await identity_router._apply_match(
                db,
                job,
                MatchRequest(apply=True),
                runner=None,  # type: ignore[arg-type]  # `_run_match` is stubbed; the runner is never used
                orchestrator=orchestrator,  # type: ignore[arg-type]
            )
        assert preview.outcomes == []
        assert orchestrator.settled == [_JOB]
    finally:
        await engine.dispose()
        _restore_column_types(saved_types)
