"""Whether a provider accepts an API key, or what the ripper last said about the MakeMKV key."""

import httpx

from arm_backend.makemkv_status import makemkv_state_detail
from arm_backend.metadata.providers.registry import KeyCheckOutcome, spec
from arm_common import Config
from arm_common.schemas import KeyCheckResponse


def makemkv_key_status(cfg: Config, stored_key: str, unsaved_value: str | None) -> KeyCheckResponse:
    if unsaved_value is not None and unsaved_value != stored_key:
        return KeyCheckResponse(
            name="makemkv",
            status="unknown",
            detail="save the key; the ripper verifies it before the next rip",
            checked_at=None,
        )
    # The ripper's verdict wins: with no purchased key stored it fetches the
    # monthly beta key itself, so "valid" is real even when Config holds
    # nothing. "no key set" only applies when there is no verdict either.
    if cfg.makemkv_key_valid is True:
        detail = None if stored_key else "using the monthly beta key"
        return KeyCheckResponse(name="makemkv", status="ok", detail=detail, checked_at=cfg.makemkv_key_checked_at)
    if cfg.makemkv_key_valid is False:
        return KeyCheckResponse(
            name="makemkv",
            status="invalid",
            detail=makemkv_state_detail(cfg.makemkv_key_state),
            checked_at=cfg.makemkv_key_checked_at,
        )
    if not stored_key and cfg.makemkv_key_checked_at is None:
        return KeyCheckResponse(
            name="makemkv",
            status="missing",
            detail="no key set; the ripper fetches the monthly beta key when it starts",
            checked_at=None,
        )
    detail = "probe failed" if cfg.makemkv_key_state == "probe_failed" else "not checked yet"
    return KeyCheckResponse(name="makemkv", status="unknown", detail=detail, checked_at=cfg.makemkv_key_checked_at)


async def check_online_key(http: httpx.AsyncClient, name: str, key: str) -> KeyCheckOutcome:
    """Ask provider `name`'s own key check; the route only passes providers that declare one."""
    provider = spec(name)
    if provider is None or provider.key_check is None:
        raise ValueError(f"provider {name} has no key check")
    return await provider.key_check(http, key)
