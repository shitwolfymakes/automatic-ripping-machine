"""Metadata search / lookup / music endpoints. Per-key validity checks live at
POST /api/config/keys/{name}/check (routers/config.py)."""

import logging
from collections.abc import Awaitable, Callable, Mapping
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi import status as http_status
from pydantic import TypeAdapter, ValidationError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from arm_backend.auth import require_jwt
from arm_backend.db import get_session
from arm_backend.identity.sources.registry import search_provider_setting
from arm_backend.external_http import LookupError as MetaLookupError
from arm_backend.external_http import LookupMiss, LookupTimeout
from arm_backend.metadata.base import MetadataResult
from arm_backend.metadata.details_cache import TtlCache
from arm_backend.metadata.facts import facts_for
from arm_backend.metadata.identity_payload import external_ids_of
from arm_backend.metadata.musicbrainz import MusicBrainzClient
from arm_backend.metadata.poster import extract_poster_url
from arm_backend.metadata.source_selection import (
    fingerprint_sources,
    known_source_ids,
    lookup_sources,
    online_source_ids,
    search_source,
)
from arm_backend.metadata.sources import MUSICBRAINZ_USER_AGENT, OnlineSource, capability
from arm_backend.constants import CONFIG_SINGLETON_ID
from arm_common import Config, ExternalService, User
from arm_common.schemas import (
    ImdbId,
    MetadataCandidate,
    MetadataReleaseDetail,
    MetadataReleaseTrack,
    MetadataSearchResponse,
    MusicBrainzId,
    NumericId,
)

logger = logging.getLogger("arm_backend.routers.metadata")

router = APIRouter(prefix="/api/metadata", tags=["metadata"])


# ---------------------------------------------------------------------------
# Search / lookup / music endpoints
# ---------------------------------------------------------------------------

SearchType = Literal["movie", "tv"]
SearchProvider = Literal["tmdb", "omdb", "tvmaze", "tvdb"]
# Deepest "Load more" page a client may ask for.
MAX_SEARCH_PAGE = 50


def _to_candidate(r: MetadataResult) -> MetadataCandidate:
    payload = r.payload or {}
    provider_id = payload.get("imdb_id") or payload.get("imdbID") or payload.get("id")
    rg = payload.get("release-group") or {}
    track_count = payload.get("track_count") or payload.get("track-count")
    return MetadataCandidate(
        title=r.title,
        year=r.year,
        kind=r.kind,
        poster_url=extract_poster_url(r),
        provider_id=str(provider_id) if provider_id is not None else None,
        release_type=(rg.get("primary-type") if isinstance(rg, dict) else None),
        format=payload.get("format"),
        country=payload.get("country"),
        status=payload.get("status"),
        track_count=int(track_count) if isinstance(track_count, int) else None,
        external_ids=external_ids_of(r),
        provider=r.provider,
        facts=facts_for(r.provider, r.kind, payload),
    )


def _page_response(source: OnlineSource, results: list[MetadataResult]) -> MetadataSearchResponse:
    """Candidates in provider order. `has_more` is true when the source pages and this page came back full."""
    for r in results:
        r.provider = source.id
    return MetadataSearchResponse(
        candidates=[_to_candidate(r) for r in results],
        has_more=source.page_size is not None and len(results) >= source.page_size,
    )


# Each provider's own id format: OMDb looks titles up by IMDb id, the rest by number.
_PROVIDER_ID: dict[str, TypeAdapter[str]] = {
    "omdb": TypeAdapter(ImdbId),
    "tmdb": TypeAdapter(NumericId),
    "tvmaze": TypeAdapter(NumericId),
    "tvdb": TypeAdapter(NumericId),
}


def _provider_id(provider: SearchProvider, raw: str) -> str:
    """`raw` in `provider`'s id format, normalised; a 422 naming `id` and the
    expected format otherwise, before any provider is called."""
    try:
        return _PROVIDER_ID[provider].validate_python(raw)
    except ValidationError as exc:
        reason = exc.errors()[0]["ctx"]["error"]
        raise HTTPException(
            status_code=http_status.HTTP_422_UNPROCESSABLE_CONTENT, detail=f"id: {provider} id {reason}"
        ) from exc


# (provider, type, id) -> details response; errors are never cached.
_details_cache: TtlCache[tuple[str, str, str], MetadataSearchResponse] = TtlCache()


def _registry(request: Request) -> Mapping[str, OnlineSource]:
    """The online-source registry, read off the dispatcher that owns it. These
    routes and the dispatcher must agree on enablement and order, so there is
    no second `app.state` copy for an app factory to forget to wire."""
    registry: Mapping[str, OnlineSource] = request.app.state.dispatcher.sources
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
    one, else the first listed source, else tmdb."""
    chosen = search_provider_setting(cfg, media_type)
    if chosen in known_source_ids(media_type, registry):
        return str(chosen)
    return next(iter(online_source_ids(cfg, media_type)), "tmdb")


_Ranked = list[tuple[OnlineSource, Callable[..., Any]]]


async def _first_hit(
    ranked: _Ranked, call: Callable[[Callable[..., Any]], Awaitable[MetadataResult | None]]
) -> tuple[MetadataResult | None, str]:
    """Walk `ranked` until a source answers, catching PER SOURCE.

    Every client raises LookupError on a miss, so one try/except around the
    whole walk ends it at the first source's miss and never reaches the rest
    of the operator's ranked list — the automatic walk avoids that the same
    way, in `dispatcher._call`. Returns the hit (provider stamped) and the
    detail to report: the last source's failure, else "no match"."""
    detail = "no match"
    for source, fn in ranked:
        try:
            result = await call(fn)
        except (MetaLookupError, LookupTimeout) as exc:
            detail = str(exc)
            continue
        if result is not None:
            result.provider = source.id
            return result, detail
    return None, detail


@router.get("/search", response_model=MetadataSearchResponse)
async def search_metadata(
    request: Request,
    title: str,
    type: SearchType = "movie",
    provider: SearchProvider | None = None,
    page: int = Query(default=1, ge=1, le=MAX_SEARCH_PAGE),
    _: User = Depends(require_jwt),
    db: AsyncSession = Depends(get_session),
) -> MetadataSearchResponse:
    cfg = await _config(db)
    registry = _registry(request)
    if provider is not None:
        source = registry.get(provider)
        if source is not None and type not in source.media_types:
            raise HTTPException(
                status_code=http_status.HTTP_400_BAD_REQUEST, detail=f"{provider} does not search {type}"
            )
        if source is None or source.configured(cfg) is not None:
            raise HTTPException(status_code=http_status.HTTP_400_BAD_REQUEST, detail=f"no {provider} key configured")
    else:
        source = search_source(cfg, type, registry)
        if source is None:
            name = _preferred_id(cfg, type, registry)
            raise HTTPException(status_code=http_status.HTTP_400_BAD_REQUEST, detail=f"no {name} key configured")
    search = capability(source, "search_candidates")
    if search is None:
        raise HTTPException(status_code=http_status.HTTP_400_BAD_REQUEST, detail=f"{source.id} cannot search titles")
    return await _search_page(source, _title_page(source, search, cfg, type, title), page)


_Fetch = Callable[[int], Awaitable[list[MetadataResult]]]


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
    provider: SearchProvider,
    raw_id: str = Query(alias="id"),
    type: SearchType = "movie",
    _: User = Depends(require_jwt),
    db: AsyncSession = Depends(get_session),
) -> MetadataSearchResponse:
    """One title's full record for the match picker's detail pane. `id` is
    the provider's own id (TMDb id, IMDb id for OMDb, TVmaze id, TVDB id)."""
    provider_id = _provider_id(provider, raw_id)
    cfg = await _config(db)
    source = _registry(request).get(provider)
    if source is None or type not in source.media_types:
        raise HTTPException(status_code=http_status.HTTP_400_BAD_REQUEST, detail=f"{provider} has no {type} details")
    if source.configured(cfg) is not None:
        return MetadataSearchResponse(candidates=[], detail=f"no {provider} key configured")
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
    result.provider = source.id
    response = MetadataSearchResponse(candidates=[_to_candidate(result)])
    _details_cache.put(key, response)
    return response


@router.get("/lookup", response_model=MetadataSearchResponse)
async def lookup_metadata(
    request: Request,
    imdb_id: ImdbId | None = None,
    crc64: str | None = None,
    _: User = Depends(require_jwt),
    db: AsyncSession = Depends(get_session),
) -> MetadataSearchResponse:
    if (imdb_id is None) == (crc64 is None):
        raise HTTPException(
            status_code=http_status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="exactly one of imdb_id or crc64 is required",
        )
    registry = _registry(request)
    if imdb_id is not None:
        cfg = await _config(db)
        ranked = [(s, fn) for s in lookup_sources(cfg, "movie", registry) if (fn := capability(s, "lookup_imdb"))]
        if not ranked:
            name = _preferred_id(cfg, "movie", registry)
            raise HTTPException(status_code=http_status.HTTP_400_BAD_REQUEST, detail=f"no {name} key configured")
        result, detail = await _first_hit(ranked, lambda fn: fn(cfg, imdb_id))
    else:
        # The community DB needs no key or Config; a missing Config row
        # must not block it (today's behaviour), so read the row nullable.
        fp_cfg = await _maybe_config(db)
        fp_ranked = [
            (s, fn) for s in fingerprint_sources(fp_cfg, registry) if (fn := capability(s, "lookup_fingerprint"))
        ]
        result, detail = await _first_hit(fp_ranked, lambda fn: fn(fp_cfg, "crc64", crc64))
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


@router.get("/music/{release_id}", response_model=MetadataReleaseDetail)
async def music_release_detail(
    release_id: MusicBrainzId,
    request: Request,
    _: User = Depends(require_jwt),
) -> MetadataReleaseDetail:
    service = request.app.state.external_http[ExternalService.MUSICBRAINZ]
    try:
        result = await MusicBrainzClient(MUSICBRAINZ_USER_AGENT, service).get_release(release_id)
    except MetaLookupError as exc:
        # An unknown MBID is a LookupMiss → 404; any other failure (timeout,
        # transport error, bad status, backing off) is an upstream outage → 502.
        if isinstance(exc, LookupMiss):
            raise HTTPException(status_code=http_status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        raise HTTPException(
            status_code=http_status.HTTP_502_BAD_GATEWAY, detail=f"musicbrainz unavailable: {exc}"
        ) from exc
    payload = result.payload or {}
    raw_tracks = payload.get("tracks") or []
    tracks = [
        MetadataReleaseTrack(
            position=t.get("position"),
            title=t.get("title") or "",
            length_ms=t.get("length_ms"),
            disc_number=t.get("disc_number"),
            genres=t.get("genres") or [],
        )
        for t in raw_tracks
    ]
    return MetadataReleaseDetail(
        release_id=release_id,
        title=result.title,
        artist=payload.get("artist"),
        year=result.year,
        poster_url=extract_poster_url(result),
        catalog_number=payload.get("catalog_number"),
        barcode=payload.get("barcode"),
        country=payload.get("country"),
        format=payload.get("format"),
        status=payload.get("status"),
        disc_count=payload.get("disc_count"),
        track_count=payload.get("track_count"),
        tracks=tracks,
        genres=payload.get("genre_votes") or [],
    )
