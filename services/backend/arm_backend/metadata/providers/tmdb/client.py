import asyncio
from typing import Any, Literal, NamedTuple
from urllib.parse import quote

from arm_backend.metadata.providers.tmdb.settings import api_base_url
from arm_backend.external_http import ExternalHttp, LookupError, LookupMiss
from arm_backend.metadata import facts
from arm_backend.metadata.base import ProviderRecord, ProviderRef, country_codes, first_str, object_body, other_titles
from arm_backend.metadata.years import year_from, year_from_any
from arm_common.schemas import ExternalIds, present_ids
from arm_common.schemas.job_metadata import IdentityFacts
from arm_common.schemas.video_extension import VideoExtension


# TMDB serves posters from a CDN; `w500` (500px-wide) is the size used
# here and renders fine for thumbnail and detail-card use. Full hashed path is
# `{base}{poster_path}` where poster_path is the leading-slash fragment
# returned in the API payload.
TMDB_POSTER_BASE_URL = "https://image.tmdb.org/t/p/w500"


def _poster_url(poster_path: Any) -> str | None:
    """The poster URL for a TMDb `poster_path`, or None when it is not a leading-slash fragment."""
    if isinstance(poster_path, str) and poster_path.startswith("/"):
        return f"{TMDB_POSTER_BASE_URL}{poster_path}"
    return None


def tmdb_facts(payload: dict[str, Any], kind: str) -> IdentityFacts:
    is_tv = kind == "tv"
    status = str(payload.get("status") or "").lower()
    # A show's details carry every season's credits; a search row only the latest.
    credits = facts.as_dict(payload.get("aggregate_credits")) if is_tv else {}
    credits = credits or facts.as_dict(payload.get("credits"))
    cast = sorted(facts.dicts(credits.get("cast")), key=lambda c: facts.sort_key(c, "order"))
    votes = facts.count(payload.get("vote_count"))
    rating, source = facts.rating(payload.get("vote_average"), votes, "tmdb")
    if is_tv:
        creators = facts.names(payload.get("created_by"))
    else:
        creators = facts.names([c for c in facts.dicts(credits.get("crew")) if c.get("job") == "Director"])
    return IdentityFacts(
        end_year=year_from_any(payload.get("last_air_date")) if is_tv and status in facts.ENDED_STATUSES else None,
        rating=rating,
        rating_source=source,
        votes=votes if rating is not None else None,
        genres=facts.names(payload.get("genres")),
        creators=creators,
        cast=facts.names(cast)[: facts.CAST_LIMIT],
        episode_count=facts.count(payload.get("number_of_episodes")) if is_tv else None,
    )


class _TypedFields(NamedTuple):
    ids: ExternalIds
    poster_url: str | None
    overview: str | None
    ref: str | None
    titles: tuple[str, ...]
    extension: VideoExtension


def tmdb_runtime(payload: dict[str, Any], kind: Literal["movie", "tv"]) -> float | None:
    """A film's `runtime`, or a show's episode length: its first `episode_run_time`, else its last aired episode's."""
    if kind == "movie":
        return facts.minutes(payload.get("runtime"))
    episode = payload.get("episode_run_time")
    if isinstance(episode, list) and episode:
        return facts.minutes(episode[0])
    return facts.minutes(facts.as_dict(payload.get("last_episode_to_air")).get("runtime"))


def _tmdb_titles(payload: dict[str, Any], kind: Literal["movie", "tv"], title: str | None) -> tuple[str, ...]:
    """The original title and the `alternative_titles` of a TMDb record, without `title`."""
    original = payload.get("original_title" if kind == "movie" else "original_name")
    alternatives = facts.as_dict(payload.get("alternative_titles"))
    rows = facts.dicts(alternatives.get("titles" if kind == "movie" else "results"))
    return other_titles(title, original, *(row.get("title") for row in rows))


def _tmdb_countries(payload: dict[str, Any]) -> tuple[str, ...]:
    """A record's `origin_country` codes, then its `production_countries`."""
    origin = payload.get("origin_country")
    produced = facts.dicts(payload.get("production_countries"))
    return country_codes(*(origin if isinstance(origin, list) else []), *(c.get("iso_3166_1") for c in produced))


class TmdbClient:
    """TMDB v3 search via v4 bearer auth.

    The v4 bearer token authorizes v3 read endpoints, which keeps the API key
    out of query strings (and httpx DEBUG request logs).
    """

    def __init__(self, api_key: str, service: ExternalHttp) -> None:
        self._api_key = api_key
        self._service = service

    @property
    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._api_key}", "Accept": "application/json"}

    async def _get_results(self, endpoint: str, params: dict[str, Any]) -> list[dict[str, Any]]:
        """GET /search/{endpoint} through the shared handler and return the raw
        `results` list (shared by the top-hit and multi-candidate paths)."""
        body = await self._service.get_json(f"{api_base_url()}/search/{endpoint}", params=params, headers=self._headers)
        results: list[dict[str, Any]] = object_body(body, self._service.name).get("results") or []
        return results

    @staticmethod
    def _parse_one(top: dict[str, Any], kind: Literal["movie", "tv"]) -> ProviderRecord | None:
        """Map one TMDB result dict to a ProviderRecord, or None if it has no
        usable title. Movie/TV differ only in the title/date field names."""
        if kind == "movie":
            release = top.get("release_date") or ""
            title_val = top.get("title") or top.get("original_title") or ""
        else:
            release = top.get("first_air_date") or ""
            title_val = top.get("name") or top.get("original_name") or ""
        if not title_val:
            return None
        year_val = year_from(release)
        typed = TmdbClient._typed_fields(top, kind, top.get("external_ids"))
        return ProviderRecord(
            title=title_val,
            year=year_val,
            kind=kind,
            ids=typed.ids,
            poster_url=typed.poster_url,
            overview=typed.overview,
            titles=typed.titles,
            extension=typed.extension,
            ref=ProviderRef(raw=top, ref=typed.ref),
        )

    @staticmethod
    def _typed_fields(payload: dict[str, Any], kind: Literal["movie", "tv"], external: Any) -> _TypedFields:
        """The typed fields of a TMDb record: its ids (its own id, whether that
        names a movie or a show, plus the IMDb and TVDB ids of its `external_ids`
        body), its poster URL, its overview, its own id, its other titles (the original title first) and its video
        extension (facts, runtime and origin countries). Called after every step that replaces the payload's inputs
        to them."""
        ids = TmdbClient._id_map(external) if isinstance(external, dict) else {}
        tmdb = first_str(payload.get("id"))
        own_title = first_str(payload.get("title" if kind == "movie" else "name"))
        external_ids = present_ids(
            {"tmdb": tmdb, "tmdb_kind": kind if tmdb else None, "imdb": ids.get("imdb_id"), "tvdb": ids.get("tvdb_id")}
        )
        return _TypedFields(
            external_ids,
            _poster_url(payload.get("poster_path")),
            facts.text(payload.get("overview")),
            tmdb,
            _tmdb_titles(payload, kind, own_title),
            VideoExtension(
                kind="video",
                facts=tmdb_facts(payload, kind),
                runtime_minutes=tmdb_runtime(payload, kind),
                origin_countries=_tmdb_countries(payload),
            ),
        )

    async def search_movie_candidates(
        self, title: str, year: int | None = None, limit: int = 10, *, enrich: bool = True, page: int = 1
    ) -> list[ProviderRecord]:
        params: dict[str, Any] = {"query": title, "page": page}
        if year is not None:
            params["year"] = year
        return await self._search_candidates("movie", params, kind="movie", limit=limit, enrich=enrich)

    async def search_tv_candidates(
        self, title: str, limit: int = 10, *, enrich: bool = True, page: int = 1
    ) -> list[ProviderRecord]:
        return await self._search_candidates(
            "tv", {"query": title, "page": page}, kind="tv", limit=limit, enrich=enrich
        )

    async def _search_candidates(
        self,
        endpoint: str,
        params: dict[str, Any],
        *,
        kind: Literal["movie", "tv"],
        limit: int,
        enrich: bool = True,
    ) -> list[ProviderRecord]:
        results = await self._get_results(endpoint, params)
        out: list[ProviderRecord] = []
        for top in results[:limit]:
            parsed = self._parse_one(top, kind)
            if parsed is not None:
                out.append(parsed)
        if not enrich:
            return out
        # One detail call per candidate (external ids + credits appended); the call
        # carries the facts the match picker shows. A TV row takes the latest
        # season's `credits`, not `aggregate_credits`: a long-running show's
        # all-seasons credits run to megabytes, and a row shows two names.
        # The details endpoint fetches the full set. A failed call keeps the
        # search row with None ids; gather(return_exceptions=True) keeps one
        # failure from failing the batch.
        enrichable = [r for r in out if r.ref.raw.get("id") is not None]
        details = await asyncio.gather(
            *(self.fetch_detail(r.ref.raw["id"], kind, all_seasons=False) for r in enrichable),
            return_exceptions=True,
        )
        resolved = {id(r): d for r, d in zip(enrichable, details) if isinstance(d, dict)}
        for r in out:
            self._merge_detail(r, resolved.get(id(r), {}), kind)
        return out

    @staticmethod
    def _id_map(body: dict[str, Any]) -> dict[str, str]:
        """`{"imdb_id", "tvdb_id"}` from a TMDb `external_ids` body, known ones only."""
        out: dict[str, str] = {}
        imdb = body.get("imdb_id")
        if isinstance(imdb, str) and imdb:
            out["imdb_id"] = imdb
        tvdb = body.get("tvdb_id")
        if isinstance(tvdb, int) or (isinstance(tvdb, str) and tvdb):
            out["tvdb_id"] = str(tvdb)
        return out

    async def fetch_detail(
        self, tmdb_id: int | str, kind: Literal["movie", "tv"], *, all_seasons: bool = True
    ) -> dict[str, Any]:
        """`/{kind}/{id}` with external ids, alternative titles and credits appended in one call. A show's credits
        cover every season unless `all_seasons` is false. Raises LookupError/LookupTimeout."""
        credits = "aggregate_credits" if kind == "tv" and all_seasons else "credits"
        body = await self._service.get_json(
            f"{api_base_url()}/{kind}/{tmdb_id}",
            params={"append_to_response": f"external_ids,{credits},alternative_titles"},
            headers=self._headers,
        )
        return object_body(body, self._service.name)

    @staticmethod
    def _merge_detail(result: ProviderRecord, detail: dict[str, Any], kind: Literal["movie", "tv"]) -> None:
        result.ref.raw.update(detail)
        typed = TmdbClient._typed_fields(result.ref.raw, kind, detail.get("external_ids"))
        result.ids = typed.ids
        result.poster_url = typed.poster_url
        result.overview = typed.overview
        result.ref.ref = typed.ref
        result.titles = typed.titles
        result.extension = typed.extension

    async def detail_result(self, tmdb_id: int | str, kind: Literal["movie", "tv"]) -> ProviderRecord:
        """One title's full record as a ProviderRecord (details endpoint)."""
        body = await self.fetch_detail(tmdb_id, kind)
        result = self._parse_one(body, kind)
        if result is None:
            raise LookupError("tmdb detail missing title")
        return result

    async def get_external_id_map(self, tmdb_id: int | str, kind: Literal["movie", "tv"]) -> dict[str, str]:
        """A result's IMDb and TVDB ids via TMDb `external_ids`, as
        `{"imdb_id": ..., "tvdb_id": ...}` with only the known ones present.
        Empty on any failure; NEVER raises (it runs per candidate in the search
        fan-out and per identify hit, and one failure must fail neither)."""
        try:
            return await self._fetch_id_map(tmdb_id, kind)
        except LookupError:
            return {}

    async def _fetch_id_map(self, tmdb_id: int | str, kind: Literal["movie", "tv"]) -> dict[str, str]:
        body = await self._service.get_json(f"{api_base_url()}/{kind}/{tmdb_id}/external_ids", headers=self._headers)
        return self._id_map(object_body(body, self._service.name))

    async def external_ids(self, tmdb_id: int | str, kind: Literal["movie", "tv"]) -> ExternalIds:
        """The work's ids TMDb knows (IMDb, TVDB) with its own; raises the lookup's error on failure."""
        found = await self._fetch_id_map(tmdb_id, kind)
        return present_ids(
            {"imdb": found.get("imdb_id"), "tvdb": found.get("tvdb_id"), "tmdb": tmdb_id, "tmdb_kind": kind}
        )

    async def get_external_ids(self, tmdb_id: int | str, kind: Literal["movie", "tv"]) -> str | None:
        """The result's IMDb id only (kept for callers that need just that)."""
        return (await self.get_external_id_map(tmdb_id, kind)).get("imdb_id")

    @staticmethod
    def _with_imdb_id(parsed: ProviderRecord, imdb_id: str) -> ProviderRecord:
        """/find payloads carry no imdb_id; keep the one that was looked up."""
        parsed.ids.setdefault("imdb", imdb_id)
        return parsed

    async def find_by_imdb_id(self, imdb_id: str) -> ProviderRecord:
        """Resolve an imdb_id to a TMDB record via /find. Used by the
        provider-driven detail lookup when TMDb is the movie search provider."""
        body = await self._service.get_json(
            f"{api_base_url()}/find/{quote(imdb_id, safe='')}",
            params={"external_source": "imdb_id"},
            headers=self._headers,
        )
        data = object_body(body, self._service.name)
        if data.get("movie_results"):
            parsed = self._parse_one(data["movie_results"][0], "movie")
            if parsed is None:
                raise LookupError("tmdb find result missing title")
            return self._with_imdb_id(parsed, imdb_id)
        if data.get("tv_results"):
            parsed = self._parse_one(data["tv_results"][0], "tv")
            if parsed is None:
                raise LookupError("tmdb find result missing title")
            return self._with_imdb_id(parsed, imdb_id)
        raise LookupMiss(f"tmdb find no results for {imdb_id}")
