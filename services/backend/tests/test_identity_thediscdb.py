"""TheDiscDB identity source: duration parse, SourceFile join, claim build."""

from __future__ import annotations

import dataclasses
from datetime import datetime, timezone
from typing import Any

import pytest


from arm_backend.identity.sources.thediscdb import (
    build_claims,
    external_imdb_id,
    parse_duration,
    role_for_disc_type,
)
from arm_backend.identity.sources.thediscdb_snapshot import DiscMatch
from arm_common import DiscType
from arm_common.enums import TrackRole
from arm_common.schemas import BdPlaylist, ScanResult, ScanTitle

NOW = datetime(2026, 9, 28, tzinfo=timezone.utc)


def _match(titles: list[dict[str, Any]], kind: str = "movie") -> DiscMatch:
    return DiscMatch(
        kind=kind,
        title_slug="round-midnight-1986",
        release_slug="2022-criterion-blu-ray",
        disc={"ContentHash": "2D61282D8DA5EAC2CA87B451BCE9A055", "Titles": titles},
        metadata={"Title": "Round Midnight", "Year": 1986, "ExternalIds": {"Imdb": "tt0090557", "Tmdb": "14670"}},
        release={"Slug": "2022-criterion-blu-ray"},
    )


def test_parse_duration() -> None:
    assert parse_duration("2:11:34") == 2 * 3600 + 11 * 60 + 34
    assert parse_duration("56:03") == 56 * 60 + 3
    assert parse_duration("") is None
    assert parse_duration("garbage") is None


def test_parse_duration_non_numeric_component_returns_none() -> None:
    # Right shape (2-3 colon-separated parts) but non-numeric -> int() raises
    # ValueError inside the try, caught and treated as unparseable.
    assert parse_duration("aa:bb") is None


@pytest.mark.parametrize(
    ("type_name", "role"),
    [
        ("MainMovie", TrackRole.MAIN),
        ("Episode", TrackRole.EPISODE),
        ("Trailer", TrackRole.TRAILER),
        ("Featurette", TrackRole.FEATURETTE),
        ("DeletedScene", TrackRole.DELETED_SCENE),
        ("BehindTheScenes", TrackRole.BEHIND_THE_SCENES),
        ("Interview", TrackRole.INTERVIEW),
        ("Short", TrackRole.SHORT),
        ("Extra", TrackRole.EXTRA),
        ("Nonsense", TrackRole.EXTRA),
        ("", TrackRole.EXTRA),
    ],
)
def test_role_for_disc_type(type_name: str, role: TrackRole) -> None:
    assert role_for_disc_type(type_name) is role


def test_build_claims_joins_by_source_file() -> None:
    match = _match(
        [
            {
                "SourceFile": "00001.mpls",
                "Duration": "2:11:34",
                "Comment": "Main.mkv",
                "Item": {"Title": "Round Midnight", "Type": "MainMovie"},
            },
            {
                "SourceFile": "00011.mpls",
                "Duration": "0:12:00",
                "Comment": "Making Of.mkv",
                "Item": {"Title": "The Making Of", "Type": "Featurette"},
            },
        ]
    )
    scan = ScanResult(
        disc_type=DiscType.BLURAY,
        titles=[
            ScanTitle(index=0, duration_seconds=7894, source_file="00001.mpls"),
            ScanTitle(index=1, duration_seconds=720, source_file="00011.mpls"),
            ScanTitle(index=2, duration_seconds=30, source_file="00029.mpls"),  # not in db
        ],
    )
    result = build_claims(match, scan, now=NOW)
    assert result.extra["release_slug"] == match.release_slug
    assert result.tracks["0"].role is TrackRole.MAIN
    assert result.tracks["0"].episode_name == "Round Midnight"
    assert result.tracks["0"].season is None
    assert result.tracks["0"].episode is None
    assert result.tracks["0"].filename == "Main.mkv"
    assert result.tracks["0"].selected is True
    assert result.tracks["1"].role is TrackRole.FEATURETTE
    assert "selected" not in result.tracks["1"].model_fields_set
    assert "2" not in result.tracks  # unmatched scan title untouched


def test_build_claims_series_episode_fields() -> None:
    match = _match(
        [
            {
                "SourceFile": "00800.mpls",
                "Duration": "1:06:55",
                "Comment": "1883 S01E01.mkv",
                "Item": {"Title": "1883", "Type": "Episode", "Season": "1", "Episode": "1"},
            }
        ],
        kind="series",
    )
    scan = ScanResult(
        disc_type=DiscType.BLURAY,
        titles=[ScanTitle(index=5, duration_seconds=4015, source_file="00800.mpls")],
    )
    result = build_claims(match, scan, now=NOW)
    assert result.tracks["5"].role is TrackRole.EPISODE
    assert result.tracks["5"].episode_name == "1883"
    assert result.tracks["5"].season == 1
    assert result.tracks["5"].episode == 1
    assert result.tracks["5"].filename == "1883 S01E01.mkv"
    assert result.tracks["5"].selected is True


def test_build_claims_duration_fallback_when_no_source_file() -> None:
    # DVD scans may lack source_file; duration within +-2s joins.
    match = _match(
        [
            {
                "SourceFile": "VTS_01_1.VOB",
                "Duration": "1:30:00",
                "Comment": "Movie.mkv",
                "Item": {"Title": "Movie", "Type": "MainMovie"},
            }
        ]
    )
    scan = ScanResult(
        disc_type=DiscType.DVD,
        titles=[ScanTitle(index=0, duration_seconds=5401, source_file=None)],
    )
    result = build_claims(match, scan, now=NOW)
    assert result.tracks["0"].role is TrackRole.MAIN


def test_build_claims_ambiguous_duration_no_join() -> None:
    # Two scan titles inside the window and no source_file -> ambiguous, skip.
    match = _match(
        [
            {
                "SourceFile": "VTS_01_1.VOB",
                "Duration": "1:30:00",
                "Comment": "Movie.mkv",
                "Item": {"Title": "Movie", "Type": "MainMovie"},
            }
        ]
    )
    scan = ScanResult(
        disc_type=DiscType.DVD,
        titles=[
            ScanTitle(index=0, duration_seconds=5400, source_file=None),
            ScanTitle(index=1, duration_seconds=5401, source_file=None),
        ],
    )
    assert build_claims(match, scan, now=NOW).tracks == {}


def test_build_claims_duration_fallback_ignores_with_source_file() -> None:
    # Duration fallback only considers scan titles with source_file=None.
    # A scan title WITH a source_file within the duration window must NOT
    # be joined by duration fallback.
    match = _match(
        [
            {
                "SourceFile": "VTS_01_1.VOB",
                "Duration": "1:30:00",
                "Comment": "Movie.mkv",
                "Item": {"Title": "Movie", "Type": "MainMovie"},
            }
        ]
    )
    scan = ScanResult(
        disc_type=DiscType.DVD,
        titles=[
            # This has a source_file, so duration fallback should skip it.
            ScanTitle(index=0, duration_seconds=5401, source_file="VTS_02_1.VOB"),
        ],
    )
    result = build_claims(match, scan, now=NOW)
    # No join by duration fallback since the title has a source_file.
    assert result.tracks == {}


def test_build_claims_skips_non_dict_title_entry() -> None:
    # Malformed third-party JSON: a non-dict entry in Titles must be skipped,
    # not raise (AttributeError on entry.get would otherwise 500 identify).
    match = _match(
        [
            "not a dict",
            {
                "SourceFile": "00001.mpls",
                "Duration": "2:11:34",
                "Comment": "Main.mkv",
                "Item": {"Title": "Round Midnight", "Type": "MainMovie"},
            },
        ]
    )
    scan = ScanResult(
        disc_type=DiscType.BLURAY,
        titles=[ScanTitle(index=0, duration_seconds=7894, source_file="00001.mpls")],
    )
    result = build_claims(match, scan, now=NOW)
    assert result.tracks["0"].role is TrackRole.MAIN


def test_build_claims_non_dict_item_treated_as_missing() -> None:
    # Item present but not a dict (upstream layout drift) -> treated as {}.
    match = _match(
        [
            {
                "SourceFile": "00001.mpls",
                "Duration": "2:11:34",
                "Comment": "Main.mkv",
                "Item": "also not a dict",
            }
        ]
    )
    scan = ScanResult(
        disc_type=DiscType.BLURAY,
        titles=[ScanTitle(index=0, duration_seconds=7894, source_file="00001.mpls")],
    )
    result = build_claims(match, scan, now=NOW)
    assert result.tracks["0"].role is TrackRole.EXTRA
    assert result.tracks["0"].episode_name is None


def test_build_claims_selects_only_main_and_episodes() -> None:
    # Featurette fixture:
    # a Featurette entry must produce a claim WITHOUT `selected` in model_fields_set.
    match = _match(
        [
            {
                "SourceFile": "00001.mpls",
                "Duration": "2:11:34",
                "Comment": "bonus.mkv",
                "Item": {"Title": "Behind the Scenes", "Type": "Featurette"},
            }
        ]
    )
    scan = ScanResult(
        disc_type=DiscType.BLURAY,
        titles=[ScanTitle(index=0, duration_seconds=7894, source_file="00001.mpls")],
    )
    result = build_claims(match, scan, now=NOW)
    assert result.tracks["0"].role is TrackRole.FEATURETTE
    assert "selected" not in result.tracks["0"].model_fields_set


def test_build_claims_malformed_season_episode_ignored() -> None:
    # Malformed Season/Episode (e.g. non-numeric) must not raise; the field
    # is simply absent from the claim. No Comment key here either, exercising
    # the "no filename" path.
    match = _match(
        [
            {
                "SourceFile": "00001.mpls",
                "Duration": "2:11:34",
                "Item": {
                    "Title": "Round Midnight",
                    "Type": "MainMovie",
                    "Season": "garbage",
                    "Episode": "also_garbage",
                },
            }
        ]
    )
    scan = ScanResult(
        disc_type=DiscType.BLURAY,
        titles=[ScanTitle(index=0, duration_seconds=7894, source_file="00001.mpls")],
    )
    result = build_claims(match, scan, now=NOW)
    assert "season" not in result.tracks["0"].model_fields_set
    assert "episode" not in result.tracks["0"].model_fields_set
    assert "filename" not in result.tracks["0"].model_fields_set


def test_build_claims_duration_fallback_unparseable_duration_no_join() -> None:
    # No SourceFile match, and the disc entry's own Duration is unparseable
    # -> the duration-fallback branch bails before it can even look for
    # candidates.
    match = _match(
        [
            {
                "SourceFile": "nomatch.mpls",
                "Duration": "garbage",
                "Comment": "Movie.mkv",
                "Item": {"Title": "Movie", "Type": "MainMovie"},
            }
        ]
    )
    scan = ScanResult(
        disc_type=DiscType.DVD,
        titles=[ScanTitle(index=0, duration_seconds=5401, source_file="other.mpls")],
    )
    assert build_claims(match, scan, now=NOW).tracks == {}


def test_build_claims_duplicate_ref_first_entry_wins() -> None:
    # Two disc entries joining to the same scan title (e.g. a duplicated
    # SourceFile in TheDiscDB data) -> the first entry's claim wins; the
    # second is skipped rather than flip-flopping the claim.
    match = _match(
        [
            {
                "SourceFile": "00001.mpls",
                "Duration": "2:11:34",
                "Comment": "Main.mkv",
                "Item": {"Title": "Round Midnight", "Type": "MainMovie"},
            },
            {
                "SourceFile": "00001.mpls",
                "Duration": "2:11:34",
                "Comment": "Duplicate.mkv",
                "Item": {"Title": "Duplicate", "Type": "Episode"},
            },
        ]
    )
    scan = ScanResult(
        disc_type=DiscType.BLURAY,
        titles=[ScanTitle(index=0, duration_seconds=7894, source_file="00001.mpls")],
    )
    result = build_claims(match, scan, now=NOW)
    assert len(result.tracks) == 1
    assert result.tracks["0"].role is TrackRole.MAIN
    assert result.tracks["0"].episode_name == "Round Midnight"


def test_external_imdb_id_returns_id() -> None:
    match = _match([])
    assert external_imdb_id(match) == "tt0090557"


def test_external_imdb_id_malformed_external_ids_returns_none() -> None:
    # ExternalIds as a non-dict (malformed third-party JSON) must not raise.
    match = DiscMatch(
        kind="movie",
        title_slug="x",
        release_slug="y",
        disc={"ContentHash": "X", "Titles": []},
        metadata={"ExternalIds": "garbage"},
        release={},
    )
    assert external_imdb_id(match) is None


def _release_match(**overrides: Any) -> DiscMatch:
    base: dict[str, Any] = dict(
        kind="movie", title_slug="round-midnight-1986", release_slug="r", disc={}, metadata={}, release={}
    )
    base.update(overrides)
    return DiscMatch(**base)


def test_release_kind_maps_thediscdb_directories() -> None:
    from arm_backend.identity.sources.thediscdb import release_kind

    assert release_kind(_release_match(kind="movies")) == "movie"
    assert release_kind(_release_match(kind="movie")) == "movie"
    assert release_kind(_release_match(kind="series")) == "tv"
    assert release_kind(_release_match(kind="tv")) == "tv"


def test_release_identity_prefers_metadata_then_slug() -> None:
    from arm_backend.identity.sources.thediscdb import release_identity

    assert release_identity(_release_match(metadata={"Title": "Round Midnight", "Year": 1986})) == (
        "Round Midnight",
        1986,
    )
    assert release_identity(_release_match(metadata={"Title": "Round Midnight", "Year": "1986"})) == (
        "Round Midnight",
        1986,
    )
    assert release_identity(_release_match(metadata={}, title_slug="round-midnight-1986")) == ("Round Midnight", 1986)
    assert release_identity(_release_match(metadata={}, title_slug="lost")) == ("Lost", None)
    assert release_identity(_release_match(metadata={}, title_slug="")) == (None, None)


def test_release_identity_keeps_a_title_that_ends_in_a_year() -> None:
    """The slug's trailing number is a year suffix, not the tail of the title
    -- unless it is. This names the completed folder (ripper `miss_title`), so
    "Blade Runner 2049" must not become "Blade Runner"."""
    from arm_backend.identity.sources.thediscdb import release_identity

    # Past the 2029 cap the dispatcher's own year-suffix regex uses.
    assert release_identity(_release_match(metadata={}, title_slug="blade-runner-2049")) == ("Blade Runner 2049", None)
    # TheDiscDB's own Year settles the ambiguous ones either way.
    assert release_identity(_release_match(metadata={"Year": 2017}, title_slug="blade-runner-2049")) == (
        "Blade Runner 2049",
        2017,
    )
    assert release_identity(_release_match(metadata={"Year": 2017}, title_slug="blade-runner-2049-2017")) == (
        "Blade Runner 2049",
        2017,
    )
    assert release_identity(_release_match(metadata={"Year": 1975}, title_slug="death-race-2000")) == (
        "Death Race 2000",
        1975,
    )
    # A year-only title keeps its suffix read as the year, the one reading the
    # slug alone supports.
    assert release_identity(_release_match(metadata={}, title_slug="1917-2019")) == ("1917", 2019)


def test_release_result_builds_the_thediscdb_identity() -> None:
    from arm_backend.identity.sources.thediscdb import release_result

    result = release_result(_release_match(kind="series", metadata={"Title": "Round Midnight", "Year": 1986}), "tt1")
    assert result is not None
    assert (result.title, result.year, result.kind, result.provider) == ("Round Midnight", 1986, "tv", "thediscdb")
    assert result.payload == {"imdb_id": "tt1", "thediscdb_release": "r"}
    assert release_result(_release_match(title_slug=""), "tt1") is None


def _episodes(season: str, count: int = 3) -> list[dict[str, Any]]:
    return [
        {
            "SourceFile": f"0000{i}.mpls",
            "Duration": "0:45:00",
            "Item": {"Type": "Episode", "Season": season, "Episode": str(i)},
        }
        for i in range(1, count + 1)
    ]


_EPISODES_S3 = _episodes("3")


def _scan(titles: list[dict[str, Any]]) -> ScanResult:
    return ScanResult(
        disc_type=DiscType.BLURAY,
        titles=[ScanTitle(index=i, duration_seconds=2700, source_file=t["SourceFile"]) for i, t in enumerate(titles)],
    )


def test_build_claims_claims_the_season_and_disc_for_a_single_season_release() -> None:
    match = _match(_EPISODES_S3, kind="series")
    match.disc["Index"] = 2
    match.release_seasons = [3]
    claims = build_claims(match, _scan(_EPISODES_S3), now=NOW)
    assert claims.job.season == 3 and claims.job.disc_number == 2


def test_build_claims_skips_disc_number_for_a_multi_season_release() -> None:
    match = _match(_EPISODES_S3, kind="series")
    match.disc["Index"] = 14
    match.release_seasons = [1, 2, 3, 4]
    claims = build_claims(match, _scan(_EPISODES_S3), now=NOW)
    assert claims.job.season == 3 and claims.job.disc_number is None


def test_build_claims_skips_disc_number_when_index_is_not_an_int() -> None:
    match = _match(_EPISODES_S3, kind="series")
    match.disc["Index"] = "two"
    match.release_seasons = [3]
    claims = build_claims(match, _scan(_EPISODES_S3), now=NOW)
    assert claims.job.season == 3 and claims.job.disc_number is None


def test_build_claims_claims_no_season_when_titles_span_seasons() -> None:
    titles = _episodes("3", 2) + [
        {"SourceFile": "00009.mpls", "Duration": "0:45:00", "Item": {"Type": "Episode", "Season": "4", "Episode": "1"}}
    ]
    claims = build_claims(_match(titles, kind="series"), _scan(titles), now=NOW)
    assert claims.job.season is None


def test_build_claims_ignores_the_season_of_non_episode_titles() -> None:
    titles = _episodes("3", 2) + [
        {"SourceFile": "00009.mpls", "Duration": "0:05:00", "Item": {"Type": "Extra", "Season": "9"}}
    ]
    claims = build_claims(_match(titles, kind="series"), _scan(titles), now=NOW)
    assert claims.job.season == 3


# --- structure scans: claims are keyed by title ref, and an angle-ambiguous entry joins nothing ---


def _bd_structure_scan(*playlists: tuple[str, int, int]) -> ScanResult:
    """A structure scan with (name, seconds, extra angles) playlists."""
    return ScanResult(
        disc_type=DiscType.BLURAY,
        playlists=[
            BdPlaylist(
                name=name,
                clips=[n],
                clip_seconds=[float(seconds)],
                duration_seconds=seconds,
                chapter_count=1,
                angle_clips=[[100 + n]] * angles,
            )
            for n, (name, seconds, angles) in enumerate(playlists, start=1)
        ],
    )


def test_build_claims_keys_a_structure_scan_by_title_ref() -> None:
    match = _match([{"SourceFile": "00001.mpls", "Duration": "2:00:00", "Item": {"Type": "MainMovie"}}])
    scan = _bd_structure_scan(("00001.mpls", 7200, 0))
    assert set(build_claims(match, scan, now=NOW).tracks) == {"00001.mpls"}


def test_build_claims_joins_an_entry_whose_playlist_has_two_angles_to_neither() -> None:
    match = _match(
        [
            {"SourceFile": "00334.mpls", "Duration": "2:43:00", "Item": {"Type": "MainMovie"}},
            {"SourceFile": "00102.mpls", "Duration": "0:04:47", "Item": {"Type": "Featurette"}},
        ]
    )
    scan = _bd_structure_scan(("00334.mpls", 9800, 1), ("00102.mpls", 287, 0))
    claims = build_claims(match, scan, now=NOW)
    assert set(claims.tracks) == {"00102.mpls"}  # no `selected` claim lands on either angle


def _movie_entry(source_file: str, title: str, type_name: str = "MainMovie") -> dict[str, Any]:
    return {"SourceFile": source_file, "Duration": "1:57:00", "Item": {"Title": title, "Type": type_name}}


def _movie_scan(*files: str) -> ScanResult:
    return ScanResult(
        disc_type=DiscType.BLURAY,
        titles=[ScanTitle(index=i, duration_seconds=7020, source_file=f) for i, f in enumerate(files)],
    )


def test_build_claims_two_main_movies_claim_their_titles_as_editions() -> None:
    entries = [_movie_entry("00800.mpls", "Theatrical"), _movie_entry("00801.mpls", "Director's Cut")]
    result = build_claims(_match(entries), _movie_scan("00800.mpls", "00801.mpls"), now=NOW)
    assert result.tracks["0"].edition == "Theatrical"
    assert result.tracks["1"].edition == "Director's Cut"


def test_build_claims_a_single_main_movie_claims_no_edition() -> None:
    entries = [_movie_entry("00800.mpls", "Round Midnight"), _movie_entry("00801.mpls", "Making Of", "Featurette")]
    result = build_claims(_match(entries), _movie_scan("00800.mpls", "00801.mpls"), now=NOW)
    assert "edition" not in result.tracks["0"].model_fields_set
    assert "edition" not in result.tracks["1"].model_fields_set


@pytest.mark.parametrize(
    ("item_title", "edition"),
    [
        ("Round Midnight", None),
        ("round midnight", None),
        ("Round Midnight: The Final Cut", "The Final Cut"),
        ("Round Midnight (Extended Edition)", "Extended Edition"),
        ("Round Midnights", "Round Midnights"),
    ],
)
def test_build_claims_a_main_movie_titled_as_the_film_claims_no_edition(item_title: str, edition: str | None) -> None:
    """TheDiscDB titles a cut after the film as often as after the cut: the film's own name is no edition."""
    entries = [_movie_entry("00800.mpls", item_title), _movie_entry("00801.mpls", "Director's Cut")]
    result = build_claims(_match(entries), _movie_scan("00800.mpls", "00801.mpls"), now=NOW)
    assert result.tracks["0"].edition == edition
    assert ("edition" in result.tracks["0"].model_fields_set) is (edition is not None)
    assert result.tracks["1"].edition == "Director's Cut"


def test_build_claims_editions_of_a_release_with_no_title() -> None:
    """A match that names no film keeps each item's title whole."""
    match = _match([_movie_entry("00800.mpls", "Theatrical"), _movie_entry("00801.mpls", "Director's Cut")])
    match = dataclasses.replace(match, metadata={}, title_slug="")
    result = build_claims(match, _movie_scan("00800.mpls", "00801.mpls"), now=NOW)
    assert result.tracks["0"].edition == "Theatrical"


def test_build_claims_edition_claim_loses_to_a_higher_source() -> None:
    """With the production tiers, an operator's edition outranks TheDiscDB's: the claim only fills a blank."""
    from arm_backend.identity.resolver import resolve
    from arm_backend.identity.sources.registry import SOURCE_TIERS
    from arm_common.schemas.identity import IdentityClaims, SourceClaims, TrackClaim

    entries = [_movie_entry("00800.mpls", "Theatrical"), _movie_entry("00801.mpls", "Director's Cut")]
    disc = build_claims(_match(entries), _movie_scan("00800.mpls", "00801.mpls"), now=NOW)
    manual = SourceClaims(run_at=NOW, status="ok", tracks={"1": TrackClaim(edition="Final Cut")})
    res = resolve(IdentityClaims(sources={"thediscdb": disc, "manual": manual}), tiers=SOURCE_TIERS)
    assert res.tracks["0"]["edition"].value == "Theatrical"
    assert res.tracks["1"]["edition"].value == "Final Cut"
