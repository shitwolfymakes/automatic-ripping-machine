"""GET /api/system/resources — JWT-protected system resource metrics."""

from __future__ import annotations

import secrets
from types import SimpleNamespace


import arm_backend.routers.system as system_mod
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from arm_backend.db import get_session
from arm_backend.jwt_utils import issue_access_token
from arm_backend.routers import system as system_router
from arm_common import User
from arm_common.models.user import GUEST_ROLE

from tests._fakes import FakeSession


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


def _make_app(signing_key: bytes) -> tuple[FastAPI, str]:
    db = FakeSession()
    _seed(db)
    app = FastAPI()
    app.state.signing_key = signing_key
    app.state.system_paths = {"Raw": "/raw"}
    app.include_router(system_router.router)

    async def _override() -> FakeSession:
        return db

    app.dependency_overrides[get_session] = _override
    token, _ = issue_access_token("usr_admin", "admin", signing_key)
    return app, token


def _auth(t: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {t}"}


def test_resources_requires_jwt(signing_key: bytes) -> None:
    """No Authorization header falls back to the guest account (read-only route)."""
    app, _ = _make_app(signing_key)
    with TestClient(app) as c:
        resp = c.get("/api/system/resources")
    assert resp.status_code == 200


def test_resources_shape(signing_key: bytes, monkeypatch) -> None:
    monkeypatch.setattr(system_mod.psutil, "cpu_percent", lambda interval=None: 12.5)
    monkeypatch.setattr(
        system_mod.psutil,
        "virtual_memory",
        lambda: SimpleNamespace(
            total=16 * 1073741824,
            used=2 * 1073741824,
            available=13 * 1073741824,
            percent=12.5,
        ),
    )
    monkeypatch.setattr(system_mod.psutil, "sensors_temperatures", lambda: {})
    monkeypatch.setattr(system_mod, "system_roots", lambda app: {"Raw": "/raw"})
    monkeypatch.setattr(
        system_mod,
        "get_disk_usage",
        lambda path: {
            "total": 100 * 1073741824,
            "used": 40 * 1073741824,
            "free": 60 * 1073741824,
            "percent": 40.0,
            "dev": 7,
        },
    )

    app, token = _make_app(signing_key)
    with TestClient(app) as c:
        resp = c.get("/api/system/resources", headers=_auth(token))

    assert resp.status_code == 200
    body = resp.json()
    assert body["cpu_percent"] == 12.5
    assert body["cpu_temp"] == 0.0  # no sensors → 0.0
    assert body["memory"]["free_gb"] == 13.0
    assert body["storage"][0] == {
        "names": ["Raw"],
        "paths": ["/raw"],
        "total_gb": 100.0,
        "used_gb": 40.0,
        "free_gb": 60.0,
        "percent": 40.0,
        "placement": None,
    }


def test_resources_staging_root_carries_its_placement(signing_key: bytes, monkeypatch) -> None:
    monkeypatch.setattr(system_mod.psutil, "cpu_percent", lambda interval=None: 1.0)
    monkeypatch.setattr(
        system_mod.psutil,
        "virtual_memory",
        lambda: SimpleNamespace(total=1073741824, used=0, available=1073741824, percent=0.0),
    )
    monkeypatch.setattr(system_mod.psutil, "sensors_temperatures", lambda: {})
    monkeypatch.setattr(
        system_mod, "system_roots", lambda request: {"RAW_ROOT": "/raw", "STAGING_ROOT": "/raw/.staging"}
    )
    monkeypatch.setattr(
        system_mod,
        "get_disk_usage",
        lambda path: {"total": 1073741824, "used": 0, "free": 1073741824, "percent": 0.0},
    )
    monkeypatch.setattr(
        system_mod, "root_placement", lambda name, roots, s: "inside_raw" if name == "STAGING_ROOT" else None
    )

    app, token = _make_app(signing_key)
    with TestClient(app) as c:
        resp = c.get("/api/system/resources", headers=_auth(token))

    by_name = {r["name"]: r for r in resp.json()["storage"]}
    assert by_name["STAGING_ROOT"]["placement"] == "inside_raw"
    assert by_name["RAW_ROOT"]["placement"] is None


def test_resources_omits_uncached_root(signing_key: bytes, monkeypatch) -> None:
    monkeypatch.setattr(system_mod.psutil, "cpu_percent", lambda interval=None: 1.0)
    monkeypatch.setattr(
        system_mod.psutil,
        "virtual_memory",
        lambda: SimpleNamespace(total=1073741824, used=0, available=1073741824, percent=0.0),
    )
    monkeypatch.setattr(system_mod.psutil, "sensors_temperatures", lambda: {})
    monkeypatch.setattr(system_mod, "system_roots", lambda app: {"Raw": "/raw", "Iso": "/iso"})
    monkeypatch.setattr(system_mod, "get_disk_usage", lambda path: None)  # nothing cached

    app, token = _make_app(signing_key)
    with TestClient(app) as c:
        resp = c.get("/api/system/resources", headers=_auth(token))

    assert resp.status_code == 200
    assert resp.json()["storage"] == []


def _usage(dev: int, free_gib: int) -> dict[str, float]:
    gib = 1073741824
    return {
        "total": 100 * gib,
        "used": (100 - free_gib) * gib,
        "free": free_gib * gib,
        "percent": 100.0 - free_gib,
        "dev": dev,
    }


def _stub_cpu_and_memory(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(system_mod.psutil, "cpu_percent", lambda interval=None: 1.0)
    monkeypatch.setattr(
        system_mod.psutil,
        "virtual_memory",
        lambda: SimpleNamespace(total=1073741824, used=0, available=1073741824, percent=0.0),
    )
    monkeypatch.setattr(system_mod.psutil, "sensors_temperatures", lambda: {})


def test_resources_lists_roots_on_one_filesystem_as_one_row(signing_key: bytes, monkeypatch) -> None:
    """Media and logs on the same NAS share are one row, named for both."""
    _stub_cpu_and_memory(monkeypatch)
    monkeypatch.setattr(
        system_mod, "system_roots", lambda app: {"MEDIA_ROOT": "/media", "RAW_ROOT": "/raw", "LOG_DIR": "/logs"}
    )
    usage = {
        "/media": _usage(dev=2, free_gib=8),
        "/raw": _usage(dev=1, free_gib=74),
        "/logs": _usage(dev=2, free_gib=8),
    }
    monkeypatch.setattr(system_mod, "get_disk_usage", usage.get)

    app, token = _make_app(signing_key)
    with TestClient(app) as c:
        storage = c.get("/api/system/resources", headers=_auth(token)).json()["storage"]

    assert [(row["names"], row["paths"], row["free_gb"]) for row in storage] == [
        (["MEDIA_ROOT", "LOG_DIR"], ["/media", "/logs"], 8.0),
        (["RAW_ROOT"], ["/raw"], 74.0),
    ]


def test_resources_leaves_an_uncached_root_out_of_its_filesystem_row(signing_key: bytes, monkeypatch) -> None:
    """A root's filesystem is known only once it has a reading."""
    _stub_cpu_and_memory(monkeypatch)
    monkeypatch.setattr(system_mod, "system_roots", lambda app: {"MEDIA_ROOT": "/media", "LOG_DIR": "/logs"})
    usage = {"/logs": _usage(dev=2, free_gib=8)}
    monkeypatch.setattr(system_mod, "get_disk_usage", usage.get)

    app, token = _make_app(signing_key)
    with TestClient(app) as c:
        storage = c.get("/api/system/resources", headers=_auth(token)).json()["storage"]

    assert [row["names"] for row in storage] == [["LOG_DIR"]]


def test_cpu_temp_reads_first_known_sensor(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        system_mod.psutil,
        "sensors_temperatures",
        lambda: {"k10temp": [SimpleNamespace(current=47.5)]},
    )
    assert system_mod._cpu_temp() == 47.5


def test_cpu_temp_zero_when_platform_has_no_sensors(monkeypatch: pytest.MonkeyPatch) -> None:
    def _boom() -> dict[str, list[object]]:
        raise AttributeError("sensors_temperatures not available on this platform")

    monkeypatch.setattr(system_mod.psutil, "sensors_temperatures", _boom)
    assert system_mod._cpu_temp() == 0.0
