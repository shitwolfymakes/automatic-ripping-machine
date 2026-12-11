"""Concurrent config PATCHes that save different providers' settings both survive: each PATCH reads the config row
afresh under a row lock and merges only the providers and fields it carries into the one provider settings column."""

from __future__ import annotations

import asyncio
import copy
import secrets
from typing import Any

import httpx
from fastapi import FastAPI

from arm_backend.auth import require_writer
from arm_backend.db import get_session
from arm_backend.routers import config as config_router
from arm_common import Config, User

from tests._fakes import _Result


class _Database:
    """The committed config row, as a real database holds it, with its row lock."""

    def __init__(self) -> None:
        self.provider_settings: dict[str, Any] = {"thediscdb": {"enabled": True, "refresh_days": 7}}
        self.lock = asyncio.Lock()


class _Session:
    """One request's transaction: every read is a snapshot of what is committed (as a real session sees it), a
    locked read holds the row lock until commit, and commit writes the row back. Each read waits a moment,
    so two requests interleave between their read and their commit."""

    def __init__(self, database: _Database) -> None:
        self._db = database
        self._row: Config | None = None
        self._holds = False

    async def execute(self, stmt: Any) -> _Result:
        if stmt._for_update_arg is not None and not self._holds:
            await self._db.lock.acquire()
            self._holds = True
        self._row = Config(
            id=1,
            provider_settings=copy.deepcopy(self._db.provider_settings),
            auto_transcode_on_idle=False,
            auto_rip_on_insert=True,
            block_on_miss=True,
            notification_apprise_urls=[],
            notifications_enabled=False,
        )
        await asyncio.sleep(0.01)
        return _Result([self._row])

    def add(self, obj: object) -> None:
        del obj

    async def refresh(self, obj: object) -> None:
        del obj

    async def commit(self) -> None:
        assert self._row is not None
        self._db.provider_settings = copy.deepcopy(self._row.provider_settings)
        self._release()

    async def close(self) -> None:
        self._release()

    def _release(self) -> None:
        if self._holds:
            self._holds = False
            self._db.lock.release()


def _app(database: _Database) -> FastAPI:
    app = FastAPI()
    app.state.signing_key = secrets.token_bytes(32)
    app.include_router(config_router.router)

    async def _session() -> Any:
        session = _Session(database)
        try:
            yield session
        finally:
            await session.close()

    app.dependency_overrides[get_session] = _session
    app.dependency_overrides[require_writer] = lambda: User(
        id="usr_admin", username="admin", password_hash="x", password_must_change=False
    )
    return app


async def test_interleaved_saves_of_two_providers_keys_both_survive() -> None:
    database = _Database()
    transport = httpx.ASGITransport(app=_app(database))
    async with httpx.AsyncClient(transport=transport, base_url="http://arm") as client:
        tmdb, omdb = await asyncio.gather(
            client.patch("/api/config", json={"provider_settings": {"tmdb": {"api_key": "tmdb-key"}}}),
            client.patch("/api/config", json={"provider_settings": {"omdb": {"api_key": "omdb-key"}}}),
        )
    assert tmdb.status_code == omdb.status_code == 200, (tmdb.text, omdb.text)
    assert database.provider_settings == {
        "thediscdb": {"enabled": True, "refresh_days": 7},
        "tmdb": {"api_key": "tmdb-key"},
        "omdb": {"api_key": "omdb-key"},
    }


async def test_interleaved_saves_of_one_providers_two_fields_both_survive() -> None:
    database = _Database()
    transport = httpx.ASGITransport(app=_app(database))
    async with httpx.AsyncClient(transport=transport, base_url="http://arm") as client:
        await asyncio.gather(
            client.patch("/api/config", json={"provider_settings": {"thediscdb": {"enabled": False}}}),
            client.patch("/api/config", json={"provider_settings": {"thediscdb": {"refresh_days": 3}}}),
        )
    assert database.provider_settings == {"thediscdb": {"enabled": False, "refresh_days": 3}}
