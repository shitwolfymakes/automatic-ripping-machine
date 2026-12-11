"""The ARM community database: disc fingerprint (DVD CRC64) lookups, switched by its settings' `enabled`."""

from __future__ import annotations

from arm_common import Config
from arm_common.schemas.ripper import CRC64_ALGO

from arm_backend.external_http import ServicePolicy
from arm_backend.metadata.providers.arm_server.client import ArmServerClient
from arm_backend.metadata.base import ProviderRecord
from arm_backend.metadata.providers.arm_server.settings import ArmServerSettings
from arm_backend.metadata.providers.registry import ProviderSessions, ProviderSpec, Services, register
from arm_backend.metadata.providers.settings_model import settings_for
from arm_backend.metadata.sources import OnlineSourceBase

PROVIDER_ID = "arm_server"


class ArmServerSource(OnlineSourceBase):
    """The ARM community database: DVD CRC64 → title. A fingerprint source
    only, never a title-search source."""

    async def lookup_fingerprint(self, cfg: Config | None, algo: str, value: str) -> ProviderRecord | None:
        if algo != CRC64_ALGO or not value:
            return None
        return await ArmServerClient(self._service).lookup_by_crc64(value)


def arm_server_enabled(cfg: Config | None) -> bool:
    """The operator's switch for community-database lookups; on by default."""
    return settings_for(cfg, ArmServerSettings).enabled


def _source(services: Services, sessions: ProviderSessions) -> ArmServerSource:
    del sessions
    return ArmServerSource(SPEC, services)


SPEC = register(
    ProviderSpec(
        id=PROVIDER_ID,
        label="ARM community database",
        service=PROVIDER_ID,
        http_policy=ServicePolicy(min_interval_s=0.1),
        fingerprint_algos=frozenset({CRC64_ALGO}),
        settings_model=ArmServerSettings,
        online_source=_source,
        enabled=arm_server_enabled,
    )
)
