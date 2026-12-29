"""`require_jwt` ends its user lookup's transaction before the handler runs.

The lookup opens a transaction on the request's session, and an AsyncSession
keeps its pooled connection until that transaction ends. A handler that then
waits on slow I/O (a log read on a saturated network share) would hold the
connection, "idle in transaction", for the whole request; enough of them
drain the pool and starve every other request and background worker.
"""

from __future__ import annotations

import secrets

from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from arm_backend.auth import require_jwt
from arm_backend.db import get_session
from arm_backend.jwt_utils import issue_access_token
from arm_common import User
from arm_common.models.user import GUEST_ROLE

from tests._fakes import FakeSession


def _app() -> tuple[TestClient, FakeSession, str]:
    signing_key = secrets.token_bytes(32)
    db = FakeSession()
    db.rows["users"] = [
        User(id="usr_admin", username="admin", password_hash="x", password_must_change=False),
        User(id="usr_guest", username="guest", password_hash="x", password_must_change=False, role=GUEST_ROLE),
    ]
    app = FastAPI()
    app.state.signing_key = signing_key

    @app.get("/probe")
    async def probe(_: User = Depends(require_jwt), session: FakeSession = Depends(get_session)) -> dict[str, int]:
        # The handler sees the session state require_jwt left behind.
        return {"committed": session.committed}

    async def _override_session() -> FakeSession:
        return db

    app.dependency_overrides[get_session] = _override_session
    token, _ = issue_access_token("usr_admin", "admin", signing_key)
    return TestClient(app), db, token


def test_require_jwt_ends_the_lookup_transaction_for_a_user() -> None:
    client, _, token = _app()
    with client:
        r = client.get("/probe", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 200
    assert r.json()["committed"] == 1


def test_require_jwt_ends_the_lookup_transaction_for_the_guest() -> None:
    client, _, _ = _app()
    with client:
        r = client.get("/probe")
    assert r.status_code == 200
    assert r.json()["committed"] == 1
