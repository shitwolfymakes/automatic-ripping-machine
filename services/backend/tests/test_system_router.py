"""GET /api/system/diagnostics — heal-on-read + report."""

from __future__ import annotations

import os
import secrets
from datetime import datetime, timedelta, timezone


import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from arm_backend import release_check
from arm_backend.db import get_session
from arm_backend.jwt_utils import issue_access_token
from arm_backend.routers import system as system_router
from arm_common import Config, DiscType, Drive, DriveKind, DriveLifecycle, DriveStatus, Event, Gpu, Job, JobStatus, User
from arm_common.enums import GpuVendor
from arm_common.models.user import GUEST_ROLE

from tests._fakes import FakeSession

not_root = pytest.mark.skipif(os.geteuid() == 0, reason="chmod-based unwritable dirs don't bind as root")


@pytest.fixture
def signing_key() -> bytes:
    return secrets.token_bytes(32)


def _seed(db: FakeSession) -> None:
    db.rows["users"] = [
        User(id="usr_admin", username="admin", password_hash="x", password_must_change=False),
        User(
            id="usr_guest",
            username="guest",
            password_hash="x",
            password_must_change=False,
            role=GUEST_ROLE,
            disabled=False,
        ),
    ]
    db.rows["config"] = [Config(id=1)]
    db.rows["drives"] = [
        Drive(id="drv_on0000000000000000000001", hostname="h1", device_path="/dev/sr0", status=DriveStatus.ONLINE),
        Drive(id="drv_off000000000000000000002", hostname="h2", device_path="/dev/sr1", status=DriveStatus.OFFLINE),
    ]
    db.rows["jobs"] = [
        Job(
            id="job_0000000000000000000000001",
            drive_id="drv_on0000000000000000000001",
            disc_type=DiscType.DVD,
            status=JobStatus.RIPPING,
        ),
        Job(
            id="job_0000000000000000000000002",
            drive_id="drv_on0000000000000000000001",
            disc_type=DiscType.DVD,
            status=JobStatus.RIPPED,
        ),
    ]
    db.rows["events"] = [
        Event(id="evt_0000000000000000000000001", event_type="rip.completed", notified_at=None),
        Event(id="evt_0000000000000000000000002", event_type="rip.completed", notified_at=datetime.now(timezone.utc)),
    ]


def _make_app(signing_key: bytes, db: FakeSession, *, tmp) -> tuple[FastAPI, str]:
    app = FastAPI()
    app.state.signing_key = signing_key
    app.state.started_at = datetime.now(timezone.utc) - timedelta(seconds=42)
    # transcode_dispatcher intentionally NOT set; tests that need it set it directly on app.state
    media = tmp / "media"
    media.mkdir()
    raw = tmp / "raw"
    raw.mkdir()
    logs = tmp / "logs"
    logs.mkdir()
    staging = tmp / "staging"
    staging.mkdir()
    app.state.system_paths = {
        "MEDIA_ROOT": str(media),
        "RAW_ROOT": str(raw),
        "LOG_DIR": str(logs),
        "STAGING_ROOT": str(staging),
    }
    app.include_router(system_router.router)

    async def _override() -> FakeSession:
        return db

    app.dependency_overrides[get_session] = _override
    token, _ = issue_access_token("usr_admin", "admin", signing_key)
    return app, token


def _auth(t: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {t}"}


def _get(app: FastAPI, token: str):
    with TestClient(app) as c:
        return c.get("/api/system/diagnostics", headers=_auth(token))


def test_diagnostics_ok(signing_key: bytes, tmp_path) -> None:
    db = FakeSession()
    _seed(db)
    # An unvalidated MakeMKV key degrades overall status to "warning" by
    # design — seed it validated so the baseline really is all-healthy.
    db.rows["config"][0].makemkv_key = "M-x"
    db.rows["config"][0].makemkv_key_valid = True
    db.rows["config"][0].makemkv_key_state = "valid"
    db.rows["config"][0].community_keydb_state = "ok"
    db.rows["config"][0].makemkv_sdf_state = "updated"
    app, token = _make_app(signing_key, db, tmp=tmp_path)
    # An absent transcode dispatcher also degrades to "warning" — stub a live one.
    app.state.transcode_dispatcher = _StubDispatcher(host_paths=True)
    # Likewise an absent ripper manager — stub a live one.
    app.state.ripper_manager = _StubRipperManager()
    r = _get(app, token)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "ok"
    names = {ch["name"] for ch in body["checks"]}
    assert {"config", "MEDIA_ROOT", "RAW_ROOT", "STAGING_ROOT", "LOG_DIR", "drives"} <= names
    media = next(p for p in body["paths"] if p["name"] == "MEDIA_ROOT")
    assert media["exists"] is True and media["writable"] is True


@not_root
def test_diagnostics_uncreatable_required_root_is_error(signing_key: bytes, tmp_path) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db, tmp=tmp_path)
    fence = tmp_path / "fence"
    fence.mkdir()
    fence.chmod(0o555)
    app.state.system_paths["MEDIA_ROOT"] = str(fence / "sub")
    try:
        r = _get(app, token)
    finally:
        fence.chmod(0o755)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "error"
    media = next(ch for ch in r.json()["checks"] if ch["name"] == "MEDIA_ROOT")
    assert media["status"] == "error"
    assert "exists=False" in media["detail"]


@not_root
def test_diagnostics_uncreatable_optional_root_is_warning(signing_key: bytes, tmp_path) -> None:
    """Roots outside _REQUIRED_ROOTS degrade to a warning, not an error."""
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db, tmp=tmp_path)
    fence = tmp_path / "fence"
    fence.mkdir()
    fence.chmod(0o555)
    app.state.system_paths = {**app.state.system_paths, "EXTRA_ROOT": str(fence / "extra")}
    try:
        r = _get(app, token)
    finally:
        fence.chmod(0o755)
    assert r.status_code == 200, r.text
    extra = next(ch for ch in r.json()["checks"] if ch["name"] == "EXTRA_ROOT")
    assert extra["status"] == "warning"
    assert r.json()["status"] == "warning"


def test_diagnostics_no_drives_is_warning(signing_key: bytes, tmp_path) -> None:
    db = FakeSession()
    _seed(db)
    db.rows["drives"] = []
    app, token = _make_app(signing_key, db, tmp=tmp_path)
    r = _get(app, token)
    assert r.status_code == 200, r.text
    drives = next(ch for ch in r.json()["checks"] if ch["name"] == "drives")
    assert drives["status"] == "warning"


def _unserved_online_drives() -> list[Drive]:
    # Every row here is status=online but has no ripper serving it.
    return [
        Drive(
            id="drv_det000000000000000000003",
            hostname="h1",
            device_path="/dev/sr2",
            status=DriveStatus.ONLINE,
            lifecycle=DriveLifecycle.DETECTED,
        ),
        Drive(
            id="drv_ign000000000000000000004",
            hostname="h1",
            device_path="/dev/sr3",
            status=DriveStatus.ONLINE,
            lifecycle=DriveLifecycle.IGNORED,
        ),
        Drive(
            id="drv_iso000000000000000000005",
            hostname="h1",
            device_path="iso:x",
            status=DriveStatus.ONLINE,
            kind=DriveKind.VIRTUAL,
        ),
    ]


def test_diagnostics_detected_ignored_and_virtual_drives_do_not_count(signing_key: bytes, tmp_path) -> None:
    db = FakeSession()
    _seed(db)
    db.rows["drives"] = _unserved_online_drives()
    app, token = _make_app(signing_key, db, tmp=tmp_path)
    r = _get(app, token)
    assert r.status_code == 200, r.text
    drives = next(ch for ch in r.json()["checks"] if ch["name"] == "drives")
    assert drives["status"] == "warning"
    assert drives["detail"] == "no online drives registered"


def test_diagnostics_config_missing_is_error(signing_key: bytes, tmp_path) -> None:
    db = FakeSession()
    _seed(db)
    db.rows["config"] = []
    app, token = _make_app(signing_key, db, tmp=tmp_path)
    r = _get(app, token)
    assert r.status_code == 200, r.text
    cfg_check = next(ch for ch in r.json()["checks"] if ch["name"] == "config")
    assert cfg_check["status"] == "error"
    assert r.json()["status"] == "error"


def test_diagnostics_unauthenticated_reads_as_guest(signing_key: bytes, tmp_path) -> None:
    """No Authorization header falls back to the guest account (read-only route)."""
    db = FakeSession()
    _seed(db)
    app, _ = _make_app(signing_key, db, tmp=tmp_path)
    with TestClient(app) as c:
        r = c.get("/api/system/diagnostics")
    assert r.status_code == 200


def test_diagnostics_unauthenticated_401_when_guest_disabled(signing_key: bytes, tmp_path) -> None:
    """With guest access disabled, an anonymous request is rejected."""
    db = FakeSession()
    _seed(db)
    db.rows["users"][1].disabled = True
    app, _ = _make_app(signing_key, db, tmp=tmp_path)
    with TestClient(app) as c:
        r = c.get("/api/system/diagnostics")
    assert r.status_code == 401


def test_system_version(signing_key: bytes, tmp_path) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db, tmp=tmp_path)
    with TestClient(app) as client:
        r = client.get("/api/system/version", headers=_auth(token))
    assert r.status_code == 200
    assert isinstance(r.json()["version"], str) and r.json()["version"]


def test_app_version_env_override_wins(monkeypatch) -> None:
    from arm_backend.routers import system as system_router

    monkeypatch.setenv("ARM_VERSION", "9.9.9-test")
    system_router._app_version.cache_clear()
    try:
        assert system_router._app_version() == "9.9.9-test"
    finally:
        system_router._app_version.cache_clear()


def test_app_version_reads_version_file(monkeypatch, tmp_path) -> None:
    """The canonical VERSION file (baked into the image at /app/VERSION,
    repo root in dev) is the source of truth — not the static pyproject
    version, which is pinned 0.0.0."""
    from arm_backend.routers import system as system_router

    vfile = tmp_path / "VERSION"
    vfile.write_text("3.1.4-test\n")
    monkeypatch.delenv("ARM_VERSION", raising=False)
    monkeypatch.setattr(system_router, "_VERSION_FILE_CANDIDATES", (vfile,))
    system_router._app_version.cache_clear()
    try:
        assert system_router._app_version() == "3.1.4-test"
    finally:
        system_router._app_version.cache_clear()


def test_system_version_requires_auth(signing_key: bytes, tmp_path) -> None:
    """No Authorization header falls back to the guest account (read-only route)."""
    db = FakeSession()
    _seed(db)
    app, _ = _make_app(signing_key, db, tmp=tmp_path)
    with TestClient(app) as client:
        assert client.get("/api/system/version").status_code == 200


def test_app_version_real_fallback(monkeypatch) -> None:
    import importlib.metadata

    from arm_backend.routers import system as system_router

    def _raise(_name: str) -> str:
        raise importlib.metadata.PackageNotFoundError("arm_backend")

    monkeypatch.delenv("ARM_VERSION", raising=False)
    monkeypatch.setattr(system_router, "_VERSION_FILE_CANDIDATES", ())
    monkeypatch.setattr(importlib.metadata, "version", _raise)
    system_router._app_version.cache_clear()
    try:
        assert system_router._app_version() == "0.0.0+unknown"
    finally:
        system_router._app_version.cache_clear()


def test_diagnostics_includes_makemkv_key_check_ok(signing_key: bytes, tmp_path) -> None:
    db = FakeSession()
    _seed(db)
    db.rows["config"][0].makemkv_key = "M-x"
    db.rows["config"][0].makemkv_key_valid = True
    db.rows["config"][0].makemkv_key_state = "valid"
    app, token = _make_app(signing_key, db, tmp=tmp_path)
    with TestClient(app) as c:
        r = c.get("/api/system/diagnostics", headers=_auth(token))
    checks = {ch["name"]: ch for ch in r.json()["checks"]}
    assert checks["makemkv_key"]["status"] == "ok"


def test_diagnostics_makemkv_key_warning_when_unknown(signing_key: bytes, tmp_path) -> None:
    db = FakeSession()
    _seed(db)
    db.rows["config"][0].makemkv_key = "M-x"
    # makemkv_key_valid defaults to None → never checked
    app, token = _make_app(signing_key, db, tmp=tmp_path)
    with TestClient(app) as c:
        r = c.get("/api/system/diagnostics", headers=_auth(token))
    checks = {ch["name"]: ch for ch in r.json()["checks"]}
    assert checks["makemkv_key"]["status"] == "warning"


def test_diagnostics_makemkv_key_error_when_invalid(signing_key: bytes, tmp_path) -> None:
    db = FakeSession()
    _seed(db)
    db.rows["config"][0].makemkv_key = "M-x"
    db.rows["config"][0].makemkv_key_valid = False
    db.rows["config"][0].makemkv_key_state = "binary_expired"
    app, token = _make_app(signing_key, db, tmp=tmp_path)
    with TestClient(app) as c:
        r = c.get("/api/system/diagnostics", headers=_auth(token))
    checks = {ch["name"]: ch for ch in r.json()["checks"]}
    assert checks["makemkv_key"]["status"] == "error"


def test_diagnostics_uses_settings_fallback(signing_key: bytes, tmp_path, monkeypatch) -> None:
    """When system_paths is absent from app.state, system_roots falls back to
    settings-derived defaults."""
    from arm_backend.config import settings

    monkeypatch.setattr(settings, "MEDIA_ROOT", str(tmp_path / "m"))
    monkeypatch.setattr(settings, "RAW_ROOT", str(tmp_path / "r"))
    db = FakeSession()
    _seed(db)
    app = FastAPI()
    app.state.signing_key = signing_key
    app.include_router(system_router.router)

    async def _override() -> FakeSession:
        return db

    app.dependency_overrides[get_session] = _override
    token, _ = issue_access_token("usr_admin", "admin", signing_key)

    r = _get(app, token)
    assert r.status_code == 200, r.text
    paths = {p["name"]: p for p in r.json()["paths"]}
    assert {"MEDIA_ROOT", "RAW_ROOT", "LOG_DIR", "STAGING_ROOT"} <= set(paths)
    # read-only diagnostics: settings-pointed roots are reported, not created
    assert paths["MEDIA_ROOT"]["exists"] is False
    assert not (tmp_path / "m").exists() and not (tmp_path / "r").exists()


class _StubDispatcher:
    """Minimal stand-in for TranscodeDispatcher exposing only the gate the
    diagnostics check reads. A real dispatcher needs a docker client + settings,
    which the Tier-1 fake-session suite has no business constructing."""

    def __init__(
        self,
        *,
        host_paths: bool,
        probe=(True, None),
        last_spawn_error: str | None = None,
        backend_url_warning: str | None = None,
        certs_dir_warning: str | None = None,
    ) -> None:
        self._host_paths = host_paths
        self._probe = probe
        self.last_spawn_error = last_spawn_error
        self.backend_url_warning = backend_url_warning
        self.certs_dir_warning = certs_dir_warning

    def host_paths_set(self) -> bool:
        return self._host_paths

    def probe(self) -> tuple[bool, str | None]:
        return self._probe


class _StubRipperManager:
    def __init__(self, *, host_paths: bool = True, probe=(True, None)) -> None:
        self._host_paths = host_paths
        self._probe = probe

    def host_paths_set(self) -> bool:
        return self._host_paths

    def probe(self) -> tuple[bool, str | None]:
        return self._probe


def _ripper_check(body: dict) -> dict:
    return next(ch for ch in body["checks"] if ch["name"] == "ripper_manager")


def test_diagnostics_ripper_manager_warning_when_absent(signing_key: bytes, tmp_path) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db, tmp=tmp_path)
    with TestClient(app) as c:
        r = c.get("/api/system/diagnostics", headers=_auth(token))
    check = _ripper_check(r.json())
    assert check["status"] == "warning" and "docker" in check["detail"]


def test_diagnostics_ripper_manager_warning_when_host_paths_unset(signing_key: bytes, tmp_path) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db, tmp=tmp_path)
    app.state.ripper_manager = _StubRipperManager(host_paths=False)
    with TestClient(app) as c:
        r = c.get("/api/system/diagnostics", headers=_auth(token))
    check = _ripper_check(r.json())
    assert check["status"] == "warning" and "ARM_HOST" in check["detail"]


def test_diagnostics_ripper_manager_warning_when_probe_fails(signing_key: bytes, tmp_path) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db, tmp=tmp_path)
    app.state.ripper_manager = _StubRipperManager(probe=(False, "image arm-ripper:latest not present on docker host"))
    with TestClient(app) as c:
        r = c.get("/api/system/diagnostics", headers=_auth(token))
    check = _ripper_check(r.json())
    assert check["status"] == "warning" and "not present" in check["detail"]


def test_diagnostics_ripper_manager_ok(signing_key: bytes, tmp_path) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db, tmp=tmp_path)
    app.state.ripper_manager = _StubRipperManager()
    with TestClient(app) as c:
        r = c.get("/api/system/diagnostics", headers=_auth(token))
    check = _ripper_check(r.json())
    assert check["status"] == "ok" and check["detail"] is None


def test_diagnostics_transcoder_warning_when_no_dispatcher(signing_key: bytes, tmp_path) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db, tmp=tmp_path)
    # _make_app does not set app.state.transcode_dispatcher -> getattr falls to None
    with TestClient(app) as c:
        r = c.get("/api/system/diagnostics", headers=_auth(token))
    assert r.status_code == 200, r.text
    check = next(ch for ch in r.json()["checks"] if ch["name"] == "transcoder")
    assert check["status"] == "warning"
    assert "not running" in check["detail"]


def test_diagnostics_transcoder_ok_on_ripper_only_deployment(signing_key: bytes, tmp_path, monkeypatch) -> None:
    """A ripper-only deployment (capability off, no remote docker host) is a
    supported configuration: the transcoder check reports ok with an
    explanatory detail, even though the dispatcher has no docker client and
    its probe would fail."""
    from arm_backend.config import settings

    monkeypatch.setattr(settings, "ARM_TRANSCODE_CAPABLE", False)
    monkeypatch.setattr(settings, "ARM_TRANSCODE_DOCKER_HOST", "")
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db, tmp=tmp_path)
    app.state.transcode_dispatcher = _StubDispatcher(
        host_paths=True, probe=(False, "no docker client (ripper-only deployment or docker unavailable)")
    )
    with TestClient(app) as c:
        r = c.get("/api/system/diagnostics", headers=_auth(token))
    assert r.status_code == 200, r.text
    check = next(ch for ch in r.json()["checks"] if ch["name"] == "transcoder")
    assert check["status"] == "ok"
    assert check["detail"] == "ripper-only deployment (transcoding not installed)"


def test_diagnostics_transcoder_ripper_only_ok_even_without_dispatcher(
    signing_key: bytes, tmp_path, monkeypatch
) -> None:
    from arm_backend.config import settings

    monkeypatch.setattr(settings, "ARM_TRANSCODE_CAPABLE", False)
    monkeypatch.setattr(settings, "ARM_TRANSCODE_DOCKER_HOST", "")
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db, tmp=tmp_path)
    with TestClient(app) as c:
        r = c.get("/api/system/diagnostics", headers=_auth(token))
    check = next(ch for ch in r.json()["checks"] if ch["name"] == "transcoder")
    assert check["status"] == "ok"
    assert "ripper-only" in check["detail"]


def test_diagnostics_ripper_only_warns_about_held_encode_tasks(signing_key: bytes, tmp_path, monkeypatch) -> None:
    """Encode tasks queued before the box went ripper-only are held
    forever; diagnostics must say so instead of an unconditional ok."""
    from arm_backend.config import settings

    from tests.test_transcodes_router import _seed_encode_and_passthrough_queue

    monkeypatch.setattr(settings, "ARM_TRANSCODE_CAPABLE", False)
    monkeypatch.setattr(settings, "ARM_TRANSCODE_DOCKER_HOST", "")
    db = FakeSession()
    _seed(db)
    _seed_encode_and_passthrough_queue(db)
    app, token = _make_app(signing_key, db, tmp=tmp_path)
    with TestClient(app) as c:
        r = c.get("/api/system/diagnostics", headers=_auth(token))
    check = next(ch for ch in r.json()["checks"] if ch["name"] == "transcoder")
    assert check["status"] == "warning"
    assert check["detail"] == (
        "ripper-only deployment: 2 queued encode task(s) are held; "
        "re-run setup without --ripper-only to resume them, or delete them"
    )


def test_diagnostics_transcoder_remote_host_overrides_capability_off(signing_key: bytes, tmp_path, monkeypatch) -> None:
    """A remote docker host implies capability, so the normal probe path runs."""
    from arm_backend.config import settings

    monkeypatch.setattr(settings, "ARM_TRANSCODE_CAPABLE", False)
    monkeypatch.setattr(settings, "ARM_TRANSCODE_DOCKER_HOST", "ssh://sam@transcoder-server")
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db, tmp=tmp_path)
    app.state.transcode_dispatcher = _StubDispatcher(host_paths=True, probe=(False, "unreachable"))
    with TestClient(app) as c:
        r = c.get("/api/system/diagnostics", headers=_auth(token))
    check = next(ch for ch in r.json()["checks"] if ch["name"] == "transcoder")
    assert check["status"] == "warning" and check["detail"] == "unreachable"


def test_diagnostics_transcoder_warning_when_host_paths_unset(signing_key: bytes, tmp_path) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db, tmp=tmp_path)
    app.state.transcode_dispatcher = _StubDispatcher(host_paths=False)
    with TestClient(app) as c:
        r = c.get("/api/system/diagnostics", headers=_auth(token))
    assert r.status_code == 200, r.text
    check = next(ch for ch in r.json()["checks"] if ch["name"] == "transcoder")
    assert check["status"] == "warning"
    assert "ARM_HOST" in check["detail"]


def test_diagnostics_transcoder_ok_when_live(signing_key: bytes, tmp_path) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db, tmp=tmp_path)
    app.state.transcode_dispatcher = _StubDispatcher(host_paths=True)
    with TestClient(app) as c:
        r = c.get("/api/system/diagnostics", headers=_auth(token))
    assert r.status_code == 200, r.text
    check = next(ch for ch in r.json()["checks"] if ch["name"] == "transcoder")
    assert check["status"] == "ok"
    assert check["detail"] is None


def test_diagnostics_transcoder_warning_when_probe_fails(signing_key: bytes, tmp_path) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db, tmp=tmp_path)
    app.state.transcode_dispatcher = _StubDispatcher(
        host_paths=True, probe=(False, "image x not present on docker host")
    )
    with TestClient(app) as c:
        r = c.get("/api/system/diagnostics", headers=_auth(token))
    assert r.status_code == 200, r.text
    check = next(ch for ch in r.json()["checks"] if ch["name"] == "transcoder")
    assert check["status"] == "warning" and "not present" in check["detail"]


def test_diagnostics_transcoder_warning_when_last_spawn_failed(signing_key: bytes, tmp_path) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db, tmp=tmp_path)
    app.state.transcode_dispatcher = _StubDispatcher(host_paths=True, last_spawn_error="409 name in use")
    with TestClient(app) as c:
        r = c.get("/api/system/diagnostics", headers=_auth(token))
    assert r.status_code == 200, r.text
    check = next(ch for ch in r.json()["checks"] if ch["name"] == "transcoder")
    assert check["status"] == "warning" and "409" in check["detail"]


_ACCESS = (
    "Transcodes will fail: the transcoder runs as user 1000:1000, but its media folder /srv/arm/media on this "
    "machine is owned by 1001:1001. Set ARM_TRANSCODE_PUID=1001 and ARM_TRANSCODE_PGID=1001 in .env, or make "
    "the folder writable by 1000:1000. Then re-probe the GPU in Settings > Transcoding, or restart ARM."
)


def _gpu_row(*, enabled: bool = True, probe_error: str | None = _ACCESS) -> Gpu:
    return Gpu(id="gpu_1", vendor=GpuVendor.NVENC, device_path="nvidia0", enabled=enabled, probe_error=probe_error)


def _transcoder_check(signing_key: bytes, tmp_path, db: FakeSession, **dispatcher: object) -> dict:
    app, token = _make_app(signing_key, db, tmp=tmp_path)
    app.state.transcode_dispatcher = _StubDispatcher(host_paths=True, **dispatcher)
    with TestClient(app) as c:
        r = c.get("/api/system/diagnostics", headers=_auth(token))
    assert r.status_code == 200, r.text
    return next(ch for ch in r.json()["checks"] if ch["name"] == "transcoder")


def test_diagnostics_transcoder_warns_when_an_enabled_gpu_reports_a_folder_problem(
    signing_key: bytes, tmp_path
) -> None:
    db = FakeSession()
    _seed(db)
    db.rows["gpus"] = [_gpu_row()]
    check = _transcoder_check(signing_key, tmp_path, db)
    assert check["status"] == "warning"
    assert check["detail"] == _ACCESS


@pytest.mark.parametrize(
    "rows",
    [
        [],
        [_gpu_row(enabled=False)],
        [_gpu_row(probe_error="probe failed (exit 1); the transcode image may predate --probe-device")],
        [_gpu_row(probe_error=None)],
    ],
    ids=["no-gpus", "disabled-gpu", "other-probe-error", "clean-gpu"],
)
def test_diagnostics_transcoder_ignores_gpus_without_an_enabled_folder_problem(
    signing_key: bytes, tmp_path, rows: list[Gpu]
) -> None:
    db = FakeSession()
    _seed(db)
    db.rows["gpus"] = rows
    check = _transcoder_check(signing_key, tmp_path, db)
    assert check["status"] == "ok"
    assert check["detail"] is None


def test_diagnostics_transcoder_spawn_failure_outranks_a_folder_problem(signing_key: bytes, tmp_path) -> None:
    db = FakeSession()
    _seed(db)
    db.rows["gpus"] = [_gpu_row()]
    check = _transcoder_check(signing_key, tmp_path, db, last_spawn_error="409 name in use")
    assert check["detail"] == "last spawn failed: 409 name in use"


def test_diagnostics_transcoder_warns_about_a_backend_url_check_set_to_warn(signing_key: bytes, tmp_path) -> None:
    """With ARM_TRANSCODE_BACKEND_URL_CHECK=warn a failed URL
    check no longer holds spawns, but the operator still sees it."""
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db, tmp=tmp_path)
    app.state.transcode_dispatcher = _StubDispatcher(host_paths=True, backend_url_warning="backend URL x unreachable")
    with TestClient(app) as c:
        r = c.get("/api/system/diagnostics", headers=_auth(token))
    check = next(ch for ch in r.json()["checks"] if ch["name"] == "transcoder")
    assert check["status"] == "warning"
    assert check["detail"] == "backend URL x unreachable (ARM_TRANSCODE_BACKEND_URL_CHECK=warn: spawning anyway)"


def test_diagnostics_transcoder_warns_about_differing_certs_dirs(signing_key: bytes, tmp_path) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db, tmp=tmp_path)
    app.state.transcode_dispatcher = _StubDispatcher(
        host_paths=True, certs_dir_warning="ARM_RIPPER_CERTS_PATH (/b) differs"
    )
    with TestClient(app) as c:
        r = c.get("/api/system/diagnostics", headers=_auth(token))
    check = next(ch for ch in r.json()["checks"] if ch["name"] == "transcoder")
    assert check["status"] == "warning"
    assert check["detail"] == "ARM_RIPPER_CERTS_PATH (/b) differs"


def test_diagnostics_transcoder_ok_when_probe_and_spawns_clean(signing_key: bytes, tmp_path) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db, tmp=tmp_path)
    app.state.transcode_dispatcher = _StubDispatcher(host_paths=True)
    with TestClient(app) as c:
        r = c.get("/api/system/diagnostics", headers=_auth(token))
    assert r.status_code == 200, r.text
    check = next(ch for ch in r.json()["checks"] if ch["name"] == "transcoder")
    assert check["status"] == "ok"


@pytest.mark.parametrize(
    "state,expected_status",
    [
        ("ok", "ok"),
        ("fresh_kept", "ok"),
        ("disabled", "ok"),
        ("download_failed", "warning"),
        ("empty", "warning"),
        ("probe_failed", "warning"),
        (None, "warning"),
    ],
)
def test_diagnostics_community_keydb_check(signing_key: bytes, tmp_path, state, expected_status) -> None:
    db = FakeSession()
    _seed(db)
    db.rows["config"][0].community_keydb_state = state
    app, token = _make_app(signing_key, db, tmp=tmp_path)
    with TestClient(app) as c:
        r = c.get("/api/system/diagnostics", headers=_auth(token))
    assert r.status_code == 200, r.text
    check = next(ch for ch in r.json()["checks"] if ch["name"] == "community_keydb")
    assert check["status"] == expected_status


def test_diagnostics_community_keydb_ok_reports_vuk_count(signing_key: bytes, tmp_path) -> None:
    db = FakeSession()
    _seed(db)
    db.rows["config"][0].community_keydb_state = "ok"
    db.rows["config"][0].community_keydb_vuk_count = 4200
    app, token = _make_app(signing_key, db, tmp=tmp_path)
    with TestClient(app) as c:
        r = c.get("/api/system/diagnostics", headers=_auth(token))
    assert r.status_code == 200, r.text
    check = next(ch for ch in r.json()["checks"] if ch["name"] == "community_keydb")
    assert check["detail"] == "4200 VUK keys installed"


def test_diagnostics_overall_not_error_when_only_transcoder_warns(signing_key: bytes, tmp_path) -> None:
    # Roots are fine; dispatcher absent -> transcoder warns. Overall must be
    # "warning" (degraded), never promoted to "error".
    db = FakeSession()
    _seed(db)
    db.rows["config"][0].makemkv_key = "M-x"
    db.rows["config"][0].makemkv_key_valid = True
    db.rows["config"][0].makemkv_key_state = "valid"
    app, token = _make_app(signing_key, db, tmp=tmp_path)
    with TestClient(app) as c:
        r = c.get("/api/system/diagnostics", headers=_auth(token))
    body = r.json()
    transcoder = next(ch for ch in body["checks"] if ch["name"] == "transcoder")
    assert transcoder["status"] == "warning"
    assert body["status"] == "warning"


def test_diagnostics_makemkv_sdf_ok_when_updated(signing_key: bytes, tmp_path) -> None:
    db = FakeSession()
    _seed(db)
    db.rows["config"][0].makemkv_sdf_state = "updated"
    app, token = _make_app(signing_key, db, tmp=tmp_path)
    with TestClient(app) as c:
        r = c.get("/api/system/diagnostics", headers=_auth(token))
    checks = {ch["name"]: ch for ch in r.json()["checks"]}
    assert checks["makemkv_sdf"]["status"] == "ok"


def test_diagnostics_makemkv_sdf_warning_when_download_failed(signing_key: bytes, tmp_path) -> None:
    db = FakeSession()
    _seed(db)
    db.rows["config"][0].makemkv_sdf_state = "download_failed"
    app, token = _make_app(signing_key, db, tmp=tmp_path)
    with TestClient(app) as c:
        r = c.get("/api/system/diagnostics", headers=_auth(token))
    checks = {ch["name"]: ch for ch in r.json()["checks"]}
    assert checks["makemkv_sdf"]["status"] == "warning"


def test_diagnostics_makemkv_sdf_ok_when_disabled(signing_key: bytes, tmp_path) -> None:
    db = FakeSession()
    _seed(db)
    db.rows["config"][0].makemkv_sdf_state = "disabled"
    app, token = _make_app(signing_key, db, tmp=tmp_path)
    with TestClient(app) as c:
        r = c.get("/api/system/diagnostics", headers=_auth(token))
    checks = {ch["name"]: ch for ch in r.json()["checks"]}
    assert checks["makemkv_sdf"]["status"] == "ok"
    assert "disabled" in checks["makemkv_sdf"]["detail"]


def test_diagnostics_makemkv_sdf_warning_when_not_yet_checked(signing_key: bytes, tmp_path) -> None:
    db = FakeSession()
    _seed(db)
    # makemkv_sdf_state defaults to None on a fresh Config
    app, token = _make_app(signing_key, db, tmp=tmp_path)
    with TestClient(app) as c:
        r = c.get("/api/system/diagnostics", headers=_auth(token))
    checks = {ch["name"]: ch for ch in r.json()["checks"]}
    assert checks["makemkv_sdf"]["status"] == "warning"
    assert "not yet checked" in checks["makemkv_sdf"]["detail"]


def test_stats_counts(signing_key: bytes, tmp_path) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db, tmp=tmp_path)
    with TestClient(app) as c:
        r = c.get("/api/system/stats", headers=_auth(token))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["uptime_seconds"] >= 40
    assert body["drives_online"] == 1
    assert body["events_unsent"] == 1
    assert body["jobs_by_status"].get("ripping") == 1


def test_stats_drives_online_ignores_unserved_drives(signing_key: bytes, tmp_path) -> None:
    db = FakeSession()
    _seed(db)
    db.rows["drives"] += _unserved_online_drives()
    app, token = _make_app(signing_key, db, tmp=tmp_path)
    with TestClient(app) as c:
        r = c.get("/api/system/stats", headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["drives_online"] == 1


def test_stats_no_started_at(signing_key: bytes, tmp_path) -> None:
    """When started_at is not set on app.state, uptime_seconds should be 0."""
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db, tmp=tmp_path)
    del app.state.started_at
    with TestClient(app) as c:
        r = c.get("/api/system/stats", headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["uptime_seconds"] == 0


def test_thediscdb_refresh_now_returns_count_and_persists_refreshed_at(
    signing_key: bytes, tmp_path, monkeypatch
) -> None:
    async def _fake(http, path):  # noqa: ANN001, ANN202 — matches thediscdb_refresh signature
        return 4724

    monkeypatch.setattr(system_router, "thediscdb_refresh", _fake)
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db, tmp=tmp_path)
    app.state.http = object()
    with TestClient(app) as c:
        r = c.post("/api/system/thediscdb/refresh", headers=_auth(token))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["discs"] == 4724
    assert datetime.fromisoformat(body["refreshed_at"])
    assert db.rows["config"][0].thediscdb_refreshed_at is not None


def test_thediscdb_refresh_now_maps_failure_to_502(signing_key: bytes, tmp_path, monkeypatch) -> None:
    async def _fake(http, path):  # noqa: ANN001, ANN202 — matches thediscdb_refresh signature
        raise RuntimeError("down")

    monkeypatch.setattr(system_router, "thediscdb_refresh", _fake)
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db, tmp=tmp_path)
    app.state.http = object()
    with TestClient(app) as c:
        r = c.post("/api/system/thediscdb/refresh", headers=_auth(token))
    assert r.status_code == 502, r.text
    assert db.rows["config"][0].thediscdb_refreshed_at is None


def test_thediscdb_refresh_now_409_when_the_lock_is_taken_after_the_check(
    signing_key: bytes, tmp_path, monkeypatch
) -> None:
    """The daily loop can take the lock between the running check and the
    call; refresh then raises RefreshBusy and the route still answers 409."""

    async def _busy(http, path):  # noqa: ANN001, ANN202 — matches thediscdb_refresh signature
        raise system_router.RefreshBusy("thediscdb refresh already in progress")

    monkeypatch.setattr(system_router, "thediscdb_refresh", _busy)
    monkeypatch.setattr(system_router, "thediscdb_refresh_running", lambda: False)
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db, tmp=tmp_path)
    app.state.http = object()
    with TestClient(app) as c:
        r = c.post("/api/system/thediscdb/refresh", headers=_auth(token))
    assert r.status_code == 409
    assert "already in progress" in r.json()["detail"]


def test_thediscdb_refresh_now_409_while_refresh_running(signing_key: bytes, tmp_path, monkeypatch) -> None:
    """A manual refresh during the loop's (or another click's) build is refused."""
    called: list[bool] = []

    async def _fake(http, path):  # noqa: ANN001, ANN202 — matches thediscdb_refresh signature
        called.append(True)
        return 1

    monkeypatch.setattr(system_router, "thediscdb_refresh", _fake)
    monkeypatch.setattr(system_router, "thediscdb_refresh_running", lambda: True)
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db, tmp=tmp_path)
    app.state.http = object()
    with TestClient(app) as c:
        r = c.post("/api/system/thediscdb/refresh", headers=_auth(token))
    assert r.status_code == 409, r.text
    assert "already in progress" in r.json()["detail"]
    assert called == []
    assert db.rows["config"][0].thediscdb_refreshed_at is None


def test_thediscdb_refresh_now_denied_for_guest(signing_key: bytes, tmp_path) -> None:
    """Refresh is a mutating route (network fetch + config write) — guests get 403."""
    db = FakeSession()
    _seed(db)
    app, _ = _make_app(signing_key, db, tmp=tmp_path)
    guest_token, _ = issue_access_token("usr_guest", "guest", signing_key)
    with TestClient(app) as c:
        r = c.post("/api/system/thediscdb/refresh", headers=_auth(guest_token))
    assert r.status_code == 403


# --- Setup walkthrough detail ---


def _diag(app: FastAPI, token: str) -> dict:
    with TestClient(app) as c:
        r = c.get("/api/system/diagnostics", headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()


def test_diagnostics_paths_carry_host_path_and_ids(signing_key: bytes, tmp_path, monkeypatch) -> None:
    from arm_backend.config import settings

    monkeypatch.setattr(settings, "ARM_HOST_MEDIA_PATH", "/srv/arm/media")
    monkeypatch.setattr(settings, "ARM_HOST_RAW_PATH", "")
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db, tmp=tmp_path)
    body = _diag(app, token)
    by_name = {p["name"]: p for p in body["paths"]}
    assert by_name["MEDIA_ROOT"]["host_path"] == "/srv/arm/media"
    assert by_name["RAW_ROOT"]["host_path"] is None
    assert by_name["MEDIA_ROOT"]["uid"] == os.getuid()
    assert by_name["MEDIA_ROOT"]["gid"] == os.getgid()


def test_diagnostics_lists_staging_with_placement_and_host_path(signing_key: bytes, tmp_path, monkeypatch) -> None:
    from arm_backend.config import settings

    monkeypatch.setattr(settings, "ARM_HOST_RAW_PATH", "/srv/arm/raw")
    monkeypatch.setattr(settings, "ARM_HOST_STAGING_PATH", "/srv/arm/staging")
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db, tmp=tmp_path)
    roots = app.state.system_paths
    monkeypatch.setattr(
        "arm_backend.storage_placement.get_disk_usage",
        lambda path: {"total": 1, "used": 0, "free": 1, "percent": 0.0, "dev": 1.0} if path in roots.values() else None,
    )
    body = _diag(app, token)
    by_name = {p["name"]: p for p in body["paths"]}
    staging = by_name["STAGING_ROOT"]
    assert staging["exists"] is True and staging["writable"] is True
    assert staging["host_path"] == "/srv/arm/staging"
    assert staging["placement"] == "same_device"  # both roots cached on one device
    assert by_name["RAW_ROOT"]["placement"] is None
    assert {ch["name"]: ch["status"] for ch in body["checks"]}["STAGING_ROOT"] == "ok"


def test_diagnostics_missing_staging_is_a_warning_without_placement(signing_key: bytes, tmp_path, monkeypatch) -> None:
    from arm_backend.config import settings

    monkeypatch.setattr(settings, "ARM_HOST_RAW_PATH", "/srv/arm/raw")
    monkeypatch.setattr(settings, "ARM_HOST_STAGING_PATH", "/srv/arm/staging")
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db, tmp=tmp_path)
    app.state.system_paths["STAGING_ROOT"] = str(tmp_path / "gone")
    body = _diag(app, token)
    staging = next(p for p in body["paths"] if p["name"] == "STAGING_ROOT")
    assert staging["exists"] is False and staging["placement"] is None
    assert {ch["name"]: ch["status"] for ch in body["checks"]}["STAGING_ROOT"] == "warning"


def test_diagnostics_ripper_details_split_socket_and_image(signing_key: bytes, tmp_path) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db, tmp=tmp_path)
    app.state.ripper_manager = _StubRipperManager(probe=(False, "image arm-ripper:latest not present on docker host"))
    check = _ripper_check(_diag(app, token))
    assert check["details"] == [
        {"label": "Docker socket", "ok": True, "message": None},
        {"label": "Ripper image", "ok": False, "message": "image arm-ripper:latest not present on docker host"},
    ]


def test_diagnostics_ripper_details_socket_failure(signing_key: bytes, tmp_path) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db, tmp=tmp_path)
    app.state.ripper_manager = _StubRipperManager(probe=(False, "permission denied on /var/run/docker.sock"))
    check = _ripper_check(_diag(app, token))
    assert check["details"] == [
        {"label": "Docker socket", "ok": False, "message": "permission denied on /var/run/docker.sock"},
    ]


def test_diagnostics_ripper_details_ok(signing_key: bytes, tmp_path) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db, tmp=tmp_path)
    app.state.ripper_manager = _StubRipperManager()
    check = _ripper_check(_diag(app, token))
    assert [d["ok"] for d in check["details"]] == [True, True]


def test_diagnostics_ripper_details_absent_and_host_paths(signing_key: bytes, tmp_path) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db, tmp=tmp_path)
    assert _ripper_check(_diag(app, token))["details"] == [
        {"label": "Docker socket", "ok": False, "message": "docker socket unavailable"}
    ]
    app.state.ripper_manager = _StubRipperManager(host_paths=False)
    assert _ripper_check(_diag(app, token))["details"] == [
        {"label": "Host paths", "ok": False, "message": "ARM_HOST_*_PATH not set"}
    ]


def _transcoder(body: dict) -> dict:
    return next(ch for ch in body["checks"] if ch["name"] == "transcoder")


def test_diagnostics_transcoder_location_local(signing_key: bytes, tmp_path, monkeypatch) -> None:
    from arm_backend.config import settings

    monkeypatch.setattr(settings, "ARM_TRANSCODE_CAPABLE", True)
    monkeypatch.setattr(settings, "ARM_TRANSCODE_DOCKER_HOST", "")
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db, tmp=tmp_path)
    app.state.transcode_dispatcher = _StubDispatcher(host_paths=True)
    tc = _transcoder(_diag(app, token))
    assert tc["location"] == "local" and tc["remote_host"] is None
    assert [d["label"] for d in tc["details"]] == ["Docker socket", "Transcode image"]


def test_diagnostics_transcoder_location_remote(signing_key: bytes, tmp_path, monkeypatch) -> None:
    from arm_backend.config import settings

    monkeypatch.setattr(settings, "ARM_TRANSCODE_DOCKER_HOST", "ssh://arm@gpu-box.lan")
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db, tmp=tmp_path)
    app.state.transcode_dispatcher = _StubDispatcher(host_paths=True)
    tc = _transcoder(_diag(app, token))
    assert tc["location"] == "remote" and tc["remote_host"] == "***@gpu-box.lan"


def test_diagnostics_transcoder_remote_host_never_shows_credentials(signing_key: bytes, tmp_path, monkeypatch) -> None:
    from arm_backend.config import settings

    monkeypatch.setattr(settings, "ARM_TRANSCODE_DOCKER_HOST", "ssh://user:pw@host")
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db, tmp=tmp_path)
    app.state.transcode_dispatcher = _StubDispatcher(host_paths=True)
    tc = _transcoder(_diag(app, token))
    assert tc["remote_host"] == "***@host"
    assert "user" not in tc["remote_host"] and "pw" not in tc["remote_host"]


def test_diagnostics_transcoder_remote_without_a_host_shows_none(signing_key: bytes, tmp_path, monkeypatch) -> None:
    from arm_backend.config import settings

    monkeypatch.setattr(settings, "ARM_TRANSCODE_DOCKER_HOST", "ssh://")
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db, tmp=tmp_path)
    app.state.transcode_dispatcher = _StubDispatcher(host_paths=True)
    tc = _transcoder(_diag(app, token))
    assert tc["location"] == "remote" and tc["remote_host"] is None


def test_diagnostics_transcoder_location_none_when_ripper_only(signing_key: bytes, tmp_path, monkeypatch) -> None:
    from arm_backend.config import settings

    monkeypatch.setattr(settings, "ARM_TRANSCODE_CAPABLE", False)
    monkeypatch.setattr(settings, "ARM_TRANSCODE_DOCKER_HOST", "")
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db, tmp=tmp_path)
    tc = _transcoder(_diag(app, token))
    assert tc["location"] == "none" and tc["details"] == []


def _get_version(signing_key: bytes, tmp_path, monkeypatch, running: str) -> dict:
    monkeypatch.setattr(system_router, "_app_version", lambda: running)
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db, tmp=tmp_path)
    with TestClient(app) as client:
        r = client.get("/api/system/version", headers=_auth(token))
    assert r.status_code == 200
    return r.json()


REPO_URL = "https://github.com/automatic-ripping-machine/automatic-ripping-machine"


def test_system_version_without_a_known_release_has_null_fields(signing_key: bytes, tmp_path, monkeypatch) -> None:
    release_check.cache.release = None
    body = _get_version(signing_key, tmp_path, monkeypatch, "3.0.0")
    assert body == {
        "version": "3.0.0",
        "latest_version": None,
        "update_available": None,
        "release_url": None,
        "repo_url": REPO_URL,
    }


@pytest.mark.parametrize(
    ("running", "tag", "available"),
    [
        ("3.0.0-rc3", "v3.0.0", True),
        ("3.0.0-rc3", "2.24.4", False),
        ("3.0.0", "v3.0.0", False),
    ],
)
def test_system_version_reports_the_cached_release(
    signing_key: bytes, tmp_path, monkeypatch, running: str, tag: str, available: bool
) -> None:
    monkeypatch.setattr(release_check.cache, "release", release_check.Release(tag=tag, url="https://x/rel"))
    body = _get_version(signing_key, tmp_path, monkeypatch, running)
    assert body == {
        "version": running,
        "latest_version": tag,
        "update_available": available,
        "release_url": "https://x/rel",
        "repo_url": REPO_URL,
    }


def test_system_version_with_an_unparseable_version_shows_it_alone(signing_key: bytes, tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(release_check.cache, "release", release_check.Release(tag="v3.0.0", url="https://x/rel"))
    body = _get_version(signing_key, tmp_path, monkeypatch, "0.0.0+unknown")
    assert body == {
        "version": "0.0.0+unknown",
        "latest_version": None,
        "update_available": None,
        "release_url": None,
        "repo_url": REPO_URL,
    }


def test_system_version_never_calls_github(signing_key: bytes, tmp_path, monkeypatch) -> None:
    def boom(*args, **kwargs):
        raise AssertionError("the endpoint must not fetch")

    monkeypatch.setattr("httpx.AsyncClient.send", boom)
    monkeypatch.setattr("httpx.AsyncClient.get", boom)
    _get_version(signing_key, tmp_path, monkeypatch, "3.0.0")
