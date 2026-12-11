"""PATCH /api/jobs/{id}: disabling a staged track releases its stage; enabling a finished track stages it."""

from __future__ import annotations

import secrets
from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

from arm_backend import early_staging
from arm_backend.db import get_session
from arm_backend.jwt_utils import issue_access_token
from arm_backend.routers import jobs as jobs_router
from arm_common import Config, StageStatus, TrackStage, User
from arm_common.models import Track
from tests._stage_env import JOB, Env, add_job, add_stage, add_track
from tests._identify_app import install


@pytest.fixture
def woken(monkeypatch: pytest.MonkeyPatch, env: Env) -> list[int]:
    calls: list[int] = []
    monkeypatch.setattr(early_staging, "settings", env.settings)
    monkeypatch.setattr(early_staging, "stager_running", lambda: True)
    monkeypatch.setattr(early_staging, "wake_active_stager", lambda: calls.append(1))
    return calls


async def _patch_excluded(env: Env, track_id: str, excluded: bool) -> httpx.Response:
    key = secrets.token_bytes(32)
    app = FastAPI()
    app.state.signing_key = key
    app.state.ws_hub = env.hub
    install(app)
    app.include_router(jobs_router.router)

    async def _session() -> AsyncIterator[AsyncSession]:
        async with env.factory() as db:
            yield db

    app.dependency_overrides[get_session] = _session
    async with env.factory() as db:
        if await db.get(User, "usr_admin") is None:
            db.add(User(id="usr_admin", username="admin", password_hash="x", password_must_change=False))
            await db.commit()
        if await db.get(Config, 1) is None:
            db.add(Config(id=1))
            await db.commit()
    token, _ = issue_access_token("usr_admin", "admin", key)
    body = {"tracks": [{"track_id": track_id, "excluded": excluded}]}
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        return await client.patch(f"/api/jobs/{JOB}", json=body, headers={"Authorization": f"Bearer {token}"})


async def _rows(env: Env) -> list[TrackStage]:
    async with env.factory() as db:
        return list((await db.execute(select(TrackStage))).scalars().all())


async def test_disabling_a_staged_track_releases_its_stage(env: Env, woken: list[int]) -> None:
    async with env.factory() as db:
        await add_job(db)
        track = await add_track(env, db)
        stage = await add_stage(env, db, track, status=StageStatus.STAGED)
        staged = Path(stage.dest_path)
        staged.parent.mkdir(parents=True, exist_ok=True)
        staged.write_bytes(b"staged")
        await db.commit()
    r = await _patch_excluded(env, "trk_a", True)
    assert r.status_code == 200, r.text
    assert await _rows(env) == []
    assert not staged.exists()
    async with env.factory() as db:
        assert (await db.get(Track, "trk_a")).excluded is True  # type: ignore[union-attr]


async def test_enabling_a_finished_track_stages_it_again(env: Env, woken: list[int]) -> None:
    async with env.factory() as db:
        await add_job(db)
        track = await add_track(env, db)
        track.excluded = True
        await db.commit()
    r = await _patch_excluded(env, "trk_a", False)
    assert r.status_code == 200, r.text
    assert [(s.track_id, s.status) for s in await _rows(env)] == [("trk_a", StageStatus.PENDING)]
    assert woken == [1]


async def test_an_edit_that_leaves_excluded_alone_does_not_touch_stages(env: Env, woken: list[int]) -> None:
    async with env.factory() as db:
        await add_job(db)
        await add_track(env, db)
        await db.commit()
    r = await _patch_excluded(env, "trk_a", False)
    assert r.status_code == 200, r.text
    assert await _rows(env) == []
    assert woken == []
