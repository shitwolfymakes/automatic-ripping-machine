"""Transcode preset CRUD. Built-in protection mirrors sessions.py and rip_presets.py."""

import json
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import inspect
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from arm_backend.auth import require_jwt, require_writer
from arm_backend.db import get_session
from arm_backend.handbrake_schema_store import SchemaStore, get_schema_store
from arm_backend.preset_views import normalise_settings, preset_view
from arm_backend.shared_profile import free_name, unknown_base_issues, version_warnings
from arm_backend.session_drain import redrain_parked_applications
from arm_common import ContainerFormat, Gpu, MediaType, Session, TranscodePreset, TranscodeTool, User
from arm_common.enums import transcode_preset_media_types
from arm_common.encoders import encoder_allowed_for_tool, encoder_supports_container, get_encoder
from arm_common.handbrake_schema.family_bases import (
    STOCK_GPU_BASES,
    base_for_encoder,
    base_mismatch_issue,
    family_bases_issues,
    missing_base_issue,
)
from arm_common.handbrake_schema.effective import UnknownBasePreset
from arm_common.handbrake_schema.importer import ExportNotRecognised, import_export
from arm_common.handbrake_schema.types import HandbrakeSchema
from arm_common.handbrake_schema.validate import validate_settings
from arm_common.profile_file import ProfileFileNotReadable, export_profile, is_profile_file, read_profile_file
from arm_common.schemas.profile_file import SharedProfileView, TranscodeImportResponse, TranscodeProfileFile
from arm_common.schemas import (
    HandbrakeSettings,
    SettingIssue,
    TranscodePresetCreateRequest,
    TranscodePresetUpdateRequest,
    TranscodePresetView,
)
from arm_common.transcode_behaviours import PresetBehaviours, import_start_behaviours

router = APIRouter(prefix="/api/transcode-presets", tags=["transcode-presets"])

_NO_SCHEMA = "No HandBrake schema loaded yet"
_MAX_IMPORT_BYTES = 1_048_576
# A patch touching one of these can change what the settings mean, so it re-validates them.
_SETTINGS_INPUTS = frozenset({"handbrake_settings", "tool", "encoder", "preset_ref", "family_bases"})
# A patch touching one of these can let an application held by the encode gate go ahead. The container is
# one: a device that cannot write it is no candidate (`usable_gpus`).
_GATE_INPUTS = _SETTINGS_INPUTS | {"behaviours", "container"}
# Fields whose post-patch combination `_validate_encoder` checks.
_ENCODER_INPUTS = frozenset({"encoder", "tool", "container"})

# NOT NULL columns (name, tool, container, encoder): the update schema lets a
# client send null for them, which means "leave it as is".
_NOT_NULL_FIELDS = frozenset(c.key for c in inspect(TranscodePreset).columns if not c.nullable)


def _validate_encoder(encoder: str, tool: TranscodeTool, container: ContainerFormat) -> None:
    """422 unless `encoder` is a catalog id the preset's tool can run and its
    engine can write `container`."""
    try:
        get_encoder(encoder)
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    if not encoder_allowed_for_tool(encoder, tool):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"encoder {encoder!r} is not valid for tool {tool.value}; only 'preset' is",
        )
    if not encoder_supports_container(encoder, container):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"encoder {encoder!r} cannot write {container.value}; AMD VAAPI encoders write mkv or mp4",
        )


def _settings_issues(
    store: SchemaStore,
    *,
    tool: TranscodeTool,
    encoder: str,
    preset_ref: str | None,
    family_bases: dict[str, str] | None,
    settings: dict[str, Any] | None,
) -> list[SettingIssue]:
    """The issues of a row's settings; none when a HandBrake row has a base preset or settings, and the family bases, the encoder's pairing with the base preset and the
    settings a row will hold are valid; 503 when there is any of them and no schema to check them against.
    A row with none needs no schema, and the stock GPU bases of a stock preset need no check. Only a HandBrake
    profile may carry family bases."""
    if family_bases and tool != TranscodeTool.HANDBRAKE:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "family_bases apply to HandBrake profiles only")
    parsed = HandbrakeSettings.model_validate(settings) if settings else None
    has_settings = parsed is not None and not parsed.is_empty()
    missing = _missing_base_issues(tool, encoder, preset_ref, has_settings=has_settings)
    if missing:
        return missing
    to_check = family_bases if family_bases and family_bases != _stock_bases(tool, preset_ref) else None
    pairs_encoder = _pairs_encoder_with_base(tool, encoder, preset_ref)
    if not to_check and not has_settings and not pairs_encoder:
        return []
    schema = _loaded(store)
    issues = family_bases_issues(schema, to_check) if to_check else []
    if not issues and pairs_encoder:
        issues = _mismatch_issues(schema, encoder, preset_ref, family_bases)
    if not issues and has_settings:
        issues = validate_settings(
            schema, tool=tool, encoder_id=encoder, preset_ref=preset_ref, family_bases=family_bases, settings=parsed
        )
    return issues


def _missing_base_issues(
    tool: TranscodeTool, encoder: str, preset_ref: str | None, *, has_settings: bool
) -> list[SettingIssue]:
    """The issue of a HandBrake row with neither a base preset nor settings."""
    if tool != TranscodeTool.HANDBRAKE:
        return []
    issue = missing_base_issue(encoder, preset_ref, has_settings=has_settings)
    if issue is None:
        return []
    return [issue.model_copy(update={"message": f"{issue.message}; choose a base preset or change a setting"})]


def _pairs_encoder_with_base(tool: TranscodeTool, encoder: str, preset_ref: str | None) -> bool:
    """Whether the row names both a base preset and a HandBrake encoder of its own, which then have to match."""
    spec = get_encoder(encoder)
    return (
        tool == TranscodeTool.HANDBRAKE
        and preset_ref is not None
        and spec.engine == "handbrake"
        and spec.codec is not None
    )


def _mismatch_issues(
    schema: HandbrakeSchema, encoder: str, preset_ref: str | None, family_bases: dict[str, str] | None
) -> list[SettingIssue]:
    """The issue of a base preset that cannot encode with the encoder, naming one that can; or of an unknown base."""
    try:
        issue = base_mismatch_issue(schema, encoder, preset_ref, family_bases)
    except UnknownBasePreset as error:
        return [SettingIssue(key="preset_ref", code="not_in_list", message=str(error))]
    if issue is None:
        return []
    example = base_for_encoder(schema, encoder)
    advice = (
        f"choose a base preset that does, such as {example!r}, and set the resolution you want"
        if example
        else "HandBrake has no preset that does, so leave the base preset empty and choose the encoder's settings"
    )
    return [issue.model_copy(update={"message": f"{issue.message}; {advice}"})]


def _stock_bases(tool: TranscodeTool, preset_ref: str | None) -> dict[str, str] | None:
    """The stock GPU bases of a stock CPU preset, for a HandBrake profile; None otherwise."""
    if tool != TranscodeTool.HANDBRAKE or preset_ref not in STOCK_GPU_BASES:
        return None
    return dict(STOCK_GPU_BASES[preset_ref])


def _raise_issues(issues: list[SettingIssue]) -> None:
    if issues:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            {"issues": [issue.model_dump(mode="json") for issue in issues]},
        )


def _stored_behaviours(behaviours: PresetBehaviours | None) -> dict[str, Any] | None:
    return behaviours.model_dump(mode="json") if behaviours is not None else None


def _loaded(store: SchemaStore) -> HandbrakeSchema:
    schema = store.current()
    if schema is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, _NO_SCHEMA)
    return schema


async def _load_gpus(db: AsyncSession) -> list[Gpu]:
    return list((await db.execute(select(Gpu))).scalars().all())


async def _require_preset(db: AsyncSession, preset_id: str) -> TranscodePreset:
    row = (await db.execute(select(TranscodePreset).where(col(TranscodePreset.id) == preset_id))).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"unknown transcode_preset_id: {preset_id}")
    return row


def _decode_export(raw: bytes) -> Any:
    """The export's JSON, or 413 when the file is over 1 MB and 422 when it is not JSON."""
    if len(raw) > _MAX_IMPORT_BYTES:
        raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, "The file is larger than 1 MB")
    try:
        return json.loads(raw)
    except (ValueError, RecursionError) as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "The file is not valid JSON") from exc


def _shared_issues(store: SchemaStore, profile: TranscodePresetCreateRequest) -> list[SettingIssue]:
    """The issues saving the profile here would raise, and a base preset this HandBrake does not have."""
    if profile.tool == TranscodeTool.HANDBRAKE:
        _loaded(store)
    issues = _settings_issues(
        store,
        tool=profile.tool,
        encoder=profile.encoder,
        preset_ref=profile.preset_ref,
        family_bases=profile.family_bases,
        settings=normalise_settings(profile.handbrake_settings),
    )
    return issues or unknown_base_issues(profile, store.current())


async def _parse_shared_profile(body: dict[str, Any], store: SchemaStore, db: AsyncSession) -> TranscodeImportResponse:
    """The review of an ARM profile file; 422 when it cannot be read or no encoder can write its container."""
    try:
        file, warnings = read_profile_file(body)
    except ProfileFileNotReadable as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    profile = file.profile
    _validate_encoder(profile.encoder, profile.tool, profile.container)
    issues = _shared_issues(store, profile)
    taken = {row.name for row in (await db.execute(select(TranscodePreset))).scalars().all()}
    schema = store.current()
    shared = SharedProfileView(
        profile=profile.model_copy(update={"name": free_name(profile.name, taken)}),
        warnings=[*version_warnings(file.handbrake_version, schema), *warnings],
        issues=issues,
    )
    versions = {"export": file.handbrake_version or "unknown", "schema": schema.handbrake_tag if schema else "unknown"}
    return TranscodeImportResponse(handbrake_version=versions, presets=[], shared=shared)


@router.post(
    "/import/parse",
    response_model=TranscodeImportResponse,
    openapi_extra={"requestBody": {"required": True, "content": {"application/json": {"schema": {}}}}},
)
async def parse_import_file(
    request: Request,
    _: User = Depends(require_writer),
    db: AsyncSession = Depends(get_session),
    store: SchemaStore = Depends(get_schema_store),
) -> TranscodeImportResponse:
    """Turn a HandBrake GUI export into preset proposals, or an ARM profile file into its review. Stores nothing."""
    body = _decode_export(await request.body())
    if is_profile_file(body):
        return await _parse_shared_profile(body, store, db)
    schema = _loaded(store)
    try:
        return TranscodeImportResponse(**import_export(schema, body).model_dump())
    except ExportNotRecognised as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc


@router.get("", response_model=list[TranscodePresetView])
async def list_transcode_presets(
    media_type: MediaType | None = Query(
        default=None,
        description=(
            "Only the presets that fit a session of this media type: a movie or TV preset fits either, "
            "every other type only its own."
        ),
    ),
    _: User = Depends(require_jwt),
    db: AsyncSession = Depends(get_session),
    store: SchemaStore = Depends(get_schema_store),
) -> list[TranscodePresetView]:
    stmt = select(TranscodePreset).order_by(col(TranscodePreset.name).asc())
    if media_type is not None:
        # The presets that fit a session of that media type (movie and TV presets fit either).
        stmt = stmt.where(col(TranscodePreset.media_type).in_(sorted(transcode_preset_media_types(media_type))))
    result = await db.execute(stmt)
    gpus = await _load_gpus(db)
    schema = store.current()
    return [preset_view(row, schema, gpus) for row in result.scalars().all()]


@router.get("/{preset_id}", response_model=TranscodePresetView)
async def get_transcode_preset(
    preset_id: str,
    _: User = Depends(require_jwt),
    db: AsyncSession = Depends(get_session),
    store: SchemaStore = Depends(get_schema_store),
) -> TranscodePresetView:
    row = await _require_preset(db, preset_id)
    return preset_view(row, store.current(), await _load_gpus(db))


@router.get("/{preset_id}/export", response_model=TranscodeProfileFile)
async def export_transcode_preset(
    preset_id: str,
    _: User = Depends(require_jwt),
    db: AsyncSession = Depends(get_session),
    store: SchemaStore = Depends(get_schema_store),
) -> TranscodeProfileFile:
    """The saved profile as a file another ARM can import."""
    schema = store.current()
    return export_profile(await _require_preset(db, preset_id), schema.handbrake_tag if schema else None)


@router.post("", response_model=TranscodePresetView, status_code=status.HTTP_201_CREATED)
async def create_transcode_preset(
    req: TranscodePresetCreateRequest,
    user: User = Depends(require_writer),
    db: AsyncSession = Depends(get_session),
    store: SchemaStore = Depends(get_schema_store),
) -> TranscodePresetView:
    _validate_encoder(req.encoder, req.tool, req.container)
    settings = normalise_settings(req.handbrake_settings)
    # Null or omitted lets ARM fill the stock GPU bases; an explicit {} means none.
    family_bases = req.family_bases if req.family_bases is not None else _stock_bases(req.tool, req.preset_ref)
    _raise_issues(
        _settings_issues(
            store,
            tool=req.tool,
            encoder=req.encoder,
            preset_ref=req.preset_ref,
            family_bases=family_bases,
            settings=settings,
        )
    )
    behaviours = req.behaviours
    if behaviours is None and req.imported:
        behaviours = import_start_behaviours((settings or {}).get("common", {}).get("VideoHWDecode"))
    row = TranscodePreset(
        name=req.name,
        media_type=req.media_type,
        is_builtin=False,
        tool=req.tool,
        preset_ref=req.preset_ref,
        handbrake_settings=settings,
        family_bases=family_bases,
        behaviours=_stored_behaviours(behaviours),
        imported=req.imported,
        container=req.container,
        encoder=req.encoder,
        extra_args=req.extra_args,
        created_by_user_id=user.id,
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return preset_view(row, store.current(), await _load_gpus(db))


def _patch_fields(req: TranscodePresetUpdateRequest) -> dict[str, Any]:
    """The fields the patch sets: null for a NOT NULL column means "leave it as is"; settings normalised."""
    fields = {k: v for k, v in req.model_dump(exclude_unset=True).items() if not (k in _NOT_NULL_FIELDS and v is None)}
    if "handbrake_settings" in fields:
        fields["handbrake_settings"] = normalise_settings(req.handbrake_settings)
    if "behaviours" in fields:
        fields["behaviours"] = _stored_behaviours(req.behaviours)
    return fields


def _patched(fields: dict[str, Any], row: TranscodePreset, key: str) -> Any:
    """What the row will hold for `key` after the patch."""
    return fields.get(key, getattr(row, key))


def _fill_stock_bases(fields: dict[str, Any], row: TranscodePreset) -> None:
    """A patch that changes the base preset and leaves the family bases alone moves bases ARM filled in
    (none, or the old preset's stock GPU bases) to the new preset's stock GPU bases; customised bases stay."""
    if "preset_ref" not in fields or "family_bases" in fields:
        return
    if row.family_bases is not None and row.family_bases != STOCK_GPU_BASES.get(row.preset_ref or ""):
        return
    fields["family_bases"] = _stock_bases(_patched(fields, row, "tool"), fields["preset_ref"])


def _validate_patch(store: SchemaStore, fields: dict[str, Any], row: TranscodePreset) -> None:
    """Validate what the row will hold after the patch, so switching the tool away from HandBrake cannot
    strand a codec encoder on it, a container change cannot pair a VAAPI encoder with WebM, and the
    family bases and settings are checked against the post-patch tool, encoder and base presets."""
    if fields.keys() & _ENCODER_INPUTS:
        _validate_encoder(
            _patched(fields, row, "encoder"), _patched(fields, row, "tool"), _patched(fields, row, "container")
        )
    if fields.keys() & _SETTINGS_INPUTS:
        _raise_issues(
            _settings_issues(
                store,
                tool=_patched(fields, row, "tool"),
                encoder=_patched(fields, row, "encoder"),
                preset_ref=_patched(fields, row, "preset_ref"),
                family_bases=_patched(fields, row, "family_bases"),
                settings=_patched(fields, row, "handbrake_settings"),
            )
        )


@router.patch("/{preset_id}", response_model=TranscodePresetView)
async def update_transcode_preset(
    preset_id: str,
    req: TranscodePresetUpdateRequest,
    request: Request,
    _: User = Depends(require_writer),
    db: AsyncSession = Depends(get_session),
    store: SchemaStore = Depends(get_schema_store),
) -> TranscodePresetView:
    row = await _require_preset(db, preset_id)

    fields = _patch_fields(req)
    _fill_stock_bases(fields, row)
    if row.is_builtin and fields:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="built-in transcode preset is read-only; create a new preset to customise",
        )
    _validate_patch(store, fields, row)

    for key, value in fields.items():
        setattr(row, key, value)
    await db.commit()
    await db.refresh(row)
    view = preset_view(row, store.current(), await _load_gpus(db))
    if fields.keys() & _GATE_INPUTS:
        await redrain_parked_applications(db, getattr(request.app.state, "ws_hub", None), trigger="preset edited")
    return view


@router.delete("/{preset_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_transcode_preset(
    preset_id: str,
    _: User = Depends(require_writer),
    db: AsyncSession = Depends(get_session),
) -> None:
    row = await _require_preset(db, preset_id)
    if row.is_builtin:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="cannot delete built-in transcode preset",
        )

    refs = (
        await db.execute(select(Session.id, Session.name).where(col(Session.transcode_preset_id) == preset_id))
    ).all()
    if refs:
        names = ", ".join(r.name for r in refs)
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"transcode preset is referenced by session(s): {names}",
        )

    await db.delete(row)
    await db.commit()
