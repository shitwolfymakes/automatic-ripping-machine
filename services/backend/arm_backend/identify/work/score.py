"""Score a work candidate under a media profile: the weighted sum of the profile's features."""

from __future__ import annotations

from collections.abc import Iterable

from arm_backend.identify.facts.model import DiscFacts
from arm_backend.identify.profiles import PROFILES, IdentifyProfile
from arm_backend.identify.work.features import FEATURES
from arm_backend.identify.work.model import ScoredCandidate, WorkCandidate


def check_profile_weights(profiles: Iterable[IdentifyProfile]) -> None:
    """Raise ValueError when a profile weights a feature that does not exist."""
    missing = sorted({f"{p.id}.{name}" for p in profiles for name in p.weights if name not in FEATURES})
    if missing:
        raise ValueError(f"profile weights with no feature: {', '.join(missing)}")


check_profile_weights(PROFILES.values())


def score(facts: DiscFacts, cand: WorkCandidate, profile: IdentifyProfile) -> ScoredCandidate:
    features = tuple(FEATURES[name](facts, cand) for name in profile.weights)
    total = sum(profile.weights[f.name] * f.value for f in features)
    return ScoredCandidate(cand, features, total)
