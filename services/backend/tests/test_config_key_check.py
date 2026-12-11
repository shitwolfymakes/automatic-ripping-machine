"""POST /api/config/keys/{name}/check — per-key live validation probe.

Covers the three live providers (tmdb/omdb/tvdb) against respx-mocked upstream
responses, the missing-key path, the makemkv stored-verdict mapping, and the
guest -> 403 write gate.
"""

from __future__ import annotations

import secrets
from datetime import datetime, timezone


import httpx
import pytest
import respx
from fastapi import FastAPI
from fastapi.testclient import TestClient

from arm_backend.db import get_session
from arm_backend.jwt_utils import issue_access_token
from arm_backend.key_checks import check_online_key
from arm_backend.routers import config as config_router
from arm_common import Config, User
from arm_common.models.user import GUEST_ROLE

from tests._fakes import FakeSession

_TMDB_URL = "https://api.themoviedb.org/3/configuration"
_OMDB_URL = "https://www.omdbapi.com/"
_TVDB_URL = "https://api4.thetvdb.com/v4/login"


@pytest.fixture
def signing_key() -> bytes:
    return secrets.token_bytes(32)


def _seed(db: FakeSession, **config_keys: object) -> None:
    """The config row; `<provider>_key` sets that provider's API key."""
    keyed = {k: v for k, v in config_keys.items() if k.endswith("_key") and k != "makemkv_key"}
    for k in keyed:
        del config_keys[k]
    base: dict[str, object] = dict(
        id=1,
        provider_settings={k.removesuffix("_key"): {"api_key": v} for k, v in keyed.items()},
        makemkv_key=None,
        auto_transcode_on_idle=False,
        auto_rip_on_insert=True,
        block_on_miss=True,
        notification_apprise_urls=[],
        notifications_enabled=False,
    )
    base.update(config_keys)
    db.rows["config"] = [Config(**base)]
    db.rows.setdefault("users", []).append(
        User(id="usr_admin", username="admin", password_hash="x", password_must_change=False)
    )


def _make_app(signing_key: bytes, db: FakeSession) -> tuple[FastAPI, str]:
    app = FastAPI()
    app.state.signing_key = signing_key
    app.state.http = httpx.AsyncClient(timeout=5.0)
    app.include_router(config_router.router)

    async def _override_session() -> FakeSession:
        return db

    app.dependency_overrides[get_session] = _override_session
    token, _ = issue_access_token("usr_admin", "admin", signing_key)
    return app, token


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


# ---------------------------------------------------------------------------
# tmdb
# ---------------------------------------------------------------------------


def test_tmdb_check_ok(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db, tmdb_key="stored-tmdb-key")
    app, token = _make_app(signing_key, db)
    with respx.mock:
        respx.get(_TMDB_URL).mock(return_value=httpx.Response(200, json={}))
        with TestClient(app) as c:
            r = c.post("/api/config/keys/tmdb/check", json={}, headers=_auth(token))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["name"] == "tmdb"
    assert body["status"] == "ok"


def test_tmdb_check_invalid_401(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db, tmdb_key="bad-key")
    app, token = _make_app(signing_key, db)
    with respx.mock:
        respx.get(_TMDB_URL).mock(return_value=httpx.Response(401, json={}))
        with TestClient(app) as c:
            r = c.post("/api/config/keys/tmdb/check", json={}, headers=_auth(token))
    body = r.json()
    assert body["status"] == "invalid"
    assert body["detail"] == "TMDb rejected the key"


def test_tmdb_check_other_status_is_error(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db, tmdb_key="stored-tmdb-key")
    app, token = _make_app(signing_key, db)
    with respx.mock:
        respx.get(_TMDB_URL).mock(return_value=httpx.Response(503, json={}))
        with TestClient(app) as c:
            r = c.post("/api/config/keys/tmdb/check", json={}, headers=_auth(token))
    body = r.json()
    assert body["status"] == "error"
    assert "503" in body["detail"]


def test_tmdb_check_transport_error(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db, tmdb_key="stored-tmdb-key")
    app, token = _make_app(signing_key, db)
    with respx.mock:
        respx.get(_TMDB_URL).mock(side_effect=httpx.ConnectError("boom"))
        with TestClient(app) as c:
            r = c.post("/api/config/keys/tmdb/check", json={}, headers=_auth(token))
    body = r.json()
    assert body["status"] == "error"
    assert "boom" in body["detail"]


def test_tmdb_check_uses_unsaved_value_over_stored(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db, tmdb_key="stored-tmdb-key")
    app, token = _make_app(signing_key, db)
    with respx.mock:
        route = respx.get(_TMDB_URL).mock(return_value=httpx.Response(200, json={}))
        with TestClient(app) as c:
            r = c.post("/api/config/keys/tmdb/check", json={"value": "unsaved-key"}, headers=_auth(token))
    assert r.json()["status"] == "ok"
    assert route.calls.last.request.headers["Authorization"] == "Bearer unsaved-key"


# ---------------------------------------------------------------------------
# omdb
# ---------------------------------------------------------------------------


def test_omdb_check_ok(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db, omdb_key="stored-omdb-key")
    app, token = _make_app(signing_key, db)
    with respx.mock:
        respx.get(_OMDB_URL).mock(return_value=httpx.Response(200, json={"Response": "True"}))
        with TestClient(app) as c:
            r = c.post("/api/config/keys/omdb/check", json={}, headers=_auth(token))
    assert r.json()["status"] == "ok"


def test_omdb_check_invalid_401(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db, omdb_key="bad-key")
    app, token = _make_app(signing_key, db)
    with respx.mock:
        respx.get(_OMDB_URL).mock(return_value=httpx.Response(401, json={}))
        with TestClient(app) as c:
            r = c.post("/api/config/keys/omdb/check", json={}, headers=_auth(token))
    assert r.json()["status"] == "invalid"


def test_omdb_check_response_false_is_invalid(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db, omdb_key="stored-omdb-key")
    app, token = _make_app(signing_key, db)
    with respx.mock:
        respx.get(_OMDB_URL).mock(
            return_value=httpx.Response(200, json={"Response": "False", "Error": "Invalid API key!"})
        )
        with TestClient(app) as c:
            r = c.post("/api/config/keys/omdb/check", json={}, headers=_auth(token))
    body = r.json()
    assert body["status"] == "invalid"
    assert body["detail"] == "Invalid API key!"


def test_omdb_check_other_status_is_error(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db, omdb_key="stored-omdb-key")
    app, token = _make_app(signing_key, db)
    with respx.mock:
        respx.get(_OMDB_URL).mock(return_value=httpx.Response(503, json={}))
        with TestClient(app) as c:
            r = c.post("/api/config/keys/omdb/check", json={}, headers=_auth(token))
    assert r.json()["status"] == "error"


def test_omdb_check_transport_error(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db, omdb_key="stored-omdb-key")
    app, token = _make_app(signing_key, db)
    with respx.mock:
        respx.get(_OMDB_URL).mock(side_effect=httpx.ConnectError("boom"))
        with TestClient(app) as c:
            r = c.post("/api/config/keys/omdb/check", json={}, headers=_auth(token))
    assert r.json()["status"] == "error"


def test_omdb_check_non_json_body_is_error(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db, omdb_key="stored-omdb-key")
    app, token = _make_app(signing_key, db)
    with respx.mock:
        respx.get(_OMDB_URL).mock(return_value=httpx.Response(200, text="<html>not json</html>"))
        with TestClient(app) as c:
            r = c.post("/api/config/keys/omdb/check", json={}, headers=_auth(token))
    body = r.json()
    assert body["status"] == "error"
    assert "non-JSON" in body["detail"]


def test_omdb_check_unexpected_response_shape_is_error(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db, omdb_key="stored-omdb-key")
    app, token = _make_app(signing_key, db)
    with respx.mock:
        respx.get(_OMDB_URL).mock(return_value=httpx.Response(200, json={"nothing": "useful"}))
        with TestClient(app) as c:
            r = c.post("/api/config/keys/omdb/check", json={}, headers=_auth(token))
    body = r.json()
    assert body["status"] == "error"
    assert body["detail"] == "omdb returned an unexpected response"


# ---------------------------------------------------------------------------
# tvdb
# ---------------------------------------------------------------------------


def test_tvdb_check_ok(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db, tvdb_key="stored-tvdb-key")
    app, token = _make_app(signing_key, db)
    with respx.mock:
        respx.post(_TVDB_URL).mock(return_value=httpx.Response(200, json={}))
        with TestClient(app) as c:
            r = c.post("/api/config/keys/tvdb/check", json={}, headers=_auth(token))
    assert r.json()["status"] == "ok"


def test_tvdb_check_invalid_401(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db, tvdb_key="bad-key")
    app, token = _make_app(signing_key, db)
    with respx.mock:
        respx.post(_TVDB_URL).mock(return_value=httpx.Response(401, json={}))
        with TestClient(app) as c:
            r = c.post("/api/config/keys/tvdb/check", json={}, headers=_auth(token))
    assert r.json()["status"] == "invalid"


def test_tvdb_check_other_status_is_error(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db, tvdb_key="stored-tvdb-key")
    app, token = _make_app(signing_key, db)
    with respx.mock:
        respx.post(_TVDB_URL).mock(return_value=httpx.Response(503, json={}))
        with TestClient(app) as c:
            r = c.post("/api/config/keys/tvdb/check", json={}, headers=_auth(token))
    assert r.json()["status"] == "error"


def test_tvdb_check_transport_error(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db, tvdb_key="stored-tvdb-key")
    app, token = _make_app(signing_key, db)
    with respx.mock:
        respx.post(_TVDB_URL).mock(side_effect=httpx.ConnectError("boom"))
        with TestClient(app) as c:
            r = c.post("/api/config/keys/tvdb/check", json={}, headers=_auth(token))
    body = r.json()
    assert body["status"] == "error"
    assert "boom" in body["detail"]


# ---------------------------------------------------------------------------
# missing key
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("name", ["tmdb", "omdb", "tvdb"])
def test_missing_key_no_stored_no_value(signing_key: bytes, name: str) -> None:
    db = FakeSession()
    _seed(db)  # all keys None
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.post(f"/api/config/keys/{name}/check", json={}, headers=_auth(token))
    body = r.json()
    assert body["status"] == "missing"
    assert body["detail"] == "no key set"


def test_missing_key_empty_string_value_falls_back_to_missing(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)  # no TMDb key
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.post("/api/config/keys/tmdb/check", json={"value": ""}, headers=_auth(token))
    body = r.json()
    assert body["status"] == "missing"
    assert body["detail"] == "no key set"


# ---------------------------------------------------------------------------
# makemkv
# ---------------------------------------------------------------------------


def test_makemkv_check_stored_valid(signing_key: bytes) -> None:
    db = FakeSession()
    checked = datetime.now(timezone.utc)
    _seed(db, makemkv_key="M-x", makemkv_key_valid=True, makemkv_key_state="valid")
    db.rows["config"][0].makemkv_key_checked_at = checked
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.post("/api/config/keys/makemkv/check", json={}, headers=_auth(token))
    body = r.json()
    assert body["status"] == "ok"
    assert body["checked_at"] is not None


def test_makemkv_check_stored_invalid(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db, makemkv_key="M-x", makemkv_key_valid=False, makemkv_key_state="binary_expired")
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.post("/api/config/keys/makemkv/check", json={}, headers=_auth(token))
    body = r.json()
    assert body["status"] == "invalid"
    assert body["detail"]


def test_makemkv_check_unchecked(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db, makemkv_key="M-x")  # no valid/state/checked_at
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.post("/api/config/keys/makemkv/check", json={}, headers=_auth(token))
    body = r.json()
    assert body["status"] == "unknown"
    assert body["detail"] == "not checked yet"


def test_makemkv_check_probe_failed(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db, makemkv_key="M-x", makemkv_key_state="probe_failed")
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.post("/api/config/keys/makemkv/check", json={}, headers=_auth(token))
    body = r.json()
    assert body["status"] == "unknown"
    assert body["detail"] == "probe failed"


def test_makemkv_check_unsaved_value_differs_is_unknown(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db, makemkv_key="M-x", makemkv_key_valid=True, makemkv_key_state="valid")
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.post("/api/config/keys/makemkv/check", json={"value": "M-different"}, headers=_auth(token))
    body = r.json()
    assert body["status"] == "unknown"
    assert body["detail"] == "save the key; the ripper verifies it before the next rip"


def test_makemkv_check_unsaved_value_same_as_stored_uses_stored_verdict(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db, makemkv_key="M-x", makemkv_key_valid=True, makemkv_key_state="valid")
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.post("/api/config/keys/makemkv/check", json={"value": "M-x"}, headers=_auth(token))
    body = r.json()
    assert body["status"] == "ok"


def test_makemkv_check_missing_no_stored_key(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)  # makemkv_key None
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.post("/api/config/keys/makemkv/check", json={}, headers=_auth(token))
    body = r.json()
    assert body["status"] == "missing"
    assert body["detail"].startswith("no key set")


def test_makemkv_beta_key_verdict_wins_over_empty_stored_key(signing_key: bytes) -> None:
    """No purchased key in Config, but the ripper fetched the monthly beta key
    and reported it valid: that verdict is the answer, not "no key set"."""
    db = FakeSession()
    _seed(db, makemkv_key_valid=True, makemkv_key_state="valid")
    db.rows["config"][0].makemkv_key_checked_at = datetime.now(timezone.utc)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.post("/api/config/keys/makemkv/check", json={}, headers=_auth(token))
    body = r.json()
    assert body["status"] == "ok"
    assert body["detail"] == "using the monthly beta key"


def test_makemkv_empty_stored_key_but_checked_is_unknown_not_missing(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db, makemkv_key_state="probe_failed")
    db.rows["config"][0].makemkv_key_checked_at = datetime.now(timezone.utc)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.post("/api/config/keys/makemkv/check", json={}, headers=_auth(token))
    body = r.json()
    assert body["status"] == "unknown"
    assert body["detail"] == "probe failed"


# ---------------------------------------------------------------------------
# auth
# ---------------------------------------------------------------------------


def test_guest_forbidden(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db, tmdb_key="stored-tmdb-key")
    db.rows["users"].append(
        User(id="usr_guest", username="guest", password_hash="x", password_must_change=False, role=GUEST_ROLE)
    )
    app = FastAPI()
    app.state.signing_key = signing_key
    app.state.http = httpx.AsyncClient(timeout=5.0)
    app.include_router(config_router.router)

    async def _override_session() -> FakeSession:
        return db

    app.dependency_overrides[get_session] = _override_session
    token, _ = issue_access_token("usr_guest", "guest", signing_key)
    with TestClient(app) as c:
        r = c.post("/api/config/keys/tmdb/check", json={}, headers=_auth(token))
    assert r.status_code == 403


@pytest.mark.parametrize("name", ["bogus", "tvmaze"])
def test_a_name_without_a_key_check_is_422(signing_key: bytes, name: str) -> None:
    """Only MakeMKV and the providers that declare a key check are checked; a keyless provider is not."""
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.post(f"/api/config/keys/{name}/check", json={}, headers=_auth(token))
    assert r.status_code == 422
    assert r.json()["detail"] == f"no key check for {name}"


def test_missing_singleton_is_500(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    db.rows["config"] = []
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.post("/api/config/keys/tmdb/check", json={}, headers=_auth(token))
    assert r.status_code == 500
    assert "config singleton missing" in r.json()["detail"]


def test_saving_a_new_makemkv_key_clears_the_old_keys_verdict(signing_key: bytes) -> None:
    """The verdict belongs to the key a ripper checked. A new
    key has none until a ripper checks it; re-saving the same key keeps it."""
    db = FakeSession()
    _seed(db, makemkv_key="M-old", makemkv_key_valid=False, makemkv_key_state="key_invalid")
    app, token = _make_app(signing_key, db)
    cfg = db.rows["config"][0]
    with TestClient(app) as c:
        assert c.patch("/api/config", json={"makemkv_key": "M-old"}, headers=_auth(token)).status_code == 200
        assert cfg.makemkv_key_valid is False
        r = c.patch("/api/config", json={"makemkv_key": "M-new"}, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["makemkv_key_valid"] is None
    assert cfg.makemkv_key_valid is None and cfg.makemkv_key_state is None and cfg.makemkv_key_checked_at is None


@pytest.mark.parametrize("name", ["makemkv", "musicbrainz", "nope"])
async def test_only_a_provider_with_a_key_check_is_asked(name: str) -> None:
    with pytest.raises(ValueError, match="has no key check"):
        await check_online_key(httpx.AsyncClient(), name, "k")
