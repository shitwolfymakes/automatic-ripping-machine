"""Event retention: the dispatcher prunes settled events past the window.

A settled event is one no notification still waits on: either the dispatcher
has stamped it `notified_at`, or its type is one the dispatcher never selects
(progress and lifecycle events). An unstamped notable event is kept at any age.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta

import pytest

from arm_backend import notification_dispatcher
from arm_backend.config import Settings
from arm_backend.notification_dispatcher import MessageDispatcher, prune_events
from arm_common import Config, Event

from tests._fakes import FakeSession

NOW = datetime(2026, 12, 1, tzinfo=UTC)
OLD = NOW - timedelta(days=31)
RECENT = NOW - timedelta(days=29)


def _event(eid: str, event_type: str, emitted_at: datetime, notified_at: datetime | None = None) -> Event:
    return Event(id=eid, event_type=event_type, emitted_at=emitted_at, notified_at=notified_at, payload_json={})


def _db(retention_days: int | None = 30, now: datetime = NOW) -> FakeSession:
    old, recent = now - (NOW - OLD), now - (NOW - RECENT)
    db = FakeSession()
    db.rows["config"] = [Config(id=1, event_retention_days=retention_days)]
    db.rows["events"] = [
        _event("evt_old_notified", "rip.completed", old, notified_at=old),
        _event("evt_old_unnotable", "track.progress", old),
        _event("evt_old_pending", "rip.needs_user_input", old),
        _event("evt_recent_notified", "rip.completed", recent, notified_at=recent),
        _event("evt_recent_unnotable", "track.progress", recent),
    ]
    return db


def _ids(db: FakeSession) -> set[str]:
    return {e.id for e in db.rows["events"]}


@pytest.mark.asyncio
async def test_prune_deletes_old_settled_events_only() -> None:
    db = _db()
    pruned = await prune_events(db, now=NOW)
    assert pruned == 2
    # Recent rows stay, and an old notable event the dispatcher has not
    # stamped yet is never dropped before its notification goes out.
    assert _ids(db) == {"evt_old_pending", "evt_recent_notified", "evt_recent_unnotable"}
    assert db.committed == 1


@pytest.mark.asyncio
async def test_prune_with_retention_zero_keeps_everything() -> None:
    db = _db(retention_days=0)
    assert await prune_events(db, now=NOW) == 0
    assert len(db.rows["events"]) == 5
    assert db.call_log == ["execute"]


@pytest.mark.asyncio
async def test_prune_uses_the_default_window_without_a_config_row() -> None:
    db = _db()
    db.rows["config"] = []
    assert await prune_events(db, now=NOW) == 2


@pytest.mark.asyncio
async def test_prune_deletes_in_bounded_batches(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(notification_dispatcher, "EVENT_PRUNE_BATCH", 2)
    db = _db()
    db.rows["events"] = [_event(f"evt_{i}", "rip.completed", OLD, notified_at=OLD) for i in range(5)]
    assert await prune_events(db, now=NOW) == 5
    assert db.rows["events"] == []
    # 2 + 2 + 1: the short batch ends the pass; each batch commits on its own.
    assert db.committed == 3


@pytest.mark.asyncio
async def test_prune_logs_the_count(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG, logger="arm_backend.notification_dispatcher")
    await prune_events(_db(), now=NOW)
    assert "pruned 2 events older than 30 days" in caplog.text
    caplog.clear()
    await prune_events(_db(), now=RECENT - timedelta(days=1))
    assert "pruned 0 events older than 30 days" in caplog.text


def _factory(db: FakeSession):
    class _Ctx:
        async def __aenter__(self) -> FakeSession:
            return db

        async def __aexit__(self, *a: object) -> None:
            return None

    return lambda: _Ctx()


@pytest.mark.asyncio
async def test_dispatcher_prunes_at_most_once_per_interval(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = [1000.0]
    monkeypatch.setattr(notification_dispatcher.time, "monotonic", lambda: clock[0])
    db = _db(now=datetime.now(UTC))
    d = MessageDispatcher(settings=Settings(), db_factory=_factory(db), listeners=[])  # type: ignore[arg-type]
    await d._maybe_prune()
    assert _ids(db) == {"evt_old_pending", "evt_recent_notified", "evt_recent_unnotable"}

    db.rows["events"].append(_event("evt_late", "track.progress", datetime.now(UTC) - timedelta(days=31)))
    clock[0] += notification_dispatcher.EVENT_PRUNE_INTERVAL_SECONDS - 1
    await d._maybe_prune()
    assert "evt_late" in _ids(db)

    clock[0] += 1
    await d._maybe_prune()
    assert "evt_late" not in _ids(db)


@pytest.mark.asyncio
async def test_run_loop_prunes_and_survives_a_failing_prune(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []
    d = MessageDispatcher(settings=Settings(), db_factory=_factory(FakeSession()), listeners=[])  # type: ignore[arg-type]
    d._tick_interval = 0  # type: ignore[assignment]

    async def _tick() -> None:
        calls.append("tick")

    async def _prune() -> None:
        calls.append("prune")
        if calls.count("prune") == 2:
            d.stop()
        raise RuntimeError("prune boom")

    monkeypatch.setattr(d, "_tick", _tick)
    monkeypatch.setattr(d, "_maybe_prune", _prune)
    await d.run()
    # A failed prune is logged and the loop keeps ticking.
    assert calls == ["tick", "prune", "tick", "prune"]
