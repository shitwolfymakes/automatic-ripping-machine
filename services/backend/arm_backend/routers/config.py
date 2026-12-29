"""UI-side config read/write. Never wire-exposes `session_signing_key`.

`notification_apprise_urls` is read back redacted to each URL's scheme
(`discord://****`): the URLs carry the destination's credential, and this
route is readable by every logged-in user, the guest included. The handler
logs nothing about config bodies. The
`notifications_enabled` master toggle (default False) lets the UI enable
or disable outbound Apprise dispatch without dropping the saved URL list.

`notification_apprise_urls` is DEPRECATED as a delivery source — the
dispatcher reads `notification_channels` rows. The field is still
returned here (redacted) for backward compatibility but is not used for
dispatch; `notifications_enabled` remains the global
master toggle. New URLs should be added as channels via /api/notifications.
"""

import logging
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone
from typing import Any

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import create_model
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from arm_backend.auth import require_jwt, require_writer
from arm_backend.config import effective_transcode_capable, settings, stages_copy
from arm_backend.config_effects import reresolve_identity
from arm_backend.routers._deps import get_identify
from arm_backend.config_row import load_config_for_update, load_config_or_none
from arm_backend.config_validation import reject_non_editable_keys, validate_config_update
from arm_backend.db import get_session
from arm_backend.identify.settings import (
    episode_sources_setting,
    episode_tolerance,
    hint_sources_setting,
    movie_sources_setting,
    music_sources_setting,
    search_provider_setting,
    sources_setting,
    switch,
    SOURCES_SETTING,
)
from arm_backend.key_checks import check_online_key, makemkv_key_status
from arm_backend.metadata.providers.registry import spec, with_capability
from arm_backend.metadata.providers.settings import (
    ProviderSettings,
    ProviderSettingsUpdate,
    apply_settings_update,
    settings_view,
)
from arm_backend.metadata.providers.settings_model import key_value
from arm_backend.min_title_length import min_title_length_seconds
from arm_backend.notifications.url_composer import redact_apprise_url
from arm_backend.session_drain import redrain_parked_applications
from arm_common import Config, Job, JobStatus, User
from arm_common.config_metadata import CONFIG_FIELD_META
from arm_common.enums import (
    DeinterlaceBehaviour,
    HwDecodeBehaviour,
    LanguageListsBehaviour,
    MissMediaType,
    MissTitlesKept,
    PreviouslyRippedAction,
    RipMethod,
    TenBitBehaviour,
)
from arm_common.schemas.drives import DEFAULT_SCAN_IDLE_TIMEOUT_SECONDS, DEFAULT_SCAN_TIMEOUT_SECONDS
from arm_common.schemas import (
    ConfigUpdateRequest as CommonConfigUpdateRequest,
    ConfigView as CommonConfigView,
    KeyCheckRequest,
    KeyCheckResponse,
    no_countdown_reason,
)
from arm_common.secrets import HIDDEN_SECRET

router = APIRouter(prefix="/api/config", tags=["config"])

logger = logging.getLogger("arm_backend.routers.config")

# The config view and PATCH body with `provider_settings` typed per registered provider.
ConfigView = create_model("ConfigView", __base__=CommonConfigView, provider_settings=(ProviderSettings, ...))
ConfigUpdateRequest = create_model(
    "ConfigUpdateRequest", __base__=CommonConfigUpdateRequest, provider_settings=(ProviderSettingsUpdate | None, None)
)

# Secret-tier config fields, derived from the registry so a future secret field
# auto-masks. The `& ConfigView.model_fields` guard keeps masking aligned to what's
# actually exposed. A provider's secrets are masked by its settings (`SecretStr` fields).
_SECRET_KEYS = frozenset(m.key for m in CONFIG_FIELD_META if m.tier == "secret") & set(ConfigView.model_fields)


def _int_or(value: int | None, default: int) -> int:
    """`value` as an int, or `default` when it is NULL (0 is kept)."""
    return int(value) if value is not None else default


def _masked(view: CommonConfigView) -> CommonConfigView:
    """`view` with every stored secret replaced by the hidden marker; an unset one stays as it is."""
    for key in _SECRET_KEYS:
        if getattr(view, key):
            setattr(view, key, HIDDEN_SECRET)
    return view


def _stored_or[T](value: T | None, default: T) -> T:
    """A stored setting, or `default` for one a bare in-memory Config leaves unset."""
    return value or default


def _to_view(cfg: Config) -> CommonConfigView:
    view = ConfigView(
        makemkv_key=cfg.makemkv_key,
        provider_settings=settings_view(cfg),
        auto_transcode_on_idle=cfg.auto_transcode_on_idle,
        auto_rip_on_insert=cfg.auto_rip_on_insert,
        block_on_miss=cfg.block_on_miss,
        rip_method=cfg.rip_method or RipMethod.MKV_ALL,
        rip_auto_full_disc_percent=cfg.rip_auto_full_disc_percent,
        rip_end_on_completion_message=bool(cfg.rip_end_on_completion_message),
        # `bool(...)` coerces the None a bare in-memory Config carries (these
        # columns' server_default is DB-level only) to False, so _to_view works
        # for rows/fixtures predating them. The sibling bools above predate their
        # consumers' fixtures, so they don't need it.
        community_keydb_enabled=bool(cfg.community_keydb_enabled),
        makemkv_sdf_enabled=bool(cfg.makemkv_sdf_enabled),
        episode_sources=list(episode_sources_setting(cfg)),
        disc_hint_sources=list(hint_sources_setting(cfg)),
        episode_match_tolerance_seconds=episode_tolerance(cfg),
        episode_auto_apply=switch(cfg, "episode_auto_apply"),
        tv_auto_apply=switch(cfg, "tv_auto_apply"),
        tv_auto_pick_best=switch(cfg, "tv_auto_pick_best"),
        ripping_paused=bool(cfg.ripping_paused),
        # bool()/int() coerce the None a bare in-memory Config carries (DB-level
        # server_default only) for rows/fixtures predating these columns.
        hold_for_review=bool(cfg.hold_for_review),
        manual_wait_seconds=_int_or(cfg.manual_wait_seconds, 60),
        on_previously_ripped=_stored_or(cfg.on_previously_ripped, PreviouslyRippedAction.HOLD),
        miss_media_type=_stored_or(cfg.miss_media_type, MissMediaType.MOVIE),
        miss_titles_kept=_stored_or(cfg.miss_titles_kept, MissTitlesKept.ALL),
        transcode_deinterlace=_stored_or(cfg.transcode_deinterlace, DeinterlaceBehaviour.AUTO),
        transcode_hw_decode=_stored_or(cfg.transcode_hw_decode, HwDecodeBehaviour.AUTO),
        transcode_ten_bit=_stored_or(cfg.transcode_ten_bit, TenBitBehaviour.ALLOW_8BIT),
        transcode_language_lists=_stored_or(cfg.transcode_language_lists, LanguageListsBehaviour.FILL),
        audio_languages=list(cfg.audio_languages or []),
        subtitle_languages=list(cfg.subtitle_languages or []),
        drive_scan_interval_seconds=int(cfg.drive_scan_interval_seconds or 30),
        drive_detected_prune_days=int(cfg.drive_detected_prune_days or 7),
        # NULL falls back to the env value, exactly as the dispatcher does.
        max_parallel_transcodes=_int_or(cfg.max_parallel_transcodes, settings.MAX_PARALLEL_TRANSCODES),
        max_parallel_cpu_transcodes=int(cfg.max_parallel_cpu_transcodes),
        max_parallel_audio_transcodes=int(cfg.max_parallel_audio_transcodes),
        max_parallel_iso_rips=int(cfg.max_parallel_iso_rips or 1),
        max_parallel_stages=int(cfg.max_parallel_stages or 1),
        min_title_length_seconds=min_title_length_seconds(cfg),
        default_scan_timeout_seconds=DEFAULT_SCAN_TIMEOUT_SECONDS,
        default_scan_idle_timeout_seconds=DEFAULT_SCAN_IDLE_TIMEOUT_SECONDS,
        # None-coerce covers rows/fixtures predating the column (NULL = enabled).
        # A deployment that cannot transcode reports disabled, as every
        # enforcement point already treats it.
        transcode_enabled=effective_transcode_capable(settings) and cfg.transcode_enabled is not False,
        transcode_capable=effective_transcode_capable(settings),
        stages_copy=stages_copy(settings),
        remove_raw_on_abandon=cfg.remove_raw_on_abandon,
        remove_raw_on_delete=cfg.remove_raw_on_delete,
        # Credentials live inside the URLs; the read shows only their scheme.
        notification_apprise_urls=[redact_apprise_url(u) for u in cfg.notification_apprise_urls or []],
        notifications_enabled=cfg.notifications_enabled,
        event_retention_days=cfg.event_retention_days,
        movie_sources=list(movie_sources_setting(cfg)),
        music_sources=list(music_sources_setting(cfg)),
        search_provider_movie=search_provider_setting(cfg, "movie"),
        search_provider_tv=search_provider_setting(cfg, "tv"),
        search_provider_music=search_provider_setting(cfg, "music"),
        movie_auto_apply=switch(cfg, "movie_auto_apply"),
        movie_auto_pick_best=switch(cfg, "movie_auto_pick_best"),
        music_auto_apply=switch(cfg, "music_auto_apply"),
        makemkv_key_valid=cfg.makemkv_key_valid,
        makemkv_key_state=cfg.makemkv_key_state,
        makemkv_key_checked_at=cfg.makemkv_key_checked_at,
        makemkv_key_checked_by_drive_id=cfg.makemkv_key_checked_by_drive_id,
        updated_by_user_id=cfg.updated_by_user_id,
        updated_at=cfg.updated_at,
    )
    return _masked(view)


async def _load_config(
    session: AsyncSession, load: Callable[[AsyncSession], Awaitable[Config | None]] = load_config_or_none
) -> Config:
    cfg = await load(session)
    if cfg is None:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="config singleton missing")
    return cfg


@router.get("", response_model=ConfigView)
async def get_config(
    _: User = Depends(require_jwt),
    session: AsyncSession = Depends(get_session),
) -> CommonConfigView:
    return _to_view(await _load_config(session))


def _drop_masked_secrets(fields: dict[str, Any]) -> None:
    # A secret field whose submitted value is the masked sentinel means "keep the
    # stored secret" — drop it from the update set so it isn't overwritten with the
    # literal "<hidden>". Real values update; "" / None clears (normal setattr below).
    for key in _SECRET_KEYS:
        if fields.get(key) == HIDDEN_SECRET:
            del fields[key]


def _require_transcode_capable(fields: dict[str, Any]) -> None:
    if fields.get("transcode_enabled") is True and not effective_transcode_capable(settings):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="cannot enable transcoding: this deployment is ripper-only "
            "(ARM_TRANSCODE_CAPABLE=false and no ARM_TRANSCODE_DOCKER_HOST)",
        )


def _is_unpausing(cfg: Config, fields: dict[str, Any]) -> bool:
    # Detect un-pause (ripping_paused ON -> OFF) before applying, so we can give
    # held review-gate discs a FRESH countdown rather than resuming an already-
    # expired one (which would auto-rip the instant ripping resumes — surprising
    # to an operator who paused to deal with it later).
    return bool(cfg.ripping_paused) and fields.get("ripping_paused") is False


def _is_reenabling_transcode(cfg: Config, fields: dict[str, Any]) -> bool:
    # Detect transcoding re-enable (OFF -> ON). A NULL column reads as enabled,
    # so only an explicit False counts as "was off". Encode applications that
    # reached the parked-application drain while the toggle was off stayed
    # WAITING_IDENTIFY; they're re-drained after the commit.
    return cfg.transcode_enabled is False and fields.get("transcode_enabled") is True


def _is_allowing_eight_bit(cfg: Config, fields: dict[str, Any]) -> bool:
    # Require -> Allow 8-bit: applications held for a 10-bit device can go ahead.
    wanted = fields.get("transcode_ten_bit")
    return wanted == TenBitBehaviour.ALLOW_8BIT and cfg.transcode_ten_bit != wanted


def _redrain_trigger(cfg: Config, fields: dict[str, Any]) -> str | None:
    """Why parked encode applications may be able to encode after this update; None when nothing lets them."""
    if _is_reenabling_transcode(cfg, fields):
        return "transcode re-enable"
    return "8-bit allowed" if _is_allowing_eight_bit(cfg, fields) else None


def _identity_sources_changed(cfg: Config, fields: dict[str, Any]) -> bool:
    # Which sources may contribute to a job's identity changed: the resolver
    # only consults the setting when it runs, so re-run it for live jobs
    # after the commit or a disabled source's fields stay on them.
    return any(key in fields and fields[key] != _current_value(cfg, key) for key in _IDENTITY_SOURCE_KEYS)


def _current_value(cfg: Config, key: str) -> Any:
    """A setting as identification reads it: a provider list resolved (a NULL list is the registered order)."""
    return list(sources_setting(cfg, key)) if key in SOURCES_SETTING.values() else getattr(cfg, key)


def _makemkv_key_changed(cfg: Config, fields: dict[str, Any]) -> bool:
    # A ripper's verdict belongs to the key it checked. A new key has none
    # until a ripper checks it, so the old one must not be read as its own.
    return "makemkv_key" in fields and fields["makemkv_key"] != cfg.makemkv_key


def _apply_update(cfg: Config, fields: dict[str, Any], user: User, makemkv_key_changed: bool) -> None:
    for key, value in fields.items():
        setattr(cfg, key, value)
    if makemkv_key_changed:
        cfg.makemkv_key_valid = None
        cfg.makemkv_key_state = None
        cfg.makemkv_key_checked_at = None
        cfg.makemkv_key_checked_by_drive_id = None
    cfg.updated_by_user_id = user.id
    cfg.updated_at = datetime.now(timezone.utc)


async def _restart_held_countdowns(session: AsyncSession) -> None:
    now = datetime.now(timezone.utc)
    held = (await session.execute(select(Job).where(col(Job.status) == JobStatus.AWAITING_REVIEW))).scalars().all()
    for job in held:
        if no_countdown_reason(job.metadata_json) is not None:
            continue
        job.wait_start_time = now
        session.add(job)


@router.patch("", response_model=ConfigView)
async def update_config(
    req: ConfigUpdateRequest,  # type: ignore[valid-type]
    request: Request,
    user: User = Depends(require_writer),
    session: AsyncSession = Depends(get_session),
) -> CommonConfigView:
    # FastAPI has already validated the body into `req` (a ConfigUpdateRequest),
    # so a non-object body is rejected with 422 before we get here — `raw` is
    # always a dict. We re-read the raw body because `req` silently drops unknown
    # keys, so model_dump() would never reveal a forbidden (infra/non-editable) key.
    raw = await request.json()
    reject_non_editable_keys(raw)
    # Read afresh and locked: the provider settings are one JSON column, and only the providers and fields this
    # body carries are merged into it (`apply_settings_update`), so a concurrent save of other settings survives.
    cfg = await _load_config(session, load_config_for_update)
    fields = req.model_dump(exclude_unset=True)  # type: ignore[attr-defined]
    _drop_masked_secrets(fields)
    validate_config_update(fields, raw, cfg)
    # Stored by its own provider settings below, never as a column write.
    fields.pop("provider_settings", None)
    _require_transcode_capable(fields)

    unpausing = _is_unpausing(cfg, fields)
    redrain_trigger = _redrain_trigger(cfg, fields)
    identity_sources_changed = _identity_sources_changed(cfg, fields)
    makemkv_key_changed = _makemkv_key_changed(cfg, fields)

    _apply_update(cfg, fields, user, makemkv_key_changed)
    apply_settings_update(cfg, req.provider_settings)  # type: ignore[attr-defined]
    if unpausing:
        await _restart_held_countdowns(session)

    await session.commit()
    await session.refresh(cfg)
    view = _to_view(cfg)
    if redrain_trigger is not None:
        await redrain_parked_applications(session, getattr(request.app.state, "ws_hub", None), trigger=redrain_trigger)
    if identity_sources_changed:
        await reresolve_identity(session, get_identify(request))
    return view


# Settings that pick which identity sources run (and so which stored claims
# the resolver applies).
_IDENTITY_SOURCE_KEYS = ("episode_sources", "disc_hint_sources", "movie_sources", "music_sources")


# The Config column of each checkable key that is not a provider's: a provider's key is its settings' own.
_KEY_ATTR = {"makemkv": "makemkv_key"}


def _checkable(name: str) -> None:
    """Refuse a key name that is neither MakeMKV's nor a provider's that declares a key check."""
    if name not in _KEY_ATTR and name not in {s.id for s in with_capability("key_check")}:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=f"no key check for {name}")


def _stored_key(cfg: Config, name: str) -> str:
    provider = spec(name)
    return key_value(cfg, provider) if provider is not None else getattr(cfg, _KEY_ATTR[name]) or ""


@router.post("/keys/{name}/check", response_model=KeyCheckResponse)
async def check_key(
    name: str,
    body: KeyCheckRequest,
    request: Request,
    _: User = Depends(require_writer),
    session: AsyncSession = Depends(get_session),
) -> KeyCheckResponse:
    _checkable(name)
    cfg = await _load_config(session)

    stored_key = _stored_key(cfg, name)
    unsaved_value = body.value if isinstance(body.value, str) and body.value else None

    if name in _KEY_ATTR:
        return makemkv_key_status(cfg, stored_key, unsaved_value)

    key = unsaved_value or stored_key
    if not key:
        return KeyCheckResponse(name=name, status="missing", detail="no key set", checked_at=None)

    http: httpx.AsyncClient = request.app.state.http
    check_status, check_detail = await check_online_key(http, name, key)
    return KeyCheckResponse(name=name, status=check_status, detail=check_detail, checked_at=datetime.now(timezone.utc))
