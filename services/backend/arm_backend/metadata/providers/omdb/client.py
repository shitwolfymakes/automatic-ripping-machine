import re
from typing import Any, Literal

from arm_backend.metadata.providers.omdb.settings import api_base_url
from arm_backend.external_http import ExternalHttp, LookupError, LookupMiss
from arm_backend.metadata import facts
from arm_backend.metadata.base import ProviderRecord, ProviderRef, first_str, http_url, object_body
from arm_backend.metadata.years import year_from, year_from_any
from arm_common.schemas import present_ids
from arm_common.schemas.job_metadata import IdentityFacts
from arm_common.schemas.video_extension import VideoExtension


# Our `kind` vocabulary ("movie"/"tv", shared with TMDb) isn't OMDb's own
# `type=` values (movie/series/episode — "tv" is invalid and 400s), so every
# call site maps through this before it hits the wire.
_OMDB_TYPE: dict[Literal["movie", "tv"], str] = {"movie": "movie", "tv": "series"}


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
        rating=rating,
        rating_source=source,
        votes=votes if rating is not None else None,
        genres=facts.csv_list(payload.get("Genre")),
        creators=facts.csv_list(payload.get("Director") if kind == "movie" else payload.get("Writer")),
        cast=facts.csv_list(payload.get("Actors"))[: facts.CAST_LIMIT],
    )


def _video_extension(payload: dict[str, Any], kind: str) -> VideoExtension:
    return VideoExtension(
        kind="video", facts=omdb_facts(payload, kind), runtime_minutes=omdb_runtime(payload.get("Runtime"))
    )


class OmdbClient:
    """OMDB title search: a movie and TV source for identify and the metadata routes.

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
        body = await self._service.get_json(api_base_url(), params={"apikey": self._api_key, **params})
        return object_body(body, self._service.name)

    async def search_candidates(
        self,
        title: str,
        kind: Literal["movie", "tv"] = "movie",
        limit: int = 10,
        page: int = 1,
    ) -> list[ProviderRecord]:
        """Return up to `limit` candidates for an interactive search (OMDB `s=`).

        OMDB's `s=` returns at most 10 results per page (`page=` picks the page);
        `limit` is applied client-side on top of that, so the effective cap is
        min(limit, 10).
        """
        body = await self._get_json({"s": title, "type": _OMDB_TYPE[kind], "page": page})
        if body.get("Response") != "True":
            return []  # "Movie not found!" etc. — a real empty result, not an error
        out: list[ProviderRecord] = []
        for item in (body.get("Search") or [])[:limit]:
            title_val = item.get("Title")
            if not title_val:
                continue
            year_str = item.get("Year") or ""
            year_val = year_from(year_str)
            out.append(
                ProviderRecord(
                    title=title_val,
                    year=year_val,
                    kind=kind,
                    ids=present_ids({"imdb": first_str(item.get("imdbID"))}),
                    poster_url=http_url(item.get("Poster")),
                    overview=facts.text(item.get("Plot")),
                    extension=_video_extension(item, kind),
                    ref=ProviderRef(raw=item, ref=first_str(item.get("imdbID"))),
                )
            )
        return out

    async def lookup_by_imdb_id(self, imdb_id: str) -> ProviderRecord:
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
        return ProviderRecord(
            title=title_val,
            year=year_val,
            kind=kind,
            ids=present_ids({"imdb": first_str(body.get("imdbID"))}),
            poster_url=http_url(body.get("Poster")),
            overview=facts.text(body.get("Plot")),
            extension=_video_extension(body, kind),
            ref=ProviderRef(raw=body, ref=first_str(body.get("imdbID"))),
        )
