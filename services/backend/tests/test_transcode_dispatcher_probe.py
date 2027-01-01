"""Coverage for `TranscodeDispatcher.probe()` and `last_spawn_error`.

`/api/system/diagnostics` must not call the transcoder `ok` when the
docker host is unreachable or the transcode image is missing there (asking
only "is a dispatcher wired up + are host paths set" never answers
"can this dispatcher actually run a transcode right now"). `probe()` answers
that question; `last_spawn_error` remembers the most recent spawn failure so
a crash-looping container (image present, spawn itself failing) is visible
too.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from unittest.mock import MagicMock


import docker.errors

from arm_common import (
    ContainerFormat,
    GpuVendor,
    MediaType,
    Session,
    SessionApplication,
    SessionApplicationStatus,
    TranscodePreset,
    TranscodeTask,
    TranscodeTaskStatus,
    TranscodeTool,
)

import pytest

from arm_backend.docker_probe import TtlProbe

from tests._fakes import FakeSession
from tests._staged_sources import staged_by_default
from tests.test_transcode_dispatcher_full import _disp


@pytest.fixture(autouse=True)
def _staged_sources(monkeypatch: pytest.MonkeyPatch) -> None:
    staged_by_default(monkeypatch)


def _make_dispatcher():
    # _disp builds a TranscodeDispatcher with docker_client=MagicMock(); ARM_TRANSCODE_IMAGE is pinned
    # so the image-check message can be asserted on.
    return _disp(FakeSession(), ARM_TRANSCODE_IMAGE="arm-transcode:test")


def test_probe_ok_when_ping_and_image_succeed() -> None:
    d = _make_dispatcher()
    d._docker.ping.return_value = True
    assert d.probe() == (True, None)


def test_probe_reports_unreachable_host() -> None:
    d = _make_dispatcher()
    d._docker.ping.side_effect = docker.errors.DockerException("ssh: connect refused")
    ok, detail = d.probe()
    assert ok is False and "unreachable" in detail and "connect refused" in detail


def test_probe_reports_missing_image() -> None:
    d = _make_dispatcher()
    d._docker.ping.return_value = True
    d._docker.images.get.side_effect = docker.errors.ImageNotFound("nope")
    ok, detail = d.probe()
    assert ok is False and detail == "image arm-transcode:test not present on docker host"


def test_probe_reports_image_check_failure() -> None:
    """Any other docker-py exception from the image lookup (a flaky remote
    host mid-check, a malformed image reference) is caught too — same
    "the transcoder cannot run right now" answer, distinct detail text."""
    d = _make_dispatcher()
    d._docker.ping.return_value = True
    d._docker.images.get.side_effect = docker.errors.APIError("boom")
    ok, detail = d.probe()
    assert ok is False and detail == "image check failed: boom"


def test_probe_result_is_cached_within_ttl() -> None:
    """/api/system/diagnostics calls probe() on every poll; an unreachable
    ssh host would otherwise stall docker-py's client timeout on each call.
    Two probe() calls inside the TTL window must ping only once."""
    d = _make_dispatcher()
    d._docker.ping.return_value = True
    assert d.probe() == (True, None)
    assert d.probe() == (True, None)
    assert d._docker.ping.call_count == 1
    assert d._docker.images.get.call_count == 1


def test_probe_cache_expires_after_ttl(monkeypatch) -> None:
    d = _make_dispatcher()
    d._docker.ping.return_value = True

    fake_now = {"t": 1000.0}
    monkeypatch.setattr(
        "arm_backend.docker_probe.time.monotonic",
        lambda: fake_now["t"],
    )

    assert d.probe() == (True, None)
    assert d._docker.ping.call_count == 1

    fake_now["t"] += 31.0  # past PROBE_TTL_SECONDS (30.0)
    assert d.probe() == (True, None)
    assert d._docker.ping.call_count == 2


def test_probe_order_pins_unreachable_host_detail_before_image_check() -> None:
    """Both ping and the image lookup are set to fail in the same call — the
    "unreachable" detail (from ping) must win, proving ping runs first and
    the image check is never reached when the host itself is down."""
    d = _make_dispatcher()
    d._docker.ping.side_effect = docker.errors.DockerException("x")
    d._docker.images.get.side_effect = docker.errors.ImageNotFound("y")
    ok, detail = d.probe()
    assert ok is False
    assert detail is not None and "unreachable" in detail
    d._docker.images.get.assert_not_called()


def test_image_exists_false_when_docker_none() -> None:
    from arm_backend.transcode_dispatcher import TranscodeDispatcher
    from arm_backend.ws import WSHub
    from tests.test_transcode_dispatcher import _db_factory, _settings

    disp = TranscodeDispatcher(_settings(), _db_factory(FakeSession()), None, WSHub())
    assert disp.images.image_exists("arm-transcode:latest-intel") is False


def test_image_exists_true_and_cached_across_calls() -> None:
    d = _make_dispatcher()
    d._docker.ping.return_value = True
    assert d.images.image_exists("arm-transcode:test-intel") is True
    assert d.images.image_exists("arm-transcode:test-intel") is True
    assert d._docker.images.get.call_count == 1


def test_image_exists_false_and_cached_per_image_independently() -> None:
    d = _make_dispatcher()
    d._docker.ping.return_value = True
    d._docker.images.get.side_effect = docker.errors.ImageNotFound("nope")
    assert d.images.image_exists("arm-transcode:test-intel") is False
    assert d.images.image_exists("arm-transcode:test-amd") is False
    # Two distinct images -> two distinct TtlProbe cache entries.
    assert d._docker.images.get.call_count == 2


def _base_only(d) -> None:
    """Base image present, every variant absent locally."""

    def _images_get(image: str) -> object:
        if image == "arm-transcode:test":
            return object()
        raise docker.errors.ImageNotFound("nope")

    d._docker.ping.return_value = True
    d._docker.images.get.side_effect = _images_get


def test_probe_notes_missing_variant_will_be_pulled_on_first_use() -> None:
    """Absent locally with no recorded pull failure: the note says the
    variant will be pulled on first use, and diagnostics itself never pulls."""
    d = _make_dispatcher()
    d._enabled_gpu_vendors = {GpuVendor.QSV}
    _base_only(d)
    ok, detail = d.probe()
    assert ok is True
    assert detail == "qsv variant image arm-transcode:test-intel not present locally; it will be pulled on first use"
    d._docker.images.pull.assert_not_called()
    assert d.images._variant_pull_failed == {}


def test_probe_notes_recent_pull_failure_with_retry_time(monkeypatch) -> None:
    """Absent locally after a spawn-path pull failed: the note says it could
    not be pulled and when the next attempt is allowed. Still no pull."""
    fake_now = {"t": 8000.0}
    monkeypatch.setattr("arm_backend.transcode_image_pool.time.monotonic", lambda: fake_now["t"])
    d = _make_dispatcher()
    d._enabled_gpu_vendors = {GpuVendor.QSV}
    _base_only(d)
    d.images._variant_pull_failed["arm-transcode:test-intel"] = fake_now["t"] - 100.0
    ok, detail = d.probe()
    assert ok is True
    assert detail == (
        "qsv variant image arm-transcode:test-intel could not be pulled; "
        "falling back to the base image (retry after 500 s)"
    )
    d._docker.images.pull.assert_not_called()


def test_probe_notes_expired_pull_failure_as_pulled_on_first_use(monkeypatch) -> None:
    """A failure older than the retry window no longer blocks a pull, so the
    note goes back to "pulled on first use"."""
    fake_now = {"t": 8000.0}
    monkeypatch.setattr("arm_backend.transcode_image_pool.time.monotonic", lambda: fake_now["t"])
    d = _make_dispatcher()
    d._enabled_gpu_vendors = {GpuVendor.QSV}
    _base_only(d)
    d.images._variant_pull_failed["arm-transcode:test-intel"] = fake_now["t"] - 601.0
    ok, detail = d.probe()
    assert ok is True
    assert detail is not None and "it will be pulled on first use" in detail
    d._docker.images.pull.assert_not_called()


def test_probe_has_no_note_when_variant_exists() -> None:
    d = _make_dispatcher()
    d._enabled_gpu_vendors = {GpuVendor.QSV}
    d._docker.ping.return_value = True
    d._docker.images.get.return_value = object()
    assert d.probe() == (True, None)
    d._docker.images.pull.assert_not_called()


def test_probe_has_no_note_when_vendor_overridden() -> None:
    """An override always wins in `image_for`, so a missing variant image
    is never a problem for that vendor, so no note even though it's missing."""
    d = _disp(FakeSession(), ARM_TRANSCODE_IMAGE="arm-transcode:test", ARM_TRANSCODE_IMAGE_QSV="custom-qsv:latest")
    d._enabled_gpu_vendors = {GpuVendor.QSV}
    _base_only(d)
    assert d.probe() == (True, None)
    d._docker.images.pull.assert_not_called()


def test_probe_has_no_note_when_no_enabled_gpu_vendors() -> None:
    d = _make_dispatcher()
    d._docker.ping.return_value = True
    d._docker.images.get.return_value = object()
    assert d.probe() == (True, None)
    d._docker.images.pull.assert_not_called()


def test_probe_has_no_note_for_vendor_without_a_variant_suffix() -> None:
    """NVENC has no VARIANT_SUFFIX entry, so an enabled NVENC GPU never
    produces a missing-variant note; there's nothing to derive for it."""
    d = _make_dispatcher()
    d._enabled_gpu_vendors = {GpuVendor.NVENC}
    d._docker.ping.return_value = True
    d._docker.images.get.return_value = object()
    assert d.probe() == (True, None)
    d._docker.images.pull.assert_not_called()


def test_probe_reports_multiple_missing_variants() -> None:
    d = _make_dispatcher()
    d._enabled_gpu_vendors = {GpuVendor.QSV, GpuVendor.VAAPI}
    _base_only(d)
    ok, detail = d.probe()
    assert ok is True
    assert detail is not None
    assert "qsv" in detail and "vaapi" in detail
    d._docker.images.pull.assert_not_called()


def test_probe_missing_base_image_never_pulls() -> None:
    d = _make_dispatcher()
    d._enabled_gpu_vendors = {GpuVendor.QSV}
    d._docker.ping.return_value = True
    d._docker.images.get.side_effect = docker.errors.ImageNotFound("nope")
    ok, _detail = d.probe()
    assert ok is False
    d._docker.images.pull.assert_not_called()


# --- variant_available: pull a missing variant on demand ----------------------


def _absent_locally(d) -> None:
    d._docker.ping.return_value = True
    d._docker.images.get.side_effect = docker.errors.ImageNotFound("nope")


def test_variant_available_false_when_docker_none() -> None:
    from arm_backend.transcode_dispatcher import TranscodeDispatcher
    from arm_backend.ws import WSHub
    from tests.test_transcode_dispatcher import _db_factory, _settings

    disp = TranscodeDispatcher(_settings(), _db_factory(FakeSession()), None, WSHub())
    assert disp.images.variant_available("arm-transcode:latest-intel") is False


def test_variant_available_local_hit_never_pulls() -> None:
    d = _make_dispatcher()
    d._docker.ping.return_value = True
    assert d.images.variant_available("arm-transcode:test-intel") is True
    d._docker.images.pull.assert_not_called()


def test_variant_available_pulls_a_missing_variant() -> None:
    d = _make_dispatcher()
    _absent_locally(d)
    assert d.images.variant_available("reg:5000/ns/arm-transcode:v3-intel") is True
    d._docker.images.pull.assert_called_once_with("reg:5000/ns/arm-transcode", tag="v3-intel")
    # The cached "absent" presence answer is dropped, so the next check
    # re-asks the docker host (where the pulled image now is) and never pulls.
    d._docker.images.get.side_effect = None
    d._docker.images.get.return_value = object()
    assert d.images.variant_available("reg:5000/ns/arm-transcode:v3-intel") is True
    assert d._docker.images.pull.call_count == 1


def test_variant_available_untagged_reference_pulls_latest() -> None:
    d = _make_dispatcher()
    _absent_locally(d)
    assert d.images.variant_available("arm-transcode") is True
    d._docker.images.pull.assert_called_once_with("arm-transcode", tag="latest")


def test_variant_available_pull_failure_is_cached_for_ten_minutes(monkeypatch) -> None:
    from arm_backend.transcode_image_pool import VARIANT_PULL_RETRY_SECONDS

    assert VARIANT_PULL_RETRY_SECONDS == 600.0
    fake_now = {"t": 5000.0}
    monkeypatch.setattr("arm_backend.transcode_image_pool.time.monotonic", lambda: fake_now["t"])
    d = _make_dispatcher()
    _absent_locally(d)
    d._docker.images.pull.side_effect = docker.errors.NotFound("no such tag")

    assert d.images.variant_available("arm-transcode:test-intel") is False
    assert d._docker.images.pull.call_count == 1

    # Inside the window: base image, no second registry round trip.
    fake_now["t"] += VARIANT_PULL_RETRY_SECONDS - 1
    assert d.images.variant_available("arm-transcode:test-intel") is False
    assert d._docker.images.pull.call_count == 1

    # Window over: the pull is tried again, and a success clears the record.
    fake_now["t"] += 2
    d._docker.images.pull.side_effect = None
    assert d.images.variant_available("arm-transcode:test-intel") is True
    assert d._docker.images.pull.call_count == 2
    assert d.images._variant_pull_failed == {}


def test_variant_available_failure_cache_is_per_image() -> None:
    d = _make_dispatcher()
    _absent_locally(d)
    d._docker.images.pull.side_effect = docker.errors.APIError("denied")
    assert d.images.variant_available("arm-transcode:test-intel") is False
    assert d.images.variant_available("arm-transcode:test-amd") is False
    assert d._docker.images.pull.call_count == 2


def _concurrent_callers(d, pull_outcome) -> list[bool]:
    """Run two variant_available calls for the same image in two threads,
    the second one arriving while the first is inside its pull."""
    import threading
    import time as _time

    in_pull = threading.Event()
    release = threading.Event()
    pulled = {"done": False}

    def _pull(repo: str, tag: str) -> object:
        in_pull.set()
        assert release.wait(5)
        if pull_outcome is not None:
            raise pull_outcome
        pulled["done"] = True
        return object()

    def _images_get(image: str) -> object:
        if pulled["done"]:
            return object()
        raise docker.errors.ImageNotFound("nope")

    d._docker.ping.return_value = True
    d._docker.images.get.side_effect = _images_get
    d._docker.images.pull.side_effect = _pull
    results: list[bool] = []
    first = threading.Thread(target=lambda: results.append(d.images.variant_available("arm-transcode:test-amd")))
    second = threading.Thread(target=lambda: results.append(d.images.variant_available("arm-transcode:test-amd")))
    first.start()
    assert in_pull.wait(5)
    second.start()
    _time.sleep(0.1)  # let the second caller reach the pull lock
    release.set()
    first.join(5)
    second.join(5)
    return results


def test_variant_available_concurrent_callers_share_one_successful_pull() -> None:
    d = _make_dispatcher()
    assert _concurrent_callers(d, None) == [True, True]
    assert d._docker.images.pull.call_count == 1


def test_variant_available_concurrent_callers_share_one_failed_pull() -> None:
    d = _make_dispatcher()
    assert _concurrent_callers(d, docker.errors.NotFound("no such tag")) == [False, False]
    assert d._docker.images.pull.call_count == 1


def test_variant_available_digest_is_never_pulled() -> None:
    d = _make_dispatcher()
    _absent_locally(d)
    assert d.images.variant_available("arm-transcode@sha256:" + "a" * 64) is False
    d._docker.images.pull.assert_not_called()


def test_digest_base_image_spawns_base_without_a_pull() -> None:
    """A digest-pinned base has no tag to derive a variant from: image_for
    uses the base image and nothing is pulled."""
    from arm_backend.transcode_images import image_for

    digest = "reg.example/arm-transcode@sha256:" + "b" * 64
    d = _disp(FakeSession(), ARM_TRANSCODE_IMAGE=digest)
    _absent_locally(d)
    assert image_for(d._settings, GpuVendor.QSV, exists=d.images.variant_available) == digest
    d._docker.images.pull.assert_not_called()
    d._docker.images.get.assert_not_called()


def test_last_spawn_error_defaults_none() -> None:
    assert _make_dispatcher().last_spawn_error is None


async def test_last_spawn_error_set_on_failure_and_cleared_on_next_success() -> None:
    """Drives the spawn loop's except branch (sets last_spawn_error) and then
    its success branch (clears it back to None) in one dispatcher instance —
    covers both the set and the clear line in transcode_dispatcher.py."""
    db = FakeSession()
    db.rows["session_applications"] = [
        SessionApplication(
            id="sap_probe",
            session_id="ses_probe",
            job_id="job_01JZXR7K3M5Q8N4VWA00000099",
            status=SessionApplicationStatus.RUNNING,
            overwrite=False,
        )
    ]
    # Real ENCODE preset: a None preset would now route through the
    # in-process passthrough executor instead of the container-spawn path
    # this test is pinning.
    db.rows["sessions"] = [
        Session(
            id="ses_probe",
            name="Movie to Plex",
            media_type=MediaType.MOVIE,
            is_builtin=True,
            rip_preset_id="rpr_x",
            transcode_preset_id="tpr_x",
            output_path_template="{title}/{title}.mkv",
        )
    ]
    db.rows["transcode_presets"] = [
        TranscodePreset(
            id="tpr_x",
            name="Plex 1080p",
            media_type=MediaType.MOVIE,
            is_builtin=True,
            tool=TranscodeTool.HANDBRAKE,
            preset_ref="H.265 MKV 1080p30",
            container=ContainerFormat.MKV,
            encoder="preset",
        )
    ]
    db.rows["gpus"] = []
    now = datetime.now(UTC)
    db.rows["transcode_tasks"] = [
        TranscodeTask(
            id="txt_fail",
            session_application_id="sap_probe",
            source_track_id="trk_fail",
            status=TranscodeTaskStatus.QUEUED,
            attempts=0,
            progress_pct=0,
            output_path="fail.mkv",
            created_at=now,
        )
    ]
    d = _disp(db, MAX_PARALLEL_TRANSCODES=1)
    d._docker.containers.run.side_effect = RuntimeError("docker daemon unreachable")

    spawned = await d.spawn_pending(db)
    assert spawned == 0
    assert d.last_spawn_error is not None
    assert "docker daemon unreachable" in d.last_spawn_error

    # A second tick with a fresh queued task and a healthy docker client
    # clears the recorded error.
    db.rows["transcode_tasks"] = [
        TranscodeTask(
            id="txt_ok",
            session_application_id="sap_probe",
            source_track_id="trk_ok",
            status=TranscodeTaskStatus.QUEUED,
            attempts=0,
            progress_pct=0,
            output_path="ok.mkv",
            created_at=now,
        )
    ]
    d._docker.containers.run.side_effect = None
    d._docker.containers.run.return_value = MagicMock()

    spawned = await d.spawn_pending(db)
    assert spawned == 1
    assert d.last_spawn_error is None


def _one_encode_task_db(attempts: int = 0) -> FakeSession:
    db = FakeSession()
    db.rows["session_applications"] = [
        SessionApplication(
            id="sap_probe",
            session_id="ses_probe",
            job_id="job_01JZXR7K3M5Q8N4VWA00000099",
            status=SessionApplicationStatus.RUNNING,
            overwrite=False,
        )
    ]
    db.rows["sessions"] = [
        Session(
            id="ses_probe",
            name="Movie to Plex",
            media_type=MediaType.MOVIE,
            rip_preset_id="rpr_x",
            transcode_preset_id="tpr_x",
            output_path_template="{title}/{title}.mkv",
        )
    ]
    db.rows["transcode_presets"] = [
        TranscodePreset(
            id="tpr_x",
            name="Plex 1080p",
            media_type=MediaType.MOVIE,
            tool=TranscodeTool.HANDBRAKE,
            preset_ref="H.265 MKV 1080p30",
            container=ContainerFormat.MKV,
            encoder="preset",
        )
    ]
    db.rows["gpus"] = []
    db.rows["transcode_tasks"] = [
        TranscodeTask(
            id="txt_1",
            session_application_id="sap_probe",
            source_track_id="trk_1",
            status=TranscodeTaskStatus.QUEUED,
            attempts=attempts,
            progress_pct=0,
            output_path="a.mkv",
            created_at=datetime.now(UTC),
        )
    ]
    return db


async def test_missing_image_holds_spawns_with_one_rate_limited_line(caplog) -> None:
    """With the base image absent every spawn fails the same way; the
    tick holds the task (no attempts burned) and logs once, not per tick."""
    db = _one_encode_task_db()
    d = _disp(db, MAX_PARALLEL_TRANSCODES=1, ARM_TRANSCODE_IMAGE="arm-transcode:test")
    d._docker.images.get.side_effect = docker.errors.ImageNotFound("nope")
    with caplog.at_level("INFO", logger="arm_backend.transcode_dispatcher"):
        for _ in range(3):
            assert await d.spawn_pending(db) == 0
    d._docker.containers.run.assert_not_called()
    task = db.rows["transcode_tasks"][0]
    assert task.status == TranscodeTaskStatus.QUEUED and task.attempts == 0
    held = [r for r in caplog.records if "transcode spawns held" in r.getMessage()]
    assert len(held) == 1 and "image arm-transcode:test not present" in held[0].getMessage()


async def test_a_missing_base_image_is_pulled_before_spawns_are_held() -> None:
    """Before the probe gated spawning, containers.run pulled
    a missing image. A pruned host must still pull it instead of holding
    every encode task until someone pulls it by hand."""
    db = _one_encode_task_db()
    d = _disp(db, MAX_PARALLEL_TRANSCODES=1, ARM_TRANSCODE_IMAGE="ghcr.io/arm/arm-transcode:3.0.0")
    pulled: list[tuple[str, str]] = []

    def _get(image: str) -> object:
        if not pulled:
            raise docker.errors.ImageNotFound("nope")
        return object()

    def _pull(repo: str, tag: str) -> None:
        pulled.append((repo, tag))

    d._docker.images.get.side_effect = _get
    d._docker.images.pull.side_effect = _pull
    assert await d.spawn_pending(db) == 1
    assert pulled == [("ghcr.io/arm/arm-transcode", "3.0.0")]
    d._docker.containers.run.assert_called_once()


async def test_a_failed_base_image_pull_holds_and_is_not_retried_every_tick() -> None:
    db = _one_encode_task_db()
    d = _disp(db, MAX_PARALLEL_TRANSCODES=1, ARM_TRANSCODE_IMAGE="arm-transcode:test")
    d._docker.images.get.side_effect = docker.errors.ImageNotFound("nope")
    d._docker.images.pull.side_effect = docker.errors.APIError("no registry")
    for _ in range(3):
        assert await d.spawn_pending(db) == 0
    assert d._docker.images.pull.call_count == 1
    d._docker.containers.run.assert_not_called()


async def test_spawn_failures_count_toward_max_attempts() -> None:
    """A spawn that fails with the host healthy is task-specific; it
    must end at ARM_TRANSCODE_MAX_ATTEMPTS instead of looping forever."""
    db = _one_encode_task_db()
    d = _disp(db, MAX_PARALLEL_TRANSCODES=1, ARM_TRANSCODE_MAX_ATTEMPTS=2)
    d._docker.containers.run.side_effect = RuntimeError("invalid mount config")
    await d.spawn_pending(db)
    task = db.rows["transcode_tasks"][0]
    assert task.status == TranscodeTaskStatus.QUEUED and task.attempts == 1
    await d.spawn_pending(db)
    assert task.status == TranscodeTaskStatus.FAILED
    assert task.last_error == "transcode container could not start: RuntimeError: invalid mount config (attempts=2)"


async def test_commit_failure_after_a_started_spawn_is_not_an_attempt() -> None:
    """When the container started and only the commit after
    it failed, the transcoder is running and will claim the task. That must
    not count toward ARM_TRANSCODE_MAX_ATTEMPTS."""
    db = _one_encode_task_db()
    d = _disp(db, MAX_PARALLEL_TRANSCODES=1, ARM_TRANSCODE_MAX_ATTEMPTS=1)
    real_commit = db.commit
    failed = False

    async def _commit_once_fails() -> None:
        nonlocal failed
        if not failed:
            failed = True
            raise RuntimeError("db blip")
        await real_commit()

    db.commit = _commit_once_fails  # type: ignore[method-assign]
    await d.spawn_pending(db)
    d._docker.containers.run.assert_called_once()
    task = db.rows["transcode_tasks"][0]
    assert failed and task.status == TranscodeTaskStatus.QUEUED and task.attempts == 0


def test_remote_spawn_probe_checks_the_backend_url(monkeypatch) -> None:
    """A remote transcoder that cannot reach ARM_TRANSCODE_BACKEND_URL
    spawns and then never claims; the probe (which gates spawning) must fail
    with the URL, the resolved address and the TLS reason."""
    import ssl

    import httpx

    from arm_backend import docker_probe

    d = _disp(
        FakeSession(),
        ARM_TRANSCODE_IMAGE="arm-transcode:test",
        ARM_TRANSCODE_DOCKER_HOST="ssh://sam@gpu-box",
        ARM_TRANSCODE_BACKEND_URL="https://192.168.0.71:8080",
    )
    d._docker.ping.return_value = True
    seen: list[str] = []

    class _Client:
        def __init__(self, *, verify: object, timeout: float) -> None:
            assert isinstance(verify, ssl.SSLContext)

        def __enter__(self) -> "_Client":
            return self

        def __exit__(self, *exc: object) -> None:
            return None

        def get(self, url: str) -> None:
            seen.append(url)
            raise httpx.ConnectError("certificate is not valid for '192.168.0.71'")

    monkeypatch.setattr(docker_probe.httpx, "Client", _Client)
    monkeypatch.setattr(docker_probe.socket, "getaddrinfo", lambda *a, **kw: [(0, 0, 0, "", ("192.168.0.71", 8080))])
    ok, detail = d.probe()
    assert ok is False and seen == ["https://192.168.0.71:8080/api/health"]
    assert detail == (
        "backend URL https://192.168.0.71:8080 (192.168.0.71) not reachable from the backend host: "
        "certificate is not valid for '192.168.0.71'"
    )


def test_backend_url_check_set_to_warn_reports_but_does_not_hold(monkeypatch) -> None:
    """A backend that cannot reach a URL the offload host can
    (no NAT hairpin, split DNS) must not hold every spawn once the operator
    sets ARM_TRANSCODE_BACKEND_URL_CHECK=warn; the failure is still kept for
    diagnostics."""
    d = _disp(
        FakeSession(),
        ARM_TRANSCODE_IMAGE="arm-transcode:test",
        ARM_TRANSCODE_DOCKER_HOST="ssh://sam@gpu-box",
        ARM_TRANSCODE_BACKEND_URL="https://192.168.0.71:8080",
        ARM_TRANSCODE_BACKEND_URL_CHECK="warn",
    )
    d._docker.ping.return_value = True
    d._backend_url_probe = lambda: (False, "backend URL https://192.168.0.71:8080 unreachable")  # type: ignore[assignment]
    ok, _detail = d.probe()
    assert ok is True
    assert d.backend_url_warning == "backend URL https://192.168.0.71:8080 unreachable"
    d._backend_url_probe = lambda: (True, None)  # type: ignore[assignment]
    assert d.probe()[0] is True and d.backend_url_warning is None


def test_backend_url_that_does_not_resolve(monkeypatch) -> None:
    from arm_backend import docker_probe

    def _fail(*a, **kw):
        raise OSError("Name or service not known")

    monkeypatch.setattr(docker_probe.socket, "getaddrinfo", _fail)
    ok, detail = docker_probe.probe_backend_url("https://quark.example:8080")
    assert ok is False
    assert (
        detail
        == "backend URL https://quark.example:8080 does not resolve from the backend host: Name or service not known"
    )


def _capture_getaddrinfo(monkeypatch) -> list[tuple[object, object]]:
    from arm_backend import docker_probe

    seen: list[tuple[object, object]] = []

    def _fail(host, port, **kw):
        seen.append((host, port))
        raise OSError("Name or service not known")

    monkeypatch.setattr(docker_probe.socket, "getaddrinfo", _fail)
    return seen


def test_backend_url_without_a_host_resolves_the_empty_host(monkeypatch) -> None:
    from arm_backend import docker_probe

    seen = _capture_getaddrinfo(monkeypatch)
    ok, _ = docker_probe.probe_backend_url("https:///api")
    assert ok is False and seen == [("", 443)]


def test_http_backend_url_without_a_port_defaults_to_80(monkeypatch) -> None:
    from arm_backend import docker_probe

    seen = _capture_getaddrinfo(monkeypatch)
    ok, _ = docker_probe.probe_backend_url("http://arm.example")
    assert ok is False and seen == [("arm.example", 80)]


def test_backend_url_with_a_bad_port_fails_the_probe_without_raising() -> None:
    """`probe()` promises never to raise; a typo in the URL
    must read as a failed check, not abort every spawn tick."""
    from arm_backend import docker_probe

    ok, detail = docker_probe.probe_backend_url("https://host:84a3")
    assert ok is False and detail is not None and detail.startswith("backend URL https://host:84a3 is not a valid URL")


def test_backend_url_with_a_malformed_ca_fails_the_probe_without_raising(tmp_path, monkeypatch) -> None:
    from arm_backend import docker_probe

    ca = tmp_path / "arm-ca.crt"
    ca.write_text("not a certificate")
    monkeypatch.setattr(docker_probe, "ARM_CA_FILE", str(ca))
    monkeypatch.setattr(docker_probe.socket, "getaddrinfo", lambda *a, **kw: [(0, 0, 0, "", ("10.0.0.5", 443))])
    ok, detail = docker_probe.probe_backend_url("https://arm.example")
    assert ok is False and detail is not None and detail.startswith(f"ARM CA {ca} could not be loaded")


def test_backend_url_reachable(monkeypatch) -> None:
    from arm_backend import docker_probe

    class _Client:
        def __init__(self, **kw: object) -> None:
            pass

        def __enter__(self) -> "_Client":
            return self

        def __exit__(self, *exc: object) -> None:
            return None

        def get(self, url: str) -> None:
            return None

    monkeypatch.setattr(docker_probe.httpx, "Client", _Client)
    monkeypatch.setattr(docker_probe.socket, "getaddrinfo", lambda *a, **kw: [(0, 0, 0, "", ("10.0.0.5", 443))])
    monkeypatch.setattr(docker_probe, "ARM_CA_FILE", __file__)  # any readable file path; load is stubbed below
    monkeypatch.setattr(docker_probe.ssl.SSLContext, "load_verify_locations", lambda self, *a, **kw: None)
    assert docker_probe.probe_backend_url("https://arm.example") == (True, None)


def test_backend_url_detail_never_carries_credentials_when_it_does_not_resolve(monkeypatch) -> None:
    """The detail reaches /api/system/diagnostics and the copied deployment report."""
    from arm_backend import docker_probe

    def _fail(*a, **kw):
        raise OSError("Name or service not known")

    monkeypatch.setattr(docker_probe.socket, "getaddrinfo", _fail)
    ok, detail = docker_probe.probe_backend_url("https://admin:hunter2@arm.invalid:8443")
    assert ok is False
    assert detail == (
        "backend URL https://***@arm.invalid:8443 does not resolve from the backend host: Name or service not known"
    )


def test_backend_url_detail_never_carries_credentials_when_unreachable(monkeypatch) -> None:
    from arm_backend import docker_probe

    class _Client:
        def __init__(self, **kw: object) -> None:
            pass

        def __enter__(self) -> "_Client":
            return self

        def __exit__(self, *exc: object) -> None:
            return None

        def get(self, url: str) -> None:
            raise docker_probe.httpx.ConnectError("connection refused")

    monkeypatch.setattr(docker_probe.httpx, "Client", _Client)
    monkeypatch.setattr(docker_probe.socket, "getaddrinfo", lambda *a, **kw: [(0, 0, 0, "", ("10.0.0.5", 443))])
    monkeypatch.setattr(docker_probe.ssl.SSLContext, "load_verify_locations", lambda self, *a, **kw: None)
    ok, detail = docker_probe.probe_backend_url("https://admin:hunter2@arm.example")
    assert ok is False
    assert detail == (
        "backend URL https://***@arm.example (10.0.0.5) not reachable from the backend host: connection refused"
    )


def test_backend_url_detail_never_carries_credentials_when_invalid() -> None:
    from arm_backend import docker_probe

    ok, detail = docker_probe.probe_backend_url("https://admin:hunter2@host:84a3")
    assert ok is False and detail is not None
    assert "hunter2" not in detail and "admin" not in detail
    assert detail.startswith("backend URL https://***@host:84a3 is not a valid URL")


def test_backend_url_detail_never_carries_a_password_fragment_when_the_password_breaks_parsing() -> None:
    """An unencoded `#` ends the host part at `hun`, and urlsplit's port error quotes it."""
    from arm_backend import docker_probe

    ok, detail = docker_probe.probe_backend_url("https://admin:hun#ter2@arm.example:8443")
    assert ok is False
    assert detail == "backend URL *** is not a valid URL"


def test_local_spawn_never_checks_the_backend_url() -> None:
    d = _make_dispatcher()
    d._docker.ping.return_value = True

    def _boom() -> tuple[bool, str | None]:
        raise AssertionError("local spawns dial arm-backend on the docker network")

    d._backend_url_probe = _boom
    assert d.probe() == (True, None)


def test_probe_hold_logs_once_when_the_host_recovers(caplog) -> None:
    d = _make_dispatcher()
    with caplog.at_level("INFO", logger="arm_backend.transcode_dispatcher"):
        d._log_probe_hold((False, "image arm-transcode:test not present"))
        d._log_probe_hold((True, None))
        d._log_probe_hold((True, None))
    assert d._probe_hold_logged is None
    resumed = [r for r in caplog.records if "encode spawns resume" in r.getMessage()]
    assert len(resumed) == 1


async def test_failed_spawn_is_not_counted_once_the_task_left_queued() -> None:
    """Another session claimed or cancelled the task meanwhile: nothing to count."""
    db = _one_encode_task_db()
    task = db.rows["transcode_tasks"][0]
    task.status = TranscodeTaskStatus.IN_PROGRESS
    d = _disp(db, ARM_TRANSCODE_MAX_ATTEMPTS=1)
    await d._count_failed_spawn(db, "txt_1")
    await d._count_failed_spawn(db, "txt_missing")
    assert task.attempts == 0 and task.status == TranscodeTaskStatus.IN_PROGRESS
    assert db.committed == 0


async def test_an_error_counting_a_failed_spawn_does_not_abort_the_tick(caplog) -> None:
    db = _one_encode_task_db()
    d = _disp(db, MAX_PARALLEL_TRANSCODES=1)
    d._docker.containers.run.side_effect = RuntimeError("invalid mount config")

    async def _raising_count(_db, _task_id) -> None:
        raise RuntimeError("db blip")

    d._count_failed_spawn = _raising_count  # type: ignore[method-assign]
    assert await d.spawn_pending(db) == 0
    assert "could not count the failed spawn task_id=txt_1" in caplog.text
    assert db.call_log.count("rollback") == 2  # the spawn failure, then the count failure


async def test_counting_an_attempt_below_the_limit_keeps_the_task_queued() -> None:
    db = _one_encode_task_db(attempts=1)
    task = db.rows["transcode_tasks"][0]
    d = _disp(db, ARM_TRANSCODE_MAX_ATTEMPTS=3)

    await d._count_attempt(db, task, "did not run")

    assert (task.status, task.attempts, task.last_error) == (TranscodeTaskStatus.QUEUED, 2, None)
    assert db.committed == 1


async def test_counting_the_last_attempt_fails_the_task_with_the_reason() -> None:
    db = _one_encode_task_db(attempts=2)
    task = db.rows["transcode_tasks"][0]
    d = _disp(db, ARM_TRANSCODE_MAX_ATTEMPTS=3)

    await d._count_attempt(db, task, "did not run")

    assert (task.status, task.attempts, task.last_error) == (TranscodeTaskStatus.FAILED, 3, "did not run (attempts=3)")


# --- transcode CA check -------------------------------------------------------


def test_probe_holds_spawns_when_the_transcode_ca_is_not_the_backends() -> None:
    d = _make_dispatcher()
    d._ca_probe = lambda: (False, "transcoders would mount /x/arm-ca.crt, a CA other than this backend's")
    ok, detail = d.probe()
    assert ok is False and detail is not None and "arm-ca.crt" in detail


def test_probe_notes_differing_certs_dirs_without_holding_spawns() -> None:
    d = _disp(FakeSession(), ARM_HOST_CERTS_PATH="/a/certs", ARM_RIPPER_CERTS_PATH="/b/certs")
    ok, _detail = d.probe()
    assert ok is True
    assert d.certs_dir_warning is not None and "/b/certs" in d.certs_dir_warning
    d._settings.ARM_RIPPER_CERTS_PATH = "/a/certs"
    d.probe()
    assert d.certs_dir_warning is None


def test_a_docker_client_rebuild_forgets_the_ca_probe_answer() -> None:
    d = _make_dispatcher()
    calls: list[int] = []
    d._ca_probe = TtlProbe(lambda: (calls.append(1), (True, None))[1])
    d.probe()
    d.probe()
    d._invalidate_docker_probes()
    d.probe()
    assert len(calls) == 2


async def test_startup_check_logs_the_mismatch_and_the_certs_dir_warning(caplog) -> None:
    d = _disp(FakeSession(), ARM_HOST_CERTS_PATH="/a/certs", ARM_RIPPER_CERTS_PATH="/b/certs")
    d._ca_probe = lambda: (False, "CA mismatch detail")
    with caplog.at_level("WARNING", logger="arm_backend.transcode_dispatcher"):
        await d.startup_checks()
    assert "encode spawns held: CA mismatch detail" in caplog.text
    assert "transcode startup check: ARM_RIPPER_CERTS_PATH (/b/certs)" in caplog.text


async def test_startup_check_logs_differing_certs_dirs(caplog) -> None:
    d = _disp(FakeSession(), ARM_HOST_CERTS_PATH="/a/certs", ARM_RIPPER_CERTS_PATH="/b/certs")
    with caplog.at_level("WARNING", logger="arm_backend.transcode_dispatcher"):
        await d.startup_checks()
    assert "transcode startup check: ARM_RIPPER_CERTS_PATH (/b/certs)" in caplog.text


async def test_startup_check_is_quiet_when_all_is_well(caplog) -> None:
    d = _make_dispatcher()
    with caplog.at_level("WARNING", logger="arm_backend.transcode_dispatcher"):
        await d.startup_checks()
    assert caplog.text == ""


async def test_startup_check_skips_a_ripper_only_deployment(caplog) -> None:
    d = _make_dispatcher()
    d._docker_client = None
    with caplog.at_level("WARNING", logger="arm_backend.transcode_dispatcher"):
        await d.startup_checks()
    assert caplog.text == ""


async def test_startup_check_never_raises(caplog) -> None:
    d = _make_dispatcher()

    def boom() -> tuple[bool, str | None]:
        raise RuntimeError("probe exploded")

    d.probe = boom  # type: ignore[method-assign]
    with caplog.at_level("ERROR", logger="arm_backend.transcode_dispatcher"):
        await d.startup_checks()
    assert "transcode startup check failed" in caplog.text


_URL_DOWN = "backend URL https://192.168.0.71:8080 (192.168.0.71) not reachable from the backend host: EOF"


def _remote_dispatcher(monkeypatch, url_answers: list[tuple[bool, str | None]]):
    """A remote-spawning dispatcher whose backend URL probe gives `url_answers` in turn, then the last
    one again; rechecks run without waiting."""
    from arm_backend import transcode_dispatcher

    monkeypatch.setattr(transcode_dispatcher, "STARTUP_URL_RECHECK_SECONDS", 0)
    d = _disp(
        FakeSession(),
        ARM_TRANSCODE_IMAGE="arm-transcode:test",
        ARM_TRANSCODE_DOCKER_HOST="ssh://sam@gpu-box",
        ARM_TRANSCODE_BACKEND_URL="https://192.168.0.71:8080",
    )
    d._docker.ping.return_value = True
    answers = list(url_answers)
    d._backend_url_probe = TtlProbe(lambda: answers.pop(0) if len(answers) > 1 else answers[0])
    return d


async def test_startup_check_rechecks_a_backend_url_this_backend_is_not_serving_yet(monkeypatch, caplog) -> None:
    """At startup the backend's own URL fails until uvicorn listens: warn, recheck, and say when it answers."""
    d = _remote_dispatcher(monkeypatch, [(False, _URL_DOWN), (False, _URL_DOWN), (True, None)])
    with caplog.at_level("INFO", logger="arm_backend.transcode_dispatcher"):
        await d.startup_checks()
        assert d._startup_recheck is not None
        await d._startup_recheck
    errors = [r for r in caplog.records if r.levelname == "ERROR"]
    assert errors == []
    messages = [r.getMessage() for r in caplog.records]
    assert f"transcode startup check: {_URL_DOWN}; rechecking while this backend starts serving" in messages
    assert "transcode startup check: backend URL https://192.168.0.71:8080 reachable now" in messages
    assert d.probe() == (True, None)


async def test_startup_check_reports_a_backend_url_that_stays_unreachable(monkeypatch, caplog) -> None:
    d = _remote_dispatcher(monkeypatch, [(False, _URL_DOWN)])
    with caplog.at_level("INFO", logger="arm_backend.transcode_dispatcher"):
        await d.startup_checks()
        assert d._startup_recheck is not None
        await d._startup_recheck
    errors = [r.getMessage() for r in caplog.records if r.levelname == "ERROR"]
    assert errors == [f"transcode startup check failed; encode spawns held: {_URL_DOWN}"]
    assert "reachable now" not in caplog.text


async def test_startup_recheck_ends_quietly_when_the_dispatcher_stops(monkeypatch, caplog) -> None:
    d = _remote_dispatcher(monkeypatch, [(False, _URL_DOWN)])
    d.stop()
    with caplog.at_level("INFO", logger="arm_backend.transcode_dispatcher"):
        await d.startup_checks()
        assert d._startup_recheck is not None
        await d._startup_recheck
    assert [r for r in caplog.records if r.levelname == "ERROR"] == []
    assert "reachable now" not in caplog.text


async def test_startup_recheck_stops_waiting_when_the_dispatcher_stops(monkeypatch, caplog) -> None:
    """A stop during the wait between two rechecks ends the recheck at once, without another probe."""
    from arm_backend import transcode_dispatcher

    d = _remote_dispatcher(monkeypatch, [(False, _URL_DOWN), (True, None)])
    monkeypatch.setattr(transcode_dispatcher, "STARTUP_URL_RECHECK_SECONDS", 60)
    with caplog.at_level("INFO", logger="arm_backend.transcode_dispatcher"):
        await d.startup_checks()
        assert d._startup_recheck is not None
        await asyncio.sleep(0)  # let the recheck reach its wait
        d.stop()
        await asyncio.wait_for(d._startup_recheck, 5)
    assert [r for r in caplog.records if r.levelname == "ERROR"] == []
    assert "reachable now" not in caplog.text


async def test_shutdown_cancels_a_startup_recheck_still_waiting(monkeypatch, caplog) -> None:
    """The recheck is a tracked background task: `stop_background_cancels` ends it, so no task outlives
    the dispatcher."""
    from arm_backend import transcode_dispatcher

    d = _remote_dispatcher(monkeypatch, [(False, _URL_DOWN), (True, None)])
    monkeypatch.setattr(transcode_dispatcher, "STARTUP_URL_RECHECK_SECONDS", 60)
    with caplog.at_level("INFO", logger="arm_backend.transcode_dispatcher"):
        await d.startup_checks()
        assert d._startup_recheck is not None and len(d.background_rechecks) == 1
        await asyncio.sleep(0)
        await d.stop_background_cancels()
    assert d._startup_recheck.cancelled() and len(d.background_rechecks) == 0
    assert [r for r in caplog.records if r.levelname == "ERROR"] == []


async def test_startup_recheck_never_raises(monkeypatch, caplog) -> None:
    d = _remote_dispatcher(monkeypatch, [(False, _URL_DOWN)])
    await d.startup_checks()
    d._backend_url_probe = TtlProbe(MagicMock(side_effect=RuntimeError("boom")))
    with caplog.at_level("ERROR", logger="arm_backend.transcode_dispatcher"):
        assert d._startup_recheck is not None
        await d._startup_recheck
    errors = [r.getMessage() for r in caplog.records if r.levelname == "ERROR"]
    assert errors == ["transcode startup check failed"]
    assert "boom" in caplog.text


async def test_startup_check_still_errors_at_once_for_other_failures(monkeypatch, caplog) -> None:
    d = _remote_dispatcher(monkeypatch, [(True, None)])
    d._ca_probe = lambda: (False, "CA mismatch detail")
    with caplog.at_level("WARNING", logger="arm_backend.transcode_dispatcher"):
        await d.startup_checks()
    assert d._startup_recheck is None
    assert "encode spawns held: CA mismatch detail" in caplog.text


async def test_diagnostics_reports_the_ca_mismatch_as_a_warning() -> None:
    from arm_backend.system_diagnostics import _probed_transcoder_status

    d = _make_dispatcher()
    d._ca_probe = lambda: (False, "CA mismatch detail")
    status, detail, _details = await _probed_transcoder_status(d, FakeSession())
    assert status == "warning" and detail == "CA mismatch detail"
