"""REST authentication and authorization deps.

Two principal types co-exist on the same `Authorization: Bearer ...` header:

* Service token — shared `ARM_SERVICE_TOKEN` from `.env`. Used by ripper /
  transcoder containers. Routes that require it use `Depends(require_service_token)`.
* UI JWT — HS256, signed with `config.session_signing_key`, issued by
  `POST /api/auth/login`. Used by the browser SPA. Routes that require it
  use `Depends(require_jwt)`.

The two are mutually exclusive: `require_jwt` rejects values that match
the service token, and `require_service_token` rejects values that look
like a JWT (3 dot-separated segments). This enforces the
"UI endpoints reject service token, ripper endpoints reject UI JWT" rule
from [05-cross-cutting.md § Authorization rules](../../../docs/developers/architecture/05-cross-cutting.md#authorization-rules).
"""

from collections.abc import Callable, Iterator, Sequence
from typing import Any

import jwt
from fastapi import Depends, Header, HTTPException, Request, Security, status
from fastapi.dependencies.models import Dependant
from fastapi.routing import APIRoute
from fastapi.security import HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.routing import BaseRoute
from sqlmodel import col, select

from arm_backend.config import settings
from arm_backend.db import get_session
from arm_backend.jwt_utils import verify_access_token
from arm_backend.constants import GUEST_USERNAME
from arm_common import Drive, Job, User
from arm_common.models import Track
from arm_common.models.user import ADMIN_ROLE


def check_service_token(token: str) -> bool:
    """Constant-time-ish service-token compare. Used by both the REST dep and the WS auth path."""
    return bool(token) and token == settings.ARM_SERVICE_TOKEN


def looks_like_jwt(token: str) -> bool:
    """A signed JWT has exactly two `.` separators (header.payload.sig)."""
    return bool(token) and token.count(".") == 2


class _BearerHeader(HTTPBearer):
    """Declares a bearer scheme in the OpenAPI schema but hands the dep the raw
    `Authorization` header, so the checks below keep their exact semantics
    (absent vs malformed header matters for the guest fallback)."""

    async def __call__(self, request: Request) -> str | None:  # type: ignore[override]
        return request.headers.get("authorization")


_user_jwt = _BearerHeader(
    scheme_name="UserJWT",
    bearerFormat="JWT",
    description="UI session JWT from POST /api/auth/login. Omit it to act as the guest account when enabled.",
    auto_error=False,
)
_service_token = _BearerHeader(
    scheme_name="ServiceToken",
    description="Shared ARM_SERVICE_TOKEN used by ripper and transcoder containers.",
    auto_error=False,
)


def _extract_bearer(authorization: str | None) -> str:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="missing bearer token")
    return authorization.removeprefix("Bearer ").strip()


async def require_service_token(authorization: str | None = Security(_service_token)) -> None:
    token = _extract_bearer(authorization)
    if looks_like_jwt(token):
        # A JWT-shaped token reaching a ripper/transcoder endpoint is the
        # explicit "UI JWT used in service path" case; reject deterministically.
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="service endpoint requires service token, not UI JWT",
        )
    if not check_service_token(token):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="invalid service token")


# Routes that a `password_must_change=true` user is still allowed to hit.
# Path-prefix match against `request.url.path`.
_MUST_CHANGE_WHITELIST: tuple[str, ...] = (
    "/api/auth/password",
    "/api/auth/logout",
)

# Read-only GETs the first-run walkthrough's step 1 renders before the password
# is changed. Exact path + GET only, so the setup
# write routes (PUT /api/setup/steps/..., POST /api/setup/...) stay locked.
_MUST_CHANGE_GET_EXACT: frozenset[str] = frozenset({"/api/setup", "/api/system/resources", "/api/system/version"})


async def require_jwt(
    request: Request,
    authorization: str | None = Security(_user_jwt),
    session: AsyncSession = Depends(get_session),
) -> User:
    if authorization is None:
        # Anonymous request → act as the guest account when guest access is
        # enabled. A present-but-bad token
        # never falls back — only a fully absent header.
        guest = (await session.execute(select(User).where(col(User.username) == GUEST_USERNAME))).scalar_one_or_none()
        if guest is None:
            raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="guest account missing")
        if guest.disabled:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="authentication required")
        await _end_lookup(session)
        return guest

    token = _extract_bearer(authorization)
    if not looks_like_jwt(token):
        # Service-token presented to a UI endpoint.
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="UI endpoint requires user JWT, not service token",
        )
    signing_key: bytes | None = getattr(request.app.state, "signing_key", None)
    if signing_key is None:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="signing key not initialized",
        )
    try:
        payload = verify_access_token(token, signing_key)
    except jwt.InvalidTokenError as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=f"invalid jwt: {exc}") from exc

    user_id = payload.get("sub")
    if not isinstance(user_id, str):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="jwt missing sub")
    user = (await session.execute(select(User).where(col(User.id) == user_id))).scalar_one_or_none()
    if user is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="unknown user")
    if user.disabled:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="account disabled")

    if user.password_must_change and not _must_change_allowed(request):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="password change required",
        )
    await _end_lookup(session)
    return user


async def _end_lookup(session: AsyncSession) -> None:
    """End the transaction the user lookup opened, so the request gives its pooled connection back.

    An AsyncSession holds its connection until its transaction ends. Left open, a handler that then waits on slow
    I/O (a log read on a saturated network share) keeps the connection idle in transaction for the whole request,
    and enough of them drain the pool for every other request and background worker. Nothing is pending yet, so
    the commit writes nothing; `expire_on_commit=False` keeps the returned user loaded, and the handler's next query
    takes a connection again."""
    await session.commit()


def _must_change_allowed(request: Request) -> bool:
    if request.method == "GET" and request.url.path in _MUST_CHANGE_GET_EXACT:
        return True
    return _path_in_whitelist(request.url.path)


def _path_in_whitelist(path: str) -> bool:
    return any(path.startswith(p) for p in _MUST_CHANGE_WHITELIST)


async def require_writer(user: User = Depends(require_jwt)) -> User:
    """Admin-only gate for mutating routes. Guests read everything, write nothing."""
    if user.role != ADMIN_ROLE:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="read-only role: write access required",
        )
    return user


def guest_readable(route: APIRoute) -> bool:
    """True when the route authenticates through `require_jwt` without the
    writer gate, so an absent token is served as the guest account."""
    calls = set(_dependency_calls(route.dependant))
    return require_jwt in calls and require_writer not in calls


def _dependency_calls(dependant: Dependant) -> Iterator[Callable[..., Any] | None]:
    for sub in dependant.dependencies:
        yield sub.call
        yield from _dependency_calls(sub)


def declare_guest_reads(routes: Sequence[BaseRoute]) -> None:
    """Mark guest-readable operations in the OpenAPI schema. FastAPI emits
    `security: [{UserJWT: []}]` for every route behind the scheme; the extra
    empty requirement merged in here is how OpenAPI says the token is optional,
    so guest-readable operations end up as `[{UserJWT: []}, {}]` while
    writer-only operations keep the single entry."""
    for route in routes:
        if isinstance(route, APIRoute) and guest_readable(route):
            route.openapi_extra = {**(route.openapi_extra or {}), "security": [{}]}


async def _verify_drive_owner(session: AsyncSession, drive_id: str | None, hostname_header: str | None) -> None:
    if not hostname_header:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="missing X-ARM-Hostname header",
        )
    if drive_id is None:
        # The drive that ran this job was deleted after the fact (SET NULL).
        # No ripper should legitimately be posting updates against a job
        # whose drive is gone — treat like any other unowned-job attempt.
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="job has no owning drive")
    drive = (await session.execute(select(Drive).where(col(Drive.id) == drive_id))).scalar_one_or_none()
    if drive is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"unknown drive_id: {drive_id}")
    if drive.hostname != hostname_header:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="hostname does not own this drive",
        )


async def require_drive_owner_by_job(
    job_id: str,
    _: None = Depends(require_service_token),
    x_arm_hostname: str | None = Header(default=None),
    session: AsyncSession = Depends(get_session),
) -> Job:
    job = (await session.execute(select(Job).where(col(Job.id) == job_id))).scalar_one_or_none()
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"unknown job_id: {job_id}")
    await _verify_drive_owner(session, job.drive_id, x_arm_hostname)
    return job


async def require_drive_owner_by_track(
    track_id: str,
    _: None = Depends(require_service_token),
    x_arm_hostname: str | None = Header(default=None),
    session: AsyncSession = Depends(get_session),
) -> Track:
    track = (await session.execute(select(Track).where(col(Track.id) == track_id))).scalar_one_or_none()
    if track is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"unknown track_id: {track_id}")
    job = (await session.execute(select(Job).where(col(Job.id) == track.job_id))).scalar_one()
    await _verify_drive_owner(session, job.drive_id, x_arm_hostname)
    return track
