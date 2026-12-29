"""TVmaze: keyless TV search, details, akas and episode lists."""

from __future__ import annotations

from arm_common import Config
from arm_common.schemas import NumericId

from arm_backend.external_http import ServicePolicy
from arm_backend.metadata.providers.tvmaze.episodes import TvmazeEpisodeSource
from arm_backend.metadata.base import ProviderRecord
from arm_backend.metadata.providers.registry import ProviderSessions, ProviderSpec, Services, http_handler, register
from arm_backend.metadata.providers.tvmaze.settings import TvmazeSettings
from arm_backend.metadata.sources import OnlineSourceBase, Kind
from arm_backend.metadata.providers.tvmaze.client import TvmazeClient

PROVIDER_ID = "tvmaze"


class TvmazeSource(OnlineSourceBase):
    """TVmaze: keyless TV title search, candidates and IMDb lookup."""

    async def search_candidates(
        self, cfg: Config | None, kind: Kind, title: str, limit: int = 10, *, enrich: bool = True
    ) -> list[ProviderRecord]:
        if kind != "tv":
            return []
        return await TvmazeClient(self._service).search_candidates(title, limit=limit)

    async def lookup_imdb(self, cfg: Config | None, imdb_id: str) -> ProviderRecord | None:
        return await TvmazeClient(self._service).lookup_by_imdb_id(imdb_id)

    async def details(self, cfg: Config | None, kind: Kind, provider_id: str) -> ProviderRecord:
        return await TvmazeClient(self._service).show_details(provider_id)

    async def akas(self, cfg: Config | None, provider_id: str) -> tuple[str, ...]:
        return await TvmazeClient(self._service).akas(provider_id)


def _source(services: Services, sessions: ProviderSessions) -> TvmazeSource:
    del sessions
    return TvmazeSource(SPEC, services)


def _episodes(services: Services, cfg: Config, sessions: ProviderSessions) -> TvmazeEpisodeSource:
    del cfg, sessions
    return TvmazeEpisodeSource(http_handler(services, SPEC))


SPEC = register(
    ProviderSpec(
        id=PROVIDER_ID,
        label="TVmaze",
        service=PROVIDER_ID,
        http_policy=ServicePolicy(min_interval_s=0.5),
        settings_model=TvmazeSettings,
        id_format=NumericId,
        detail_url_template="https://www.tvmaze.com/shows/{id}",
        id_key="tvmaze",
        kinds=frozenset({"tv"}),
        settings_lists=frozenset({"episode_sources"}),
        # Posters are served directly (checked 2026-10-16: 200, no redirect).
        image_hosts=frozenset({"static.tvmaze.com"}),
        online_source=_source,
        episode_provider=_episodes,
    )
)
