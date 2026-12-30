"""Metadata search / lookup / music endpoints. Per-key validity checks live at
POST /api/config/keys/{name}/check (routers/config.py)."""

import logging
from collections.abc import Awaitable, Callable, Mapping
from functools import cache
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi import status as http_status
from pydantic import TypeAdapter, ValidationError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from arm_backend.auth import require_jwt
from arm_backend.db import get_session
from arm_backend.identify.settings import search_provider_setting
from arm_backend.external_http import LookupError as MetaLookupError
from arm_backend.external_http import LookupMiss, LookupTimeout
from arm_backend.metadata.base import ProviderRecord, music_extension, stamp_provider, video_extension
from arm_backend.metadata.details_cache import TtlCache
from arm_backend.metadata.source_selection import (
    known_source_ids,
    lookup_sources,
    online_source_ids,
    search_source,
)
from arm_backend.metadata.providers.id_keys import well_formed
from arm_backend.metadata.providers.registry import ProviderSpec, capabilities, for_kind, specs, title_provider
from arm_backend.metadata.providers.settings_model import settings_fields
from arm_backend.metadata.sources import OnlineSource, capability
from arm_backend.constants import CONFIG_SINGLETON_ID
from arm_common import Config, User
from arm_common.schemas.music_extension import MusicRecordExtension, MusicExtension
from arm_common.schemas.video_extension import VideoRecordExtension
from arm_common.schemas import (
    ImdbId,
    ProviderRecordView,
    ProviderView,
    MetadataReleaseDetail,
    MetadataReleaseTrack,
    MetadataSearchResponse,
    MusicBrainzId,
)

logger = logging.getLogger("arm_backend.routers.metadata")

router = APIRouter(prefix="/api/metadata", tags=["metadata"])


# ---------------------------------------------------------------------------
# Search / lookup / music endpoints
# ---------------------------------------------------------------------------

SearchType = Literal["movie", "tv"]
# Deepest "Load more" page a client may ask for.
MAX_SEARCH_PAGE = 50


def _candidate_extension(r: ProviderRecord) -> VideoRecordExtension | MusicRecordExtension | None:
    """The part of a record's extension a search result shows: a film or show's facts, a music release's facts."""
    video = video_extension(r)
    if video is not None:
        return VideoRecordExtension(kind="video", facts=video.facts)
    music = music_extension(r)
    return MusicRecordExtension(kind="music", release=music.release) if music is not None else None


def _to_candidate(r: ProviderRecord) -> ProviderRecordView:
    return ProviderRecordView(
        title=r.title,
        year=r.year,
        kind=r.kind,
        poster_url=r.poster_url,
        provider_id=r.lookup_id,
        external_ids=well_formed(r.ids)[0],
        provider=r.ref.provider,
        overview=r.overview,
        extension=_candidate_extension(r),
    )


def _page_response(source: OnlineSource, results: list[ProviderRecord]) -> MetadataSearchResponse:
    """Candidates in provider order. `has_more` is true when the source pages and this page came back full."""
    return MetadataSearchResponse(
        candidates=[_to_candidate(stamp_provider(r, source.id)) for r in results],
        has_more=source.page_size is not None and len(results) >= source.page_size,
    )


def _title_provider(provider: str) -> ProviderSpec:
    """The registered provider `provider` when it searches movies or TV; a 422 naming `provider` otherwise."""
    found = title_provider(provider)
    if found is None:
        raise HTTPException(
            status_code=http_status.HTTP_422_UNPROCESSABLE_CONTENT, detail=f"provider: no title provider {provider}"
        )
    return found


@cache
def _id_adapter(id_format: Any) -> TypeAdapter[Any]:
    """The validator of ids in `id_format`, built once per format."""
    return TypeAdapter(id_format)


def _provider_id(provider: ProviderSpec, raw: str) -> str:
    """`raw` in the provider's own id format (its spec's `id_format`), normalised; a 422 naming `id` and the
    expected format otherwise, before any provider is called."""
    if provider.id_format is None:
        return raw
    try:
        return str(_id_adapter(provider.id_format).validate_python(raw))
    except ValidationError as exc:
        reason = exc.errors()[0]["ctx"]["error"]
        raise HTTPException(
            status_code=http_status.HTTP_422_UNPROCESSABLE_CONTENT, detail=f"id: {provider.id} id {reason}"
        ) from exc


# (provider, type, id) -> details response; errors are never cached.
_details_cache: TtlCache[tuple[str, str, str], MetadataSearchResponse] = TtlCache()


def _registry(request: Request) -> Mapping[str, OnlineSource]:
    """The online-source registry identify searches too, so the routes and identify agree on enablement and
    order."""
    registry: Mapping[str, OnlineSource] = request.app.state.online_sources
    return registry


async def _maybe_config(db: AsyncSession) -> Config | None:
    return (await db.execute(select(Config).where(col(Config.id) == CONFIG_SINGLETON_ID))).scalar_one_or_none()


async def _config(db: AsyncSession) -> Config:
    cfg = await _maybe_config(db)
    if cfg is None:
        raise HTTPException(status_code=http_status.HTTP_400_BAD_REQUEST, detail="config not initialised")
    return cfg


def _preferred_id(cfg: Config | None, media_type: str, registry: Mapping[str, OnlineSource]) -> str:
    """The provider a "no key configured" error names: the operator's chosen
    one, else the first listed source, else the type's default search provider."""
    chosen = search_provider_setting(cfg, media_type)
    if chosen in known_source_ids(media_type, registry):
        return str(chosen)
    return next(iter(online_source_ids(cfg, media_type)), search_provider_setting(None, media_type))


_Ranked = list[tuple[OnlineSource, Callable[..., Any]]]


async def _first_hit(
    ranked: _Ranked, call: Callable[[Callable[..., Any]], Awaitable[ProviderRecord | None]]
) -> tuple[ProviderRecord | None, str]:
    """Walk `ranked` until a source answers, catching PER SOURCE.

    Every client raises LookupError on a miss, so one try/except around the
    whole walk ends it at the first source's miss and never reaches the rest
    of the operator's ranked list. Returns the hit (provider stamped) and the
    detail to report: the last source's failure, else "no match"."""
    detail = "no match"
    for source, fn in ranked:
        try:
            result = await call(fn)
        except (MetaLookupError, LookupTimeout) as exc:
            detail = str(exc)
            continue
        if result is not None:
            return stamp_provider(result, source.id), detail
    return None, detail


def _id_pattern(id_format: Any) -> str | None:
    """The pattern ids of `id_format` (an annotated str type) match; None for ids of any form."""
    if id_format is None:
        return None
    pattern = _id_adapter(id_format).json_schema().get("pattern")
    return str(pattern) if pattern is not None else None


def _provider_view(provider: ProviderSpec) -> ProviderView:
    return ProviderView(
        id=provider.id,
        label=provider.label,
        id_key=provider.id_key,
        id_label=(provider.id_label or provider.label) if provider.id_key else None,
        aux_id_keys=list(provider.aux_id_keys),
        id_kind_key=provider.id_kind_key,
        kinds=sorted(provider.kinds),
        capabilities=list(capabilities(provider)),
        requires_key=provider.requires_key,
        detail_url_template=provider.detail_url_template,
        id_format=_id_pattern(provider.id_format),
        settings_fields=settings_fields(provider.settings_model),
    )


@router.get("/providers", response_model=list[ProviderView])
async def list_providers(_: User = Depends(require_jwt)) -> list[ProviderView]:
    """Every metadata provider, in registration order: its name, the id keys and kinds of work it has, what it does,
    the API key it needs, how its ids and pages look, and its settings' fields."""
    return [_provider_view(s) for s in specs()]


@router.get("/search", response_model=MetadataSearchResponse)
async def search_metadata(
    request: Request,
    title: str,
    type: SearchType = "movie",
    provider: str | None = None,
    page: int = Query(default=1, ge=1, le=MAX_SEARCH_PAGE),
    _: User = Depends(require_jwt),
    db: AsyncSession = Depends(get_session),
) -> MetadataSearchResponse:
    cfg = await _config(db)
    registry = _registry(request)
    if provider is not None:
        chosen = _title_provider(provider)
        source = registry.get(provider)
        if source is not None and type not in source.media_types:
            raise HTTPException(
                status_code=http_status.HTTP_400_BAD_REQUEST, detail=f"{provider} does not search {type}"
            )
        reason = chosen.unusable_reason(cfg)
        if source is None or reason is not None:
            raise HTTPException(
                status_code=http_status.HTTP_400_BAD_REQUEST, detail=reason or f"no {provider} key configured"
            )
    else:
        source = search_source(cfg, type, registry)
        if source is None:
            name = _preferred_id(cfg, type, registry)
            raise HTTPException(status_code=http_status.HTTP_400_BAD_REQUEST, detail=f"no {name} key configured")
    search = capability(source, "search_candidates")
    if search is None:
        raise HTTPException(status_code=http_status.HTTP_400_BAD_REQUEST, detail=f"{source.id} cannot search titles")
    return await _search_page(source, _title_page(source, search, cfg, type, title), page)


_Fetch = Callable[[int], Awaitable[list[ProviderRecord]]]


def _title_page(source: OnlineSource, search: Callable[..., Any], cfg: Config, kind: SearchType, title: str) -> _Fetch:
    """`fetch(page)` for a title search: a source that pages is asked for `page_size` rows of `page`."""
    if source.page_size is None:
        return lambda page: search(cfg, kind, title)
    return lambda page: search(cfg, kind, title, source.page_size, page=page)


async def _search_page(source: OnlineSource, fetch: _Fetch, page: int) -> MetadataSearchResponse:
    """One page of a search, `fetch(page)` asking the provider. A source that cannot page has page 1 only;
    a provider error is a 200 with `detail`, so the UI can show it under the rows it already has."""
    if source.page_size is None and page > 1:
        return MetadataSearchResponse(candidates=[])
    try:
        results = await fetch(page)
    except (MetaLookupError, LookupTimeout) as exc:
        return MetadataSearchResponse(candidates=[], detail=str(exc))
    return _page_response(source, results)


@router.get("/details", response_model=MetadataSearchResponse)
async def match_details(
    request: Request,
    provider: str,
    raw_id: str = Query(alias="id"),
    type: SearchType = "movie",
    _: User = Depends(require_jwt),
    db: AsyncSession = Depends(get_session),
) -> MetadataSearchResponse:
    """One title's full record for the match picker's detail pane. `id` is
    the provider's own id (TMDb id, IMDb id for OMDb, TVmaze id, TVDB id)."""
    chosen = _title_provider(provider)
    provider_id = _provider_id(chosen, raw_id)
    cfg = await _config(db)
    source = _registry(request).get(provider)
    if source is None or type not in source.media_types:
        raise HTTPException(status_code=http_status.HTTP_400_BAD_REQUEST, detail=f"{provider} has no {type} details")
    reason = chosen.unusable_reason(cfg)
    if reason is not None:
        return MetadataSearchResponse(candidates=[], detail=reason)
    key = (provider, type, provider_id)
    cached = _details_cache.get(key)
    if cached is not None:
        return cached
    fetch = capability(source, "details")
    if fetch is None:
        raise HTTPException(status_code=http_status.HTTP_400_BAD_REQUEST, detail=f"{provider} has no details")
    try:
        result = await fetch(cfg, type, provider_id)
    except (MetaLookupError, LookupTimeout) as exc:
        return MetadataSearchResponse(candidates=[], detail=f"{provider}: {exc}")
    response = MetadataSearchResponse(candidates=[_to_candidate(stamp_provider(result, source.id))])
    _details_cache.put(key, response)
    return response


@router.get("/lookup", response_model=MetadataSearchResponse)
async def lookup_metadata(
    request: Request,
    imdb_id: ImdbId,
    _: User = Depends(require_jwt),
    db: AsyncSession = Depends(get_session),
) -> MetadataSearchResponse:
    """The work an IMDb id names, from the first listed movie source that knows it."""
    registry = _registry(request)
    cfg = await _config(db)
    ranked = [(s, fn) for s in lookup_sources(cfg, "movie", registry) if (fn := capability(s, "lookup_imdb"))]
    if not ranked:
        name = _preferred_id(cfg, "movie", registry)
        raise HTTPException(status_code=http_status.HTTP_400_BAD_REQUEST, detail=f"no {name} key configured")
    result, detail = await _first_hit(ranked, lambda fn: fn(cfg, imdb_id))
    if result is None:
        return MetadataSearchResponse(candidates=[], detail=detail)
    return MetadataSearchResponse(candidates=[_to_candidate(result)])


@router.get("/music/search", response_model=MetadataSearchResponse)
async def search_music(
    request: Request,
    query: str,
    artist: str | None = None,
    track_count: int | None = None,
    release_type: str | None = None,
    format: str | None = None,
    country: str | None = None,
    status: str | None = None,
    page: int = Query(default=1, ge=1, le=MAX_SEARCH_PAGE),
    _: User = Depends(require_jwt),
    db: AsyncSession = Depends(get_session),
) -> MetadataSearchResponse:
    cfg = await _maybe_config(db)
    source = search_source(cfg, "music", _registry(request))
    search = capability(source, "search_releases") if source is not None else None
    if source is None or search is None:
        raise HTTPException(status_code=http_status.HTTP_400_BAD_REQUEST, detail="no music source configured")

    def fetch(page: int) -> Any:
        return search(
            cfg,
            query,
            artist=artist,
            track_count=track_count,
            release_type=release_type,
            format=format,
            country=country,
            status=status,
            page=page,
        )

    return await _search_page(source, fetch, page)


def _music_release_details(request: Request) -> Callable[..., Awaitable[ProviderRecord]]:
    """The details call of the provider music releases are looked up by id in."""
    registry = _registry(request)
    for provider in for_kind("music"):
        source = registry.get(provider.id) if provider.detail_key else None
        fetch = capability(source, "details") if source is not None else None
        if fetch is not None:
            return fetch
    raise HTTPException(status_code=http_status.HTTP_400_BAD_REQUEST, detail="no music source configured")


@router.get("/music/{release_id}", response_model=MetadataReleaseDetail)
async def music_release_detail(
    release_id: MusicBrainzId,
    request: Request,
    _: User = Depends(require_jwt),
) -> MetadataReleaseDetail:
    fetch = _music_release_details(request)
    try:
        result = await fetch(None, "music", release_id)
    except MetaLookupError as exc:
        # An unknown MBID is a LookupMiss → 404; any other failure (timeout,
        # transport error, bad status, backing off) is an upstream outage → 502.
        if isinstance(exc, LookupMiss):
            raise HTTPException(status_code=http_status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        raise HTTPException(
            status_code=http_status.HTTP_502_BAD_GATEWAY, detail=f"musicbrainz unavailable: {exc}"
        ) from exc
    found = music_extension(result) or MusicExtension(kind="music")
    release, music = found.release, found.music
    tracks = [
        MetadataReleaseTrack(
            position=t.position, title=t.title, length_ms=t.length_ms, disc_number=t.disc_number, genres=t.genres
        )
        for t in (music.tracks if music else [])
    ]
    return MetadataReleaseDetail(
        release_id=release_id,
        title=result.title,
        artist=music.artist if music else None,
        year=result.year,
        poster_url=result.poster_url,
        catalog_number=release.catalog_number,
        barcode=release.barcode,
        country=release.country,
        format=release.format,
        status=release.status,
        disc_count=release.disc_count,
        track_count=release.track_count,
        tracks=tracks,
        genres=music.genres if music else [],
    )
