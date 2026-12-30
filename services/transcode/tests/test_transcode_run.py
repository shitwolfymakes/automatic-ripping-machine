"""Characterisation tests for `arm_transcode.main.run` and its `_on_cancel` closure."""

from __future__ import annotations

import logging
import ssl
import sys
import threading
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

import arm_transcode.main as m
from arm_common import ContainerFormat, MediaType, TranscodeTool
from arm_common.schemas import HardwareCaps, MusicTags, TranscodePresetView, WSEnvelope
from arm_common.transcode_behaviours import ResolvedBehaviours
from arm_transcode.heartbeat import ProgressState
from arm_transcode.stop import EncodeStopped, StopRequest


def _handbrake_preset(*, preset_ref: str | None, extra_args: str | None = None) -> TranscodePresetView:
    return TranscodePresetView(
        id="p1",
        name="AMD HEVC",
        media_type=MediaType.MOVIE,
        is_builtin=True,
        tool=TranscodeTool.HANDBRAKE,
        preset_ref=preset_ref,
        handbrake_settings=None,
        family_bases=None,
        behaviours=None,
        imported=False,
        container=ContainerFormat.MKV,
        encoder="vaapi_h265",
        extra_args=extra_args,
        created_by_user_id=None,
        created_at=None,
        updated_at=None,
    )


class Harness:
    """Records every boundary call made by `run`."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, Any]] = []
        self.api_kwargs: dict[str, Any] = {}
        self.ws_kwargs: dict[str, Any] = {}
        self.pump_kwargs: dict[str, Any] = {}
        self.log_ctx_kwargs: dict[str, Any] = {}
        self.encoder_kwargs: dict[str, Any] = {}
        self.subscriptions: list[tuple[str, Callable[[WSEnvelope], Awaitable[None]]]] = []
        self.inside = False
        self.claim_inside: bool | None = None
        self.encoder_inside: bool | None = None
        self.register_kwargs: dict[str, Any] = {}
        self.fail_kwargs: list[tuple[Any, ...]] = []
        self.complete_kwargs: dict[str, Any] = {}
        self.size = 4242
        self.encoder_exc: BaseException | None = None
        self.lose_claim_during_encode = False
        self.cancel_during_encode = False
        self.register_exc: BaseException | None = None
        self.claim_exc: BaseException | None = None
        self.shipped: list[logging.LogRecord] = []
        self.cover: tuple[bytes, str] | None = None
        self.cover_exc: BaseException | None = None
        self.cover_seen: bytes | None = None
        self.response = SimpleNamespace(
            task=SimpleNamespace(
                output_path="Movies/Film/film.mkv", source_track_id="trk1", session_application_id="sa1"
            ),
            source_track=SimpleNamespace(job_id="job1", duration_seconds=123, index=3, kind="video_title"),
            transcode_preset=_handbrake_preset(preset_ref="x"),
            behaviours=ResolvedBehaviours(deinterlace=False, hw_decode=True),
            source_path="/staging/in.mkv",
            media_root="/media",
            music_tags=None,
        )

    def names(self) -> list[str]:
        return [n for n, _ in self.calls]


@pytest.fixture
def h(monkeypatch: pytest.MonkeyPatch) -> Harness:
    hs = Harness()
    monkeypatch.setenv("ARM_TRANSCODE_TASK_ID", "t1")
    monkeypatch.setenv("ARM_BACKEND_URL", "https://backend:8443")
    monkeypatch.setenv("ARM_SERVICE_TOKEN", "tok")
    monkeypatch.setenv("HOSTNAME", "host1")

    monkeypatch.setattr(m, "configure_service_logging", lambda *a, **k: None)
    # run() wraps both crash hooks and adds the shipper's handler to the root logger; undo both after the test.
    monkeypatch.setattr(sys, "excepthook", sys.excepthook)
    monkeypatch.setattr(threading, "excepthook", threading.excepthook)
    root = logging.getLogger()
    monkeypatch.setattr(root, "handlers", list(root.handlers))

    class ShippedRecords(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            hs.shipped.append(record)

    class FakeShipper:
        def __init__(self, **_kwargs: Any) -> None:
            self.handler = ShippedRecords()

        def start(self) -> None:
            hs.calls.append(("shipper.start", None))

        def flush(self, timeout: float) -> bool:
            # How many records the shipper had seen when the flush ran: what this flush carries.
            hs.calls.append(("flush", len(hs.shipped)))
            return True

        def close(self, timeout: float) -> None:
            return None

    class FakeApi:
        def __init__(self, **kwargs: Any) -> None:
            hs.api_kwargs = kwargs

        async def register(self, **kwargs: Any) -> Any:
            hs.calls.append(("register", kwargs))
            hs.register_kwargs = kwargs
            if hs.register_exc is not None:
                raise hs.register_exc
            return hs.response

        async def cover_art(self, task_id: str) -> tuple[bytes, str] | None:
            hs.calls.append(("cover_art", task_id))
            if hs.cover_exc is not None:
                raise hs.cover_exc
            return hs.cover

        async def claim(self, *args: Any) -> None:
            hs.claim_inside = hs.inside
            hs.calls.append(("claim", args))
            if hs.claim_exc is not None:
                raise hs.claim_exc

        async def fail(self, *args: Any, **kwargs: Any) -> None:
            hs.calls.append(("fail", (args, kwargs)))
            hs.fail_kwargs.append((args, kwargs))

        async def complete(self, *args: Any, **kwargs: Any) -> None:
            hs.calls.append(("complete", (args, kwargs)))
            hs.complete_kwargs = {"args": args, **kwargs}

        async def close(self) -> None:
            hs.calls.append(("close", None))

    class FakeWS:
        def __init__(self, **kwargs: Any) -> None:
            hs.ws_kwargs = kwargs

        async def __aenter__(self) -> FakeWS:
            return self

        async def __aexit__(self, *exc: object) -> None:
            return None

        async def subscribe(self, topic: str, handler: Callable[[WSEnvelope], Awaitable[None]]) -> None:
            hs.calls.append(("subscribe", topic))
            hs.subscriptions.append((topic, handler))

        async def wait_until_connected(self, *, timeout: float) -> None:
            hs.calls.append(("wait_until_connected", timeout))

    class FakePump:
        def __init__(self, **kwargs: Any) -> None:
            hs.pump_kwargs = kwargs

        async def __aenter__(self) -> FakePump:
            return self

        async def __aexit__(self, *exc: object) -> None:
            return None

    @contextmanager
    def fake_log_context(**kwargs: Any) -> Iterator[None]:
        hs.log_ctx_kwargs = kwargs
        hs.inside = True
        try:
            yield
        finally:
            hs.inside = False

    async def fake_run_encoder(**kwargs: Any) -> int:
        hs.encoder_inside = hs.inside
        hs.encoder_kwargs = kwargs
        cover = kwargs.get("cover_path")
        hs.cover_seen = cover.read_bytes() if cover is not None else None
        hs.calls.append(("encode", None))
        if hs.lose_claim_during_encode:
            hs.pump_kwargs["stop"].lose_claim()
        if hs.cancel_during_encode:
            hs.pump_kwargs["stop"].cancel()
        if hs.encoder_exc is not None:
            raise hs.encoder_exc
        return hs.size

    monkeypatch.setattr(m, "BackendClient", FakeApi)
    monkeypatch.setattr(m, "LogShipper", FakeShipper)
    monkeypatch.setattr(m, "WSClient", FakeWS)
    monkeypatch.setattr(m, "HeartbeatPump", FakePump)
    monkeypatch.setattr(m, "with_log_context", fake_log_context)
    monkeypatch.setattr(m, "_run_encoder", fake_run_encoder)
    return hs


async def test_shipper_starts_after_claim_and_keeps_earlier_records(h: Harness, monkeypatch) -> None:
    # The Backend answers 403 to a log batch from a host that has not claimed
    # the task yet, so the sender may only start once the claim succeeded;
    # a record logged before then is still buffered and shipped.
    real_register = m.BackendClient.register

    async def register_and_log(self: Any, **kwargs: Any) -> Any:
        logging.getLogger("arm_transcode.test").warning("before claim")
        return await real_register(self, **kwargs)

    monkeypatch.setattr(m.BackendClient, "register", register_and_log)

    assert await m.run() == 0

    names = h.names()
    assert names.index("claim") < names.index("shipper.start") < names.index("encode")
    assert "before claim" in [r.getMessage() for r in h.shipped]


async def test_a_failed_claim_never_starts_the_shipper(h: Harness) -> None:
    h.claim_exc = RuntimeError("claim refused")

    with pytest.raises(RuntimeError, match="claim refused"):
        await m.run()

    assert "claim" in h.names()
    assert "shipper.start" not in h.names()


async def test_success(h: Harness) -> None:
    assert await m.run() == 0

    assert h.api_kwargs == {"base_url": "https://backend:8443", "service_token": "tok", "hostname": "host1"}
    ws = dict(h.ws_kwargs)
    ctx = ws.pop("ssl_context")
    assert isinstance(ctx, ssl.SSLContext)
    assert ws == {"url": "wss://backend:8443/ws", "service_token": "tok", "hostname": "host1", "task_id": "t1"}
    assert [(t) for t, _ in h.subscriptions] == ["transcoder.commands.t1"]
    assert h.names() == [
        "subscribe",
        "wait_until_connected",
        "register",
        "claim",
        "shipper.start",
        "encode",
        "flush",
        "complete",
        "close",
    ]
    assert ("wait_until_connected", 10.0) in h.calls
    assert h.register_kwargs["task_id"] == "t1"
    assert isinstance(h.register_kwargs["hw_caps"], HardwareCaps)
    assert ("claim", ("t1",)) in h.calls
    assert h.log_ctx_kwargs == {"job_id": "job1", "track_id": "trk1", "session_application_id": "sa1"}
    assert h.claim_inside is True
    assert h.encoder_inside is True

    ek = h.encoder_kwargs
    preset = h.response.transcode_preset
    assert ek["tool"] == TranscodeTool.HANDBRAKE
    assert ek["preset"] is preset
    assert ek["raw_input"] == Path("/staging/in.mkv")
    assert ek["final_output"] == Path("/media") / "Movies/Film/film.mkv"
    assert ek["duration_seconds"] == 123
    assert isinstance(ek["state"], ProgressState)
    assert h.pump_kwargs["state"] is ek["state"]
    assert h.pump_kwargs["task_id"] == "t1"
    assert h.pump_kwargs["api"] is not None
    assert h.pump_kwargs["ws"] is not None
    assert isinstance(h.pump_kwargs["stop"], StopRequest)
    assert ek["stop"] is h.pump_kwargs["stop"].event
    assert not ek["stop"].is_set()
    assert ek["music_tags"] is None
    assert ek["cover_path"] is None
    assert ek["behaviours"] is h.response.behaviours
    # No music tags, no music job: the cover is never asked for.
    assert "cover_art" not in h.names()

    assert h.complete_kwargs == {
        "args": ("t1",),
        "output_path": "Movies/Film/film.mkv",
        "size_bytes": 4242,
        "duration_seconds": 123,
    }
    assert "fail" not in h.names()
    assert h.names().count("close") == 1
    assert h.names()[-1] == "close"


async def test_music_tags_reach_the_encoder(h: Harness) -> None:
    tags = MusicTags(artist="Radiohead", track_number=1)
    h.response.music_tags = tags  # type: ignore[assignment]
    assert await m.run() == 0
    assert h.encoder_kwargs["music_tags"] is tags


async def test_cover_art_is_downloaded_for_the_encoder_and_removed_after(h: Harness) -> None:
    h.response.music_tags = MusicTags(title="Airbag")  # type: ignore[assignment]
    h.cover = (b"JPEGDATA", "image/jpeg")

    assert await m.run() == 0

    cover = h.encoder_kwargs["cover_path"]
    assert ("cover_art", "t1") in h.calls
    assert cover.suffix == ".jpg"
    assert h.cover_seen == b"JPEGDATA"
    assert not cover.exists()


async def test_png_cover_keeps_its_extension(h: Harness) -> None:
    h.response.music_tags = MusicTags()  # type: ignore[assignment]
    h.cover = (b"PNGDATA", "image/png")

    assert await m.run() == 0

    assert h.encoder_kwargs["cover_path"].suffix == ".png"


async def test_track_without_cover_art_encodes_without_one(h: Harness, caplog: pytest.LogCaptureFixture) -> None:
    h.response.music_tags = MusicTags()  # type: ignore[assignment]

    with caplog.at_level(logging.DEBUG, logger="arm_transcode.main"):
        assert await m.run() == 0

    assert h.encoder_kwargs["cover_path"] is None
    [record] = [r for r in caplog.records if r.getMessage() == "no cover art for this track"]
    assert record.levelno == logging.DEBUG


async def test_cover_of_an_unembeddable_type_is_dropped(h: Harness) -> None:
    h.response.music_tags = MusicTags()  # type: ignore[assignment]
    h.cover = (b"WEBP", "image/webp")

    assert await m.run() == 0

    assert h.encoder_kwargs["cover_path"] is None


async def test_failed_cover_download_never_fails_the_encode(h: Harness) -> None:
    h.response.music_tags = MusicTags()  # type: ignore[assignment]
    h.cover_exc = RuntimeError("backend unreachable")

    assert await m.run() == 0

    assert h.encoder_kwargs["cover_path"] is None
    assert "complete" in h.names()


async def test_none_tool_fails_task_passthrough_runs_in_backend(h: Harness) -> None:
    h.response.transcode_preset = _handbrake_preset(preset_ref="x").model_copy(update={"tool": TranscodeTool.NONE})
    assert await m.run() == 1
    assert h.fail_kwargs == [(("t1",), {"last_error": "passthrough runs in the backend"})]
    assert h.encoder_kwargs == {} and "complete" not in h.names()


async def test_no_preset_fails_task_passthrough_runs_in_backend(h: Harness) -> None:
    h.response.transcode_preset = None  # type: ignore[assignment]
    assert await m.run() == 1
    assert h.fail_kwargs == [(("t1",), {"last_error": "passthrough runs in the backend"})]
    assert h.encoder_kwargs == {} and h.names()[-1] == "close"


async def test_no_output_path_falls_back_to_media_root(h: Harness) -> None:
    h.response.task.output_path = None  # type: ignore[assignment]
    assert await m.run() == 0
    assert h.encoder_kwargs["final_output"] == Path("/media")
    assert h.complete_kwargs["output_path"] == "."


async def test_cancel_requested_reports_cancelled_and_returns_zero(h: Harness) -> None:
    h.cancel_during_encode = True
    h.encoder_exc = EncodeStopped()
    assert await m.run() == 0
    assert h.fail_kwargs == [(("t1",), {"last_error": "cancelled by user"})]
    assert "complete" not in h.names()
    assert h.names()[-1] == "close"


async def test_claim_lost_stops_without_reporting_and_returns_zero(h: Harness) -> None:
    h.lose_claim_during_encode = True
    h.encoder_exc = EncodeStopped()
    assert await m.run() == 0
    assert "fail" not in h.names()
    assert "complete" not in h.names()
    assert h.names()[-1] == "close"


async def test_claim_lost_after_the_last_progress_tick_skips_complete(h: Harness) -> None:
    h.lose_claim_during_encode = True
    assert await m.run() == 0
    assert "fail" not in h.names()
    assert "complete" not in h.names()
    assert h.names()[-1] == "close"


async def test_claim_lost_after_a_cancel_reports_nothing(h: Harness) -> None:
    """The Backend refuses /fail once the claim is gone, so a lost claim wins over a cancel."""
    h.cancel_during_encode = True
    h.lose_claim_during_encode = True
    h.encoder_exc = EncodeStopped()
    assert await m.run() == 0
    assert "fail" not in h.names()
    assert "complete" not in h.names()


async def test_long_error_is_clipped_and_returns_one(h: Harness) -> None:
    message = "x" * (m._MAX_ERROR_CHARS + 50)
    h.encoder_exc = RuntimeError(message)
    assert await m.run() == 1
    ((args, kwargs),) = h.fail_kwargs
    assert args == ("t1",)
    assert kwargs["last_error"] == m._clip_error(message)
    assert kwargs["last_error"].startswith("…(truncated)…")
    assert "complete" not in h.names()
    assert h.names()[-1] == "close"


async def test_short_error_is_passed_unchanged(h: Harness) -> None:
    h.encoder_exc = RuntimeError("boom")
    assert await m.run() == 1
    assert h.fail_kwargs == [(("t1",), {"last_error": "boom"})]
    assert h.names()[-1] == "close"


async def test_cancel_handler_sets_event_only_for_task_cancel(h: Harness) -> None:
    await m.run()
    (_, handler) = h.subscriptions[0]
    event = h.encoder_kwargs["stop"]

    def envelope(event_type: str) -> WSEnvelope:
        return WSEnvelope(
            event_id="e1",
            event_type=event_type,
            emitted_at=datetime.now(UTC),
            topic="transcoder.commands.t1",
        )

    await handler(envelope("something.else"))
    assert not event.is_set()
    await handler(envelope("task.cancel"))
    assert event.is_set()


def _cancel_envelope(event_type: str) -> WSEnvelope:
    return WSEnvelope(
        event_id="e1",
        event_type=event_type,
        emitted_at=datetime.now(UTC),
        topic="transcoder.commands.t1",
    )


async def test_cancel_listener_requests_a_stop_on_task_cancel() -> None:
    request = StopRequest()
    await m._cancel_listener(request)(_cancel_envelope("task.cancel"))
    assert request.event.is_set()
    assert not request.claim_lost


async def test_cancel_listener_ignores_other_event_types() -> None:
    request = StopRequest()
    await m._cancel_listener(request)(_cancel_envelope("something.else"))
    assert not request.event.is_set()


async def test_register_failure_propagates_and_closes(h: Harness) -> None:
    h.register_exc = ValueError("no register")
    with pytest.raises(ValueError, match="no register"):
        await m.run()
    assert "claim" not in h.names()
    assert "encode" not in h.names()
    assert h.names()[-1] == "close"
    assert h.names().count("close") == 1


async def test_plain_http_backend_gives_ws_url(h: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ARM_BACKEND_URL", "http://backend:8080")
    assert await m.run() == 0
    assert h.ws_kwargs["url"] == "ws://backend:8080/ws"


def test_backend_ssl_context_verifies_certificates() -> None:
    ctx = m._backend_ssl_context()
    assert isinstance(ctx, ssl.SSLContext)
    assert ctx.verify_mode == ssl.CERT_REQUIRED
    assert ctx.check_hostname is True


class _CompleteRecorder:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def complete(self, task_id: str, **kwargs: Any) -> None:
        self.calls.append((task_id, kwargs))


async def test_report_complete_sends_path_relative_to_media_root() -> None:
    api = _CompleteRecorder()
    await m._report_complete(
        api=api,  # type: ignore[arg-type]
        task_id="t1",
        planned_output="Movies/a.mkv",
        size=5,
        duration=7,
    )
    assert api.calls == [("t1", {"output_path": "Movies/a.mkv", "size_bytes": 5, "duration_seconds": 7})]


def _events(caplog: pytest.LogCaptureFixture) -> dict[str, logging.LogRecord]:
    return {r.event: r for r in caplog.records if hasattr(r, "event") and r.levelno >= logging.INFO}  # type: ignore[attr-defined]


async def test_successful_task_logs_its_lifecycle_at_info(h: Harness, caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.INFO, logger="arm_transcode.main"):
        assert await m.run() == 0
    ev = _events(caplog)
    assert list(ev) == ["transcode.claimed", "transcode.started", "transcode.completed"]
    claimed = ev["transcode.claimed"]
    assert "/staging/in.mkv" in claimed.getMessage()
    assert claimed.fields["track_index"] == 3  # type: ignore[attr-defined]
    assert claimed.fields["track_kind"] == "video_title"  # type: ignore[attr-defined]
    started = ev["transcode.started"]
    assert started.fields["tool"] == "handbrake"  # type: ignore[attr-defined]
    assert "(x)" in started.getMessage()
    done = ev["transcode.completed"]
    assert "/media/Movies/Film/film.mkv" in done.getMessage()
    assert done.fields["size_bytes"] == 4242  # type: ignore[attr-defined]
    assert "elapsed_seconds" in done.fields  # type: ignore[attr-defined]
    assert started.fields["preset_ref"] == "x"  # type: ignore[attr-defined]


async def test_completed_event_is_shipped_before_the_task_turns_terminal(
    h: Harness, caplog: pytest.LogCaptureFixture
) -> None:
    """The completed line goes out with the flush that precedes /complete, not on the shipper's close at exit."""
    with caplog.at_level(logging.INFO, logger="arm_transcode.main"):
        assert await m.run() == 0
    flushes_before_complete = [n for name, n in h.calls[: h.names().index("complete")] if name == "flush"]
    completed_at = [getattr(r, "event", None) for r in h.shipped].index("transcode.completed")
    assert flushes_before_complete and completed_at < flushes_before_complete[-1]


async def test_lost_claim_logs_no_lifecycle_end(h: Harness, caplog: pytest.LogCaptureFixture) -> None:
    """A lost claim ends silently: neither cancelled nor completed is logged, since nothing is reported."""
    h.lose_claim_during_encode = True
    h.encoder_exc = EncodeStopped()
    with caplog.at_level(logging.INFO, logger="arm_transcode.main"):
        assert await m.run() == 0
    assert list(_events(caplog)) == ["transcode.claimed", "transcode.started"]


async def test_failed_event_carries_the_clipped_reason(h: Harness, caplog: pytest.LogCaptureFixture) -> None:
    """The reason in the event is the same bounded tail `last_error` gets."""
    h.encoder_exc = RuntimeError("x" * (m._MAX_ERROR_CHARS + 10) + "decisive line")
    with caplog.at_level(logging.INFO, logger="arm_transcode.main"):
        assert await m.run() == 1
    reason = _events(caplog)["transcode.failed"].fields["reason"]  # type: ignore[attr-defined]
    assert reason.startswith("…(truncated)…") and reason.endswith("decisive line")
    assert len(reason) <= m._MAX_ERROR_CHARS + len("…(truncated)…\n")
    assert h.fail_kwargs == [(("t1",), {"last_error": reason})]


async def test_started_line_omits_an_absent_preset_ref(h: Harness, caplog: pytest.LogCaptureFixture) -> None:
    h.response.transcode_preset = _handbrake_preset(preset_ref=None)
    with caplog.at_level(logging.INFO, logger="arm_transcode.main"):
        assert await m.run() == 0
    assert "(" not in _events(caplog)["transcode.started"].getMessage()


async def test_cancelled_task_logs_the_cancel_at_info(h: Harness, caplog: pytest.LogCaptureFixture) -> None:
    h.cancel_during_encode = True
    h.encoder_exc = EncodeStopped()
    with caplog.at_level(logging.INFO, logger="arm_transcode.main"):
        assert await m.run() == 0
    ev = _events(caplog)
    assert list(ev) == ["transcode.claimed", "transcode.started", "transcode.cancelled"]
    assert "elapsed_seconds" in ev["transcode.cancelled"].fields  # type: ignore[attr-defined]


async def test_failed_task_logs_the_reason_at_error(h: Harness, caplog: pytest.LogCaptureFixture) -> None:
    h.encoder_exc = RuntimeError("encoder exploded")
    with caplog.at_level(logging.INFO, logger="arm_transcode.main"):
        assert await m.run() == 1
    ev = _events(caplog)
    assert list(ev) == ["transcode.claimed", "transcode.started", "transcode.failed"]
    failed = ev["transcode.failed"]
    assert failed.levelno == logging.ERROR
    assert failed.exc_info is not None
    assert failed.fields["reason"] == "encoder exploded"  # type: ignore[attr-defined]


async def test_startup_line_logs_at_debug(h: Harness, caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.DEBUG, logger="arm_transcode.main"):
        assert await m.run() == 0
    [record] = [r for r in caplog.records if r.getMessage().startswith("transcoder starting")]
    assert record.levelno == logging.DEBUG


@pytest.mark.parametrize("output_path", ["../etc/x.mkv", "/etc/x.mkv"])
async def test_output_path_outside_media_root_fails_before_encoding(h: Harness, output_path: str) -> None:
    h.response.task.output_path = output_path
    assert await m.run() == 1
    assert h.encoder_kwargs == {}
    ((args, kwargs),) = h.fail_kwargs
    assert args == ("t1",)
    assert "escapes" in kwargs["last_error"]
    assert "complete" not in h.names()


async def test_symlinked_library_folder_reports_the_planned_output_path(h: Harness, tmp_path: Path) -> None:
    """A library folder that is a symlink inside the media root still reports the planned path, not the resolved one.

    The Backend matches stored output paths as strings to find which job owns a path.
    """
    media_root = tmp_path / "media"
    (media_root / "disk2" / "Movies").mkdir(parents=True)
    (media_root / "Movies").symlink_to(media_root / "disk2" / "Movies")
    h.response.media_root = str(media_root)
    h.response.task.output_path = "Movies/X/X.mkv"
    assert await m.run() == 0
    assert h.encoder_kwargs["final_output"] == (media_root / "disk2" / "Movies" / "X" / "X.mkv").resolve()
    assert h.complete_kwargs["output_path"] == "Movies/X/X.mkv"
