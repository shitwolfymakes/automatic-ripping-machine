"""MusicBrainz: keyless disc-id, TOC and release lookups."""

from __future__ import annotations

from arm_common import Config
from arm_common.schemas import MusicBrainzId

from arm_backend.external_http import ServicePolicy
from arm_backend.metadata.base import ProviderRecord
from arm_backend.metadata.providers.musicbrainz.client import MusicBrainzClient
from arm_backend.metadata.providers.musicbrainz.cover_art import (
    COVERART_HOST,
    COVERART_REDIRECT_HOST_SUFFIX,
    group_cover_url,
    sized_covers,
)
from arm_backend.metadata.providers.musicbrainz.settings import MusicBrainzSettings
from arm_backend.metadata.providers.registry import ProviderSessions, ProviderSpec, Services, register
from arm_backend.metadata.sources import OnlineSourceBase, Kind

# MusicBrainz 403s any User-Agent that doesn't follow their etiquette guide's
# `AppName/version ( contact )` shape (a bare token like `armv3` is rejected).
MUSICBRAINZ_USER_AGENT = "ARM/3.0.0 ( https://github.com/automatic-ripping-machine/automatic-ripping-machine )"

PROVIDER_ID = "musicbrainz"

# One MusicBrainz release search page: the client is asked for exactly this many rows, so the route's `has_more`
# (a full page) means what it says.
MUSIC_PAGE_SIZE = 10


class MusicBrainzSource(OnlineSourceBase):
    page_size: int | None = MUSIC_PAGE_SIZE

    def _client(self) -> MusicBrainzClient:
        return MusicBrainzClient(MUSICBRAINZ_USER_AGENT, self._service)

    async def lookup_disc_id(self, cfg: Config | None, disc_id: str, toc: str | None = None) -> ProviderRecord | None:
        return await self._client().lookup_disc_id(disc_id, toc)

    async def lookup_toc(self, cfg: Config | None, toc: str) -> ProviderRecord | None:
        return await self._client().lookup_toc(toc)

    async def details(self, cfg: Config | None, kind: Kind, provider_id: str) -> ProviderRecord:
        """The release `provider_id` (a MusicBrainz release id) in full."""
        return await self._client().get_release(provider_id)

    async def search_releases(
        self,
        cfg: Config | None,
        query: str,
        *,
        artist: str | None = None,
        track_count: int | None = None,
        release_type: str | None = None,
        format: str | None = None,
        country: str | None = None,
        status: str | None = None,
        page: int = 1,
    ) -> list[ProviderRecord]:
        return await self._client().search_releases(
            query,
            MUSIC_PAGE_SIZE,
            artist=artist,
            track_count=track_count,
            release_type=release_type,
            format=format,
            country=country,
            status=status,
            page=page,
        )


def _source(services: Services, sessions: ProviderSessions) -> MusicBrainzSource:
    del sessions
    return MusicBrainzSource(SPEC, services)


SPEC = register(
    ProviderSpec(
        id=PROVIDER_ID,
        label="MusicBrainz",
        service=PROVIDER_ID,
        http_policy=ServicePolicy(min_interval_s=1.0),
        settings_model=MusicBrainzSettings,
        id_format=MusicBrainzId,
        detail_url_template="https://musicbrainz.org/release/{id}",
        id_key="musicbrainz_release",
        music_tag="musicbrainz_release_id",
        kinds=frozenset({"music"}),
        detail_key="musicbrainz_release",
        settings_lists=frozenset({"music_sources"}),
        image_hosts=frozenset({COVERART_HOST}),
        image_host_suffixes=frozenset({COVERART_REDIRECT_HOST_SUFFIX}),
        image_sizes=sized_covers,
        image_fallback=group_cover_url,
        online_source=_source,
    )
)
