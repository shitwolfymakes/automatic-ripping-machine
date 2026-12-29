"""config.transcode_enabled: view exposure, NULL-as-enabled, PATCH toggle,
and the not-capable guard (ripper-only deployments can't turn it on)."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any, get_args


import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from arm_backend import session_drain
from arm_backend.config import Settings
from arm_backend.db import get_session
from arm_backend.jwt_utils import issue_access_token
from arm_backend.routers import config as config_router
from arm_common import Config, JobStatus, SessionApplication, SessionApplicationStatus, TranscodePreset, User
from arm_common.enums import TenBitBehaviour
from arm_common.schemas import ApplySkippedReason

from tests._fakes import FakeSession


def _settings(**overrides: object) -> Settings:
    base: dict[str, object] = {
        "DATABASE_URL": "postgresql://x:x@localhost/x",
        "ARM_SERVICE_TOKEN": "tok-service",
    }
    base.update(overrides)
    return Settings.model_construct(**base)


@pytest.fixture
def signing_key() -> bytes:
    import secrets

    return secrets.token_bytes(32)


@pytest.fixture
def db() -> FakeSession:
    fake = FakeSession()
    fake.rows["config"] = [
        Config(
            id=1,
            auto_transcode_on_idle=False,
            auto_rip_on_insert=True,
            block_on_miss=True,
            notification_apprise_urls=[],
            notifications_enabled=False,
            transcode_enabled=True,
        )
    ]
    fake.rows["users"] = [User(id="usr_admin", username="admin", password_hash="x", password_must_change=False)]
    return fake


@pytest.fixture
def config_row(db: FakeSession) -> Config:
    return db.rows["config"][0]


def _make_app(signing_key: bytes, db: FakeSession) -> tuple[FastAPI, dict[str, str]]:
    app = FastAPI()
    app.state.signing_key = signing_key
    app.include_router(config_router.router)

    async def _override_session() -> FakeSession:
        return db

    app.dependency_overrides[get_session] = _override_session
    token, _ = issue_access_token("usr_admin", "admin", signing_key)
    return app, {"Authorization": f"Bearer {token}"}


@pytest.fixture
def client(signing_key: bytes, db: FakeSession) -> TestClient:
    app, auth = _make_app(signing_key, db)
    client = TestClient(app)
    client.headers.update(auth)
    return client


def test_get_exposes_transcode_flags(client: TestClient, config_row: Config) -> None:
    r = client.get("/api/config")
    assert r.status_code == 200
    body = r.json()
    assert body["transcode_enabled"] is True
    assert body["transcode_capable"] is True


def test_null_parallel_cap_reads_as_the_env_value_the_dispatcher_uses(
    client: TestClient, config_row: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Before the backfill, Settings shows the cap the dispatcher
    actually uses (the env value), not a hardcoded 1."""
    from arm_backend.config import settings

    monkeypatch.setattr(settings, "MAX_PARALLEL_TRANSCODES", 3)
    config_row.max_parallel_transcodes = None
    assert client.get("/api/config").json()["max_parallel_transcodes"] == 3


def test_null_column_reads_as_enabled(client: TestClient, config_row: Config) -> None:
    config_row.transcode_enabled = None  # pre-backfill upgrade row
    r = client.get("/api/config")
    assert r.json()["transcode_enabled"] is True


def test_not_capable_reads_as_disabled(client: TestClient, config_row: Config, monkeypatch: pytest.MonkeyPatch) -> None:
    # The column still defaults to true on a ripper-only box; the view must not say so.
    monkeypatch.setattr("arm_backend.routers.config.settings", _settings(ARM_TRANSCODE_CAPABLE=False))
    assert config_row.transcode_enabled is True
    body = client.get("/api/config").json()
    assert body["transcode_capable"] is False
    assert body["transcode_enabled"] is False


def test_patch_toggle_roundtrip(client: TestClient, config_row: Config) -> None:
    r = client.patch("/api/config", json={"transcode_enabled": False})
    assert r.status_code == 200
    assert r.json()["transcode_enabled"] is False


def test_enable_refused_when_not_capable(
    client: TestClient, config_row: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Force the deployment not-capable, then try to switch the toggle on.
    monkeypatch.setattr("arm_backend.routers.config.settings", _settings(ARM_TRANSCODE_CAPABLE=False))
    config_row.transcode_enabled = False
    r = client.patch("/api/config", json={"transcode_enabled": True})
    assert r.status_code == 422
    assert "ripper-only" in r.json()["detail"]


def test_patch_transcode_capable_is_forbidden(client: TestClient, config_row: Config) -> None:
    r = client.patch("/api/config", json={"transcode_capable": False})
    assert r.status_code == 400  # non-editable key, caught by the raw-body guard


def test_enable_allowed_when_capable_via_remote_host(
    client: TestClient, config_row: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    # ARM_TRANSCODE_CAPABLE=false but a remote docker host is configured: capable.
    monkeypatch.setattr(
        "arm_backend.routers.config.settings",
        _settings(ARM_TRANSCODE_CAPABLE=False, ARM_TRANSCODE_DOCKER_HOST="ssh://sam@transcoder-server"),
    )
    config_row.transcode_enabled = False
    r = client.patch("/api/config", json={"transcode_enabled": True})
    assert r.status_code == 200
    assert r.json()["transcode_enabled"] is True


def test_patch_rejects_explicit_null_toggle(client: TestClient, config_row: Config) -> None:
    r = client.patch("/api/config", json={"transcode_enabled": None})
    assert r.status_code == 400
    assert "transcode_enabled" in r.json()["detail"]
    assert config_row.transcode_enabled is True


# --- re-drain on re-enable ------------------------------------------------


def _seed_parked_encode(db: FakeSession, *, job_status: JobStatus) -> None:
    from tests.test_auto_session import _seed as seed_job

    seed_job(db, job_status=job_status)
    db.rows["session_applications"] = [
        SessionApplication(
            id="sap_encode",
            session_id="ses_x",
            job_id="job_01JZXR7K3M5Q8N4VWA00000001",
            status=SessionApplicationStatus.WAITING_IDENTIFY,
            overwrite=False,
        )
    ]


@pytest.fixture
def media_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    from arm_backend import config as bcfg

    monkeypatch.setattr(bcfg.settings, "MEDIA_ROOT", str(tmp_path))
    return tmp_path


def _client_with_hub(signing_key: bytes, db: FakeSession) -> tuple[TestClient, Any]:
    from tests.test_auto_session import CapturingHub

    app, auth = _make_app(signing_key, db)
    hub = CapturingHub()
    app.state.ws_hub = hub
    c = TestClient(app)
    c.headers.update(auth)
    return c, hub


@pytest.mark.parametrize("job_status", [JobStatus.RIPPED, JobStatus.RIPPED_PARTIAL])
def test_reenable_promotes_encode_application_parked_while_disabled(
    signing_key: bytes, db: FakeSession, config_row: Config, media_root: Path, job_status: JobStatus
) -> None:
    """An encode application that reached the parked-application drain while
    transcoding was off stays WAITING_IDENTIFY; switching the toggle back on
    re-drains it, promoting it to QUEUED with its tasks fanned out."""
    config_row.transcode_enabled = False
    _seed_parked_encode(db, job_status=job_status)
    c, hub = _client_with_hub(signing_key, db)

    r = c.patch("/api/config", json={"transcode_enabled": True})

    assert r.status_code == 200, r.text
    assert r.json()["transcode_enabled"] is True
    app_row = db.rows["session_applications"][0]
    assert app_row.status == SessionApplicationStatus.QUEUED
    assert len(db.rows["transcode_tasks"]) == 1
    assert db.rows["transcode_tasks"][0].session_application_id == "sap_encode"
    assert any(e["event_type"] == "session.queued" for e in hub.events)


@pytest.mark.parametrize("job_status", [JobStatus.RIPPED, JobStatus.RIPPED_PARTIAL])
def test_rip_finished_while_disabled_is_recovered_on_reenable(
    signing_key: bytes, db: FakeSession, config_row: Config, media_root: Path, job_status: JobStatus
) -> None:
    """#607: a rip that finishes while transcoding is off, routed to an encode
    session, is queued once transcoding is switched back on."""
    import asyncio

    from arm_backend.auto_session import apply_session_internal
    from tests.test_auto_session import CapturingHub
    from tests.test_auto_session import _seed as seed_job

    config_row.transcode_enabled = False
    job = seed_job(db, job_status=job_status)
    asyncio.run(
        apply_session_internal(
            db,
            job=job,
            session_id="ses_x",
            overwrite=False,
            created_by_user_id=None,
            source="auto",
            hub=CapturingHub(),  # type: ignore[arg-type]
        )
    )
    assert db.rows["transcode_tasks"] == []
    c, _hub = _client_with_hub(signing_key, db)

    r = c.patch("/api/config", json={"transcode_enabled": True})

    assert r.status_code == 200, r.text
    assert db.rows["transcode_tasks"], "the rip stayed in /raw with nothing queued"
    assert db.rows["session_applications"][0].status == SessionApplicationStatus.QUEUED


def test_pre_rip_application_held_while_disabled_wins_over_drive_default_on_reenable(
    signing_key: bytes, db: FakeSession, config_row: Config, media_root: Path
) -> None:
    """The operator's pre-rip application, held by the after-rip drain while
    transcoding is off, still wins over the drive default: re-enabling
    queues that one application only, not a second parked drive default."""
    import asyncio

    from arm_backend.session_drain import after_rip
    from arm_common import Drive, DriveStatus, Session
    from arm_common.enums import MediaType
    from tests.test_auto_session import CapturingHub

    config_row.transcode_enabled = False
    config_row.auto_transcode_on_idle = True
    _seed_parked_encode(db, job_status=JobStatus.RIPPED)
    db.rows["session_applications"][0].created_by_user_id = "usr_admin"
    db.rows["sessions"].append(
        Session(
            id="ses_default",
            name="Drive default",
            media_type=MediaType.MOVIE,
            is_builtin=False,
            rip_preset_id="rpr_x",
            transcode_preset_id="tpr_x",
            output_path_template="{title} ({year})/{title} - default.{ext}",
        )
    )
    db.rows["drives"] = [
        Drive(
            id="drv_x",
            hostname="h",
            device_path="/dev/sr0",
            status=DriveStatus.ONLINE,
            default_session_id="ses_default",
        )
    ]
    asyncio.run(after_rip(db, db.rows["jobs"][0], CapturingHub()))  # type: ignore[arg-type]
    c, _hub = _client_with_hub(signing_key, db)

    r = c.patch("/api/config", json={"transcode_enabled": True})

    assert r.status_code == 200, r.text
    assert [(a.session_id, a.status) for a in db.rows["session_applications"]] == [
        ("ses_x", SessionApplicationStatus.QUEUED)
    ]
    assert [t.session_application_id for t in db.rows["transcode_tasks"]] == ["sap_encode"]


@pytest.mark.parametrize("job_status", [JobStatus.IDENTIFIED, JobStatus.AWAITING_REVIEW])
def test_reenable_leaves_pre_rip_application_parked_even_with_review_tracks(
    signing_key: bytes,
    db: FakeSession,
    config_row: Config,
    media_root: Path,
    job_status: JobStatus,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A held (or identified, not yet ripped) disc can already carry review
    Track rows from identify's hold_for_review path. Re-enabling transcode
    must not fan those unripped titles out: the application stays parked
    until rip-complete drains it."""
    from arm_common import TrackStatus

    config_row.transcode_enabled = False
    _seed_parked_encode(db, job_status=job_status)
    for track in db.rows["tracks"]:
        track.status = TrackStatus.QUEUED
    assert db.rows["tracks"], "review tracks must be present for this regression"
    c, hub = _client_with_hub(signing_key, db)

    r = c.patch("/api/config", json={"transcode_enabled": True})

    assert r.status_code == 200, r.text
    assert db.rows["session_applications"][0].status == SessionApplicationStatus.WAITING_IDENTIFY
    assert db.rows["transcode_tasks"] == []
    assert not any(e["event_type"] == "session.queued" for e in hub.events)
    # The job is never selected for the re-drain, so no "stays parked" WARN per row.
    assert "stays parked" not in caplog.text


def test_patch_without_transition_does_not_redrain(
    signing_key: bytes, db: FakeSession, config_row: Config, media_root: Path
) -> None:
    """Already enabled -> enabled is not a re-enable; parked rows are left to
    the normal after-rip / resolve drains."""
    config_row.transcode_enabled = True
    _seed_parked_encode(db, job_status=JobStatus.RIPPED)
    c, _hub = _client_with_hub(signing_key, db)

    r = c.patch("/api/config", json={"transcode_enabled": True})

    assert r.status_code == 200
    assert db.rows["session_applications"][0].status == SessionApplicationStatus.WAITING_IDENTIFY
    assert db.rows["transcode_tasks"] == []


def test_reenable_leaves_identity_pending_jobs_parked(
    signing_key: bytes, db: FakeSession, config_row: Config, media_root: Path
) -> None:
    """A job still awaiting identity keeps its application parked; resolve
    promotes it once identity lands."""
    config_row.transcode_enabled = False
    _seed_parked_encode(db, job_status=JobStatus.RIPPED_AWAITING_IDENTIFY)
    c, _hub = _client_with_hub(signing_key, db)

    r = c.patch("/api/config", json={"transcode_enabled": True})

    assert r.status_code == 200
    assert db.rows["session_applications"][0].status == SessionApplicationStatus.WAITING_IDENTIFY
    assert db.rows["transcode_tasks"] == []


def test_reenable_with_nothing_parked_is_a_noop(
    signing_key: bytes, db: FakeSession, config_row: Config, media_root: Path
) -> None:
    config_row.transcode_enabled = False
    db.rows["session_applications"] = []
    c, _hub = _client_with_hub(signing_key, db)

    r = c.patch("/api/config", json={"transcode_enabled": True})

    assert r.status_code == 200
    assert r.json()["transcode_enabled"] is True


def test_reenable_redrain_failure_never_fails_the_patch(
    signing_key: bytes, db: FakeSession, config_row: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The toggle is already committed when the re-drain runs; a failure while
    listing parked applications is logged and swallowed."""
    config_row.transcode_enabled = False
    real_execute = db.execute
    calls = {"n": 0}

    async def _execute(stmt: Any, *args: Any, **kwargs: Any) -> Any:
        if "session_applications" in str(stmt):
            calls["n"] += 1
            raise RuntimeError("db went away")
        return await real_execute(stmt, *args, **kwargs)

    monkeypatch.setattr(db, "execute", _execute)
    c, _hub = _client_with_hub(signing_key, db)

    r = c.patch("/api/config", json={"transcode_enabled": True})

    assert r.status_code == 200
    assert r.json()["transcode_enabled"] is True
    assert calls["n"] == 1


async def test_redrain_one_failing_job_does_not_stop_the_rest(monkeypatch: pytest.MonkeyPatch) -> None:
    """A drain that raises rolls back and the loop moves on to the next job."""
    from arm_common import DiscType, Job

    db = FakeSession()
    db.rows["jobs"] = [
        Job(id="job_a", drive_id="d", disc_type=DiscType.DVD, status=JobStatus.RIPPED),
        Job(id="job_b", drive_id="d", disc_type=DiscType.DVD, status=JobStatus.RIPPED),
    ]
    db.rows["session_applications"] = [
        SessionApplication(
            id=f"sap_{j}", session_id="ses_x", job_id=j, status=SessionApplicationStatus.WAITING_IDENTIFY
        )
        for j in ("job_a", "job_b")
    ]
    drained: list[str] = []

    async def _drain(_session: Any, job: Any, _hub: Any, *, trigger: str) -> None:
        drained.append(job.id)
        if job.id == "job_a":
            raise RuntimeError("drain blew up")

    monkeypatch.setattr(session_drain, "drain_parked_applications_after_rip", _drain)
    await session_drain.redrain_parked_applications(db, None, trigger="transcode re-enable")  # type: ignore[arg-type]

    assert drained == ["job_a", "job_b"]
    assert db.call_log.count("rollback") == 1


async def test_redrain_skips_a_job_deleted_after_the_listing(monkeypatch: pytest.MonkeyPatch) -> None:
    """A job deleted after the listing is skipped: no drain, no rollback."""
    from arm_common import DiscType, Job

    db = FakeSession()
    db.rows["jobs"] = [Job(id="job_a", drive_id="d", disc_type=DiscType.DVD, status=JobStatus.RIPPED)]
    db.rows["session_applications"] = [
        SessionApplication(
            id="sap_a", session_id="ses_x", job_id="job_a", status=SessionApplicationStatus.WAITING_IDENTIFY
        )
    ]
    real_execute = db.execute

    async def _execute_then_delete_job(stmt: Any) -> Any:
        result = await real_execute(stmt)
        if "jobs.status IN" in str(stmt):  # the parked-job listing; the job goes before its fresh load
            db.rows["jobs"] = []
        return result

    drained: list[str] = []

    async def _drain(_session: Any, job: Any, _hub: Any, *, trigger: str) -> None:
        drained.append(job.id)

    monkeypatch.setattr(db, "execute", _execute_then_delete_job)
    monkeypatch.setattr(session_drain, "drain_parked_applications_after_rip", _drain)
    await session_drain.redrain_parked_applications(db, None, trigger="transcode re-enable")  # type: ignore[arg-type]

    assert drained == []
    assert "rollback" not in db.call_log


@pytest.mark.parametrize(
    "reason",
    sorted(
        set(get_args(ApplySkippedReason))
        - {"transcode_disabled", "encoder_unavailable", "schema_pending", "ten_bit_unavailable"}
    ),
)
async def test_an_application_held_for_another_reason_leaves_the_drive_default_to_apply(
    monkeypatch: pytest.MonkeyPatch, reason: str
) -> None:
    """Only a promoted application, or one held until it can encode, keeps the
    operator's choice; any other hold lets the drive default apply."""
    held = session_drain.ResolveFanOutOutcome(
        application=SessionApplication(id="sap_held", job_id="job_1", session_id="ses_x"),
        tasks=[],
        skipped_reason=reason,  # type: ignore[arg-type]
        error_detail="held",
    )
    auto_applied: list[str] = []

    async def _drain(*_a: Any, **_k: Any) -> list[session_drain.ResolveFanOutOutcome]:
        return [held]

    async def _auto(_db: Any, job: Any, _hub: Any) -> None:
        auto_applied.append(job.id)

    monkeypatch.setattr(session_drain, "drain_parked_applications_after_rip", _drain)
    monkeypatch.setattr(session_drain, "maybe_auto_apply_session", _auto)
    job = type("J", (), {"id": "job_1"})()
    assert await session_drain.after_rip(FakeSession(), job, None) == [held]  # type: ignore[arg-type]
    assert auto_applied == ["job_1"]


@pytest.mark.parametrize(
    "reason", ["transcode_disabled", "encoder_unavailable", "schema_pending", "ten_bit_unavailable"]
)
async def test_an_application_held_until_it_can_encode_keeps_the_operators_choice(
    monkeypatch: pytest.MonkeyPatch, reason: str
) -> None:
    """A pre-rip application held because it cannot encode yet is redrained
    later (`redrain_parked_applications`); the drive default must not queue
    a second encode of the same disc beside it."""
    held = session_drain.ResolveFanOutOutcome(
        application=SessionApplication(id="sap_held", job_id="job_1", session_id="ses_x"),
        tasks=[],
        skipped_reason=reason,  # type: ignore[arg-type]
        error_detail="held",
    )
    auto_applied: list[str] = []

    async def _drain(*_a: Any, **_k: Any) -> list[session_drain.ResolveFanOutOutcome]:
        return [held]

    async def _auto(_db: Any, job: Any, _hub: Any) -> None:
        auto_applied.append(job.id)

    monkeypatch.setattr(session_drain, "drain_parked_applications_after_rip", _drain)
    monkeypatch.setattr(session_drain, "maybe_auto_apply_session", _auto)
    job = type("J", (), {"id": "job_1"})()
    assert await session_drain.after_rip(FakeSession(), job, None) == [held]  # type: ignore[arg-type]
    assert auto_applied == []


def _seed_held_for_ten_bit(db: FakeSession, config_row: Config) -> TranscodePreset:
    from arm_common import Gpu, GpuVendor

    config_row.transcode_ten_bit = TenBitBehaviour.REQUIRE_10BIT
    _seed_parked_encode(db, job_status=JobStatus.RIPPED)
    db.rows["gpus"] = [
        Gpu(
            id="gpu_nv",
            vendor=GpuVendor.NVENC,
            device_path="nvidia://0",
            encoder_kinds=["h265"],
            probed_at=datetime.now(UTC),
        )
    ]
    preset = db.rows["transcode_presets"][0]
    preset.encoder, preset.preset_ref = "nvenc_h265", None
    preset.handbrake_settings = {"common": {}, "encoders": {"nvenc_h265": {"bit_depth": 10}}}
    preset.is_builtin = False
    return preset


def test_allowing_eight_bit_promotes_an_application_held_by_require(
    signing_key: bytes, db: FakeSession, config_row: Config, media_root: Path
) -> None:
    _seed_held_for_ten_bit(db, config_row)
    c, _hub = _client_with_hub(signing_key, db)

    r = c.patch("/api/config", json={"transcode_ten_bit": "allow_8bit"})

    assert r.status_code == 200, r.text
    assert db.rows["session_applications"][0].status == SessionApplicationStatus.QUEUED


def test_a_profile_override_promotes_an_application_held_by_require(
    signing_key: bytes, db: FakeSession, config_row: Config, media_root: Path
) -> None:
    from arm_backend.handbrake_schema_store import SchemaStore
    from arm_backend.routers import transcode_presets
    from tests._hb_schema import fixture_schema

    preset = _seed_held_for_ten_bit(db, config_row)
    c, _hub = _client_with_hub(signing_key, db)
    store = SchemaStore()
    store.replace(fixture_schema())
    c.app.state.handbrake_schema_store = store  # type: ignore[attr-defined]
    c.app.include_router(transcode_presets.router)  # type: ignore[attr-defined]
    url = f"/api/transcode-presets/{preset.id}"

    renamed = c.patch(url, json={"name": "n"})
    assert renamed.status_code == 200, renamed.text
    assert db.rows["session_applications"][0].status == SessionApplicationStatus.WAITING_IDENTIFY

    r = c.patch(url, json={"behaviours": {"ten_bit": "allow_8bit"}})

    assert r.status_code == 200, r.text
    assert db.rows["session_applications"][0].status == SessionApplicationStatus.QUEUED


@pytest.mark.parametrize("remove", ["disable", "delete"])
def test_removing_the_last_eight_bit_gpu_promotes_an_any_encode_held_by_require(
    signing_key: bytes, db: FakeSession, config_row: Config, media_root: Path, remove: str
) -> None:
    """With no device left for the codec an `any_*` profile encodes on the CPU, which needs no 10-bit GPU."""
    from arm_backend.routers import gpus

    preset = _seed_held_for_ten_bit(db, config_row)
    preset.encoder = "any_h265"
    c, _hub = _client_with_hub(signing_key, db)
    c.app.include_router(gpus.router)  # type: ignore[attr-defined]

    if remove == "disable":
        r = c.patch("/api/gpus/gpu_nv", json={"enabled": False})
    else:
        r = c.delete("/api/gpus/gpu_nv")

    assert r.status_code in (200, 204), r.text
    assert db.rows["session_applications"][0].status == SessionApplicationStatus.QUEUED
