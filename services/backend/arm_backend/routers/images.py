"""Image proxy with disk-backed caching."""

from __future__ import annotations

import logging
import time
from urllib.parse import parse_qs, urlencode, urlparse, urlunparse

import httpx
from fastapi import APIRouter, Depends, Query
from fastapi.responses import JSONResponse, Response

from arm_backend import image_cache
from arm_backend.auth import require_jwt, require_writer
from arm_backend.config import settings
from arm_backend.metadata.poster import COVERART_GROUP_FRONT_URL_TEMPLATE
from arm_common import User

logger = logging.getLogger("arm_backend.routers.images")

_NEGATIVE_CACHE: dict[str, float] = {}
_NEGATIVE_TTL_SECONDS = 3600
# The proxy is unauthenticated, so the negative cache must stay bounded: one
# entry per distinct failing URL would otherwise grow for the process lifetime.
_NEGATIVE_CACHE_MAX_ENTRIES = 1024
_MAX_FETCH_BYTES = 2 * 1024 * 1024  # 2 MB — matches the cache cap; the default cap, and always the proxy's

router = APIRouter(prefix="/api", tags=["images"])

# The image types the proxy serves, keyed by the signature their bytes open
# with. Upstream Content-Type headers are not trusted: a missing or generic
# header, or an HTML error page labelled as an image, must not reach a client
# (or the transcoder's ffmpeg) as a picture.
_IMAGE_SIGNATURES = (
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"GIF87a", "image/gif"),
    (b"GIF89a", "image/gif"),
)


def _sniff_image_type(content: bytes) -> str | None:
    """The image type `content`'s leading bytes name, or None when it is not a served image type."""
    for signature, media_type in _IMAGE_SIGNATURES:
        if content.startswith(signature):
            return media_type
    # WebP is a RIFF container: "RIFF", a 4-byte size, then "WEBP".
    if content[:4] == b"RIFF" and content[8:12] == b"WEBP":
        return "image/webp"
    return None


_ALLOWED_IMAGE_HOSTS = {
    "m.media-amazon.com",
    "image.tmdb.org",
    "images-na.ssl-images-amazon.com",
    "coverartarchive.org",
    "ia.media-imdb.com",
    "static.tvmaze.com",  # TVmaze posters (checked 2026-10-16: direct 200, no redirect)
    "artworks.thetvdb.com",  # TVDB posters (checked 2026-10-16: direct 200, no redirect)
}

# Suffix-matched hosts: a request/redirect host is allowed when it equals the
# entry or ends with ".<entry>". Cover Art Archive 307s to archive.org, which
# 302s to a per-request data-node subdomain (e.g. dn710304.ca.archive.org), so
# the final host can't be exact-listed — match the apex + any subdomain.
_ALLOWED_IMAGE_HOST_SUFFIXES = {
    "archive.org",
}

# Cap redirect hops so a redirect loop can't hang or recurse.
_MAX_REDIRECTS = 5


def _allowed_image_hosts() -> frozenset[str]:
    """Built-in allowlist plus any operator-added ARM_EXTRA_IMAGE_HOSTS.

    Additive only — extras never remove a built-in (SSRF guard property)."""
    return frozenset(_ALLOWED_IMAGE_HOSTS) | frozenset(settings.ARM_EXTRA_IMAGE_HOSTS)


def _host_allowed(hostname: str | None) -> bool:
    """True if the host is exact-allowlisted or a subdomain of a suffix entry.

    The SSRF boundary: applied to the initial URL AND re-checked on every
    redirect hop, so a redirect can never escape to a non-allowlisted host."""
    if not hostname:
        return False
    if hostname in _allowed_image_hosts():
        return True
    return any(hostname == suffix or hostname.endswith(f".{suffix}") for suffix in _ALLOWED_IMAGE_HOST_SUFFIXES)


def _negative_cache_put(url: str, now: float) -> None:
    """Record a failed fetch, dropping expired entries and capping the size.

    Every entry gets the same TTL and re-inserts move to the end, so dict order
    is expiry order: expired entries sit at the front, and the front is also the
    oldest entry to evict when the cap is hit."""
    _NEGATIVE_CACHE.pop(url, None)
    while _NEGATIVE_CACHE:
        oldest = next(iter(_NEGATIVE_CACHE))
        if _NEGATIVE_CACHE[oldest] > now and len(_NEGATIVE_CACHE) < _NEGATIVE_CACHE_MAX_ENTRIES:
            break
        del _NEGATIVE_CACHE[oldest]
    _NEGATIVE_CACHE[url] = now + _NEGATIVE_TTL_SECONDS


def _not_found(detail: str) -> Response:
    """Return a cacheable 404 so the browser stops re-requesting missing images."""
    return JSONResponse(
        {"detail": detail},
        status_code=404,
        headers={"Cache-Control": "public, max-age=3600"},
    )


def _split_fallback_group(url: str) -> tuple[str, str | None]:
    """Pull the optional `fallback_group` param out of a CAA cover URL.

    The backend appends `?fallback_group={rg}` to per-release cover URLs so the
    proxy can fall back to the album's release-group cover on a release-level
    404 (the canonical Picard model). Return (url_without_fallback_group,
    release_group_id_or_None). The stripped URL is what we actually fetch and
    cache-key on, keeping the upstream request and cache clean."""
    parsed = urlparse(url)
    qs = parse_qs(parsed.query, keep_blank_values=True)
    fallback_values = qs.pop("fallback_group", None)
    fallback_group = fallback_values[0] if fallback_values else None
    clean_query = urlencode(qs, doseq=True)
    clean_url = urlunparse(parsed._replace(query=clean_query))
    return clean_url, (fallback_group or None)


class ImageUnavailable(Exception):
    """An image the guarded fetch could not provide; `detail` says why."""

    def __init__(self, detail: str) -> None:
        super().__init__(detail)
        self.detail = detail


class ImageTooLarge(ImageUnavailable):
    """An image over the fetch's size cap; a smaller variant of it may still fit."""

    def __init__(self) -> None:
        super().__init__("Image too large")


class _NotAnImage(Exception):
    """Raised by _fetch_image when the body is not a served image type."""


def _next_hop(fetch_url: str, resp: httpx.Response) -> str | None:
    """The next URL to fetch for a redirect response, or None when it must not be followed."""
    location = resp.headers.get("location")
    if not location:
        return None
    # Resolve relative redirects against the current URL, then
    # re-validate the destination host (SSRF guard per hop).
    next_url = str(httpx.URL(fetch_url).join(location))
    nxt = urlparse(next_url)
    if nxt.scheme not in ("http", "https") or not _host_allowed(nxt.hostname):
        return None
    return next_url


def _check_size(size: int, max_bytes: int | None) -> None:
    """Raise ImageTooLarge when `size` bytes exceed `max_bytes`; None is no cap."""
    if max_bytes is not None and size > max_bytes:
        raise ImageTooLarge


async def _read_capped_body(resp: httpx.Response, max_bytes: int | None) -> bytes:
    """Read the response body, raising ImageTooLarge once it exceeds `max_bytes`."""
    chunks: list[bytes] = []
    total = 0
    async for chunk in resp.aiter_bytes():
        total += len(chunk)
        _check_size(total, max_bytes)
        chunks.append(chunk)
    return b"".join(chunks)


async def _fetch_image(client: httpx.AsyncClient, start_url: str, max_bytes: int | None) -> tuple[bytes, str] | None:
    """Fetch one image, following CAA redirects manually with a per-hop SSRF guard.

    Returns (content, content type read from the body) on success, or None when
    the chain terminates in a 404 (CAA returns 404 for entities with no art) or
    exhausts the redirect budget — both let the caller try a fallback. Raises
    httpx.HTTPError for transport/other-status failures, ImageTooLarge when
    the body exceeds `max_bytes` and _NotAnImage when the body is not an image."""
    fetch_url = start_url
    for _ in range(_MAX_REDIRECTS + 1):
        async with client.stream("GET", fetch_url) as resp:
            if resp.is_redirect:
                next_url = _next_hop(fetch_url, resp)
                if next_url is None:
                    return None
                fetch_url = next_url
                continue
            # A 404 means "no art for this entity" — surface as None so the
            # caller can try the release-group fallback (other statuses raise).
            if resp.status_code == 404:
                return None
            resp.raise_for_status()
            content = await _read_capped_body(resp, max_bytes)
            media_type = _sniff_image_type(content)
            if media_type is None:
                raise _NotAnImage
            return content, media_type
    # Exhausted the hop budget without reaching a terminal response.
    return None


def _image_response(content: bytes, media_type: str) -> Response:
    """The 200 image response, cacheable by the browser for a week."""
    return Response(content=content, media_type=media_type, headers={"Cache-Control": "public, max-age=604800"})


def _cached_image(safe_url: str) -> tuple[bytes, str] | None:
    """The cached (content, content type read from the body) for a hit, or None
    on a miss, an unreadable cache or a cached body that is not an image."""
    # The cache is an optimization, never a hard dependency: a broken or
    # unwritable cache dir must degrade to a live fetch, not fail the request.
    try:
        cached = image_cache.retrieve(safe_url)
    except OSError:
        logger.warning("image cache read failed; serving uncached", exc_info=True)
        cached = None
    if cached is None:
        return None
    content, _ = cached
    media_type = _sniff_image_type(content)
    if media_type is None:
        return None
    return content, media_type


def _group_cover_url(release_url: str, fallback_group: str) -> str:
    """The release-group cover in the same size variant as `release_url`: a
    `front-N` thumbnail, or `front` for the original; `front-250` when it names
    neither."""
    group_url = COVERART_GROUP_FRONT_URL_TEMPLATE.format(mbid=fallback_group)
    size = urlparse(release_url).path.rsplit("/", 1)[-1]
    if size == "front" or size.startswith("front-"):
        group_url = f"{group_url.rsplit('/', 1)[0]}/{size}"
    return group_url


async def _fetch_with_fallback(
    client: httpx.AsyncClient, safe_url: str, fallback_group: str | None, max_bytes: int | None
) -> tuple[bytes, str] | None:
    """Fetch the image, falling back to the release-group cover when the release has none."""
    fetched = await _fetch_image(client, safe_url, max_bytes)
    # On a release-level 404, fall back to the album's release-group
    # cover (Picard model) — re-validating the constructed host.
    if fetched is None and fallback_group:
        group_url = _group_cover_url(safe_url, fallback_group)
        gp = urlparse(group_url)
        if gp.scheme in ("http", "https") and _host_allowed(gp.hostname):
            fetched = await _fetch_image(client, group_url, max_bytes)
    return fetched


def _store_quietly(safe_url: str, content: bytes, safe_type: str) -> None:
    """Write the image to the cache, degrading to uncached serving if the write fails."""
    try:
        image_cache.store(safe_url, content, safe_type)
    except OSError:
        logger.warning("image cache write failed; serving uncached", exc_info=True)


def _too_large_key(safe_url: str, max_bytes: int | None) -> str:
    """The negative-cache key for `safe_url` found over `max_bytes`. Each cap
    has its own, so a fetch allowed more is not refused by a smaller cap's
    failure; it can't collide with a plain key, which starts with the scheme."""
    return f"{max_bytes}>{safe_url}"


def _raise_if_negatively_cached(safe_url: str, max_bytes: int | None, now: float) -> None:
    """Raise what a recent failed fetch of `safe_url` raised: `ImageTooLarge`
    when it was too large for this same cap, so a caller can still try a
    smaller variant; `ImageUnavailable` for any other failure."""
    if _NEGATIVE_CACHE.get(_too_large_key(safe_url, max_bytes), 0.0) > now:
        raise ImageTooLarge
    if _NEGATIVE_CACHE.get(safe_url, 0.0) > now:
        raise ImageUnavailable("Image unavailable")


async def fetch_allowed_image(url: str, max_bytes: int | None = _MAX_FETCH_BYTES) -> tuple[bytes, str]:
    """Fetch an external image through the allowlist, size cap, cache and
    negative cache, with the Cover Art Archive release-group fallback.

    `max_bytes` is the size cap (None for none): an image over it, fetched or
    cached, raises `ImageTooLarge`. Returns (content, content type); raises
    `ImageUnavailable` with the reason when the URL is refused or the image
    cannot be had. The one fetch path for both the UI proxy and the
    transcoder's cover art.
    """
    safe_url, fallback_group = _split_fallback_group(url)
    parsed = urlparse(safe_url)
    if parsed.scheme not in ("http", "https"):
        raise ImageUnavailable("Only HTTP(S) URLs are allowed")
    if not _host_allowed(parsed.hostname):
        raise ImageUnavailable("Image host not allowed")

    cached = _cached_image(safe_url)
    if cached is not None:
        _check_size(len(cached[0]), max_bytes)
        return cached

    now = time.time()
    _raise_if_negatively_cached(safe_url, max_bytes, now)

    try:
        # Redirects are followed MANUALLY so every hop's host is re-validated
        # against the allowlist (no SSRF via redirect) — Cover Art Archive 307s
        # to archive.org then 302s to a per-request data-node subdomain.
        async with httpx.AsyncClient(timeout=10.0, follow_redirects=False) as client:
            fetched = await _fetch_with_fallback(client, safe_url, fallback_group, max_bytes)
    except ImageTooLarge:
        _negative_cache_put(_too_large_key(safe_url, max_bytes), now)
        raise
    except _NotAnImage:
        _negative_cache_put(safe_url, now)
        raise ImageUnavailable("Upstream body is not an image") from None
    except httpx.HTTPError:
        _negative_cache_put(safe_url, now)
        raise ImageUnavailable("Failed to fetch image") from None

    if fetched is None:
        _negative_cache_put(safe_url, now)
        raise ImageUnavailable("Image unavailable")

    content, safe_type = fetched
    _store_quietly(safe_url, content, safe_type)
    _NEGATIVE_CACHE.pop(safe_url, None)
    return content, safe_type


# Intentionally unauthenticated: hit via <img src> (no bearer header possible).
# The host allowlist + size cap + scheme guard are the security boundary.
@router.get("/images/proxy")
async def proxy_image(url: str = Query(..., description="Image URL to proxy")) -> Response:
    """Proxy and cache external images to avoid browser ORB/CORS issues."""
    try:
        content, media_type = await fetch_allowed_image(url)
    except ImageUnavailable as e:
        return _not_found(e.detail)
    return _image_response(content, media_type)


@router.get("/images/cache")
async def image_cache_stats(_: User = Depends(require_jwt)) -> dict[str, object]:
    """Image-cache statistics (count, size)."""
    return image_cache.stats()


@router.post("/images/cache/clear")
async def image_cache_clear(_: User = Depends(require_writer)) -> dict[str, object]:
    """Clear the image cache. Returns {success, cleared, freed_bytes}."""
    return image_cache.clear()
