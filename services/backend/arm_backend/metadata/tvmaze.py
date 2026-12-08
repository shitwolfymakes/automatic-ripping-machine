"""TVmaze title search. Keyless; TVmaze asks for at most 20
requests per 10 s, which a search box and identify stay well under.
Episode listing lives in identity/episodes/providers/tvmaze.py."""

import re
from difflib import SequenceMatcher
from typing import Any

from arm_backend.config import settings
from arm_backend.external_http import ExternalHttp, LookupError
from arm_backend.metadata import facts
from arm_backend.metadata.base import MetadataResult, first_str
from arm_backend.metadata.years import year_from, year_from_any
from arm_common.schemas import ExternalIds
from arm_common.schemas.job_metadata import IdentityFacts


def _base_url() -> str:
    return settings.ARM_TVMAZE_BASE_URL


def _normalise(text: str) -> str:
    return " ".join(re.sub(r"[^\w]+", " ", text.casefold()).replace("_", " ").split())


def title_is_close(query: str, name: str) -> bool:
    """True when `name` is a credible answer to `query`: equal after
    normalisation, one contains the other as whole words, or the two are
    at least 75% similar (difflib). Used by the automatic identify path
    only; the search box shows every candidate and lets the operator pick."""
    q, n = _normalise(query), _normalise(name)
    if not q or not n:
        return False
    if q == n:
        return True
    qw, nw = set(q.split()), set(n.split())
    if qw <= nw or nw <= qw:
        return True
    return SequenceMatcher(None, q, n).ratio() >= 0.75


def _externals_to_ids(raw_externals: Any) -> ExternalIds:
    """The IMDb and TVDB ids a TVmaze `externals` object carries."""
    externals: dict[str, Any] = raw_externals if isinstance(raw_externals, dict) else {}
    imdb = externals.get("imdb")
    tvdb = externals.get("thetvdb")
    return ExternalIds(
        imdb=imdb if isinstance(imdb, str) and imdb else None,
        tvdb=str(tvdb) if isinstance(tvdb, int) or (isinstance(tvdb, str) and tvdb) else None,
    )


def _poster_of(raw_image: Any) -> str | None:
    """The show's poster URL (medium, else original), or None without an http URL."""
    image: dict[str, Any] = raw_image if isinstance(raw_image, dict) else {}
    poster = image.get("medium") or image.get("original")
    if isinstance(poster, str) and poster.startswith("http"):
        return poster
    return None


def tvmaze_facts(payload: dict[str, Any]) -> IdentityFacts:
    embedded = facts.as_dict(payload.get("_embedded"))
    rating, source = facts.rating(facts.as_dict(payload.get("rating")).get("average"), None, "tvmaze")
    genres = (
        [g for g in payload.get("genres") or [] if isinstance(g, str)]
        if isinstance(payload.get("genres"), list)
        else []
    )
    episodes = embedded.get("episodes")
    return IdentityFacts(
        end_year=year_from_any(payload.get("ended")),
        overview=facts.text(payload.get("summary")),
        rating=rating,
        rating_source=source,
        genres=genres,
        cast=facts.names([facts.as_dict(c.get("person")) for c in facts.dicts(embedded.get("cast"))])[
            : facts.CAST_LIMIT
        ],
        episode_count=len(episodes) if isinstance(episodes, list) else None,
    )


def show_to_result(show: Any) -> MetadataResult | None:
    """One TVmaze show object → MetadataResult, or None without a name.
    The ids go to `external_ids` and the poster to `poster_url`; the raw
    object is kept as the payload."""
    if not isinstance(show, dict):
        return None
    name = show.get("name")
    if not isinstance(name, str) or not name:
        return None
    premiered = show.get("premiered") or ""
    year = year_from(premiered) if isinstance(premiered, str) else None
    payload: dict[str, Any] = dict(show)
    external_ids = _externals_to_ids(show.get("externals"))
    external_ids.tvmaze = first_str(show.get("id"))
    return MetadataResult(
        title=name,
        year=year,
        kind="tv",
        raw=payload,
        external_ids=external_ids,
        poster_url=_poster_of(show.get("image")),
        overview=facts.text(show.get("summary")),
        facts=tvmaze_facts(show),
        provider_ref=external_ids.tvmaze,
        runtime_minutes=facts.minutes(show.get("averageRuntime")) or facts.minutes(show.get("runtime")),
    )


class TVMazeClient:
    def __init__(self, service: ExternalHttp) -> None:
        self._service = service

    async def _get(self, path: str, params: dict[str, Any]) -> Any:
        return await self._service.get_json(f"{_base_url()}{path}", params=params, follow_redirects=True)

    async def search_show(self, title: str) -> MetadataResult:
        result = show_to_result(await self._get("/singlesearch/shows", {"q": title}))
        if result is None:
            raise LookupError("tvmaze hit missing name")
        if not title_is_close(title, result.title):
            raise LookupError(f"tvmaze best match {result.title!r} is not close to {title!r}")
        return result

    async def search_candidates(self, title: str, limit: int = 10) -> list[MetadataResult]:
        body = await self._get("/search/shows", {"q": title})
        if not isinstance(body, list):
            raise LookupError("tvmaze malformed response")
        out: list[MetadataResult] = []
        for entry in body:
            result = show_to_result(entry.get("show") if isinstance(entry, dict) else None)
            if result is not None:
                out.append(result)
            if len(out) >= limit:
                break
        return out

    async def lookup_by_imdb_id(self, imdb_id: str) -> MetadataResult:
        result = show_to_result(await self._get("/lookup/shows", {"imdb": imdb_id}))
        if result is None:
            raise LookupError("tvmaze lookup missing name")
        return result

    async def show_details(self, tvmaze_id: str) -> MetadataResult:
        """One show with its cast and episode list embedded (details endpoint)."""
        result = show_to_result(await self._get(f"/shows/{tvmaze_id}", {"embed[]": ["cast", "episodes"]}))
        if result is None:
            raise LookupError("tvmaze show missing name")
        return result
