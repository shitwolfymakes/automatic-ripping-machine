"""The daily TheDiscDB check: one pass refreshes a missing or stale snapshot of an enabled install."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from arm_common import Config

from arm_backend.constants import CONFIG_SINGLETON_ID
from arm_backend.metadata.providers.settings_model import settings_for
from arm_backend.metadata.providers.thediscdb import schedule
from arm_backend.metadata.providers.thediscdb.settings import TheDiscDbSettings
from arm_backend.metadata.providers.thediscdb.snapshot import INDEX_FILENAME
from tests._fakes import FakeSession

HTTP = object()
# A config row another request commits while the download runs (set by a test).
SAVED_DURING_REFRESH: list[Config | None] = []


class _SessionCtx:
    def __init__(self, db: object) -> None:
        self._db = db

    async def __aenter__(self) -> object:
        return self._db

    async def __aexit__(self, *_exc: object) -> bool:
        return False


def _cfg(**kw: Any) -> Config:
    """A config row whose TheDiscDB settings are `kw` over enabled, a 7-day interval and no refresh yet."""
    settings: dict[str, Any] = {"enabled": True, "refresh_days": 7, **kw}
    return Config(id=CONFIG_SINGLETON_ID, provider_settings={"thediscdb": settings})


def _refreshed_at(cfg: Config) -> datetime | None:
    return settings_for(cfg, TheDiscDbSettings).refreshed_at


@pytest.fixture
def world(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> tuple[FakeSession, list[tuple[object, Path]]]:
    db = FakeSession()
    calls: list[tuple[object, Path]] = []

    async def _fake_refresh(http: object, path: Path) -> int:
        calls.append((http, path))
        for saved in SAVED_DURING_REFRESH:
            db.rows["config"] = [saved] if saved is not None else []
        return 3

    monkeypatch.setattr(schedule, "SessionLocal", lambda: _SessionCtx(db))
    monkeypatch.setenv("ARM_THEDISCDB_PATH", str(tmp_path))
    monkeypatch.setattr(schedule, "refresh", _fake_refresh)
    return db, calls


async def test_a_missing_snapshot_is_refreshed_and_stamped(world: Any, tmp_path: Path) -> None:
    db, calls = world
    cfg = _cfg()
    db.rows["config"] = [cfg]
    await schedule.refresh_when_stale(HTTP)  # type: ignore[arg-type]
    assert calls == [(HTTP, tmp_path)]
    assert _refreshed_at(cfg) is not None
    assert cfg.provider_settings["thediscdb"]["refresh_days"] == 7  # the other settings are kept
    assert cfg in db.added


async def test_a_stale_snapshot_is_refreshed(world: Any, tmp_path: Path) -> None:
    db, calls = world
    (tmp_path / INDEX_FILENAME).write_bytes(b"")
    db.rows["config"] = [_cfg(refreshed_at=(datetime.now(UTC) - timedelta(days=8)).isoformat())]
    await schedule.refresh_when_stale(HTTP)  # type: ignore[arg-type]
    assert calls == [(HTTP, tmp_path)]


@pytest.mark.parametrize("rows", [[], [_cfg(enabled=False)]], ids=["no config row", "disabled"])
async def test_nothing_is_refreshed_without_an_enabled_config(world: Any, rows: list[Config]) -> None:
    db, calls = world
    db.rows["config"] = rows
    await schedule.refresh_when_stale(HTTP)  # type: ignore[arg-type]
    assert calls == [] and db.added == []


async def test_a_fresh_snapshot_is_left_alone(world: Any, tmp_path: Path) -> None:
    db, calls = world
    (tmp_path / INDEX_FILENAME).write_bytes(b"")
    refreshed_at = datetime.now(UTC) - timedelta(hours=1)
    cfg = _cfg(refreshed_at=refreshed_at.isoformat())
    db.rows["config"] = [cfg]
    await schedule.refresh_when_stale(HTTP)  # type: ignore[arg-type]
    assert calls == [] and _refreshed_at(cfg) == refreshed_at and cfg not in db.added


async def test_a_setting_saved_during_the_download_is_kept(world: Any, tmp_path: Path) -> None:
    """The refresh records itself in the config row as it is after the download: a key saved meanwhile (by another
    request, so another row object) survives, and only `refreshed_at` changes."""
    db, calls = world
    db.rows["config"] = [_cfg()]
    saved = _cfg(refresh_days=3)
    saved.provider_settings = {**saved.provider_settings, "tmdb": {"api_key": "saved-meanwhile"}}
    SAVED_DURING_REFRESH.append(saved)
    try:
        await schedule.refresh_when_stale(HTTP)  # type: ignore[arg-type]
    finally:
        SAVED_DURING_REFRESH.clear()
    assert calls == [(HTTP, tmp_path)]
    [row] = db.rows["config"]
    assert row is saved and row in db.added
    assert row.provider_settings["tmdb"] == {"api_key": "saved-meanwhile"}
    assert row.provider_settings["thediscdb"]["refresh_days"] == 3 and _refreshed_at(row) is not None


async def test_a_config_row_gone_after_the_download_records_nothing(world: Any) -> None:
    db, calls = world
    db.rows["config"] = [_cfg()]
    SAVED_DURING_REFRESH.append(None)
    try:
        await schedule.refresh_when_stale(HTTP)  # type: ignore[arg-type]
    finally:
        SAVED_DURING_REFRESH.clear()
    assert len(calls) == 1 and db.added == []
