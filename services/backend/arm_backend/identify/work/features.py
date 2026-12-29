"""Scoring features: how well one work candidate fits the disc, one pure function per feature.

    title_fit           0..1   disc title words against the candidate's titles and aliases
    year_fit           -1..1   the disc's strongest year against the candidate's (never negative for TV)
    runtime_fit        -1..1   a movie against the feature, a TV show against the episode length (a movie on an
                               episodic disc: 0)
    kind_fit           -1..1   TV against movie, from the disc's p_tv (0 for a music candidate)
    provider_agreement  0..1   how many providers returned the work
    set_fit           -0.5..1  whether the season holds the disc set

A profile's weights say which features count and how much.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType

from arm_common.countries import region_alias, to_alpha2

from arm_backend.identify.facts.model import DiscFacts, DiscStructure, DiscText
from arm_backend.identify.facts.parse import STOPWORDS, fold_tokens, region_suffix, title_head
from arm_backend.identify.work.model import ScoredFeature, WorkCandidate

# --- title --------------------------------------------------------------------------------------------------------

# A disc text that is a candidate's main title before a subtitle (`kolchak` of `Kolchak: The Night Stalker`) loses
# this much per unmatched candidate word share.
SUBTITLE_EXTRA_WORD_COST = 0.3
# A cut-off last word of a truncated label matches a candidate word it starts, from this many letters.
TRUNCATION_PREFIX_MIN = 4
# A disc region (`US`) against a candidate known to be from another region.
REGION_CONFLICT = 0.75

# Number rule factors.
NUMBERS_DIFFER = 0.3
NUMBERS_PARTIAL = 0.6
DISC_NUMBER_MISSING = 0.6
CANDIDATE_SEQUEL_NUMBER = 0.7


@dataclass(frozen=True)
class _CandidateTitle:
    text: str
    # Folded words in order.
    words: tuple[str, ...]
    # Folded words of the main title, before the first subtitle separator.
    head: tuple[str, ...]
    # `words` without stopwords: what coverage counts.
    significant: tuple[str, ...]


def _significant(words: tuple[str, ...]) -> tuple[str, ...]:
    """Words without stopwords; a title of stopwords only keeps them."""
    return tuple(w for w in words if w not in STOPWORDS) or words


def _candidate_titles(cand: WorkCandidate) -> tuple[_CandidateTitle, ...]:
    raws = dict.fromkeys((cand.title, *cand.titles))
    return tuple(_candidate_title(raw) for raw in raws)


def _candidate_title(raw: str) -> _CandidateTitle:
    words = fold_tokens(raw)
    return _CandidateTitle(raw, words, title_head(raw), _significant(words))


def candidate_regions(cand: WorkCandidate) -> frozenset[str]:
    """Regions the candidate is known by: a region word on one of its titles, or its origin countries."""
    from_titles = {_title_region(raw) for raw in (cand.title, *cand.titles)}
    from_countries = {to_alpha2(code) for code in cand.origin_countries}
    return frozenset(r for r in from_titles | from_countries if r is not None)


def _title_region(raw: str) -> str | None:
    """The alpha-2 code of the region word that ends a title, if it has one."""
    word = region_suffix(raw)
    return region_alias(word) if word else None


def region_factor(disc_region: str | None, regions: frozenset[str]) -> float:
    """`disc_region` and `regions` are alpha-2 codes. 1 unless the disc names a region and the candidate is known
    only by others."""
    if disc_region is None or not regions or disc_region in regions:
        return 1.0
    return REGION_CONFLICT


def number_factor(disc: Sequence[str], cand: Sequence[str], disc_years: frozenset[str]) -> tuple[float, str]:
    """How far the numbers of the disc and the candidate agree: `Blade Runner 2049` is not `... 2099`. A year the
    disc wrote is not a sequel number."""
    disc_numbers = {w for w in disc if w.isdigit()}
    cand_numbers = {w for w in cand if w.isdigit()}
    if disc_numbers and cand_numbers:
        if not disc_numbers & cand_numbers:
            return NUMBERS_DIFFER, "numbers differ"
        return (1.0, "") if disc_numbers == cand_numbers else (NUMBERS_PARTIAL, "numbers partial")
    if disc_numbers:
        return DISC_NUMBER_MISSING, "disc number missing"
    if cand_numbers - disc_years:
        return CANDIDATE_SEQUEL_NUMBER, "candidate sequel number"
    return 1.0, ""


def _same_word(disc: str, cand: str, *, partial: bool) -> bool:
    return disc == cand or (partial and len(disc) >= TRUNCATION_PREFIX_MIN and cand.startswith(disc))


def _subtitle_fit(disc: tuple[str, ...], title: _CandidateTitle, truncated: bool) -> float | None:
    """Fit of a disc text that is the candidate's main title, the rest a separate subtitle (`alien` of
    `Alien: Covenant`, but not of `Alien Nation`); None when it is not."""
    if len(disc) != len(title.head):
        return None
    last = len(disc) - 1
    if not all(_same_word(d, c, partial=truncated and i == last) for i, (d, c) in enumerate(zip(disc, title.head))):
        return None
    return 1 - SUBTITLE_EXTRA_WORD_COST * (len(title.words) - len(disc)) / len(title.words)


def _matched_words(disc: tuple[str, ...], cand: frozenset[str], truncated: bool) -> int:
    matched = sum(1 for w in disc if w in cand)
    last = disc[-1]
    if truncated and last not in cand:
        matched += any(_same_word(last, c, partial=True) for c in cand)
    return matched


def _overlap_fit(disc: tuple[str, ...], cand: tuple[str, ...], truncated: bool) -> float:
    """The disc's words are required (squared coverage); the candidate's extra words cost less."""
    cand_set = frozenset(cand)
    matched = _matched_words(disc, cand_set, truncated)
    cov_disc = matched / len(disc)
    cov_cand = min(1.0, matched / len(cand_set))
    return cov_disc**2 * (1 + cov_cand) / 2


def _words_fit(text: DiscText, title: _CandidateTitle) -> tuple[float, str]:
    years = frozenset(str(y) for y in text.years)
    # A year the disc wrote counts when the candidate's title has it, and is not required otherwise.
    disc = tuple(w for w in text.content_tokens if w not in years or w in title.words)
    required = _significant(disc)
    if not required or not title.significant:
        return 0.0, "no shared words"
    subtitle = _subtitle_fit(disc, title, text.truncated)
    base = subtitle if subtitle is not None else _overlap_fit(required, title.significant, text.truncated)
    factor, note = number_factor(required, title.significant, years)
    return base * factor, ", ".join(n for n in ("main title" if subtitle is not None else "word overlap", note) if n)


def _pair_fit(text: DiscText, title: _CandidateTitle) -> tuple[float, str]:
    disc = _significant(text.content_tokens)
    if disc and all(w.isdigit() for w in disc):
        return (1.0, "number title") if disc == title.significant else (0.0, "number title differs")
    return _words_fit(text, title)


def _text_fit(text: DiscText, titles: Iterable[_CandidateTitle], regions: frozenset[str]) -> ScoredFeature:
    """Best fit of one disc text over the candidate's titles (the candidate always has at least one)."""
    (value, note), title = max(((_pair_fit(text, t), t) for t in titles), key=lambda found: found[0][0])
    region = region_factor(region_alias(text.region) if text.region else None, regions)
    region_note = "" if region == 1.0 else f", region {text.region} not the candidate's"
    return ScoredFeature("title_fit", value * region, f"{text.source} vs {title.text!r}: {note}{region_note}")


def title_fit(facts: DiscFacts, cand: WorkCandidate) -> ScoredFeature:
    """Best fit over every disc text and every candidate title, alias and original title."""
    titles = _candidate_titles(cand)
    regions = candidate_regions(cand)
    fits = (_text_fit(text, titles, regions) for text in facts.texts)
    return max(fits, key=lambda f: f.value, default=ScoredFeature("title_fit", 0.0, "no disc title"))


# --- year ---------------------------------------------------------------------------------------------------------

# Year factor by distance: festival vs release year is one apart; three or more apart is a different work.
_YEAR_FACTORS = {0: 1.0, 1: 0.5, 2: 0.0}
YEAR_FAR_FACTOR = -1.0
# A disc year equal to a TV candidate's start year names the series (`Doctor Who 2005`): trusted at least this much.
TV_START_YEAR_RELIABILITY = 0.8


def year_factor(distance: int, *, tv: bool) -> float:
    """1 for the same year, 0.5 one apart, 0 two apart, -1 further; never negative for a TV candidate."""
    factor = _YEAR_FACTORS.get(distance, YEAR_FAR_FACTOR)
    return max(factor, 0.0) if tv else factor


def _disc_years(facts: DiscFacts, cand_words: frozenset[str]) -> dict[int, float]:
    """Each year the disc wrote with its reliability; texts that agree combine as 1 - (1 - r1)(1 - r2). A bare year
    the candidate's own title contains is explained by it and left out."""
    merged: dict[int, float] = {}
    for text in facts.texts:
        bare = set(text.content_tokens)
        for year in text.years:
            if str(year) in bare and str(year) in cand_words:
                continue
            merged[year] = 1 - (1 - merged.get(year, 0.0)) * (1 - text.year_reliability)
    return merged


def year_fit(facts: DiscFacts, cand: WorkCandidate) -> ScoredFeature:
    if cand.year is None:
        return ScoredFeature("year_fit", 0.0, "no candidate year")
    cand_words = frozenset(w for title in _candidate_titles(cand) for w in title.words)
    years = _disc_years(facts, cand_words)
    if not years:
        return ScoredFeature("year_fit", 0.0, "no disc year")
    tv = cand.kind == "tv"
    if tv and cand.year in years:
        years[cand.year] = max(years[cand.year], TV_START_YEAR_RELIABILITY)
    year, reliability = min(years.items(), key=lambda item: (-item[1], item[0]))
    value = reliability * year_factor(abs(cand.year - year), tv=tv)
    return ScoredFeature("year_fit", value, f"disc {year} vs {cand.year}")


# --- runtime ------------------------------------------------------------------------------------------------------

# Full inside max(3 min, 3 %), zero at 10 %, -0.5 at 25 %, -1 beyond.
RUNTIME_FLAT_MINUTES = 3.0
RUNTIME_FLAT_SHARE = 0.03
RUNTIME_ZERO_SHARE = 0.10
RUNTIME_EDITION_SHARE = 0.25
RUNTIME_EDITION_FLOOR = -0.5
# How far the feature lengths are trusted: a structure read names the feature, a plain scan only guesses it.
STRUCTURE_RUNTIME_RELIABILITY = 1.0
TITLES_RUNTIME_RELIABILITY = 0.7
# A broadcast slot is longer than the episode it holds.
TV_SLOT_MIN_SHARE = 0.65
TV_SLOT_MAX_SHARE = 1.05
TV_SLOT_FACTOR = 0.5


def runtime_factor(disc_minutes: Sequence[float], candidate_minutes: float, *, capped: bool) -> tuple[float, bool]:
    """f in [-1, 1] for a movie. `capped`: the disc may be an edition, so no worse than -0.5; the second value
    says the cap was what set the result."""
    if candidate_minutes <= 0 or not disc_minutes:
        return 0.0, False
    error = min(abs(d - candidate_minutes) for d in disc_minutes)
    flat = max(RUNTIME_FLAT_MINUTES, RUNTIME_FLAT_SHARE * candidate_minutes)
    if error <= flat:
        return 1.0, False
    share = error / candidate_minutes
    flat_share = flat / candidate_minutes
    if share <= RUNTIME_ZERO_SHARE:
        return 1 - (share - flat_share) / (RUNTIME_ZERO_SHARE - flat_share), False
    if share <= RUNTIME_EDITION_SHARE:
        return RUNTIME_EDITION_FLOOR * (share - RUNTIME_ZERO_SHARE) / (
            RUNTIME_EDITION_SHARE - RUNTIME_ZERO_SHARE
        ), False
    return (RUNTIME_EDITION_FLOOR, True) if capped else (-1.0, False)


def _minutes(seconds: float) -> float:
    return round(seconds / 60, 1)


def _tv_slot_factor(episode_minutes: float, candidate_minutes: float) -> float:
    inside = TV_SLOT_MIN_SHARE * candidate_minutes <= episode_minutes <= TV_SLOT_MAX_SHARE * candidate_minutes
    return TV_SLOT_FACTOR if inside else 0.0


def _episode_runtime_fit(structure: DiscStructure, runtimes: Sequence[float]) -> ScoredFeature:
    if not structure.episodic or structure.episode_seconds is None:
        return ScoredFeature("runtime_fit", 0.0, "no episode length")
    episode = _minutes(structure.episode_seconds)
    value = max((_tv_slot_factor(episode, r) for r in runtimes if r > 0), default=0.0)
    return ScoredFeature("runtime_fit", value, f"episode {episode} min")


def _feature_note(minutes: Sequence[float], value: float, cap_used: bool) -> str:
    flags = ("runtime far" if value < 0 else "", "edition tolerance" if cap_used else "")
    return ", ".join([f"feature {'/'.join(str(m) for m in minutes)} min", *(f for f in flags if f)])


def _feature_runtime_fit(facts: DiscFacts, runtimes: Sequence[float]) -> ScoredFeature:
    structure = facts.structure
    if structure.episodic:
        return ScoredFeature("runtime_fit", 0.0, "episodic disc")
    minutes = tuple(sorted({_minutes(s) for s in structure.feature_seconds}))
    if not minutes:
        return ScoredFeature("runtime_fit", 0.0, "no feature length")
    capped = len(minutes) >= 2 or any(t.editions for t in facts.texts)
    factor, cap_used = max(runtime_factor(minutes, r, capped=capped) for r in runtimes)
    reliability = STRUCTURE_RUNTIME_RELIABILITY if structure.structured else TITLES_RUNTIME_RELIABILITY
    value = reliability * factor
    return ScoredFeature("runtime_fit", value, _feature_note(minutes, value, cap_used))


def runtime_fit(facts: DiscFacts, cand: WorkCandidate) -> ScoredFeature:
    """Like against like: a TV show against the episode length, anything else against the feature."""
    if not cand.runtimes:
        return ScoredFeature("runtime_fit", 0.0, "no candidate runtime")
    if cand.kind == "tv":
        return _episode_runtime_fit(facts.structure, cand.runtimes)
    return _feature_runtime_fit(facts, cand.runtimes)


# --- kind, agreement, set -----------------------------------------------------------------------------------------

_KIND_SIGN = {"tv": 1.0, "movie": -1.0, "music": 0.0}


def kind_fit(facts: DiscFacts, cand: WorkCandidate) -> ScoredFeature:
    """A TV candidate gains from a TV-looking disc, a movie from a movie-looking one."""
    return ScoredFeature("kind_fit", _KIND_SIGN[cand.kind] * (2 * facts.p_tv - 1), f"p_tv {facts.p_tv:.2f}")


# By distinct provider count; three or more agree in full.
_AGREEMENT = {0: 0.0, 1: 0.0, 2: 0.6}
AGREEMENT_FULL = 1.0


def provider_agreement(facts: DiscFacts, cand: WorkCandidate) -> ScoredFeature:
    count = len({m.provider for m in cand.members})
    return ScoredFeature("provider_agreement", _AGREEMENT.get(count, AGREEMENT_FULL), f"{count} providers")


def set_fit(facts: DiscFacts, cand: WorkCandidate) -> ScoredFeature:
    """Whether the candidate's season holds the disc set. Providers report a series' episode total but no
    per-season count, so this is unknown (0) for every candidate."""
    return ScoredFeature("set_fit", 0.0, "season episode count unknown")


FEATURES: Mapping[str, Callable[[DiscFacts, WorkCandidate], ScoredFeature]] = MappingProxyType(
    {
        "title_fit": title_fit,
        "year_fit": year_fit,
        "runtime_fit": runtime_fit,
        "kind_fit": kind_fit,
        "provider_agreement": provider_agreement,
        "set_fit": set_fit,
    }
)
