"""TheDiscDB: a local snapshot of the community disc database, refreshed daily, whose disc maps name a disc's
release and place its titles."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from arm_backend.metadata.providers.registry import DiscMapSource, ProviderSpec, ScheduledJob, register
from arm_backend.metadata.providers.thediscdb.lookup import (
    PROVIDER_ID,
    disc_fingerprint,
    external_imdb_id,
    release_kind,
    release_record,
    snapshot_lookup,
)
from arm_backend.metadata.providers.thediscdb.routes import router
from arm_backend.metadata.providers.thediscdb.settings import TheDiscDbSettings, thediscdb_enabled
from arm_backend.metadata.providers.thediscdb.schedule import CHECK_INTERVAL_S, refresh_when_stale
from arm_backend.metadata.providers.thediscdb.snapshot import DiscMapMatch

if TYPE_CHECKING:
    from arm_backend.identify.facts.model import DiscFacts
    from arm_backend.identify.place.model import JobPlacement, TrackPlacement


def _placements(
    match: DiscMapMatch, facts: DiscFacts
) -> tuple[dict[str, TrackPlacement], JobPlacement, dict[str, Any]]:
    """The placements the disc map's entry gives the scanned titles. Imported on first use: the placement model
    imports identification, which imports the provider registry."""
    from arm_backend.metadata.providers.thediscdb.placement import placements

    return placements(match, facts)


SPEC = register(
    ProviderSpec(
        id=PROVIDER_ID,
        label="TheDiscDB",
        # The snapshot download goes through the shared client, not a rate-limited service handler.
        settings_model=TheDiscDbSettings,
        enabled=thediscdb_enabled,
        # Its disc map's episode placements rank in the TV shows list; naming the disc is not ranked.
        settings_lists=frozenset({"episode_sources"}),
        disc_map=DiscMapSource(
            fingerprint=disc_fingerprint,
            lookup=snapshot_lookup,
            imdb_id=external_imdb_id,
            kind=release_kind,
            record=release_record,
            placements=_placements,
        ),
        scheduled=(ScheduledJob("thediscdb refresh", refresh_when_stale, CHECK_INTERVAL_S),),
        router=router,
    )
)
