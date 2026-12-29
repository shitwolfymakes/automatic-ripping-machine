"""TVmaze title search. Keyless; TVmaze asks for at most 20
requests per 10 s, which a search box and identify stay well under.
Episode listing lives in `episodes.py` beside it."""

import logging
from typing import Any

from arm_backend.metadata.providers.tvmaze.settings import api_base_url
from arm_backend.external_http import ExternalHttp, LookupError
from arm_backend.metadata import facts
from arm_backend.metadata.base import ProviderRecord, ProviderRef, country_codes, first_str, http_url, other_titles
from arm_backend.metadata.years import year_from, year_from_any
from arm_common.schemas import ExternalIds, present_ids
from arm_common.schemas.job_metadata import IdentityFacts
from arm_common.schemas.video_extension import VideoExtension


logger = logging.getLogger(__name__)


def _externals_to_ids(raw_externals: Any) -> ExternalIds:
    """The IMDb and TVDB ids a TVmaze `externals` object carries."""
    externals: dict[str, Any] = raw_externals if isinstance(raw_externals, dict) else {}
    imdb = externals.get("imdb")
    tvdb = externals.get("thetvdb")
    return present_ids({"imdb": imdb if isinstance(imdb, str) else None, "tvdb": tvdb})


def _poster_of(raw_image: Any) -> str | None:
    """The show's poster URL (medium, else original), or None without an http URL."""
    image: dict[str, Any] = raw_image if isinstance(raw_image, dict) else {}
    return http_url(image.get("medium") or image.get("original"))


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
        rating=rating,
        rating_source=source,
        genres=genres,
        cast=facts.names([facts.as_dict(c.get("person")) for c in facts.dicts(embedded.get("cast"))])[
            : facts.CAST_LIMIT
        ],
        episode_count=len(episodes) if isinstance(episodes, list) else None,
    )


def _network_countries(show: dict[str, Any]) -> tuple[str, ...]:
    """The country codes of a show's network and web channel."""
    return country_codes(
        *(facts.as_dict(facts.as_dict(show.get(key)).get("country")).get("code") for key in ("network", "webChannel"))
    )


def show_to_result(show: Any) -> ProviderRecord | None:
    """One TVmaze show object → ProviderRecord, or None without a name.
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
    tvmaze_id = first_str(show.get("id"))
    external_ids = {**_externals_to_ids(show.get("externals")), **present_ids({"tvmaze": tvmaze_id})}
    return ProviderRecord(
        title=name,
        year=year,
        kind="tv",
        ids=external_ids,
        poster_url=_poster_of(show.get("image")),
        overview=facts.text(show.get("summary")),
        extension=VideoExtension(
            kind="video",
            facts=tvmaze_facts(show),
            runtime_minutes=facts.minutes(show.get("averageRuntime")) or facts.minutes(show.get("runtime")),
            origin_countries=_network_countries(show),
        ),
        ref=ProviderRef(raw=payload, ref=tvmaze_id),
    )


class TvmazeClient:
    def __init__(self, service: ExternalHttp) -> None:
        self._service = service

    async def _get(self, path: str, params: dict[str, Any]) -> Any:
        return await self._service.get_json(f"{api_base_url()}{path}", params=params, follow_redirects=True)

    async def search_candidates(self, title: str, limit: int = 10) -> list[ProviderRecord]:
        body = await self._get("/search/shows", {"q": title})
        if not isinstance(body, list):
            raise LookupError("tvmaze malformed response")
        out: list[ProviderRecord] = []
        for entry in body:
            result = show_to_result(entry.get("show") if isinstance(entry, dict) else None)
            if result is not None:
                out.append(result)
            if len(out) >= limit:
                break
        return out

    async def lookup_by_imdb_id(self, imdb_id: str) -> ProviderRecord:
        result = show_to_result(await self._get("/lookup/shows", {"imdb": imdb_id}))
        if result is None:
            raise LookupError("tvmaze lookup missing name")
        return result

    async def show_details(self, tvmaze_id: str) -> ProviderRecord:
        """One show with its cast and episode list embedded (details endpoint)."""
        result = show_to_result(await self._get(f"/shows/{tvmaze_id}", {"embed[]": ["cast", "episodes"]}))
        if result is None:
            raise LookupError("tvmaze show missing name")
        return result

    async def akas(self, tvmaze_id: str) -> tuple[str, ...]:
        """The alternative names of a show (`/shows/{id}/akas`). Empty on any provider error."""
        try:
            body = await self._get(f"/shows/{tvmaze_id}/akas", {})
        except LookupError as exc:
            logger.debug("tvmaze akas for %s failed: %s", tvmaze_id, exc)
            return ()
        return other_titles(None, *(row.get("name") for row in facts.dicts(body)))
