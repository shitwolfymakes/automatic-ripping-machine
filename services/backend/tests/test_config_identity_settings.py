"""Identity settings (episode_sources, disc_hint_sources, episode_match_tolerance_seconds,
episode_auto_apply) on the config API: view defaults + PATCH validation."""

from __future__ import annotations

import secrets


from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from arm_backend import config_effects
from arm_backend.db import get_session
from arm_backend.jwt_utils import issue_access_token
from arm_backend.routers import config as config_router
from arm_backend.constants import CONFIG_SINGLETON_ID
from arm_common import Config, User

from tests._fakes import FakeSession
from tests._identify_app import RecordingPlacement, orchestrator  # noqa: E402


@pytest.fixture
def signing_key() -> bytes:
    return secrets.token_bytes(32)


def _seed(db: FakeSession) -> None:
    db.rows["config"] = [
        Config(
            id=CONFIG_SINGLETON_ID,
            auto_transcode_on_idle=False,
            auto_rip_on_insert=True,
            block_on_miss=True,
            notification_apprise_urls=[],
            notifications_enabled=False,
        )
    ]
    db.rows.setdefault("users", []).append(
        User(id="usr_admin", username="admin", password_hash="x", password_must_change=False)
    )


def _make_app(signing_key: bytes, db: FakeSession) -> tuple[FastAPI, str]:
    app = FastAPI()
    app.state.signing_key = signing_key
    app.state.identify = orchestrator(None, RecordingPlacement())
    app.include_router(config_router.router)

    async def _override_session() -> FakeSession:
        return db

    app.dependency_overrides[get_session] = _override_session
    token, _ = issue_access_token("usr_admin", "admin", signing_key)
    return app, token


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _patch(client: TestClient, token: str, body: dict) -> object:
    return client.patch("/api/config", json=body, headers=_auth(token))


def _row(db: FakeSession) -> Config:
    return db.rows["config"][0]


def test_config_view_includes_identity_settings(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = client.get("/api/config", headers=_auth(token))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["episode_sources"] == ["thediscdb", "tmdb", "tvmaze", "tvdb"]
    assert body["disc_hint_sources"] == ["bd_title", "iso_name", "label"]
    assert body["episode_match_tolerance_seconds"] == 300
    assert body["episode_auto_apply"] is True


def test_config_view_defaults_for_none_columns(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    row = _row(db)
    row.episode_sources = None
    row.disc_hint_sources = None
    row.episode_match_tolerance_seconds = None
    row.episode_auto_apply = None
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        body = client.get("/api/config", headers=_auth(token)).json()
    assert body["episode_sources"] == ["thediscdb", "tmdb", "tvmaze", "tvdb"]
    assert body["disc_hint_sources"] == ["bd_title", "iso_name", "label"]
    assert body["episode_match_tolerance_seconds"] == 300
    assert body["episode_auto_apply"] is True


def test_patch_keeps_the_sent_order(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = _patch(client, token, {"episode_sources": ["tvdb", "tmdb"], "disc_hint_sources": []})
    assert r.status_code == 200, r.text
    assert r.json()["episode_sources"] == ["tvdb", "tmdb"]
    assert _row(db).disc_hint_sources == []


def test_patch_accepts_thediscdb_in_the_tv_list(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = _patch(client, token, {"episode_sources": ["tvdb", "thediscdb", "tmdb"]})
    assert r.status_code == 200, r.text
    assert r.json()["episode_sources"] == ["tvdb", "thediscdb", "tmdb"]
    assert _row(db).episode_sources == ["tvdb", "thediscdb", "tmdb"]


@pytest.mark.parametrize(
    "body",
    [
        {"episode_sources": ["tmdb", "anidb"]},
        {"episode_sources": ["tmdb", "tmdb"]},
        {"episode_sources": None},
        {"disc_hint_sources": ["label", "label"]},
        {"episode_match_tolerance_seconds": 0},
        {"episode_match_tolerance_seconds": 1801},
        {"episode_match_tolerance_seconds": None},
        {"episode_match_tolerance_seconds": True},
        {"episode_auto_apply": None},
    ],
)
def test_patch_rejects_bad_identity_settings(signing_key: bytes, body: dict) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        before = (
            _row(db).episode_sources,
            list(_row(db).disc_hint_sources),
            _row(db).episode_match_tolerance_seconds,
        )
        r = _patch(client, token, body)
        assert r.status_code == 400, r.text
        after = (
            _row(db).episode_sources,
            list(_row(db).disc_hint_sources),
            _row(db).episode_match_tolerance_seconds,
        )
    assert after == before


def test_patch_non_list_ranked_value_is_rejected(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = _patch(client, token, {"episode_sources": "tmdb"})
    assert r.status_code in (400, 422), r.text


def test_patch_tolerance_and_auto_apply(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = _patch(client, token, {"episode_match_tolerance_seconds": 90, "episode_auto_apply": False})
    assert r.status_code == 200, r.text
    assert (r.json()["episode_match_tolerance_seconds"], r.json()["episode_auto_apply"]) == (90, False)


def _identity_jobs(db: FakeSession) -> None:
    from arm_common import DiscType, Job, JobStatus, SessionApplication, SessionApplicationStatus

    db.rows["jobs"] = [
        Job(id="job_live", drive_id="d", disc_type=DiscType.DVD, status=JobStatus.AWAITING_REVIEW),
        Job(id="job_ripped_unapplied", drive_id="d", disc_type=DiscType.DVD, status=JobStatus.RIPPED),
        Job(id="job_ripped_applied", drive_id="d", disc_type=DiscType.DVD, status=JobStatus.RIPPED),
        Job(id="job_failed", drive_id="d", disc_type=DiscType.DVD, status=JobStatus.FAILED),
    ]
    db.rows["session_applications"] = [
        SessionApplication(
            id="sap_1", session_id="ses_x", job_id="job_ripped_applied", status=SessionApplicationStatus.DONE
        )
    ]


class _Orchestrator:
    """Records each job `replace` settles again (with its trigger); `fail` makes every replace raise."""

    def __init__(self, *, fail: bool = False) -> None:
        self.replaced: list[tuple[str, str]] = []
        self.fail = fail

    async def replace(self, _session: object, job: object, *, trigger: str) -> None:
        self.replaced.append((job.id, trigger))  # type: ignore[attr-defined]
        if self.fail:
            raise RuntimeError("db exploded")


@pytest.mark.parametrize("key", ["episode_sources", "disc_hint_sources"])
def test_changing_identity_sources_re_resolves_live_jobs(signing_key: bytes, key: str) -> None:
    """The resolver reads the source settings only when it runs, so a change settles and places again the live
    jobs and the ripped jobs no session has been applied to yet; finished work is left alone."""
    db = FakeSession()
    _seed(db)
    _identity_jobs(db)
    app, token = _make_app(signing_key, db)
    app.state.identify = orchestrator = _Orchestrator()
    body = {"episode_sources": ["tvmaze"]} if key == "episode_sources" else {"disc_hint_sources": ["label"]}
    with TestClient(app) as client:
        r = _patch(client, token, body)
    assert r.status_code == 200, r.text  # type: ignore[attr-defined]
    assert sorted(orchestrator.replaced) == [("job_live", "settings"), ("job_ripped_unapplied", "settings")]


def test_identity_sources_patch_without_a_change_resolves_nothing(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    _row(db).episode_sources = ["tvmaze"]
    _identity_jobs(db)
    app, token = _make_app(signing_key, db)
    app.state.identify = orchestrator = _Orchestrator()
    with TestClient(app) as client:
        r = _patch(client, token, {"episode_sources": ["tvmaze"], "episode_auto_apply": False})
    assert r.status_code == 200, r.text  # type: ignore[attr-defined]
    assert orchestrator.replaced == []


def test_a_failing_re_resolve_never_fails_the_patch(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    _identity_jobs(db)
    app, token = _make_app(signing_key, db)
    app.state.identify = orchestrator = _Orchestrator(fail=True)
    with TestClient(app) as client:
        r = _patch(client, token, {"disc_hint_sources": ["label"]})
    assert r.status_code == 200, r.text  # type: ignore[attr-defined]
    # One failure did not stop the next.
    assert sorted(job_id for job_id, _ in orchestrator.replaced) == ["job_live", "job_ripped_unapplied"]
    assert _row(db).disc_hint_sources == ["label"]


@pytest.mark.parametrize(
    ("body", "detail"),
    [
        ({"manual_wait_seconds": None}, "manual_wait_seconds must be 0 or a positive integer"),
        ({"manual_wait_seconds": -5}, "manual_wait_seconds must be 0 or a positive integer"),
    ],
)
def test_not_null_int_settings_refuse_null_with_400(signing_key: bytes, body: dict, detail: str) -> None:
    """An emptied number input sends null; for a NOT NULL column that
    is a 400 the form can show, never an IntegrityError 500 on commit."""
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = _patch(client, token, body)
    assert r.status_code == 400  # type: ignore[attr-defined]
    assert r.json()["detail"] == detail  # type: ignore[attr-defined]


@pytest.mark.parametrize(
    "key",
    [
        "auto_transcode_on_idle",
        "auto_rip_on_insert",
        "block_on_miss",
        "community_keydb_enabled",
        "makemkv_sdf_enabled",
        "ripping_paused",
        "hold_for_review",
        "notifications_enabled",
    ],
)
def test_not_null_bool_settings_refuse_null_with_400(signing_key: bytes, key: str) -> None:
    """A JSON null for a NOT NULL toggle is a 400, not a 500 on commit."""
    db = FakeSession()
    _seed(db)
    before = getattr(_row(db), key)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = _patch(client, token, {key: None})
    assert r.status_code == 400  # type: ignore[attr-defined]
    assert r.json()["detail"] == f"{key} must not be null"  # type: ignore[attr-defined]
    assert getattr(_row(db), key) == before


def test_null_still_clears_a_nullable_setting(signing_key: bytes) -> None:
    """The NOT NULL guard only covers NOT NULL columns; a secret still clears."""
    db = FakeSession()
    _seed(db)
    _row(db).makemkv_key = "old"
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = _patch(client, token, {"makemkv_key": None})
    assert r.status_code == 200, r.text  # type: ignore[attr-defined]
    assert _row(db).makemkv_key is None


def test_manual_wait_seconds_accepts_zero(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = _patch(client, token, {"manual_wait_seconds": 0})
    assert r.status_code == 200, r.text  # type: ignore[attr-defined]
    assert _row(db).manual_wait_seconds == 0


async def test_re_resolve_listing_failure_is_swallowed(monkeypatch: pytest.MonkeyPatch) -> None:
    """The PATCH has committed before the re-resolve runs; a failed job listing
    is logged and nothing is settled."""
    db = FakeSession()

    async def _raising_execute(_stmt: object) -> None:
        raise RuntimeError("db went away")

    monkeypatch.setattr(db, "execute", _raising_execute)
    orchestrator = _Orchestrator()
    await config_effects.reresolve_identity(db, orchestrator)  # type: ignore[arg-type]
    assert orchestrator.replaced == []


async def test_re_resolve_skips_a_job_deleted_after_the_listing(monkeypatch: pytest.MonkeyPatch) -> None:
    db = FakeSession()
    _identity_jobs(db)
    real_execute = db.execute

    async def _execute(stmt: object) -> object:
        result = await real_execute(stmt)
        if "session_applications" in str(stmt):
            db.rows["jobs"] = []  # every candidate deleted before its lock
        return result

    monkeypatch.setattr(db, "execute", _execute)
    orchestrator = _Orchestrator()
    await config_effects.reresolve_identity(db, orchestrator)  # type: ignore[arg-type]
    assert orchestrator.replaced == []


async def test_re_resolve_with_no_live_job_settles_nothing() -> None:
    orchestrator = _Orchestrator()
    await config_effects.reresolve_identity(FakeSession(), orchestrator)  # type: ignore[arg-type]
    assert orchestrator.replaced == []
