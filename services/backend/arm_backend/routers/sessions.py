"""Session CRUD, clone, and template preview.

Built-in protection: `is_builtin=true` rows are read-only (the seeder owns
every shipped field, `name` included, and re-syncs it on each boot), and
`DELETE` is refused. Cloning a built-in is the supported escape hatch and
produces a fresh non-builtin row owned by the caller.
"""

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from arm_backend.auth import require_jwt, require_writer
from arm_backend.db import get_session
from arm_backend.path_template import (
    TemplateValidationError,
    EXTRAS_MEDIA_TYPES,
    default_extras_templates,
    switch_extras_presets,
    expand_without_optional,
    validate_extras_templates,
    validate_template,
)
from arm_backend.routers._template_validation import validate_template_or_http
from arm_common import Drive, RipPreset, Session, SessionApplication, TranscodePreset, User
from arm_common.enums import MediaType, transcode_preset_media_types
from arm_common.schemas import (
    SessionCloneRequest,
    SessionCreateRequest,
    SessionUpdateRequest,
    SessionView,
    TemplatePreviewRequest,
    TemplatePreviewResponse,
)

router = APIRouter(prefix="/api/sessions", tags=["sessions"])


async def _load_rip_preset(db: AsyncSession, rip_preset_id: str) -> RipPreset:
    rp = (await db.execute(select(RipPreset).where(col(RipPreset.id) == rip_preset_id))).scalar_one_or_none()
    if rp is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"unknown rip_preset_id: {rip_preset_id}")
    return rp


async def _load_transcode_preset(db: AsyncSession, transcode_preset_id: str | None) -> TranscodePreset | None:
    if transcode_preset_id is None:
        return None
    tp = (
        await db.execute(select(TranscodePreset).where(col(TranscodePreset.id) == transcode_preset_id))
    ).scalar_one_or_none()
    if tp is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"unknown transcode_preset_id: {transcode_preset_id}",
        )
    return tp


# Fields only a music session has.
_MUSIC_ONLY_FIELDS = (
    "music_tag_fields",
    "music_cover_size",
    "music_cover_max_size",
    "music_genre_limit",
    "music_genre_min_usage",
)


def _validate_music_fields(media_type: MediaType, fields: dict[str, Any]) -> None:
    """The music-only fields the request sets: on a music session, never null, and the
    tags with no repeats. Unknown values never get this far; the request schema rejects them."""
    for key in _MUSIC_ONLY_FIELDS:
        if key not in fields:
            continue
        if media_type != MediaType.MUSIC:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"{key} applies to music sessions only")
        if fields[key] is None:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"{key} must not be null")
    tags = fields.get("music_tag_fields")
    if tags is not None and len(set(tags)) != len(tags):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="music_tag_fields: duplicate values")


def _apply_music_fields(row: Session, req: SessionCreateRequest) -> None:
    """The music-only fields the create request sets, onto the new row as plain values
    (as an update stores them); the row's defaults stand for any left out."""
    music = req.model_dump(include=set(_MUSIC_ONLY_FIELDS), exclude_none=True, mode="json")
    for key, value in music.items():
        setattr(row, key, value)


@router.get("", response_model=list[SessionView])
async def list_sessions(
    _: User = Depends(require_jwt),
    db: AsyncSession = Depends(get_session),
) -> list[Session]:
    result = await db.execute(select(Session).order_by(col(Session.name).asc()))
    return list(result.scalars().all())


@router.get("/{session_id}", response_model=SessionView)
async def get_session_by_id(
    session_id: str,
    _: User = Depends(require_jwt),
    db: AsyncSession = Depends(get_session),
) -> Session:
    row = (await db.execute(select(Session).where(col(Session.id) == session_id))).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"unknown session_id: {session_id}")
    return row


@router.post("", response_model=SessionView, status_code=status.HTTP_201_CREATED)
async def create_session(
    req: SessionCreateRequest,
    user: User = Depends(require_writer),
    db: AsyncSession = Depends(get_session),
) -> Session:
    _validate_music_fields(req.media_type, req.model_dump(exclude_unset=True))
    rip_preset = await _load_rip_preset(db, req.rip_preset_id)
    if rip_preset.media_type != req.media_type:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"rip_preset.media_type={rip_preset.media_type.value} != session.media_type={req.media_type.value}",
        )
    transcode_preset = await _load_transcode_preset(db, req.transcode_preset_id)
    if transcode_preset is not None and transcode_preset.media_type not in transcode_preset_media_types(req.media_type):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"transcode_preset.media_type={transcode_preset.media_type.value} "
                f"!= session.media_type={req.media_type.value}"
            ),
        )

    extras_templates = req.extras_templates
    if extras_templates is None and req.media_type in EXTRAS_MEDIA_TYPES:
        extras_templates = default_extras_templates(req.media_type, transcode_preset is not None)
    try:
        validate_template(
            req.output_path_template,
            req.media_type,
            has_transcode_preset=transcode_preset is not None,
        )
        validate_extras_templates(extras_templates, req.media_type, transcode_preset is not None)
    except TemplateValidationError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc

    row = Session(
        name=req.name,
        media_type=req.media_type,
        is_builtin=False,
        rip_preset_id=req.rip_preset_id,
        transcode_preset_id=req.transcode_preset_id,
        output_path_template=req.output_path_template,
        extras_templates=extras_templates,
        tick_one_version=req.tick_one_version,
        overrides_json=req.overrides_json,
        remove_raw_on_complete=req.remove_raw_on_complete,
        created_by_user_id=user.id,
    )
    _apply_music_fields(row, req)
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return row


def _switch_extras_presets(row: Session, fields: dict[str, Any], *, has_transcode_preset: bool) -> None:
    """Gaining or losing a transcode preset, when the PATCH sends no extras map, moves the extras templates still on
    a preset to the matching variant; the operator's own templates stay and are validated after."""
    if "extras_templates" in fields or "transcode_preset_id" not in fields or row.extras_templates is None:
        return
    fields["extras_templates"] = switch_extras_presets(
        row.extras_templates,
        row.media_type,
        had_transcode_preset=row.transcode_preset_id is not None,
        has_transcode_preset=has_transcode_preset,
    )


def _validate_updated_templates(row: Session, fields: dict[str, Any], *, has_transcode_preset: bool) -> None:
    """Validate the templates a PATCH touches, directly or through a changed transcode preset; 422 on failure."""
    try:
        if {"output_path_template", "transcode_preset_id"} & fields.keys():
            validate_template(
                fields.get("output_path_template", row.output_path_template),
                row.media_type,
                has_transcode_preset=has_transcode_preset,
            )
        if {"extras_templates", "transcode_preset_id"} & fields.keys():
            validate_extras_templates(
                fields.get("extras_templates", row.extras_templates), row.media_type, has_transcode_preset
            )
    except TemplateValidationError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc


@router.patch("/{session_id}", response_model=SessionView)
async def update_session(
    session_id: str,
    req: SessionUpdateRequest,
    _: User = Depends(require_writer),
    db: AsyncSession = Depends(get_session),
) -> Session:
    row = (await db.execute(select(Session).where(col(Session.id) == session_id))).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"unknown session_id: {session_id}")

    # JSON mode, so enum values (music_tag_fields) are stored as plain strings.
    fields = req.model_dump(exclude_unset=True, mode="json")
    if row.is_builtin and fields:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="built-in session is read-only; clone it to customise",
        )
    _validate_music_fields(row.media_type, fields)

    new_rip_preset_id = fields.get("rip_preset_id", row.rip_preset_id)
    if "rip_preset_id" in fields:
        rp = await _load_rip_preset(db, new_rip_preset_id)
        if rp.media_type != row.media_type:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"rip_preset.media_type={rp.media_type.value} != session.media_type={row.media_type.value}",
            )

    new_transcode_preset_id: str | None
    if "transcode_preset_id" in fields:
        new_transcode_preset_id = fields["transcode_preset_id"]
    else:
        new_transcode_preset_id = row.transcode_preset_id
    transcode_preset = await _load_transcode_preset(db, new_transcode_preset_id)
    if transcode_preset is not None and transcode_preset.media_type not in transcode_preset_media_types(row.media_type):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"transcode_preset.media_type={transcode_preset.media_type.value} "
                f"!= session.media_type={row.media_type.value}"
            ),
        )

    _switch_extras_presets(row, fields, has_transcode_preset=transcode_preset is not None)
    _validate_updated_templates(row, fields, has_transcode_preset=transcode_preset is not None)

    for key, value in fields.items():
        setattr(row, key, value)
    await db.commit()
    await db.refresh(row)
    return row


@router.delete("/{session_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_session(
    session_id: str,
    _: User = Depends(require_writer),
    db: AsyncSession = Depends(get_session),
) -> None:
    row = (await db.execute(select(Session).where(col(Session.id) == session_id))).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"unknown session_id: {session_id}")
    if row.is_builtin:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="cannot delete built-in session; clone it first",
        )

    referenced = (
        await db.execute(select(Drive.id, Drive.display_name).where(col(Drive.default_session_id) == session_id))
    ).all()
    if referenced:
        names = ", ".join(r.display_name or r.id for r in referenced)
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"session is the default for drive(s): {names}",
        )

    # session_applications.session_id is ON DELETE RESTRICT: a session that
    # was ever applied stays as long as the jobs that used it do.
    applied = (
        await db.execute(select(SessionApplication.job_id).where(col(SessionApplication.session_id) == session_id))
    ).all()
    if applied:
        job_count = len({r.job_id for r in applied})
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"session has been applied to {job_count} job(s); delete those jobs first, or keep the session",
        )

    await db.delete(row)
    await db.commit()


@router.post("/{session_id}/clone", response_model=SessionView, status_code=status.HTTP_201_CREATED)
async def clone_session(
    session_id: str,
    req: SessionCloneRequest,
    user: User = Depends(require_writer),
    db: AsyncSession = Depends(get_session),
) -> Session:
    src = (await db.execute(select(Session).where(col(Session.id) == session_id))).scalar_one_or_none()
    if src is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"unknown session_id: {session_id}")

    clone = Session(
        name=req.name,
        media_type=src.media_type,
        is_builtin=False,
        rip_preset_id=src.rip_preset_id,
        transcode_preset_id=src.transcode_preset_id,
        output_path_template=src.output_path_template,
        extras_templates=dict(src.extras_templates) if src.extras_templates is not None else None,
        tick_one_version=src.tick_one_version,
        overrides_json=dict(src.overrides_json) if src.overrides_json is not None else None,
        music_tag_fields=list(src.music_tag_fields),
        music_cover_size=src.music_cover_size,
        music_cover_max_size=src.music_cover_max_size,
        music_genre_limit=src.music_genre_limit,
        music_genre_min_usage=src.music_genre_min_usage,
        remove_raw_on_complete=src.remove_raw_on_complete,
        created_by_user_id=user.id,
    )
    db.add(clone)
    await db.commit()
    await db.refresh(clone)
    return clone


@router.post("/preview", response_model=TemplatePreviewResponse)
async def preview_template(
    req: TemplatePreviewRequest,
    _: User = Depends(require_jwt),
) -> TemplatePreviewResponse:
    expansion = validate_template_or_http(req.template, req.media_type, req.has_transcode_preset, req.scope)
    return TemplatePreviewResponse(
        expansion=expansion,
        expansion_without_optional=expand_without_optional(req.template, req.media_type, req.scope),
    )
