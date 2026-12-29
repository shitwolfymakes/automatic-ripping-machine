"""OMDb: keyed movie and TV search and details by IMDb id."""

from __future__ import annotations

from arm_common import Config
from arm_common.schemas import ImdbId

from arm_backend.external_http import ServicePolicy
from arm_backend.metadata.base import ProviderRecord
from arm_backend.metadata.providers.omdb.client import OmdbClient
from arm_backend.metadata.providers.omdb.key_check import check_key
from arm_backend.metadata.providers.omdb.settings import OmdbSettings
from arm_backend.metadata.providers.registry import ProviderSessions, ProviderSpec, Services, register
from arm_backend.metadata.sources import OnlineSourceBase, Kind

PROVIDER_ID = "omdb"


class OmdbSource(OnlineSourceBase):
    page_size: int | None = 10  # one OMDb `s=` page

    def _client(self, cfg: Config) -> OmdbClient:
        return OmdbClient(self._key(cfg), self._service)

    async def search_candidates(
        self, cfg: Config, kind: Kind, title: str, limit: int = 10, *, enrich: bool = True, page: int = 1
    ) -> list[ProviderRecord]:
        return await self._client(cfg).search_candidates(title, kind=kind, limit=limit, page=page)

    async def lookup_imdb(self, cfg: Config, imdb_id: str) -> ProviderRecord | None:
        return await self._client(cfg).lookup_by_imdb_id(imdb_id)

    async def details(self, cfg: Config, kind: Kind, provider_id: str) -> ProviderRecord:
        return await self._client(cfg).lookup_by_imdb_id(provider_id)


def _source(services: Services, sessions: ProviderSessions) -> OmdbSource:
    del sessions
    return OmdbSource(SPEC, services)


SPEC = register(
    ProviderSpec(
        id=PROVIDER_ID,
        label="OMDb",
        service=PROVIDER_ID,
        http_policy=ServicePolicy(min_interval_s=0.1),
        settings_model=OmdbSettings,
        requires_key="api_key",
        key_check=check_key,
        id_format=ImdbId,
        detail_url_template="https://www.imdb.com/title/{id}/",
        id_key="imdb",
        id_label="IMDb",
        kinds=frozenset({"movie", "tv"}),
        detail_key="imdb",
        settings_lists=frozenset({"movie_sources"}),
        # OMDb posters are IMDb's, served from Amazon's image hosts.
        image_hosts=frozenset({"m.media-amazon.com", "images-na.ssl-images-amazon.com", "ia.media-imdb.com"}),
        online_source=_source,
    )
)
