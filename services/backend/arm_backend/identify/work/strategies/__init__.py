"""Every work strategy a media profile can name, by id."""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType

from arm_backend.identify.work.strategies.fingerprint import FingerprintStrategy
from arm_backend.identify.work.strategies.music import MusicDiscIdStrategy, MusicTrackLayoutStrategy
from arm_backend.identify.work.strategies.thediscdb import DiscMapStrategy
from arm_backend.identify.work.strategies.weighted_search import WeightedSearchStrategy
from arm_backend.identify.work.strategy import WorkStrategy

_DEFAULTS: tuple[WorkStrategy, ...] = (
    DiscMapStrategy(),
    FingerprintStrategy(),
    WeightedSearchStrategy(),
    MusicDiscIdStrategy(),
    MusicTrackLayoutStrategy(),
)

STRATEGIES: Mapping[str, WorkStrategy] = MappingProxyType({s.id: s for s in _DEFAULTS})
