"""Media profiles: what each kind of work is identified by, how its candidates are weighted and what it takes to
accept one. Every threshold and weight of identification lives in these tables."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from enum import StrEnum
from types import MappingProxyType

from arm_common import Config
from arm_common.enums import VIDEO_DISC_TYPES, DiscType

from arm_backend.identify.facts.model import DiscFacts
from arm_backend.identify.settings import switch


class IdentifyProfileId(StrEnum):
    MOVIE = "movie"
    TV = "tv"
    MUSIC = "music"


@dataclass(frozen=True)
class IdentifyThresholds:
    # The best score must reach `accept` and lead the next by `margin`; candidates under `floor` are dropped.
    accept: float
    margin: float
    floor: float
    # Raw title fit (0..1) the best candidate needs before it is accepted.
    title_min: float
    # The shortlist holds at most `shortlist_max` candidates within `shortlist_window` of the best.
    shortlist_window: float
    shortlist_max: int
    auto_pick_margin: float
    override_margin: float
    # An exact match (content hash, fingerprint) whose disc text scores below this is flagged: the text disagrees.
    text_disagrees_below: float


@dataclass(frozen=True)
class IdentifyProfile:
    id: IdentifyProfileId
    strategies: tuple[str, ...]
    placements: tuple[str, ...]
    # Feature name -> weight; the score is the weighted sum of the named features.
    weights: Mapping[str, float]
    thresholds: IdentifyThresholds


_START_THRESHOLDS = IdentifyThresholds(
    accept=65.0,
    margin=10.0,
    floor=40.0,
    title_min=0.7,
    shortlist_window=25.0,
    shortlist_max=5,
    auto_pick_margin=10.0,
    override_margin=1.3,
    text_disagrees_below=20.0,
)

# TV keeps the movie numbers except a lower accept: a clean series label rarely has a runtime or year to add.
_TV_THRESHOLDS = replace(_START_THRESHOLDS, accept=58.0)
# A CD's disc id or track layout names the release; no disc text is weighed against it.
_MUSIC_THRESHOLDS = replace(_START_THRESHOLDS, text_disagrees_below=0.0)

_VIDEO_STRATEGIES = ("thediscdb", "fingerprint", "weighted_search")
_MOVIE_WEIGHTS = {
    "title_fit": 45.0,
    "year_fit": 15.0,
    "runtime_fit": 20.0,
    "kind_fit": 10.0,
    "provider_agreement": 10.0,
}
_TV_WEIGHTS = {**_MOVIE_WEIGHTS, "set_fit": 5.0}

PROFILES: Mapping[IdentifyProfileId, IdentifyProfile] = MappingProxyType(
    {
        IdentifyProfileId.MOVIE: IdentifyProfile(
            IdentifyProfileId.MOVIE,
            _VIDEO_STRATEGIES,
            ("disc_map", "feature_classes"),
            MappingProxyType(_MOVIE_WEIGHTS),
            _START_THRESHOLDS,
        ),
        IdentifyProfileId.TV: IdentifyProfile(
            IdentifyProfileId.TV,
            _VIDEO_STRATEGIES,
            ("disc_map", "episode_runtime"),
            MappingProxyType(_TV_WEIGHTS),
            _TV_THRESHOLDS,
        ),
        IdentifyProfileId.MUSIC: IdentifyProfile(
            IdentifyProfileId.MUSIC,
            ("music_disc_id", "music_track_layout"),
            ("track_listing",),
            MappingProxyType({}),
            _MUSIC_THRESHOLDS,
        ),
    }
)


@dataclass(frozen=True)
class RetrievalLimits:
    """What one identify may spend on provider calls, and when a call is worth making."""

    list_calls: int
    detail_calls: int
    year_retries: int
    aka_calls: int
    # Rows asked of each list search.
    list_rows: int
    # A candidate lacking a runtime gets a detail call only when it already scores this much without one.
    detail_prescore_min: float
    # A disc year at least this reliable that no movie result carries gets one year-filtered TMDb search.
    year_retry_min_reliability: float
    # TV candidates (best pre-score first) whose TVmaze akas are fetched.
    aka_groups: int
    # How long a provider answer is reused.
    cache_seconds: float
    cache_entries: int
    # How long the inline identify may spend on its providers; placement runs in the background, outside it.
    inline_seconds: float


RETRIEVAL = RetrievalLimits(
    list_calls=12,
    detail_calls=3,
    year_retries=1,
    aka_calls=3,
    list_rows=10,
    detail_prescore_min=25.0,
    year_retry_min_reliability=0.8,
    aka_groups=3,
    cache_seconds=3600.0,
    cache_entries=512,
    inline_seconds=25.0,
)


@dataclass(frozen=True)
class EpisodeHoldThresholds:
    """When an episode placement is held for the operator instead of applying on its own."""

    # A fit is held below this coverage or mean match confidence.
    min_coverage: float
    min_mean_confidence: float
    # Two seasons tie when their mean costs are within this fraction of each other.
    near_tie_cost_ratio: float
    # A scanned season wins thinly when the runner-up's mean cost is within
    # max(thin_win_ratio * runner-up, thin_win_min_s) seconds of the best.
    thin_win_ratio: float
    thin_win_min_s: float
    # Nominal runtimes: every listed runtime is a whole number of these broadcast slots (seconds).
    nominal_slot_s: int
    # An alignment whose runner-up (the best one with a placed title barred from its episode) costs less than this
    # many seconds more was decided by runtime noise: its matches' confidence scales down with that gap (to 0 when the
    # runner-up costs no more) and it is held as ambiguous. 30 s is half a minute: providers list episode runtimes in
    # whole minutes, so a gap smaller than half that rounding says nothing about which episode a title is.
    alignment_margin_s: float = 30.0
    # A result with no hold that places at least this share of the titles stops the provider loop.
    coverage_stop: float = 0.8


EPISODE_HOLDS = EpisodeHoldThresholds(
    min_coverage=0.5,
    min_mean_confidence=0.4,
    near_tie_cost_ratio=0.1,
    thin_win_ratio=0.1,
    thin_win_min_s=30.0,
    nominal_slot_s=300,
)

# A video disc this TV-like is tried as TV only, this movie-like as a movie only; in between, both.
TV_ONLY_P_TV = 0.75
MOVIE_ONLY_P_TV = 0.25
TV_FIRST_P_TV = 0.5


def _video_profiles(p_tv: float) -> tuple[IdentifyProfileId, ...]:
    if p_tv >= TV_ONLY_P_TV:
        return (IdentifyProfileId.TV,)
    if p_tv <= MOVIE_ONLY_P_TV:
        return (IdentifyProfileId.MOVIE,)
    if p_tv >= TV_FIRST_P_TV:
        return (IdentifyProfileId.TV, IdentifyProfileId.MOVIE)
    return (IdentifyProfileId.MOVIE, IdentifyProfileId.TV)


def candidate_profiles(facts: DiscFacts) -> tuple[IdentifyProfileId, ...]:
    """The profiles a disc is identified under, most likely first; none for a data or unknown disc."""
    if facts.disc_type is DiscType.CD:
        return (IdentifyProfileId.MUSIC,)
    if facts.disc_type in VIDEO_DISC_TYPES:
        return _video_profiles(facts.p_tv)
    return ()


# The Config column holding each profile's "apply a confident match" switch and its "pick the best of a close
# shortlist" switch. Music has no shortlist pick.
_AUTO_APPLY_COLUMN: Mapping[IdentifyProfileId, str] = MappingProxyType(
    {
        IdentifyProfileId.MOVIE: "movie_auto_apply",
        IdentifyProfileId.TV: "tv_auto_apply",
        IdentifyProfileId.MUSIC: "music_auto_apply",
    }
)
_AUTO_PICK_COLUMN: Mapping[IdentifyProfileId, str] = MappingProxyType(
    {IdentifyProfileId.MOVIE: "movie_auto_pick_best", IdentifyProfileId.TV: "tv_auto_pick_best"}
)


def auto_apply(cfg: Config, profile: IdentifyProfileId) -> bool:
    """Whether a confident match of this profile is applied without the operator."""
    return switch(cfg, _AUTO_APPLY_COLUMN[profile])


def auto_pick(cfg: Config, profile: IdentifyProfileId) -> bool:
    """Whether the top row of a close shortlist is applied without the operator. It extends auto-apply, so that
    switch must be on too; music has none."""
    column = _AUTO_PICK_COLUMN.get(profile)
    return column is not None and auto_apply(cfg, profile) and switch(cfg, column)


def episode_auto_apply(cfg: Config) -> bool:
    """Whether placed episodes (a disc map, an episode-runtime match) are applied without the operator; independent
    of the TV work switch."""
    return switch(cfg, "episode_auto_apply")
