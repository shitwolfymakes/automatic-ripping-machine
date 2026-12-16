"""ClaimTier table, within-tier order and the post-rip override rule."""

import pytest
from arm_common.schemas.identity import IdentityClaims, SourceClaims

from arm_backend.identify.profiles import PROFILES, IdentifyProfileId
from arm_backend.identify.resolve.fields import IDENTITY_JOB_FIELDS, comparable, current_value, is_column, set_value
from arm_backend.identify.resolve.precedence import (
    DISC_MAP_PREFIX,
    HINT_PREFIX,
    MANUAL,
    PLACEMENT_PREFIX,
    PRESET,
    WORK_PREFIX,
    ClaimTier,
    effective_round,
    known_tier,
    override_ok,
    sort_key,
    tier_of,
)

from arm_common import Job

PROFILE = PROFILES[IdentifyProfileId.MOVIE]


@pytest.mark.parametrize(
    ("source_id", "tier"),
    [
        (MANUAL, ClaimTier.MANUAL),
        (DISC_MAP_PREFIX, ClaimTier.PLACEMENT),
        (f"{PLACEMENT_PREFIX}episode_runtime", ClaimTier.PLACEMENT),
        (f"{WORK_PREFIX}thediscdb", ClaimTier.WORK),
        (f"{HINT_PREFIX}bdmt", ClaimTier.HINT),
        (PRESET, ClaimTier.PRESET),
    ],
)
def test_tier_of_prefixes(source_id: str, tier: ClaimTier) -> None:
    assert tier_of(source_id) is tier


@pytest.mark.parametrize("source_id", ["", "thediscdb", "manual2", "episodes_tmdb", "preset:x"])
def test_unknown_source_rejected(source_id: str) -> None:
    with pytest.raises(ValueError, match="unknown identity source id"):
        tier_of(source_id)


def test_the_disc_map_ranks_among_the_episode_placements() -> None:
    runtime = f"{PLACEMENT_PREFIX}episode_runtime:tmdb"
    claims = IdentityClaims(sources={runtime: SourceClaims(), DISC_MAP_PREFIX: SourceClaims()})

    def ordered(pins: set[str], ranks: dict[str, int]) -> list[str]:
        return sorted(claims.sources, key=lambda s: sort_key(s, claims, pins, ranks))

    assert ordered(set(), {DISC_MAP_PREFIX: 0, runtime: 1}) == [DISC_MAP_PREFIX, runtime]
    assert ordered(set(), {runtime: 0, DISC_MAP_PREFIX: 1}) == [runtime, DISC_MAP_PREFIX]
    assert ordered({runtime}, {DISC_MAP_PREFIX: 0, runtime: 1}) == [runtime, DISC_MAP_PREFIX]


def test_sort_key_orders_within_tier() -> None:
    names = [f"{WORK_PREFIX}{n}" for n in ("a", "b", "c", "d", "e")]
    claims = IdentityClaims(sources={n: SourceClaims() for n in names})
    claims.sources[names[0]] = SourceClaims(suggestion=True)
    ranks = {names[3]: 1, names[2]: 2}
    ordered = sorted(names, key=lambda s: sort_key(s, claims, {names[4]}, ranks))
    # pinned, then ranked clean ones, then unranked clean, then the suggestion
    assert ordered == [names[4], names[3], names[2], names[1], names[0]]


def test_sort_key_tier_outranks_pin() -> None:
    claims = IdentityClaims(sources={MANUAL: SourceClaims(), f"{WORK_PREFIX}x": SourceClaims()})
    ordered = sorted(claims.sources, key=lambda s: sort_key(s, claims, {f"{WORK_PREFIX}x"}, {}))
    assert ordered == [MANUAL, f"{WORK_PREFIX}x"]


@pytest.mark.parametrize(
    ("new", "old", "expected"),
    [
        (SourceClaims(round="post_rip", margin=1.25), SourceClaims(round="scan"), False),
        (SourceClaims(round="post_rip", margin=1.3), SourceClaims(round="scan"), True),
        (SourceClaims(round="post_rip", margin=1.4), SourceClaims(round="scan"), True),
        (SourceClaims(round="post_rip"), SourceClaims(round="scan"), False),
        (SourceClaims(round="scan", margin=9.0), SourceClaims(round="scan"), False),
        (SourceClaims(round="post_rip", margin=9.0), SourceClaims(round="post_rip"), False),
        (SourceClaims(round="post_rip", margin=9.0), SourceClaims(), True),  # no round counts as scan
    ],
)
def test_override_needs_margin_1_3(new: SourceClaims, old: SourceClaims, expected: bool) -> None:
    assert override_ok(new, old, PROFILE) is expected


def test_identity_job_fields_cover_all_nine() -> None:
    assert set(IDENTITY_JOB_FIELDS) == {
        "title", "year", "end_year", "media_type", "external_ids", "poster_url", "season", "disc_number",
        "disc_total",
    }  # fmt: skip
    assert IDENTITY_JOB_FIELDS["external_ids"] == "metadata_json.identity.external_ids"
    assert IDENTITY_JOB_FIELDS["end_year"] == "metadata_json.identity.facts.end_year"
    assert is_column("title") and not is_column("end_year")


def test_current_value_reads_columns_and_metadata_paths() -> None:
    job = Job(id="j", drive_id="d", title="X", metadata_json={"identity": {"facts": {"end_year": 1999}}})
    assert current_value(job, "title") == "X"
    assert current_value(job, "end_year") == 1999
    assert current_value(job, "external_ids") is None
    job.metadata_json = {"identity": "oops"}
    assert current_value(job, "end_year") is None


def test_known_tier_is_none_for_an_unknown_id() -> None:
    assert known_tier("thediscdb") is None
    assert known_tier(f"{WORK_PREFIX}x") is ClaimTier.WORK


def test_set_value_writes_columns_and_metadata_paths() -> None:
    job = Job(id="j", drive_id="d", metadata_json={"identity": {"provider": "tmdb"}, "other": 1})
    set_value(job, "title", "X")
    set_value(job, "end_year", 1999)
    set_value(job, "external_ids", {"imdb": "tt1"})
    assert job.title == "X"
    assert job.metadata_json == {
        "identity": {"provider": "tmdb", "facts": {"end_year": 1999}, "external_ids": {"imdb": "tt1"}},
        "other": 1,
    }
    set_value(job, "end_year", None)
    assert job.metadata_json["identity"]["facts"] == {}


def test_set_value_builds_missing_containers() -> None:
    job = Job(id="j", drive_id="d", metadata_json=None)
    set_value(job, "end_year", 2001)
    assert job.metadata_json == {"identity": {"facts": {"end_year": 2001}}}


def test_comparable_ignores_blank_ids() -> None:
    assert comparable({"imdb": "tt1"}) == comparable({"imdb": "tt1", "tmdb": None})
    assert comparable(3) == 3


def test_effective_round_defaults_to_scan() -> None:
    assert effective_round(SourceClaims()) == "scan"
    assert effective_round(SourceClaims(round="post_rip")) == "post_rip"


def test_override_ok_treats_a_roundless_old_result_as_scan() -> None:
    new = SourceClaims(round="post_rip", margin=1.5)
    assert override_ok(new, SourceClaims(), PROFILE) is True
    assert override_ok(SourceClaims(margin=1.5), SourceClaims(), PROFILE) is False
