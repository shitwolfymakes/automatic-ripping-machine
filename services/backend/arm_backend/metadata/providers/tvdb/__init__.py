"""TVDB v4: keyed TV search, details and episode lists over one login shared per API key."""

from __future__ import annotations

from arm_common import Config
from arm_common.schemas import NumericId

from arm_backend.external_http import ServicePolicy
from arm_backend.metadata.providers.tvdb.episodes import TvdbEpisodeSource
from arm_backend.metadata.base import ProviderRecord
from arm_backend.metadata.providers.tvdb.key_check import check_key
from arm_backend.metadata.providers.registry import ProviderSessions, ProviderSpec, Services, http_handler, register
from arm_backend.metadata.providers.settings_model import key_value
from arm_backend.metadata.providers.tvdb.settings import TvdbSettings
from arm_backend.metadata.sources import OnlineSourceBase, Kind
from arm_backend.metadata.providers.tvdb.client import TvdbClient
from arm_backend.metadata.providers.tvdb.session import TvdbSessions

PROVIDER_ID = "tvdb"


class TvdbSource(OnlineSourceBase):
    """TVDB v4: keyed TV title search, candidates and IMDb lookup."""

    page_size: int | None = 10

    def __init__(self, spec: ProviderSpec, services: Services, sessions: TvdbSessions) -> None:
        super().__init__(spec, services)
        self._sessions = sessions

    def _client(self, cfg: Config | None) -> TvdbClient:
        """A client over the shared TVDB session for the configured key: the
        login and its token live in the session (shared with the episode
        provider), so a fresh client per call costs no extra POST /login. A key
        saved after boot gets a new session on the next call."""
        return TvdbClient(self._sessions.for_key(self._key(cfg)))

    async def search_candidates(
        self, cfg: Config | None, kind: Kind, title: str, limit: int = 10, *, enrich: bool = True, page: int = 1
    ) -> list[ProviderRecord]:
        if kind != "tv":
            return []
        return await self._client(cfg).search_candidates(title, limit=limit, page=page)

    async def lookup_imdb(self, cfg: Config | None, imdb_id: str) -> ProviderRecord | None:
        return await self._client(cfg).lookup_by_imdb_id(imdb_id)

    async def details(self, cfg: Config | None, kind: Kind, provider_id: str) -> ProviderRecord:
        return await self._client(cfg).series_details(provider_id)


def _sessions(services: Services) -> TvdbSessions:
    """The one TVDB session holder the title-search source and the episode provider share."""
    return TvdbSessions(http_handler(services, SPEC))


def _source(services: Services, sessions: ProviderSessions) -> TvdbSource:
    return TvdbSource(SPEC, services, sessions[PROVIDER_ID])


def _episodes(services: Services, cfg: Config, sessions: ProviderSessions) -> TvdbEpisodeSource:
    holder: TvdbSessions = sessions[PROVIDER_ID]
    return TvdbEpisodeSource(http_handler(services, SPEC), holder.for_optional_key(key_value(cfg, SPEC)))


SPEC = register(
    ProviderSpec(
        id=PROVIDER_ID,
        label="TVDB",
        service=PROVIDER_ID,
        http_policy=ServicePolicy(min_interval_s=0.1),
        settings_model=TvdbSettings,
        requires_key="api_key",
        key_check=check_key,
        id_format=NumericId,
        detail_url_template="https://thetvdb.com/dereferrer/series/{id}",
        fillable=True,
        id_key="tvdb",
        kinds=frozenset({"tv"}),
        detail_key="tvdb",
        settings_lists=frozenset({"episode_sources"}),
        # Posters are served directly (checked 2026-10-16: 200, no redirect).
        image_hosts=frozenset({"artworks.thetvdb.com"}),
        online_source=_source,
        episode_provider=_episodes,
        sessions_factory=_sessions,
    )
)
