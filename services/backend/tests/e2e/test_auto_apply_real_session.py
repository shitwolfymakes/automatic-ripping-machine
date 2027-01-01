"""Real-session (aiosqlite) tests for an automatic apply whose hold, or whose apply, fails.

A real `AsyncSession.rollback()` expires every loaded instance, and reading an expired attribute outside an
awaited load raises `MissingGreenlet`. FakeSession's no-op rollback cannot show this, as in
`test_redrain_real_session.py`. Rip-complete builds its response from the job after the hook, so the job has
to stay readable too.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlmodel import SQLModel, select

import arm_common.models  # noqa: F401  (populate SQLModel.metadata)
from arm_backend import auto_session
from arm_backend.auto_session import ApplySessionOutcome, maybe_auto_apply_session
from arm_backend.path_template import TemplateValidationError
from arm_common import (
    DiscType,
    Job,
    JobStatus,
    MediaType,
    ParkedReason,
    Session,
    SessionApplication,
    SessionApplicationStatus,
)
from tests.e2e.test_dispatcher_real_session import _restore_column_types, _retype_pg_columns_to_json


@pytest.fixture
async def db(tmp_path: Path) -> AsyncIterator[AsyncSession]:
    saved = _retype_pg_columns_to_json()
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/x.db")
    try:
        async with engine.begin() as conn:
            await conn.run_sync(SQLModel.metadata.create_all)
        async with async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)() as session:
            session.add(Job(id="job_1", drive_id=None, disc_type=DiscType.DVD, status=JobStatus.RIPPED))
            await session.commit()
            yield session
    finally:
        await engine.dispose()
        _restore_column_types(saved)


@pytest.fixture(autouse=True)
def routed(monkeypatch: pytest.MonkeyPatch) -> None:
    """`ses_x` is routed to the job and nothing holds the automatic apply back."""

    async def nothing_holds_it(*_a: Any) -> None:
        return None

    async def session_id(*_a: Any) -> str:
        return "ses_x"

    monkeypatch.setattr(auto_session, "auto_apply_held_back", nothing_holds_it)
    monkeypatch.setattr(auto_session, "resolve_routed_session_id", session_id)


def _apply_ends(monkeypatch: pytest.MonkeyPatch, result: ApplySessionOutcome | Exception) -> None:
    async def apply(*_a: Any, **_k: Any) -> ApplySessionOutcome:
        if isinstance(result, Exception):
            raise result
        return result

    monkeypatch.setattr(auto_session, "apply_session_internal", apply)


async def _job(db: AsyncSession) -> Job:
    return (await db.execute(select(Job).where(Job.id == "job_1"))).scalar_one()


def _refused(reason: Any) -> ApplySessionOutcome:
    """An apply refused for `reason`, carrying the parked reason the real refusal outcomes carry."""
    return ApplySessionOutcome(
        application=None,
        tasks=[],
        collisions=[],
        idempotent=False,
        skipped_reason=reason,
        parked_reason=ParkedReason(reason),
    )


@pytest.mark.parametrize(
    "result",
    [TemplateValidationError("no {year}"), _refused("collisions"), _refused("media_mismatch")],
    ids=["template", "collisions", "media mismatch"],
)
async def test_a_hold_for_a_session_deleted_meanwhile_is_logged_and_the_job_stays_readable(
    db: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    result: ApplySessionOutcome | Exception,
) -> None:
    _apply_ends(monkeypatch, result)
    job = await _job(db)

    with caplog.at_level(logging.ERROR, logger="arm_backend.auto_session"):
        await maybe_auto_apply_session(db, job, None)  # type: ignore[arg-type]

    assert "auto-apply: holding session_id=ses_x on job_id=job_1 failed" in caplog.text
    assert job.status == JobStatus.RIPPED
    assert (await db.execute(select(SessionApplication))).scalars().all() == []


@pytest.mark.parametrize(
    ("error", "logged"),
    [
        (IntegrityError("insert", {}, Exception("dup")), "auto-apply skipped: integrity error"),
        (RuntimeError("database gone"), "auto-apply unexpected error"),
    ],
)
async def test_a_failed_automatic_apply_is_logged_and_the_job_stays_readable(
    db: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    error: Exception,
    logged: str,
) -> None:
    _apply_ends(monkeypatch, error)
    job = await _job(db)

    with caplog.at_level(logging.WARNING, logger="arm_backend.auto_session"):
        await maybe_auto_apply_session(db, job, None)  # type: ignore[arg-type]

    assert f"{logged} session_id=ses_x job_id=job_1" in caplog.text
    assert job.status == JobStatus.RIPPED


async def test_a_job_that_cannot_be_reloaded_after_a_failed_apply_is_logged(
    db: AsyncSession, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    _apply_ends(monkeypatch, RuntimeError("database gone"))
    job = await _job(db)

    async def refresh(*_a: Any, **_k: Any) -> None:
        raise RuntimeError("still gone")

    monkeypatch.setattr(db, "refresh", refresh)
    with caplog.at_level(logging.WARNING, logger="arm_backend.auto_session"):
        await maybe_auto_apply_session(db, job, None)  # type: ignore[arg-type]

    assert "auto-apply: reloading job_id=job_1 after a rollback failed" in caplog.text


async def test_a_hold_reuses_the_row_already_parked_for_the_session(
    db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    db.add(
        Session(id="ses_x", name="Movies", media_type=MediaType.MOVIE, rip_preset_id="rip_x", output_path_template="x")
    )
    db.add(
        SessionApplication(
            id="sap_1",
            session_id="ses_x",
            job_id="job_1",
            status=SessionApplicationStatus.WAITING_IDENTIFY,
            overwrite=False,
        )
    )
    await db.commit()
    _apply_ends(monkeypatch, _refused("collisions"))

    await maybe_auto_apply_session(db, await _job(db), None)  # type: ignore[arg-type]

    (application,) = (await db.execute(select(SessionApplication))).scalars().all()
    assert (application.id, application.parked_reason) == ("sap_1", ParkedReason.COLLISIONS)
