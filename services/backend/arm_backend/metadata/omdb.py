import re
from typing import Any, Literal

from arm_backend.config import settings
from arm_backend.external_http import ExternalHttp, LookupError, LookupMiss
from arm_backend.metadata import facts
from arm_backend.metadata.base import MetadataResult, first_str, object_body
from arm_backend.metadata.years import year_from, year_from_any
from arm_common.schemas import ExternalIds
from arm_common.schemas.job_metadata import IdentityFacts


# Our `kind` vocabulary ("movie"/"tv", shared with TMDb) isn't OMDb's own
# `type=` values (movie/series/episode — "tv" is invalid and 400s), so every
# call site maps through this before it hits the wire.
_OMDB_TYPE: dict[Literal["movie", "tv"], str] = {"movie": "movie", "tv": "series"}


def _base_url() -> str:
    return settings.ARM_OMDB_BASE_URL


def _poster_url(poster: Any) -> str | None:
    """The poster URL OMDb sent, or None when it is missing or "N/A" (not an http URL)."""
    if isinstance(poster, str) and poster.startswith("http"):
        return poster
    return None


_RUNTIME_MIN_RE = re.compile(r"(\d+)\s*min")
_RUNTIME_HOUR_RE = re.compile(r"(\d+)\s*h")


def omdb_runtime(runtime: Any) -> float | None:
    """OMDb's `Runtime` text in minutes: "164 min", "2 h 44 min"; None for "N/A" or no text."""
    if not isinstance(runtime, str):
        return None
    mins = _RUNTIME_MIN_RE.search(runtime)
    hours = _RUNTIME_HOUR_RE.search(runtime)
    total = (int(hours.group(1)) * 60 if hours else 0) + (int(mins.group(1)) if mins else 0)
    return float(total) if total > 0 else None


def omdb_facts(payload: dict[str, Any], kind: str) -> IdentityFacts:
    years = re.split(r"[–-]", str(payload.get("Year") or ""))
    votes = facts.count(None if payload.get("imdbVotes") == "N/A" else payload.get("imdbVotes"))
    rating, source = facts.rating(
        None if payload.get("imdbRating") == "N/A" else payload.get("imdbRating"), votes, "imdb"
    )
    return IdentityFacts(
        end_year=year_from_any(years[1]) if len(years) > 1 else None,
        overview=facts.text(payload.get("Plot")),
        rating=rating,
        rating_source=source,
        votes=votes if rating is not None else None,
        genres=facts.csv_list(payload.get("Genre")),
        creators=facts.csv_list(payload.get("Director") if kind == "movie" else payload.get("Writer")),
        cast=facts.csv_list(payload.get("Actors"))[: facts.CAST_LIMIT],
    )


class OMDBClient:
    """OMDB title search. Movie-only fallback for the v3.0 dispatcher.

    OMDB requires the api key as a query parameter. This is a public service
    with no bearer-token alternative, so we accept the leak risk: the shared
    handler never logs URLs or params, and the URL never lands in metadata_json.
    """

    def __init__(self, api_key: str, service: ExternalHttp) -> None:
        self._api_key = api_key
        self._service = service

    async def _get_json(self, params: dict[str, Any]) -> dict[str, Any]:
        """GET the OMDB endpoint through the shared handler and return the
        JSON object. `apikey` is injected here so callers only pass the
        query-specific params."""
        body = await self._service.get_json(_base_url(), params={"apikey": self._api_key, **params})
        return object_body(body, self._service.name)

    async def lookup_by_title(
        self,
        title: str,
        year: int | None = None,
        kind: Literal["movie", "tv"] = "movie",
    ) -> MetadataResult:
        params: dict[str, Any] = {"t": title, "type": _OMDB_TYPE[kind]}
        if year is not None:
            params["y"] = year

        body = await self._get_json(params)
        if body.get("Response") != "True":
            raise LookupMiss(f"omdb miss: {body.get('Error', 'unknown')}")

        title_val = body.get("Title")
        year_str = body.get("Year") or ""
        year_val = year_from(year_str)
        if not title_val:
            raise LookupError("omdb hit missing title")

        return MetadataResult(
            title=title_val,
            year=year_val,
            kind=kind,
            raw=body,
            external_ids=ExternalIds(imdb=first_str(body.get("imdbID"))),
            poster_url=_poster_url(body.get("Poster")),
            overview=first_str(body.get("Plot")),
            facts=omdb_facts(body, kind),
            provider_ref=first_str(body.get("imdbID")),
            runtime_minutes=omdb_runtime(body.get("Runtime")),
        )

    async def search_candidates(
        self,
        title: str,
        kind: Literal["movie", "tv"] = "movie",
        limit: int = 10,
    ) -> list[MetadataResult]:
        """Return up to `limit` candidates for an interactive search (OMDB `s=`).

        OMDB's `s=` returns at most 10 results per page; `limit` is applied
        client-side on top of that, so the effective cap is min(limit, 10).
        """
        body = await self._get_json({"s": title, "type": _OMDB_TYPE[kind]})
        if body.get("Response") != "True":
            return []  # "Movie not found!" etc. — a real empty result, not an error
        out: list[MetadataResult] = []
        for item in (body.get("Search") or [])[:limit]:
            title_val = item.get("Title")
            if not title_val:
                continue
            year_str = item.get("Year") or ""
            year_val = year_from(year_str)
            out.append(
                MetadataResult(
                    title=title_val,
                    year=year_val,
                    kind=kind,
                    raw=item,
                    external_ids=ExternalIds(imdb=first_str(item.get("imdbID"))),
                    poster_url=_poster_url(item.get("Poster")),
                    facts=omdb_facts(item, kind),
                    provider_ref=first_str(item.get("imdbID")),
                    runtime_minutes=omdb_runtime(item.get("Runtime")),
                )
            )
        return out

    async def lookup_by_imdb_id(self, imdb_id: str) -> MetadataResult:
        """Full details for a known IMDb id (OMDB `i=`)."""
        body = await self._get_json({"i": imdb_id})
        if body.get("Response") != "True":
            raise LookupMiss(f"omdb miss: {body.get('Error', 'unknown')}")
        title_val = body.get("Title")
        if not title_val:
            raise LookupError("omdb hit missing title")
        year_str = body.get("Year") or ""
        year_val = year_from(year_str)
        kind: Literal["movie", "tv"] = "tv" if body.get("Type") == "series" else "movie"
        return MetadataResult(
            title=title_val,
            year=year_val,
            kind=kind,
            raw=body,
            external_ids=ExternalIds(imdb=first_str(body.get("imdbID"))),
            poster_url=_poster_url(body.get("Poster")),
            overview=first_str(body.get("Plot")),
            facts=omdb_facts(body, kind),
            provider_ref=first_str(body.get("imdbID")),
            runtime_minutes=omdb_runtime(body.get("Runtime")),
        )
