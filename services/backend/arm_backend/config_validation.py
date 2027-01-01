"""Checks a config PATCH body, before anything is written."""

import re
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import inspect as sa_inspect

from arm_common.languages import normalise_language_code
from arm_common import Config
from arm_common.config_metadata import CONFIG_FIELD_META, ConfigFieldMeta

from arm_backend.metadata.providers.settings import pending_setting
from arm_backend.provider_fields import config_field_meta


_NON_EDITABLE_KEYS = frozenset(m.key for m in CONFIG_FIELD_META if not m.editable)

_LANGUAGE_KEYS = tuple(m.key for m in CONFIG_FIELD_META if m.type == "languages")
_ISO_639_2 = re.compile(r"[a-z]{3}")


def _ranked_meta() -> dict[str, ConfigFieldMeta]:
    return {m.key: m for m in config_field_meta() if m.type == "ranked"}


def _enum_meta() -> dict[str, ConfigFieldMeta]:
    return {m.key: m for m in config_field_meta() if m.type == "enum" and m.key != "on_previously_ripped"}


def reject_non_editable_keys(raw: dict[str, Any]) -> None:
    forbidden = _NON_EDITABLE_KEYS & set(raw.keys())
    if forbidden:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"non-editable settings cannot be patched: {sorted(forbidden)}",
        )


def _validate_enum_field(key: str, meta: ConfigFieldMeta, fields: dict[str, Any], cfg: Config) -> None:
    if key not in fields:
        return
    value = fields[key]
    allowed = meta.enum_values or []
    if value is None or value not in allowed:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=f"{key} must be one of {', '.join(allowed)}"
        )
    required = (meta.enum_requires or {}).get(value)
    if required:
        # The key sent in this body counts; otherwise the stored one.
        present = pending_setting(cfg, fields.get("provider_settings"), required)
        if not (present or "").strip():
            label = (meta.enum_labels or {}).get(value, value)
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"{key}: {label} needs its API key")


def _validate_enum_fields(fields: dict[str, Any], cfg: Config) -> None:
    for key, meta in _enum_meta().items():
        _validate_enum_field(key, meta, fields, cfg)


def _validate_positive_ints(fields: dict[str, Any]) -> None:
    # The number inputs send null for an emptied box; these columns are NOT
    # NULL, so refuse it here rather than 500 on the commit.
    for key in (
        "drive_scan_interval_seconds",
        "drive_detected_prune_days",
        "max_parallel_transcodes",
        "max_parallel_cpu_transcodes",
        "max_parallel_audio_transcodes",
    ):
        if key in fields and (fields[key] is None or fields[key] < 1):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"{key} must be a positive integer")


def _validate_manual_wait(fields: dict[str, Any]) -> None:
    if "manual_wait_seconds" in fields and (fields["manual_wait_seconds"] is None or fields["manual_wait_seconds"] < 0):
        # 0 is a real choice: no countdown, the held disc starts at once.
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="manual_wait_seconds must be 0 or a positive integer"
        )


MAX_MIN_TITLE_LENGTH_SECONDS = 3600
MAX_EVENT_RETENTION_DAYS = 3650


def _validate_min_title_length(fields: dict[str, Any]) -> None:
    value = fields.get("min_title_length_seconds", 0)
    # 0 is a real choice: list and rip every title MakeMKV finds. An hour is
    # the ceiling; anything longer would drop most features.
    if value is None or not 0 <= value <= MAX_MIN_TITLE_LENGTH_SECONDS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"min_title_length_seconds must be 0 to {MAX_MIN_TITLE_LENGTH_SECONDS} seconds",
        )


def _validate_rip_auto_full_disc_percent(fields: dict[str, Any]) -> None:
    value = fields.get("rip_auto_full_disc_percent", 0)
    if value is None or not 0 <= value <= 100:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="rip_auto_full_disc_percent must be 0 to 100 percent"
        )


def _validate_event_retention(fields: dict[str, Any]) -> None:
    if "event_retention_days" not in fields:
        return
    days = fields["event_retention_days"]
    # 0 keeps events forever; ten years is the ceiling.
    if days is None or not 0 <= days <= MAX_EVENT_RETENTION_DAYS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"event_retention_days must be 0 to {MAX_EVENT_RETENTION_DAYS} days",
        )


def _validate_on_previously_ripped(fields: dict[str, Any]) -> None:
    if "on_previously_ripped" in fields and fields["on_previously_ripped"] is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="on_previously_ripped must be hold, reject or rip"
        )


# Each slot is a ripper (ISO rips) or a copy thread (stage copies); more than 8 only splits the same disks.
_PARALLEL_CAPS = ("max_parallel_iso_rips", "max_parallel_stages")
MAX_PARALLEL_CAP = 8


def _validate_parallel_caps(fields: dict[str, Any]) -> None:
    for key in _PARALLEL_CAPS:
        if key not in fields:
            continue
        cap = fields[key]
        if cap is None or isinstance(cap, bool) or not 1 <= cap <= MAX_PARALLEL_CAP:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail=f"{key} must be 1 to {MAX_PARALLEL_CAP}"
            )


def _validate_transcode_enabled_not_null(fields: dict[str, Any]) -> None:
    if "transcode_enabled" in fields and fields["transcode_enabled"] is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="transcode_enabled must be a boolean")


def _validate_ranked_fields(fields: dict[str, Any]) -> None:
    for key, meta in _ranked_meta().items():
        if key not in fields:
            continue
        values = fields[key]
        if values is None:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"{key} must be a list")
        unknown = [v for v in values if v not in (meta.enum_values or [])]
        if unknown:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"{key}: unknown value(s) {', '.join(unknown)}",
            )
        if len(set(values)) != len(values):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"{key}: duplicate values")


def _validate_language_lists(fields: dict[str, Any]) -> None:
    for key in _LANGUAGE_KEYS:
        if key not in fields:
            continue
        if fields[key] is None:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"{key} must be a list")
        # Stored as the ISO 639-2/T codes HandBrake matches: a /B alias (fre) becomes its /T code (fra).
        values = [normalise_language_code(v) for v in fields[key]]
        bad = [v for v in values if not _ISO_639_2.fullmatch(v)]
        if bad:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"{key}: not ISO 639-2 code(s) {bad}")
        if len(set(values)) != len(values):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"{key}: duplicate values")
        fields[key] = values


def _validate_episode_tolerance(fields: dict[str, Any], raw: dict[str, Any]) -> None:
    if "episode_match_tolerance_seconds" in fields:
        tol = fields["episode_match_tolerance_seconds"]
        # Pydantic's lax int validator accepts a JSON bool (bool is an int
        # subclass) and coerces it to 0/1 before `fields` sees it, so the
        # bool-ness check has to read the raw wire value, not `tol`.
        raw_tol = raw.get("episode_match_tolerance_seconds")
        if tol is None or isinstance(raw_tol, bool) or not 1 <= tol <= 1800:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail="episode_match_tolerance_seconds must be 1 to 1800"
            )


def _validate_auto_apply_flags(fields: dict[str, Any]) -> None:
    # The checkbox inputs send null for a cleared tri-state; these columns are
    # NOT NULL, so refuse it here rather than 500 on the commit.
    for key in (
        "episode_auto_apply",
        "tv_auto_apply",
        "tv_auto_pick_best",
        "movie_auto_apply",
        "movie_auto_pick_best",
        "music_auto_apply",
    ):
        if key in fields and fields[key] is None:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"{key} must be true or false")


def _validate_not_null_columns(fields: dict[str, Any]) -> None:
    # Catch-all for the rest of the NOT NULL columns: a JSON null would
    # otherwise reach the commit and 500. The checks above keep their
    # field-specific messages.
    columns = sa_inspect(Config).columns
    for key, value in fields.items():
        if value is None and key in columns and not columns[key].nullable:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"{key} must not be null")


def validate_config_update(fields: dict[str, Any], raw: dict[str, Any], cfg: Config) -> None:
    _validate_enum_fields(fields, cfg)
    _validate_positive_ints(fields)
    _validate_manual_wait(fields)
    _validate_min_title_length(fields)
    _validate_rip_auto_full_disc_percent(fields)
    _validate_event_retention(fields)
    _validate_on_previously_ripped(fields)
    _validate_parallel_caps(fields)
    _validate_transcode_enabled_not_null(fields)
    _validate_ranked_fields(fields)
    _validate_language_lists(fields)
    _validate_episode_tolerance(fields, raw)
    _validate_auto_apply_flags(fields)
    _validate_not_null_columns(fields)
