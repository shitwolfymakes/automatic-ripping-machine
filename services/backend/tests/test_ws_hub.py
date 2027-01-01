"""WSHub fan-out, throttle, and persist semantics."""

from __future__ import annotations

import asyncio
from typing import Any


from arm_backend.ws.hub import PROGRESS_REPLAY_TTL_SECONDS, PROGRESS_THROTTLE_SECONDS, WSHub


class _FakeWS:
    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []
        self.fail_send = False
        self.attempts = 0

    async def send_json(self, frame: dict[str, Any]) -> None:
        self.attempts += 1
        if self.fail_send:
            raise ConnectionError("simulated send failure")
        self.sent.append(frame)


class _FakeSession:
    def __init__(self) -> None:
        self.added: list[Any] = []
        self.flushed = 0

    def add(self, obj: Any) -> None:
        self.added.append(obj)

    async def flush(self) -> None:
        self.flushed += 1


async def test_subscribe_then_emit_fans_out() -> None:
    hub = WSHub()
    ws = _FakeWS()
    await hub.subscribe(ws, "ripper.events")  # type: ignore[arg-type]
    sess = _FakeSession()

    await hub.emit(
        topic="ripper.events",
        event_type="rip.started",
        payload={"job_id": "job_01JZXR7K3M5Q8N4VWA00000001"},
        job_id="job_01JZXR7K3M5Q8N4VWA00000001",
        session=sess,  # type: ignore[arg-type]
    )

    assert len(ws.sent) == 1
    assert ws.sent[0]["event_type"] == "rip.started"
    assert ws.sent[0]["topic"] == "ripper.events"
    # Persist=True path adds an Event row.
    assert len(sess.added) == 1


async def test_emit_no_subscribers_is_noop() -> None:
    hub = WSHub()
    sess = _FakeSession()
    await hub.emit(
        topic="ripper.events",
        event_type="rip.started",
        payload={},
        session=sess,  # type: ignore[arg-type]
    )
    # Still persists even without subscribers.
    assert len(sess.added) == 1


async def test_progress_topic_is_not_persisted() -> None:
    hub = WSHub()
    ws = _FakeWS()
    await hub.subscribe(ws, "ripper.progress.job_01JZXR7K3M5Q8N4VWA00000001")  # type: ignore[arg-type]
    sess = _FakeSession()

    await hub.emit(
        topic="ripper.progress.job_01JZXR7K3M5Q8N4VWA00000001",
        event_type="ripper.progress",
        payload={"track_id": "trk_1", "progress_pct": 12.3},
        persist=False,
        track_id="trk_1",
    )

    assert len(ws.sent) == 1
    assert sess.added == []


async def test_progress_throttle_collapses_bursts() -> None:
    hub = WSHub()
    ws = _FakeWS()
    await hub.subscribe(ws, "ripper.progress.job_01JZXR7K3M5Q8N4VWA00000001")  # type: ignore[arg-type]

    for pct in range(10):
        await hub.emit(
            topic="ripper.progress.job_01JZXR7K3M5Q8N4VWA00000001",
            event_type="ripper.progress",
            payload={"track_id": "trk_1", "progress_pct": pct},
            persist=False,
            track_id="trk_1",
        )

    # 10 emits within the throttle window → 1 delivery
    assert len(ws.sent) == 1
    assert ws.sent[0]["payload"]["progress_pct"] == 0


async def test_staging_progress_is_throttled_per_track_and_never_persisted() -> None:
    hub = WSHub()
    ws = _FakeWS()
    session = _FakeSession()
    await hub.subscribe(ws, "staging.progress.trk_1")  # type: ignore[arg-type]

    for done in range(5):
        await hub.emit(
            topic="staging.progress.trk_1",
            event_type="stage.progress",
            payload={"track_id": "trk_1", "bytes_done": done},
            persist=False,
            track_id="trk_1",
            session=session,  # type: ignore[arg-type]
        )

    assert [f["payload"]["bytes_done"] for f in ws.sent] == [0]
    assert session.added == []


async def test_progress_throttle_admits_after_window() -> None:
    hub = WSHub()
    ws = _FakeWS()
    await hub.subscribe(ws, "ripper.progress.job_01JZXR7K3M5Q8N4VWA00000001")  # type: ignore[arg-type]

    await hub.emit(
        topic="ripper.progress.job_01JZXR7K3M5Q8N4VWA00000001",
        event_type="ripper.progress",
        payload={"track_id": "trk_1", "progress_pct": 0.0},
        persist=False,
        track_id="trk_1",
    )
    await asyncio.sleep(PROGRESS_THROTTLE_SECONDS + 0.05)
    await hub.emit(
        topic="ripper.progress.job_01JZXR7K3M5Q8N4VWA00000001",
        event_type="ripper.progress",
        payload={"track_id": "trk_1", "progress_pct": 50.0},
        persist=False,
        track_id="trk_1",
    )
    assert len(ws.sent) == 2


async def test_progress_throttle_is_per_track() -> None:
    hub = WSHub()
    ws = _FakeWS()
    await hub.subscribe(ws, "ripper.progress.job_01JZXR7K3M5Q8N4VWA00000001")  # type: ignore[arg-type]

    await hub.emit(
        topic="ripper.progress.job_01JZXR7K3M5Q8N4VWA00000001",
        event_type="ripper.progress",
        payload={"track_id": "trk_1"},
        persist=False,
        track_id="trk_1",
    )
    await hub.emit(
        topic="ripper.progress.job_01JZXR7K3M5Q8N4VWA00000001",
        event_type="ripper.progress",
        payload={"track_id": "trk_2"},
        persist=False,
        track_id="trk_2",
    )
    # Two distinct tracks → no cross-track throttle.
    assert len(ws.sent) == 2


async def test_unsubscribe_stops_delivery() -> None:
    hub = WSHub()
    ws = _FakeWS()
    sess = _FakeSession()
    await hub.subscribe(ws, "ripper.events")  # type: ignore[arg-type]
    await hub.unsubscribe(ws, "ripper.events")  # type: ignore[arg-type]

    await hub.emit(
        topic="ripper.events",
        event_type="rip.started",
        payload={},
        session=sess,  # type: ignore[arg-type]
    )
    assert ws.sent == []


async def test_failing_subscriber_is_evicted() -> None:
    hub = WSHub()
    good = _FakeWS()
    bad = _FakeWS()
    bad.fail_send = True
    sess = _FakeSession()
    await hub.subscribe(good, "ripper.events")  # type: ignore[arg-type]
    await hub.subscribe(bad, "ripper.events")  # type: ignore[arg-type]

    await hub.emit(
        topic="ripper.events",
        event_type="rip.started",
        payload={},
        session=sess,  # type: ignore[arg-type]
    )
    assert len(good.sent) == 1
    assert hub.subscriber_count("ripper.events") == 1


async def test_disconnect_cleans_all_subscriptions() -> None:
    hub = WSHub()
    ws = _FakeWS()
    await hub.subscribe(ws, "topic_a")  # type: ignore[arg-type]
    await hub.subscribe(ws, "topic_b")  # type: ignore[arg-type]
    await hub.disconnect(ws)  # type: ignore[arg-type]
    assert hub.subscriber_count("topic_a") == 0
    assert hub.subscriber_count("topic_b") == 0


# --- progress replay ---------------------------------------------------------

_PROGRESS_TOPIC = "ripper.progress.job_01JZXR7K3M5Q8N4VWA00000001"


class _Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


async def _emit_progress(hub: WSHub, track_id: str | None, pct: float, topic: str = _PROGRESS_TOPIC) -> None:
    await hub.emit(
        topic=topic,
        event_type="ripper.progress",
        payload={"track_id": track_id, "progress_pct": pct},
        persist=False,
        track_id=track_id,
    )


async def test_replay_sends_newest_envelope_per_track() -> None:
    clock = _Clock()
    hub = WSHub(clock=clock)
    await _emit_progress(hub, "trk_1", 10)
    clock.now += PROGRESS_THROTTLE_SECONDS + 0.1
    await _emit_progress(hub, "trk_1", 20)
    await _emit_progress(hub, "trk_2", 5)

    late = _FakeWS()
    await hub.replay_progress(late, _PROGRESS_TOPIC)  # type: ignore[arg-type]

    got = {f["track_id"]: f["payload"]["progress_pct"] for f in late.sent}
    assert got == {"trk_1": 20, "trk_2": 5}
    assert len(late.sent) == 2


async def test_replay_skips_and_prunes_expired_entries() -> None:
    clock = _Clock()
    hub = WSHub(clock=clock)
    await _emit_progress(hub, "trk_1", 10)
    clock.now += PROGRESS_REPLAY_TTL_SECONDS

    late = _FakeWS()
    await hub.replay_progress(late, _PROGRESS_TOPIC)  # type: ignore[arg-type]

    assert late.sent == []
    assert hub._last_progress == {}


async def test_emit_prunes_expired_entries_of_other_topics() -> None:
    clock = _Clock()
    hub = WSHub(clock=clock)
    await _emit_progress(hub, "trk_1", 10)
    clock.now += PROGRESS_REPLAY_TTL_SECONDS + 1
    await _emit_progress(hub, "tsk_1", 1, topic="transcode.progress.tsk_1")

    assert list(hub._last_progress) == [("transcode.progress.tsk_1", "tsk_1")]


async def test_replay_sends_the_last_staging_progress_of_a_track() -> None:
    hub = WSHub(clock=_Clock())
    await _emit_progress(hub, "trk_1", 40, topic="staging.progress.trk_1")

    late = _FakeWS()
    await hub.replay_progress(late, "staging.progress.trk_1")  # type: ignore[arg-type]

    assert [(f["topic"], f["payload"]["progress_pct"]) for f in late.sent] == [("staging.progress.trk_1", 40)]


async def test_replay_only_for_the_requested_topic() -> None:
    hub = WSHub(clock=_Clock())
    await _emit_progress(hub, "trk_1", 10)
    other = _FakeWS()
    await hub.replay_progress(other, "ripper.progress.job_other")  # type: ignore[arg-type]
    assert other.sent == []


async def test_non_progress_topic_is_not_cached() -> None:
    hub = WSHub(clock=_Clock())
    await hub.emit(topic="ripper.events", event_type="x", payload={}, persist=False)
    late = _FakeWS()
    await hub.replay_progress(late, "ripper.events")  # type: ignore[arg-type]
    assert late.sent == []
    assert hub._last_progress == {}


async def test_throttled_tick_does_not_replace_cached_envelope() -> None:
    clock = _Clock()
    hub = WSHub(clock=clock)
    await _emit_progress(hub, "trk_1", 10)
    clock.now += 0.1
    await _emit_progress(hub, "trk_1", 99)

    late = _FakeWS()
    await hub.replay_progress(late, _PROGRESS_TOPIC)  # type: ignore[arg-type]
    assert [f["payload"]["progress_pct"] for f in late.sent] == [10]


async def test_replay_send_failure_evicts_socket_and_stops() -> None:
    hub = WSHub(clock=_Clock())
    await _emit_progress(hub, "trk_1", 10)
    await _emit_progress(hub, "trk_2", 5)
    bad = _FakeWS()
    bad.fail_send = True
    await hub.subscribe(bad, _PROGRESS_TOPIC)  # type: ignore[arg-type]

    await hub.replay_progress(bad, _PROGRESS_TOPIC)  # type: ignore[arg-type]

    assert hub.subscriber_count(_PROGRESS_TOPIC) == 0
    assert bad.sent == []
    assert bad.attempts == 1


async def test_replay_ends_with_the_track_reported_last() -> None:
    clock = _Clock()
    hub = WSHub(clock=clock)
    await _emit_progress(hub, "trk_1", 10)
    await _emit_progress(hub, "trk_2", 5)
    clock.now += PROGRESS_THROTTLE_SECONDS + 0.1
    await _emit_progress(hub, "trk_1", 20)

    late = _FakeWS()
    await hub.replay_progress(late, _PROGRESS_TOPIC)  # type: ignore[arg-type]

    assert [f["track_id"] for f in late.sent] == ["trk_2", "trk_1"]
