"""Which source wins a claimed field: the tier table, the order inside a tier, and when a post-rip result may
replace a scan-time one."""

from __future__ import annotations

from collections.abc import Collection, Mapping
from enum import IntEnum
from typing import Literal

from arm_common.schemas.identity import IdentityClaims, SourceClaims

from arm_backend.identify.profiles import IdentifyProfile

Round = Literal["scan", "post_rip"]

MANUAL = "manual"
PRESET = "preset"
DISC_MAP_PREFIX = "placement:disc_map"
PLACEMENT_PREFIX = "placement:"
WORK_PREFIX = "work:"
FILL_PREFIX = "fill:"
HINT_PREFIX = "hint:"
# The show ids an episode match looked up (only the keys it added). Its own tier below the work, so Clear episodes
# keeps it, a re-identify replaces it, and every claim above it, the work strategy's included, outranks it per id key.
ID_FILL_SOURCE = f"{FILL_PREFIX}ids"
SCAN: Round = "scan"
POST_RIP: Round = "post_rip"


class ClaimTier(IntEnum):
    """Lower wins."""

    MANUAL = 1
    DISC_MAP = 2
    PLACEMENT = 3
    WORK = 4
    FILL = 5
    HINT = 6
    PRESET = 7


_EXACT_TIERS: Mapping[str, ClaimTier] = {MANUAL: ClaimTier.MANUAL, PRESET: ClaimTier.PRESET}
# Order matters: the disc-map prefix is checked before the general placement prefix.
_PREFIX_TIERS: tuple[tuple[str, ClaimTier], ...] = (
    (DISC_MAP_PREFIX, ClaimTier.DISC_MAP),
    (PLACEMENT_PREFIX, ClaimTier.PLACEMENT),
    (WORK_PREFIX, ClaimTier.WORK),
    (FILL_PREFIX, ClaimTier.FILL),
    (HINT_PREFIX, ClaimTier.HINT),
)


def known_tier(source_id: str) -> ClaimTier | None:
    """The tier of `source_id`, or None for an id outside the table."""
    exact = _EXACT_TIERS.get(source_id)
    if exact is not None:
        return exact
    return next((tier for prefix, tier in _PREFIX_TIERS if source_id.startswith(prefix)), None)


def placement_method(source_id: str) -> str:
    """The placement method a `placement:` source id names (`placement:episode_runtime:tmdb` -> `episode_runtime`)."""
    return source_id.removeprefix(PLACEMENT_PREFIX).split(":", 1)[0]


def tier_of(source_id: str) -> ClaimTier:
    """The tier of `source_id`; an id outside the table raises ValueError."""
    tier = known_tier(source_id)
    if tier is None:
        raise ValueError(f"unknown identity source id: {source_id!r}")
    return tier


def sort_key(
    source_id: str, claims: IdentityClaims, pins: Collection[str], ranks: Mapping[str, int]
) -> tuple[int, int, int, bool, int, str]:
    """Order sources by tier, then pinned first, then clean before suggestion, then the operator's rank (unranked
    last), then id. `pins` holds the pinned source ids; `source_id` must be a key of `claims.sources`."""
    return (
        tier_of(source_id),
        0 if source_id in pins else 1,
        1 if claims.sources[source_id].suggestion else 0,
        source_id not in ranks,
        ranks.get(source_id, 0),
        source_id,
    )


def effective_round(source: SourceClaims) -> Round:
    """The round `source` ran in; a result stored without one counts as `scan`."""
    return source.round or SCAN


def override_ok(new: SourceClaims, old: SourceClaims, profile: IdentifyProfile) -> bool:
    """Whether a post-rip result may replace a scan-time one: only when it led its runner-up by at least the
    profile's `override_margin`. Two results of the same round are not an override."""
    if effective_round(new) != POST_RIP or effective_round(old) != SCAN or new.margin is None:
        return False
    return new.margin >= profile.thresholds.override_margin
