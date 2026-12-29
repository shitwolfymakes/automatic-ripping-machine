"""Naming variables catalog + per-job filename preview. Reuses the
transcode_apply.compute_outputs resolver so previews never drift from actual
output. Ports neu's naming/variables + jobs/{id}/naming-preview."""

from pathlib import PurePosixPath

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from arm_backend.routers._params import JobIdParam
from arm_backend.auth import require_jwt
from arm_backend.db import get_session
from arm_backend.path_sanitize import sanitize_path_component
from arm_backend.auto_session import load_transcode_preset
from arm_backend.session_routing import resolve_routed_session_id
from arm_backend.path_template import (
    TemplateValidationError,
    EXTRAS_MEDIA_TYPES,
    default_extras_templates,
    expand_template,
    suffix_extras_templates,
    synthetic_context,
    tokens_for_media,
)
from arm_backend.routers._template_validation import validate_template_or_http
from arm_backend.title_map_service import job_stereo_3d_refs
from arm_backend.transcode_apply import ResolvedTask, compute_outputs
from arm_common import Job, Session, Track, User
from arm_common.enums import MediaType
from arm_common.schemas.naming import TemplateScope
from arm_common.schemas import (
    JobNamingPreviewResponse,
    NamingPreviewItem,
    NamingPreviewRequest,
    NamingPreviewResponse,
    NamingValidateRequest,
    NamingValidateResponse,
    NamingVariable,
    NamingVariablesResponse,
    ExtrasPresetSet,
    ExtrasPresetsResponse,
    ExtrasPresetVariants,
)

router = APIRouter(tags=["naming"])


@router.get("/api/naming/variables", response_model=NamingVariablesResponse)
async def naming_variables(
    media_type: MediaType | None = None,
    scope: TemplateScope = "main",
    _: User = Depends(require_jwt),
) -> NamingVariablesResponse:
    types = [media_type] if media_type is not None else list(MediaType)
    if scope == "extra":
        # Only a movie or TV session has extras templates.
        types = [mt for mt in types if mt in EXTRAS_MEDIA_TYPES]
    variables = {mt.value: [NamingVariable(**tok) for tok in tokens_for_media(mt, scope)] for mt in types}
    return NamingVariablesResponse(variables=variables)


@router.get("/api/naming/extras-presets", response_model=ExtrasPresetsResponse)
async def naming_extras_presets(_: User = Depends(require_jwt)) -> ExtrasPresetsResponse:
    """The session editor's "Folders" and "Suffix" presets for the extras templates."""

    def variants(media_type: MediaType) -> ExtrasPresetVariants:
        def preset_set(has_transcode_preset: bool) -> ExtrasPresetSet:
            return ExtrasPresetSet(
                folders=default_extras_templates(media_type, has_transcode_preset),
                suffix=suffix_extras_templates(media_type, has_transcode_preset),
            )

        return ExtrasPresetVariants(transcode=preset_set(True), rip_only=preset_set(False))

    return ExtrasPresetsResponse(movie=variants(MediaType.MOVIE), tv=variants(MediaType.TV))


async def _preview_session(db: AsyncSession, job: Job, session_id: str | None) -> Session | None:
    """The session to preview: the one asked for (404 if unknown), else the job's routed one (None if none)."""
    if session_id is not None:
        # The Apply dialog previews the session the operator is about to pick,
        # which is not the job's effective one until it is applied.
        sess = (await db.execute(select(Session).where(col(Session.id) == session_id))).scalar_one_or_none()
        if sess is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"unknown session_id: {session_id}")
        return sess
    # The ROUTED session (pending_session_id, else the compatibility-gated
    # drive default, else a session_routes match) - via the shared
    # session_routing helper so previews cannot drift from apply.
    # auto_transcode_on_idle deliberately does not gate the preview: it only
    # gates unattended queueing at rip-complete.
    effective: str | None = await resolve_routed_session_id(db, job)
    if effective is None:
        return None
    return (await db.execute(select(Session).where(col(Session.id) == effective))).scalar_one_or_none()


def _preview_items(resolved: list[ResolvedTask], tracks: list[Track]) -> list[NamingPreviewItem]:
    """One preview item per resolved output, with its track's number."""
    track_number_by_id = {t.id: t.index for t in tracks}
    items: list[NamingPreviewItem] = []
    for r in resolved:
        p = PurePosixPath(r.output_path)
        parent = str(p.parent)
        output_dir = "" if parent == "." else parent
        items.append(
            NamingPreviewItem(
                track_id=r.track_id,
                track_number=track_number_by_id.get(r.track_id),
                output_path=r.output_path,
                output_dir=output_dir,
                output_name=p.name,
            )
        )
    return items


@router.get("/api/jobs/{job_id}/naming-preview", response_model=JobNamingPreviewResponse)
async def job_naming_preview(
    job_id: JobIdParam,
    session_id: str | None = Query(default=None, description="Preview this session instead of the job's effective one"),
    _: User = Depends(require_jwt),
    db: AsyncSession = Depends(get_session),
) -> JobNamingPreviewResponse:
    job = (await db.execute(select(Job).where(col(Job.id) == job_id))).scalar_one_or_none()
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"unknown job_id: {job_id}")

    sess = await _preview_session(db, job, session_id)
    if sess is None:
        # Not routed yet is ordinary for a job awaiting review, not an error.
        return JobNamingPreviewResponse(routed=False, job_output_dir="", job_output_name="", items=[])
    if not sess.output_path_template:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"session {sess.id} has no output template")

    # Resolve the session's transcode preset (may be None — compute_outputs then
    # leaves {transcode_slug}/{ext} empty, which validate_template already
    # forbids for non-iso templates that reference them). Same loader as the apply path.
    transcode_preset = await load_transcode_preset(db, sess)

    # Sorted by index to match the apply path (auto_session) — item order and
    # job_output_dir (taken from items[0]) must be deterministic, and a bare
    # SELECT has no ordering guarantee.
    tracks = sorted(
        (await db.execute(select(Track).where(col(Track.job_id) == job_id))).scalars().all(),
        key=lambda t: t.index,
    )

    try:
        resolved = compute_outputs(job, tracks, sess, transcode_preset, job_stereo_3d_refs(job))
    except TemplateValidationError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc

    items = _preview_items(resolved, tracks)
    job_output_dir = items[0].output_dir if items else ""
    job_output_name = sanitize_path_component(job.title or "")
    return JobNamingPreviewResponse(
        routed=True,
        session_name=sess.name,
        job_output_dir=job_output_dir,
        job_output_name=job_output_name,
        items=items,
    )


@router.post("/api/naming/validate", response_model=NamingValidateResponse)
async def naming_validate(
    req: NamingValidateRequest,
    _: User = Depends(require_jwt),
) -> NamingValidateResponse:
    # validate_template_or_http raises HTTPException(422, detail=<message>) on
    # an invalid template; returns the synthetic expansion on success.
    validate_template_or_http(req.template, req.media_type, req.has_transcode_preset, req.scope)
    return NamingValidateResponse(valid=True)


@router.post("/api/naming/preview", response_model=NamingPreviewResponse)
async def naming_preview(
    req: NamingPreviewRequest,
    _: User = Depends(require_jwt),
) -> NamingPreviewResponse:
    # Validate exactly like /naming/validate (token allowlist + preset gate) so a
    # preview can never accept a template that save-time would reject. Raises
    # HTTPException(422) on an illegal/empty/preset-gated token.
    validate_template_or_http(req.template, req.media_type, req.has_transcode_preset, req.scope)
    # Caller-supplied variables override the synthetic stand-ins; omitted tokens
    # fall back to the demo values so a zero-variable preview still renders.
    ctx = {**synthetic_context(req.media_type, req.scope), **req.variables}
    try:
        rendered = expand_template(req.template, ctx)
    except TemplateValidationError as exc:
        # e.g. caller-supplied empty values leave nothing once optional tokens are dropped.
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc
    return NamingPreviewResponse(rendered=rendered)
