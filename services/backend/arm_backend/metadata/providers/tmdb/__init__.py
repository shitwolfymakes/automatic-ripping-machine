"""TMDb: keyed movie and TV search, details, external ids and episode lists."""

from __future__ import annotations

from arm_common import Config
from arm_common.schemas import ExternalIds, NumericId

from arm_backend.external_http import ServicePolicy
from arm_backend.metadata.providers.tmdb.episodes import TmdbEpisodeSource
from arm_backend.metadata.base import ProviderRecord
from arm_backend.metadata.providers.tmdb.key_check import check_key
from arm_backend.metadata.providers.registry import ProviderSessions, ProviderSpec, Services, http_handler, register
from arm_backend.metadata.providers.settings_model import key_value
from arm_backend.metadata.providers.tmdb.settings import TmdbSettings
from arm_backend.metadata.sources import OnlineSourceBase, Kind
from arm_backend.metadata.providers.tmdb.client import TmdbClient

PROVIDER_ID = "tmdb"


class TmdbSource(OnlineSourceBase):
    page_size: int | None = 20  # one TMDb result page

    def _client(self, cfg: Config) -> TmdbClient:
        return TmdbClient(self._key(cfg), self._service)

    async def search_candidates(
        self,
        cfg: Config,
        kind: Kind,
        title: str,
        limit: int = 10,
        *,
        enrich: bool = True,
        year: int | None = None,
        page: int = 1,
    ) -> list[ProviderRecord]:
        """`year` narrows a movie search (TMDb's `year=` filter); a TV search ignores it."""
        client = self._client(cfg)
        if kind == "tv":
            return await client.search_tv_candidates(title, limit=limit, enrich=enrich, page=page)
        return await client.search_movie_candidates(title, year, limit=limit, enrich=enrich, page=page)

    async def lookup_imdb(self, cfg: Config, imdb_id: str) -> ProviderRecord | None:
        return await self._client(cfg).find_by_imdb_id(imdb_id)

    async def details(self, cfg: Config, kind: Kind, provider_id: str) -> ProviderRecord:
        return await self._client(cfg).detail_result(provider_id, kind)

    async def external_ids(self, cfg: Config, kind: Kind, provider_id: str) -> ExternalIds:
        return await self._client(cfg).external_ids(provider_id, kind)


def _episodes(services: Services, cfg: Config, sessions: ProviderSessions) -> TmdbEpisodeSource:
    del sessions
    return TmdbEpisodeSource(http_handler(services, SPEC), key_value(cfg, SPEC))


def _source(services: Services, sessions: ProviderSessions) -> TmdbSource:
    del sessions
    return TmdbSource(SPEC, services)


SPEC = register(
    ProviderSpec(
        id=PROVIDER_ID,
        label="TMDb",
        service=PROVIDER_ID,
        http_policy=ServicePolicy(min_interval_s=0.05),
        settings_model=TmdbSettings,
        requires_key="api_key",
        key_check=check_key,
        id_format=NumericId,
        detail_url_template="https://www.themoviedb.org/{kind}/{id}",
        fillable=True,
        id_key="tmdb",
        aux_id_keys=("tmdb_kind",),
        id_kind_key="tmdb_kind",
        kinds=frozenset({"movie", "tv"}),
        detail_key="tmdb",
        settings_lists=frozenset({"movie_sources", "episode_sources"}),
        year_search_kinds=frozenset({"movie"}),
        states_full_runtime=True,
        fills_ids=True,
        image_hosts=frozenset({"image.tmdb.org"}),
        online_source=_source,
        episode_provider=_episodes,
    )
)
