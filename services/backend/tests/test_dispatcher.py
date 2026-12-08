"""Dispatcher routing rules — uses respx to mock all three providers."""

import json
import re
from datetime import date

import httpx
import pytest
import respx

from tests._services import make_dispatcher
from arm_backend.metadata.base import LookupNoMatch, MatchKind, MetadataResult
from arm_backend.external_http import LookupMiss, LookupTimeout, _BudgetSpent
from arm_backend.metadata.volume_label import normalize_volume_label, release_year_pattern
from arm_common import Config, DiscType
from arm_common.schemas import ExternalIds, ScanResult


def _config(**overrides) -> Config:
    base = dict(
        id=1,
        tmdb_api_key="tmdb-k",
        omdb_api_key="omdb-k",
        musicbrainz_user_agent="arm-test/0.0 (t@example.com)",
    )
    base.update(overrides)
    return Config(**base)


def test_normalize_underscores_and_year():
    title, year = normalize_volume_label("THE_MATRIX_1999")
    assert title == "THE MATRIX"
    assert year == 1999


def test_normalize_no_year():
    title, year = normalize_volume_label("DVD_VIDEO")
    assert title == "DVD VIDEO"
    assert year is None


@pytest.mark.parametrize(
    ("label", "expected"),
    [
        # Issue #466: a number that is part of the title is not its year.
        ("BLADE_RUNNER_2049", ("BLADE RUNNER 2049", None)),
        ("1917", ("1917", None)),
        ("2001_A_SPACE_ODYSSEY", ("2001 A SPACE ODYSSEY", None)),
        ("THE_MATRIX_1999", ("THE MATRIX", 1999)),
        # A title number followed by a real release year.
        ("2001_A_SPACE_ODYSSEY_1968", ("2001 A SPACE ODYSSEY", 1968)),
        ("1917_2019", ("1917", 2019)),
        ("THE_MATRIX_(1999)", ("THE MATRIX", 1999)),
        ("THE MATRIX (1999)", ("THE MATRIX", 1999)),
        ("THE-MATRIX-1999", ("THE-MATRIX", 1999)),
        # A year followed only by edition markers is still the year; the markers go with it.
        ("HEAT_1995_WS", ("HEAT", 1995)),
        ("HEAT_1995_16X9", ("HEAT", 1995)),
        ("HEAT_1995_4K", ("HEAT", 1995)),
        ("HEAT_1995_UHD", ("HEAT", 1995)),
        ("MOVIE_1999_SKU123", ("MOVIE", 1999)),
        ("BATMAN_1989_REMASTERED", ("BATMAN", 1989)),
        # A year before season / disc markers (as label_parser reads them) is still
        # the year, and the label stays whole so the discs of one set tell apart.
        ("THE_MATRIX_1999_DISC_2", ("THE MATRIX 1999 DISC 2", 1999)),
        ("ALIENS_1986_SE_D2", ("ALIENS 1986 SE D2", 1986)),
        ("THE_OFFICE_2005_S1_D1", ("THE OFFICE 2005 S1 D1", 2005)),
        ("THE_OFFICE_2005_S1_D2", ("THE OFFICE 2005 S1 D2", 2005)),
        ("LOST_2004_S2D3", ("LOST 2004 S2D3", 2004)),
        ("WONDER_WOMAN_1984_D1", ("WONDER WOMAN 1984 D1", 1984)),
        ("SPACE_1999_S1_D1", ("SPACE 1999 S1 D1", 1999)),
        ("SHERLOCK_2010_S1D1", ("SHERLOCK 2010 S1D1", 2010)),
        ("MOVIE_(2001)_DISC1", ("MOVIE (2001) DISC1", 2001)),
        ("THE_THING_1982_DISC_1_OF_2", ("THE THING 1982 DISC 1 OF 2", 1982)),
        ("HEAT_1995_D_1", ("HEAT 1995 D 1", 1995)),
        ("HEAT_1995_SEASON_1_DISC_2", ("HEAT 1995 SEASON 1 DISC 2", 1995)),
        ("SHOW_2010_S01", ("SHOW 2010 S01", 2010)),
        # Aspect and SKU tokens are ignored around the markers, as parse_label ignores them.
        ("COLUMBO_1971_S1_D1_16X9", ("COLUMBO 1971 S1 D1 16X9", 1971)),
        ("MOVIE_1999_SKU123_D1", ("MOVIE 1999 SKU123 D1", 1999)),
        # A year followed by anything else is ambiguous: left in the title.
        ("HOUSE_1986_1", ("HOUSE 1986 1", None)),
        # A whole-label year with punctuation is the title, not a suffix.
        ("(1999)", ("(1999)", None)),
        ("-1999", ("-1999", None)),
        # Glued to a word, or a longer digit run: not a year token.
        ("MATRIX1999", ("MATRIX1999", None)),
        ("MOVIE_12345", ("MOVIE 12345", None)),
        # Non-year trailing numbers stay in the title.
        ("MOVIE_5000", ("MOVIE 5000", None)),
        ("MOVIE_DISC_2", ("MOVIE DISC 2", None)),
        # Markers without a year stay in the title, so discs of one set still tell apart.
        ("LOST_S2D3", ("LOST S2D3", None)),
        ("STAR_WARS_R2_D2", ("STAR WARS R2 D2", None)),
        ("SERIES_VOL_3", ("SERIES VOL 3", None)),
        ("SHOW_S01", ("SHOW S01", None)),
        ("HEAT_4K", ("HEAT 4K", None)),
        # Disc markers with no title or no year before them.
        ("1999_D1", ("1999 D1", None)),
        ("MOVIE_X_D1", ("MOVIE X D1", None)),
    ],
)
def test_normalize_year_only_from_trailing_year_token(label, expected):
    assert normalize_volume_label(label) == expected


@pytest.mark.parametrize(
    ("last_year", "inside", "outside"),
    [
        (2027, ["1900", "1999", "2000", "2019", "2020", "2027"], ["1899", "2028", "2049", "2100"]),
        (2030, ["2029", "2030"], ["2031", "2039"]),
        (2005, ["1999", "2000", "2005"], ["2006", "2010"]),
    ],
)
def test_release_year_pattern_spans_1900_to_the_last_year(last_year, inside, outside):
    pattern = re.compile(rf"^{release_year_pattern(last_year)}$")
    assert all(pattern.match(y) for y in inside)
    assert not any(pattern.match(y) for y in outside)


def test_the_release_year_bound_is_next_year():
    nxt = date.today().year + 1
    assert normalize_volume_label(f"MOVIE_{nxt}") == ("MOVIE", nxt)
    assert normalize_volume_label(f"MOVIE_{nxt + 1}") == (f"MOVIE {nxt + 1}", None)


def test_normalize_strips_ntsc_token():
    # `_NTSC` at end, before a year, and case-insensitively — all should drop out.
    assert normalize_volume_label("THE_MATRIX_NTSC") == ("THE MATRIX", None)
    assert normalize_volume_label("THE_MATRIX_NTSC_1999") == ("THE MATRIX", 1999)
    assert normalize_volume_label("the_matrix_ntsc") == ("the matrix", None)
    # But not when it's a substring of a larger word.
    assert normalize_volume_label("MR_NTSCH") == ("MR NTSCH", None)


def test_normalize_strips_bluray_branding():
    # Underscore-, hyphen-, and space-delimited forms, with/without the
    # trademark glyph, case-insensitively — all should drop out.
    assert normalize_volume_label("THE_MATRIX_BLU_RAY") == ("THE MATRIX", None)
    assert normalize_volume_label("THE_MATRIX_BLU_RAY_1999") == ("THE MATRIX", 1999)
    assert normalize_volume_label("Movie - Blu-rayTM") == ("Movie", None)
    assert normalize_volume_label("Movie - BLU-RAY") == ("Movie", None)
    assert normalize_volume_label("Movie Blu-ray™") == ("Movie", None)
    assert normalize_volume_label("MOVIE_BLURAY") == ("MOVIE", None)
    # But a title that merely starts with "Blu" is left intact.
    assert normalize_volume_label("BLUE_VELVET") == ("BLUE VELVET", None)


def test_normalize_strips_bd_token():
    # `_BD` at end and before a year drops out; substrings don't.
    assert normalize_volume_label("THE_MATRIX_BD") == ("THE MATRIX", None)
    assert normalize_volume_label("THE_MATRIX_BD_1999") == ("THE MATRIX", 1999)
    assert normalize_volume_label("the_matrix_bd") == ("the matrix", None)
    # Not when it's a substring of a larger token (e.g. a BDRIP marker).
    assert normalize_volume_label("MOVIE_BDRIP") == ("MOVIE BDRIP", None)


def test_normalize_preserves_unicode_titles():
    # NFKC keeps accents and non-Latin scripts intact so worldwide titles
    # still reach the providers (year still extracted where present).
    assert normalize_volume_label("Amélie_2001") == ("Amélie", 2001)
    assert normalize_volume_label("Café") == ("Café", None)
    assert normalize_volume_label("Война_и_мир") == ("Война и мир", None)
    assert normalize_volume_label("君の名は_2016") == ("君の名は", 2016)
    # But compatibility glyphs still fold: ™ → "TM", full-width → half-width.
    assert normalize_volume_label("Movie Blu-ray™") == ("Movie", None)
    assert normalize_volume_label("ＴＨＥ_ＭＡＴＲＩＸ_1999") == ("THE MATRIX", 1999)


@respx.mock
async def test_dispatcher_dvd_tmdb_movie_hit():
    respx.get("https://api.themoviedb.org/3/search/movie").mock(
        return_value=httpx.Response(200, json={"results": [{"title": "The Matrix", "release_date": "1999-03-31"}]})
    )
    async with httpx.AsyncClient() as client:
        dispatcher = make_dispatcher(client)
        scan = ScanResult(disc_type=DiscType.DVD, volume_label="THE_MATRIX_1999")
        result = await dispatcher.identify(scan, _config())
    assert result is not None
    assert result.title == "The Matrix"
    assert result.kind == "movie"


@respx.mock
async def test_dispatcher_falls_back_through_providers():
    respx.get("https://api.themoviedb.org/3/search/movie").mock(return_value=httpx.Response(200, json={"results": []}))
    respx.get("https://api.themoviedb.org/3/search/tv").mock(return_value=httpx.Response(200, json={"results": []}))
    respx.get("https://www.omdbapi.com/").mock(
        return_value=httpx.Response(
            200,
            json={"Response": "True", "Title": "Found Via OMDB", "Year": "1995"},
        )
    )
    async with httpx.AsyncClient() as client:
        dispatcher = make_dispatcher(client)
        scan = ScanResult(disc_type=DiscType.DVD, volume_label="OBSCURE_TITLE")
        result = await dispatcher.identify(scan, _config())
    assert result is not None
    assert result.title == "Found Via OMDB"


@respx.mock
async def test_dispatcher_all_miss_returns_none():
    respx.get("https://api.themoviedb.org/3/search/movie").mock(return_value=httpx.Response(200, json={"results": []}))
    respx.get("https://api.themoviedb.org/3/search/tv").mock(return_value=httpx.Response(200, json={"results": []}))
    respx.get("https://www.omdbapi.com/").mock(
        return_value=httpx.Response(200, json={"Response": "False", "Error": "no"})
    )
    async with httpx.AsyncClient() as client:
        dispatcher = make_dispatcher(client)
        scan = ScanResult(disc_type=DiscType.DVD, volume_label="NOPE")
        result = await dispatcher.identify(scan, _config(episode_sources=["tmdb"]))
    assert result is None


@respx.mock
async def test_dispatcher_cd_with_an_html_reply_from_musicbrainz_is_a_miss_not_a_crash():
    """A proxy error page answering 200 is one provider's error: identify
    ends without a match instead of raising (which answered the ripper 500
    and left it retrying with the drive held)."""
    respx.get("https://musicbrainz.org/ws/2/discid/abc123").mock(
        return_value=httpx.Response(200, text="<html>Proxy error</html>")
    )
    async with httpx.AsyncClient() as client:
        dispatcher = make_dispatcher(client)
        scan = ScanResult(disc_type=DiscType.CD, musicbrainz_disc_id="abc123")
        result = await dispatcher.identify(scan, _config())
    assert result is None
    assert [(a["source"], a["outcome"]) for a in dispatcher.last_attempts] == [("musicbrainz", "error")]


@respx.mock
async def test_dispatcher_html_reply_from_one_provider_does_not_stop_the_walk():
    respx.get("https://api.themoviedb.org/3/search/movie").mock(return_value=httpx.Response(200, json={"results": []}))
    respx.get("https://api.themoviedb.org/3/search/tv").mock(return_value=httpx.Response(200, json={"results": []}))
    respx.get("https://www.omdbapi.com/").mock(return_value=httpx.Response(200, text="<html>captive portal</html>"))
    async with httpx.AsyncClient() as client:
        dispatcher = make_dispatcher(client)
        scan = ScanResult(disc_type=DiscType.DVD, volume_label="OBSCURE_TITLE")
        result = await dispatcher.identify(scan, _config(episode_sources=["tmdb"]))
    assert result is None
    assert ("omdb", "error") in [(a["source"], a["outcome"]) for a in dispatcher.last_attempts]


async def test_dispatcher_data_short_circuits():
    async with httpx.AsyncClient() as client:
        dispatcher = make_dispatcher(client)
        scan = ScanResult(disc_type=DiscType.DATA, volume_label="WHATEVER")
        result = await dispatcher.identify(scan, _config())
    assert result is None


async def test_dispatcher_unknown_short_circuits():
    async with httpx.AsyncClient() as client:
        dispatcher = make_dispatcher(client)
        scan = ScanResult(disc_type=DiscType.UNKNOWN)
        result = await dispatcher.identify(scan, _config())
    assert result is None


@respx.mock
async def test_dispatcher_cd_uses_only_musicbrainz():
    respx.get("https://musicbrainz.org/ws/2/discid/some-disc").mock(
        return_value=httpx.Response(200, json={"releases": [{"title": "Album", "date": "1990-05-01"}]})
    )
    async with httpx.AsyncClient() as client:
        dispatcher = make_dispatcher(client)
        scan = ScanResult(disc_type=DiscType.CD, musicbrainz_disc_id="some-disc")
        result = await dispatcher.identify(scan, _config())
    assert result is not None
    assert result.kind == "music"


async def test_dispatcher_cd_without_disc_id_misses():
    async with httpx.AsyncClient() as client:
        dispatcher = make_dispatcher(client)
        scan = ScanResult(disc_type=DiscType.CD)
        result = await dispatcher.identify(scan, _config())
    assert result is None


@respx.mock
async def test_omdb_config_key_used_by_dispatcher():
    """OMDb key is read directly from cfg.omdb_api_key — no env override."""
    respx.get("https://api.themoviedb.org/3/search/movie").mock(return_value=httpx.Response(200, json={"results": []}))
    respx.get("https://api.themoviedb.org/3/search/tv").mock(return_value=httpx.Response(200, json={"results": []}))
    omdb_route = respx.get("https://www.omdbapi.com/").mock(
        return_value=httpx.Response(
            200,
            json={"Response": "True", "Title": "Config Hit", "Year": "2001"},
        )
    )

    async with httpx.AsyncClient() as client:
        dispatcher = make_dispatcher(client)
        scan = ScanResult(disc_type=DiscType.DVD, volume_label="OBSCURE")
        result = await dispatcher.identify(scan, _config(omdb_api_key="from-config"))
    assert result is not None
    assert result.title == "Config Hit"
    assert omdb_route.calls.last.request.url.params["apikey"] == "from-config"


async def test_identify_tries_title_hint_before_volume_label(monkeypatch):
    """The dispatcher searches the hint title first; a hit there must not
    reach the label-derived title at all."""
    from arm_backend.metadata import sources as sources_mod
    from arm_backend.metadata.base import MetadataResult

    searched_titles: list[str] = []

    class FakeTMDB:
        def __init__(self, api_key, http):  # matches TMDBClient signature
            pass

        async def search_movie(self, title, year):
            searched_titles.append(title)
            return None

        async def search_tv(self, title):
            searched_titles.append(title)
            if title == "the west wing":
                return MetadataResult(title="The West Wing", year=1999, kind="tv")
            return None

    monkeypatch.setattr(sources_mod, "TMDBClient", FakeTMDB)
    async with httpx.AsyncClient() as client:
        dispatcher = make_dispatcher(client)
        scan = ScanResult(disc_type=DiscType.DVD, volume_label="WW_S3D2")
        # TVmaze is keyless and in the default TV list; pin the TV walk to TMDb so this test stays about TMDb ordering and never reaches the network.
        result = await dispatcher.identify(
            scan, _config(omdb_api_key=None, episode_sources=["tmdb"]), title_hint="the west wing"
        )
    assert result is not None and result.title == "The West Wing"
    assert searched_titles[0] == "the west wing"
    # The label-derived title ("WW S3D2") must never have been searched.
    assert "WW S3D2" not in searched_titles


async def test_identify_falls_back_to_label_when_hint_misses(monkeypatch):
    """A hint that misses on every provider falls back to the normalized
    volume-label title as the next candidate."""
    from arm_backend.metadata import sources as sources_mod
    from arm_backend.metadata.base import MetadataResult

    searched_titles: list[str] = []

    class FakeTMDB:
        def __init__(self, api_key, http):
            pass

        async def search_movie(self, title, year):
            searched_titles.append(title)
            return None

        async def search_tv(self, title):
            searched_titles.append(title)
            if title == "WW S3D2":
                return MetadataResult(title="The West Wing", year=1999, kind="tv")
            return None

    monkeypatch.setattr(sources_mod, "TMDBClient", FakeTMDB)
    async with httpx.AsyncClient() as client:
        dispatcher = make_dispatcher(client)
        scan = ScanResult(disc_type=DiscType.DVD, volume_label="WW_S3D2")
        result = await dispatcher.identify(
            scan, _config(omdb_api_key=None, episode_sources=["tmdb"]), title_hint="wrong hint"
        )
    assert result is not None and result.title == "The West Wing"
    assert searched_titles[0] == "wrong hint"
    assert searched_titles[-1] == "WW S3D2"


async def test_identify_dedupes_hint_equal_to_label(monkeypatch):
    """Realistic pairing: a BD title hint ("arrival", from bd_meta name
    "Arrival") equal to the normalised label title (volume_label "ARRIVAL",
    case-insensitive) is searched only once per provider call, not once per
    candidate."""
    from arm_backend.metadata import sources as sources_mod

    call_counts: dict[str, int] = {}

    class FakeTMDB:
        def __init__(self, api_key, http):
            pass

        async def search_movie(self, title, year):
            call_counts[title] = call_counts.get(title, 0) + 1
            return None

        async def search_tv(self, title):
            call_counts[title] = call_counts.get(title, 0) + 1
            return None

    monkeypatch.setattr(sources_mod, "TMDBClient", FakeTMDB)
    async with httpx.AsyncClient() as client:
        dispatcher = make_dispatcher(client)
        scan = ScanResult(disc_type=DiscType.DVD, volume_label="ARRIVAL")
        result = await dispatcher.identify(
            scan, _config(omdb_api_key=None, episode_sources=["tmdb"]), title_hint="arrival"
        )
    assert result is None
    # movie + tv called once each, for the hint's own casing — the label
    # candidate ("ARRIVAL") was deduped away (same casefold key).
    assert call_counts == {"arrival": 2}


async def test_identify_hint_is_tv_searches_tv_before_movie(monkeypatch):
    """A season-shaped hint (title_hint_is_tv=True) searches TMDb TV first for
    that candidate, so a TV-shaped label like `LOST_S2D3` doesn't mismatch to
    TMDb's top movie hit."""
    from arm_backend.metadata import sources as sources_mod
    from arm_backend.metadata.base import MetadataResult

    call_order: list[str] = []

    class FakeTMDB:
        def __init__(self, api_key, http):
            pass

        async def search_movie(self, title, year):
            call_order.append("movie")
            return None

        async def search_tv(self, title):
            call_order.append("tv")
            return MetadataResult(title="Lost", year=2004, kind="tv")

    monkeypatch.setattr(sources_mod, "TMDBClient", FakeTMDB)
    async with httpx.AsyncClient() as client:
        dispatcher = make_dispatcher(client)
        scan = ScanResult(disc_type=DiscType.DVD, volume_label="LOST_S2D3")
        result = await dispatcher.identify(scan, _config(), title_hint="lost", title_hint_is_tv=True)
    assert result is not None and result.title == "Lost"
    assert call_order[0] == "tv"


async def test_identify_hint_not_tv_keeps_movie_first_order(monkeypatch):
    """title_hint_is_tv=False (the default) keeps the existing movie-first
    order for the hint candidate."""
    from arm_backend.metadata import sources as sources_mod
    from arm_backend.metadata.base import MetadataResult

    call_order: list[str] = []

    class FakeTMDB:
        def __init__(self, api_key, http):
            pass

        async def search_movie(self, title, year):
            call_order.append("movie")
            return MetadataResult(title="Arrival", year=2016, kind="movie")

        async def search_tv(self, title):
            call_order.append("tv")
            return None

    monkeypatch.setattr(sources_mod, "TMDBClient", FakeTMDB)
    async with httpx.AsyncClient() as client:
        dispatcher = make_dispatcher(client)
        scan = ScanResult(disc_type=DiscType.DVD, volume_label="ARRIVAL")
        result = await dispatcher.identify(scan, _config(), title_hint="arrival", title_hint_is_tv=False)
    assert result is not None and result.title == "Arrival"
    assert call_order[0] == "movie"


async def test_identify_tv_first_falls_back_to_movie_when_tv_misses(monkeypatch):
    """When title_hint_is_tv=True, the TV search runs first; if it misses,
    the movie search is tried as a fallback, and returns if it hits."""
    from arm_backend.metadata import sources as sources_mod
    from arm_backend.metadata.base import MetadataResult

    call_order: list[str] = []

    class FakeTMDB:
        def __init__(self, api_key, http):
            pass

        async def search_movie(self, title, year):
            call_order.append("movie")
            # Return a movie hit when TV missed
            return MetadataResult(title="Tron", year=1982, kind="movie")

        async def search_tv(self, title):
            call_order.append("tv")
            # TV search misses
            return None

    monkeypatch.setattr(sources_mod, "TMDBClient", FakeTMDB)
    async with httpx.AsyncClient() as client:
        dispatcher = make_dispatcher(client)
        scan = ScanResult(disc_type=DiscType.DVD, volume_label="TRON")
        result = await dispatcher.identify(
            scan, _config(episode_sources=["tmdb"]), title_hint="tron", title_hint_is_tv=True
        )
    assert result is not None and result.title == "Tron"
    # TV was searched first due to tv_first=True, then movie fallback found it
    assert call_order[0] == "tv"
    assert call_order[1] == "movie"


@respx.mock
async def test_identify_hint_is_tv_tvmaze_miss_then_movie_walk():
    """No TMDb key: the TV walk is TVmaze (keyless; a miss here), then the movie
    walk falls to OMDb `type=movie`."""
    tvmaze_route = respx.get("https://api.tvmaze.com/singlesearch/shows").mock(
        return_value=httpx.Response(404, json={})
    )
    omdb_route = respx.get("https://www.omdbapi.com/").mock(
        return_value=httpx.Response(
            200,
            json={"Response": "True", "Title": "Lost", "Year": "2004"},
        )
    )
    async with httpx.AsyncClient() as client:
        dispatcher = make_dispatcher(client)
        scan = ScanResult(disc_type=DiscType.DVD, volume_label="LOST_S2D3")
        result = await dispatcher.identify(scan, _config(tmdb_api_key=None), title_hint="lost", title_hint_is_tv=True)
    assert result is not None and result.title == "Lost" and result.kind == "movie"
    assert tvmaze_route.call_count == 1
    assert omdb_route.call_count == 1
    assert omdb_route.calls.last.request.url.params["type"] == "movie"


@respx.mock
async def test_keyless_install_identifies_tv_through_tvmaze():
    tvmaze_route = respx.get("https://api.tvmaze.com/singlesearch/shows").mock(
        return_value=httpx.Response(200, json={"id": 4607, "name": "Lost", "premiered": "2004-09-22"})
    )
    omdb_route = respx.get("https://www.omdbapi.com/").mock(return_value=httpx.Response(200, json={}))
    tmdb_route = respx.get(url__startswith="https://api.themoviedb.org/").mock(
        return_value=httpx.Response(200, json={})
    )
    async with httpx.AsyncClient() as client:
        dispatcher = make_dispatcher(client)
        scan = ScanResult(disc_type=DiscType.DVD, volume_label="LOST_S2D3")
        result = await dispatcher.identify(scan, _config(tmdb_api_key=None, omdb_api_key=None), prefer_tv=True)
    assert result is not None and result.provider == "tvmaze" and result.title == "Lost"
    assert tvmaze_route.call_count == 1
    assert omdb_route.call_count == 0 and tmdb_route.call_count == 0


@respx.mock
async def test_keyless_install_does_not_take_a_far_tvmaze_match():
    respx.get("https://api.tvmaze.com/singlesearch/shows").mock(
        return_value=httpx.Response(200, json={"id": 4607, "name": "Lost", "premiered": "2004-09-22"})
    )
    async with httpx.AsyncClient() as client:
        dispatcher = make_dispatcher(client)
        scan = ScanResult(disc_type=DiscType.DVD, volume_label="BLADE_RUNNER_1982")
        result = await dispatcher.identify(scan, _config(tmdb_api_key=None, omdb_api_key=None), prefer_tv=True)
    assert result is None


@respx.mock
async def test_identify_hint_is_tv_tmdb_tv_miss_then_movie_walk():
    """With both keys: the TV walk is TMDb TV (miss); the movie walk is TMDb
    movie (miss) then OMDb `type=movie`."""
    respx.get("https://api.themoviedb.org/3/search/tv").mock(return_value=httpx.Response(200, json={"results": []}))
    respx.get("https://api.themoviedb.org/3/search/movie").mock(return_value=httpx.Response(200, json={"results": []}))
    omdb_route = respx.get("https://www.omdbapi.com/").mock(
        return_value=httpx.Response(
            200,
            json={"Response": "True", "Title": "Lost", "Year": "2004"},
        )
    )
    async with httpx.AsyncClient() as client:
        dispatcher = make_dispatcher(client)
        scan = ScanResult(disc_type=DiscType.DVD, volume_label="LOST_S2D3")
        result = await dispatcher.identify(
            scan, _config(episode_sources=["tmdb"]), title_hint="lost", title_hint_is_tv=True
        )
    assert result is not None and result.title == "Lost"
    assert omdb_route.call_count == 1
    assert omdb_route.calls.last.request.url.params["type"] == "movie"


@respx.mock
async def test_identify_hint_not_tv_uses_omdb_movie_when_no_tmdb_key():
    """title_hint_is_tv=False keeps the OMDb `type=movie` param (the
    pre-existing behaviour)."""
    omdb_route = respx.get("https://www.omdbapi.com/").mock(
        return_value=httpx.Response(
            200,
            json={"Response": "True", "Title": "Arrival", "Year": "2016"},
        )
    )
    async with httpx.AsyncClient() as client:
        dispatcher = make_dispatcher(client)
        scan = ScanResult(disc_type=DiscType.DVD, volume_label="ARRIVAL")
        result = await dispatcher.identify(
            scan, _config(tmdb_api_key=None), title_hint="arrival", title_hint_is_tv=False
        )
    assert result is not None and result.title == "Arrival"
    assert omdb_route.calls.last.request.url.params["type"] == "movie"


async def test_identify_hint_candidate_reuses_label_year(monkeypatch):
    """The hint candidate has no year of its own; it must be searched with
    the same year the label candidate parsed (e.g. `ALIEN_1979` narrows
    the hint "alien" to 1979 too), not an unfiltered search."""
    from arm_backend.metadata import sources as sources_mod

    seen_years: dict[str, int | None] = {}

    class FakeTMDB:
        def __init__(self, api_key, http):
            pass

        async def search_movie(self, title, year):
            seen_years[title] = year
            return None

        async def search_tv(self, title):
            return None

    monkeypatch.setattr(sources_mod, "TMDBClient", FakeTMDB)
    async with httpx.AsyncClient() as client:
        dispatcher = make_dispatcher(client)
        scan = ScanResult(disc_type=DiscType.DVD, volume_label="ALIEN_1979")
        result = await dispatcher.identify(
            scan, _config(omdb_api_key=None, episode_sources=["tmdb"]), title_hint="alien"
        )
    assert result is None
    assert seen_years["alien"] == 1979


async def test_identify_retries_hint_without_trailing_year(monkeypatch):
    """A hint ending in a year is searched as given first (WONDER_WOMAN_1984),
    then without the year (THE_OFFICE_2005), before the label title."""
    from arm_backend.metadata import sources as sources_mod
    from arm_backend.metadata.base import MetadataResult

    searched_titles: list[str] = []

    class FakeTMDB:
        def __init__(self, api_key, http):
            pass

        async def search_movie(self, title, year):
            searched_titles.append(title)
            return None

        async def search_tv(self, title):
            searched_titles.append(title)
            if title == "the office":
                return MetadataResult(title="The Office", year=2005, kind="tv")
            return None

    monkeypatch.setattr(sources_mod, "TMDBClient", FakeTMDB)
    async with httpx.AsyncClient() as client:
        dispatcher = make_dispatcher(client)
        scan = ScanResult(disc_type=DiscType.DVD, volume_label="THE_OFFICE_2005_S1_D2")
        result = await dispatcher.identify(
            scan,
            _config(omdb_api_key=None, episode_sources=["tmdb"]),
            title_hint="the office 2005",
            title_hint_is_tv=True,
        )
    assert result is not None and result.title == "The Office"
    assert searched_titles == ["the office 2005", "the office 2005", "the office"]


async def test_identify_keeps_a_hint_that_is_only_a_year(monkeypatch):
    """A hint that is all year ("1917") is searched once, never as an empty title."""
    from arm_backend.metadata import sources as sources_mod

    searched_titles: list[str] = []

    class FakeTMDB:
        def __init__(self, api_key, http):
            pass

        async def search_movie(self, title, year):
            searched_titles.append(title)
            return None

        async def search_tv(self, title):
            searched_titles.append(title)
            return None

    monkeypatch.setattr(sources_mod, "TMDBClient", FakeTMDB)
    async with httpx.AsyncClient() as client:
        dispatcher = make_dispatcher(client)
        scan = ScanResult(disc_type=DiscType.DVD, volume_label="1917_D1")
        result = await dispatcher.identify(
            scan, _config(omdb_api_key=None, episode_sources=["tmdb"]), title_hint="1917"
        )
    assert result is None
    assert "" not in searched_titles
    assert searched_titles.count("1917") == 2  # movie then TV, one candidate


async def test_identify_from_imdb_walks_the_ranked_sources():
    """The exact-id lookup asks the enabled sources for the kind in rank
    order; an unconfigured source is skipped and the hit carries its source id."""
    from arm_backend.metadata.base import MetadataResult

    calls: list[str] = []

    def _source(sid: str, reason: str | None, hit: MetadataResult | None):
        class S:
            id = sid
            media_types = frozenset({"movie", "tv"})
            requires_key = None

            def configured(self, cfg):
                return reason

            async def lookup_imdb(self, cfg, imdb_id):
                calls.append(f"{sid}:{imdb_id}")
                return hit

        return S()

    reg = {
        "tmdb": _source("tmdb", "no tmdb key", MetadataResult(title="T", year=None, kind="movie")),
        "omdb": _source("omdb", None, MetadataResult(title="Round Midnight", year=1986, kind="movie")),
    }
    async with httpx.AsyncClient() as client:
        dispatcher = make_dispatcher(client, sources=reg)
        hit = await dispatcher.identify_from_imdb("tt0090557", _config(movie_sources=["tmdb", "omdb"]))
        assert hit is not None and hit.title == "Round Midnight" and hit.provider == "omdb"
        assert hit.external_ids.imdb == "tt0090557"
        assert calls == ["omdb:tt0090557"]
        assert await dispatcher.identify_from_imdb("", _config()) is None
        assert await dispatcher.identify_from_imdb("tt1", _config(movie_sources=[])) is None
        assert dispatcher.has_imdb_lookup(_config(movie_sources=["tmdb", "omdb"]), "movie") is True
        assert dispatcher.has_imdb_lookup(_config(movie_sources=["tmdb"]), "movie") is False  # tmdb unkeyed
        assert dispatcher.has_imdb_lookup(_config(movie_sources=[]), "movie") is False


async def test_identify_from_imdb_falls_through_a_miss_to_the_next_source():
    from arm_backend.metadata.base import MetadataResult

    calls: list[str] = []

    def _source(sid: str, hit: MetadataResult | None):
        class S:
            id = sid
            media_types = frozenset({"movie", "tv"})
            requires_key = None

            def configured(self, cfg):
                return None

            async def lookup_imdb(self, cfg, imdb_id):
                calls.append(f"{sid}:{imdb_id}")
                return hit

        return S()

    reg = {"tmdb": _source("tmdb", None), "omdb": _source("omdb", MetadataResult(title="T", year=None, kind="movie"))}
    async with httpx.AsyncClient() as client:
        dispatcher = make_dispatcher(client, sources=reg)
        hit = await dispatcher.identify_from_imdb("tt1", _config(movie_sources=["tmdb", "omdb"]))
    assert hit is not None and hit.provider == "omdb"
    # The trailing tmdb call is fill_external_ids asking TMDb for the omdb hit's TMDb id.
    assert calls == ["tmdb:tt1", "omdb:tt1", "tmdb:tt1"]


async def test_identify_from_imdb_uses_the_kind_list():
    from arm_backend.metadata.base import MetadataResult

    kinds: list[str] = []

    class Omdb:
        id = "omdb"
        media_types = frozenset({"movie", "tv"})
        requires_key = None

        def configured(self, cfg):
            return None

        async def lookup_imdb(self, cfg, imdb_id):
            kinds.append("called")
            return MetadataResult(title="Lost", year=2004, kind="tv")

    async with httpx.AsyncClient() as client:
        dispatcher = make_dispatcher(client, sources={"omdb": Omdb()})
        cfg = _config(movie_sources=[], episode_sources=["tmdb", "tvmaze"])
        # OMDb is not in the TV list: no TV source offers the lookup.
        assert await dispatcher.identify_from_imdb("tt0411008", cfg, kind="tv") is None
        assert dispatcher.has_imdb_lookup(cfg, "tv") is False
        assert kinds == []
        cfg = _config(movie_sources=["omdb"], episode_sources=[])
        hit = await dispatcher.identify_from_imdb("tt0411008", cfg, kind="movie")
        assert hit is not None and hit.kind == "tv" and kinds == ["called"]


async def test_label_candidate_skipped_when_the_label_hint_is_ignored():
    """With `label` removed from disc_hint_sources the volume label is not
    searched; only the hint title (and its year-free retry) is."""
    searched: list[str] = []

    class Tmdb:
        id = "tmdb"
        media_types = frozenset({"movie", "tv"})
        requires_key = None

        def configured(self, cfg):
            return None

        async def search_title(self, cfg, kind, title, year):
            searched.append(f"{kind}:{title}:{year}")
            return None

    async with httpx.AsyncClient() as client:
        dispatcher = make_dispatcher(client, sources={"tmdb": Tmdb()})
        scan = ScanResult(disc_type=DiscType.DVD, volume_label="HEAT_1995")
        cfg = _config(disc_hint_sources=["bd_title"], movie_sources=["tmdb"], episode_sources=["tmdb"])
        assert await dispatcher.identify(scan, cfg) is None
        assert searched == []
        assert await dispatcher.identify(scan, cfg, title_hint="Heat") is None
    # The label's year still narrows the hint search (the hint gate applies to the candidate, not the year).
    assert searched == ["movie:Heat:1995", "tv:Heat:1995"]


async def test_label_candidate_searched_when_the_label_hint_is_enabled():
    searched: list[str] = []

    class Tmdb:
        id = "tmdb"
        media_types = frozenset({"movie", "tv"})
        requires_key = None

        def configured(self, cfg):
            return None

        async def search_title(self, cfg, kind, title, year):
            searched.append(f"{kind}:{title}")
            return None

    async with httpx.AsyncClient() as client:
        dispatcher = make_dispatcher(client, sources={"tmdb": Tmdb()})
        scan = ScanResult(disc_type=DiscType.DVD, volume_label="HEAT_1995")
        cfg = _config(disc_hint_sources=["bd_title", "label"], movie_sources=["tmdb"], episode_sources=["tmdb"])
        assert await dispatcher.identify(scan, cfg) is None
    assert searched == ["movie:HEAT", "tv:HEAT"]


@respx.mock
async def test_omdb_skipped_when_config_key_empty():
    """When cfg.omdb_api_key is None the OMDb branch is skipped entirely."""
    respx.get("https://api.themoviedb.org/3/search/movie").mock(return_value=httpx.Response(200, json={"results": []}))
    respx.get("https://api.themoviedb.org/3/search/tv").mock(return_value=httpx.Response(200, json={"results": []}))
    # OMDb must NOT be called — any unexpected call will raise via respx strict mode.
    omdb_route = respx.get("https://www.omdbapi.com/").mock(
        return_value=httpx.Response(
            200,
            json={"Response": "True", "Title": "Should Not Appear", "Year": "1999"},
        )
    )

    async with httpx.AsyncClient() as client:
        dispatcher = make_dispatcher(client)
        scan = ScanResult(disc_type=DiscType.DVD, volume_label="OBSCURE")
        result = await dispatcher.identify(scan, _config(omdb_api_key=None, episode_sources=["tmdb"]))
    assert result is None
    assert omdb_route.call_count == 0


@pytest.mark.asyncio
async def test_call_stamps_the_source_id_as_provider() -> None:
    """_call is the one place that knows which source produced a hit; it
    stamps MetadataResult.provider with the source id so identity and
    provider_raw key on it, overwriting anything the client set."""
    from arm_backend.metadata.base import MetadataResult

    dispatcher = make_dispatcher(httpx.AsyncClient())

    async def _hit() -> MetadataResult:
        return MetadataResult(title="X", year=None, kind="movie", raw={}, provider="spoofed")

    for sid in ("tmdb", "omdb", "arm_server", "musicbrainz"):
        result = await dispatcher._call(sid, _hit())
        assert result is not None and result.provider == sid, sid

    async def _miss() -> None:
        return None

    assert await dispatcher._call("tmdb", _miss()) is None
    await dispatcher.aclose()


async def test_identify_prefer_tv_searches_tv_first_for_every_candidate(monkeypatch):
    """An episodic disc (prefer_tv) searches TMDb TV before movie for the hint
    AND the label candidate. Kolchak: TMDb's movie search returns a placeholder
    "Kolchak: The Night Stalker Collection" entry; TV finds the 1974 series."""
    from arm_backend.metadata import dispatcher as dispatcher_mod
    from arm_backend.metadata import sources as sources_mod
    from arm_backend.metadata.base import MetadataResult

    calls: list[str] = []

    class FakeTMDB:
        def __init__(self, api_key, http):
            pass

        async def search_movie(self, title, year):
            calls.append(f"movie:{title}")
            return MetadataResult(title="Kolchak: The Night Stalker Collection", year=None, kind="movie", raw={})

        async def search_tv(self, title):
            calls.append(f"tv:{title}")
            if title == "kolchak the night stalker":
                return None  # the hint misses on TV; the label candidate must still try TV first
            return MetadataResult(title="Kolchak: The Night Stalker", year=1974, kind="tv", raw={"id": 5084})

        async def get_external_id_map(self, tmdb_id, kind):
            return {}

    monkeypatch.setattr(sources_mod, "TMDBClient", FakeTMDB)
    monkeypatch.setattr(dispatcher_mod, "TMDBClient", FakeTMDB)  # the id enrichment in fill_external_ids
    async with httpx.AsyncClient() as client:
        dispatcher = make_dispatcher(client)
        scan = ScanResult(disc_type=DiscType.BLURAY, volume_label="KOLCHAK_NIGHT_STALKER")
        result = await dispatcher.identify(
            scan,
            _config(omdb_api_key=None, episode_sources=["tmdb"]),
            title_hint="kolchak the night stalker",
            prefer_tv=True,
        )
    assert result is not None and result.kind == "tv" and result.year == 1974
    # TV across every candidate before any movie search: the hint's movie
    # fallback (the placeholder) must never be reached while TV can still hit.
    assert calls[0] == "tv:kolchak the night stalker"
    assert len(calls) == 2 and calls[1].startswith("tv:")


async def test_two_candidates_walk_kind_major_per_candidate(monkeypatch):
    """Per candidate, each kind asks every source before the next kind; the
    second candidate starts only after the first is exhausted."""
    from arm_backend.metadata import dispatcher as dispatcher_mod
    from arm_backend.metadata import sources as sources_mod
    from arm_backend.metadata.base import MetadataResult

    calls: list[str] = []

    class FakeTMDB:
        def __init__(self, api_key, http):
            pass

        async def search_movie(self, title, year):
            calls.append(f"tmdb:movie:{title}")

        async def search_tv(self, title):
            calls.append(f"tmdb:tv:{title}")
            if title == "BETA":
                return MetadataResult(title="Hit", year=None, kind="tv")

    class FakeOMDB:
        def __init__(self, api_key, http):
            pass

        async def lookup_by_title(self, title, year, kind):
            calls.append(f"omdb:{kind}:{title}")

    monkeypatch.setattr(sources_mod, "TMDBClient", FakeTMDB)
    monkeypatch.setattr(dispatcher_mod, "TMDBClient", FakeTMDB)
    monkeypatch.setattr(sources_mod, "OMDBClient", FakeOMDB)
    async with httpx.AsyncClient() as client:
        scan = ScanResult(disc_type=DiscType.DVD, volume_label="BETA")
        result = await make_dispatcher(client).identify(scan, _config(episode_sources=["tmdb"]), title_hint="alpha")
    assert calls == [
        "tmdb:movie:alpha", "omdb:movie:alpha", "tmdb:tv:alpha",
        "tmdb:movie:BETA", "omdb:movie:BETA", "tmdb:tv:BETA",
    ]  # fmt: skip
    assert result is not None and result.title == "Hit" and result.provider == "tmdb"


@respx.mock
async def test_identify_prefer_tv_omdb_only_asks_tvmaze_then_movie(monkeypatch):
    """No TMDb key: OMDb is not a TV source, so an episodic disc asks TVmaze
    (a miss here) for the TV walk and only then OMDb for a movie."""
    from arm_backend.metadata import sources as sources_mod

    kinds: list[str] = []

    class FakeOMDB:
        def __init__(self, api_key, http):
            pass

        async def lookup_by_title(self, title, year, kind):
            kinds.append(kind)
            return None

    monkeypatch.setattr(sources_mod, "OMDBClient", FakeOMDB)
    tvmaze_route = respx.get("https://api.tvmaze.com/singlesearch/shows").mock(
        return_value=httpx.Response(404, json={})
    )
    async with httpx.AsyncClient() as client:
        dispatcher = make_dispatcher(client)
        scan = ScanResult(disc_type=DiscType.DVD, volume_label="SHOW_DISC_1")
        result = await dispatcher.identify(scan, _config(tmdb_api_key=None, omdb_api_key="k"), prefer_tv=True)
    assert result is None
    assert tvmaze_route.call_count >= 1
    assert kinds == ["movie"]


async def test_identify_prefer_tv_with_no_provider_finds_nothing(monkeypatch):
    async with httpx.AsyncClient() as client:
        dispatcher = make_dispatcher(client)
        scan = ScanResult(disc_type=DiscType.DVD, volume_label="SHOW_DISC_1")
        assert (
            await dispatcher.identify(
                scan, _config(tmdb_api_key=None, omdb_api_key=None, episode_sources=["tmdb"]), prefer_tv=True
            )
            is None
        )


@respx.mock
async def test_identify_enriches_the_tmdb_tv_hit_with_imdb_and_tvdb():
    respx.get("https://api.themoviedb.org/3/search/tv").mock(
        return_value=httpx.Response(
            200, json={"results": [{"id": 5084, "name": "Kolchak: The Night Stalker", "first_air_date": "1974-09-13"}]}
        )
    )
    respx.get("https://api.themoviedb.org/3/tv/5084/external_ids").mock(
        return_value=httpx.Response(200, json={"imdb_id": "tt0071003", "tvdb_id": 77170})
    )
    async with httpx.AsyncClient() as client:
        scan = ScanResult(disc_type=DiscType.BLURAY, volume_label="KOLCHAK")
        hit = await make_dispatcher(client).identify(
            scan, _config(omdb_api_key=None), title_hint="kolchak", title_hint_is_tv=True
        )
    assert hit is not None and hit.provider == "tmdb"
    assert (hit.external_ids.imdb, hit.external_ids.tvdb) == ("tt0071003", "77170")
    assert "imdb_id" not in hit.raw and "tvdb_id" not in hit.raw


@respx.mock
async def test_identify_keeps_the_hit_when_enrichment_fails():
    respx.get("https://api.themoviedb.org/3/search/movie").mock(
        return_value=httpx.Response(
            200, json={"results": [{"id": 603, "title": "The Matrix", "release_date": "1999-03-31"}]}
        )
    )
    respx.get("https://api.themoviedb.org/3/movie/603/external_ids").mock(return_value=httpx.Response(500))
    async with httpx.AsyncClient() as client:
        scan = ScanResult(disc_type=DiscType.DVD, volume_label="THE_MATRIX_1999")
        hit = await make_dispatcher(client).identify(scan, _config())
    assert hit is not None and hit.title == "The Matrix" and hit.external_ids.tvdb is None


@respx.mock
async def test_identify_from_imdb_keeps_the_known_imdb_and_adds_tvdb():
    respx.get("https://api.themoviedb.org/3/find/tt0071003").mock(
        return_value=httpx.Response(
            200,
            json={
                "movie_results": [],
                "tv_results": [{"id": 5084, "name": "Kolchak: The Night Stalker", "first_air_date": "1974-09-13"}],
            },
        )
    )
    respx.get("https://api.themoviedb.org/3/tv/5084/external_ids").mock(
        return_value=httpx.Response(200, json={"imdb_id": "tt0071003", "tvdb_id": 77170})
    )
    async with httpx.AsyncClient() as client:
        hit = await make_dispatcher(client).identify_from_imdb("tt0071003", _config())
    assert hit is not None and hit.kind == "tv"
    assert (hit.external_ids.imdb, hit.external_ids.tvdb) == ("tt0071003", "77170")


async def test_fill_external_ids_skips_non_tmdb_keyless_and_idless_hits():
    from arm_backend.metadata.base import MetadataResult

    async with httpx.AsyncClient() as client:
        d = make_dispatcher(client)
        omdb = MetadataResult(
            provider="omdb",
            kind="movie",
            title="X",
            year=1999,
            raw={"imdbID": "tt1"},
            external_ids=ExternalIds(imdb="tt1"),
        )
        assert await d.fill_external_ids(None, _config()) is None
        assert await d.fill_external_ids(omdb, _config()) is omdb
        tmdb_hit = MetadataResult(
            provider="tmdb", kind="movie", title="X", year=1999, raw={"id": 1}, external_ids=ExternalIds(tmdb="1")
        )
        assert await d.fill_external_ids(tmdb_hit, _config(tmdb_api_key=None)) is tmdb_hit
        assert tmdb_hit.external_ids.imdb is None
        idless = MetadataResult(provider="tmdb", kind="movie", title="X", year=1999, raw={})
        assert await d.fill_external_ids(idless, _config()) is idless
        assert idless.external_ids == ExternalIds()


async def test_fill_external_ids_timeout_keeps_the_hit(monkeypatch):
    """A slow `external_ids` call is bounded by PROVIDER_TIMEOUT_SECONDS; on
    timeout the hit is returned unchanged."""
    import asyncio

    from arm_backend.metadata import dispatcher as dispatcher_mod
    from arm_backend.metadata.base import MetadataResult
    from arm_backend.metadata.tmdb import TMDBClient

    async def slow(self, tmdb_id, kind):
        await asyncio.sleep(10)
        return {"imdb_id": "tt9"}

    monkeypatch.setattr(TMDBClient, "get_external_id_map", slow)
    monkeypatch.setattr(dispatcher_mod, "PROVIDER_TIMEOUT_SECONDS", 0.01)
    async with httpx.AsyncClient() as client:
        hit = MetadataResult(
            provider="tmdb", kind="tv", title="X", year=1999, raw={"id": 1}, external_ids=ExternalIds(tmdb="1")
        )
        assert await make_dispatcher(client).fill_external_ids(hit, _config()) is hit
    assert hit.external_ids == ExternalIds(tmdb="1")


async def test_title_search_is_kind_major(monkeypatch):
    """All movie sources before any TV source for a movie-shaped candidate:
    tmdb movie, omdb movie, tmdb tv. OMDb is a movie source only in
    the automatic order."""
    from arm_backend.metadata import sources as sources_mod

    order: list[str] = []

    class FakeTMDB:
        def __init__(self, api_key, http):
            pass

        async def search_movie(self, title, year):
            order.append("tmdb:movie")
            return None

        async def search_tv(self, title):
            order.append("tmdb:tv")
            return None

    class FakeOMDB:
        def __init__(self, api_key, http):
            pass

        async def lookup_by_title(self, title, year=None, kind="movie"):
            order.append(f"omdb:{kind}")
            return None

    monkeypatch.setattr(sources_mod, "TMDBClient", FakeTMDB)
    monkeypatch.setattr(sources_mod, "OMDBClient", FakeOMDB)
    async with httpx.AsyncClient() as client:
        dispatcher = make_dispatcher(client)
        scan = ScanResult(disc_type=DiscType.DVD, volume_label="SOMETHING")
        assert await dispatcher.identify(scan, _config(episode_sources=["tmdb"])) is None
    assert order == ["tmdb:movie", "omdb:movie", "tmdb:tv"]


async def test_dispatcher_accepts_an_injected_registry():
    from arm_backend.metadata.base import MetadataResult

    class OnlyOmdb:
        id = "omdb"
        media_types = frozenset({"movie", "tv"})
        requires_key = "omdb_api_key"

        def configured(self, cfg):
            return None

        async def search_title(self, cfg, kind, title, year):
            return MetadataResult(title=f"{kind}:{title}", year=year, kind=kind)

    async with httpx.AsyncClient() as client:
        dispatcher = make_dispatcher(client, sources={"omdb": OnlyOmdb()})
        scan = ScanResult(disc_type=DiscType.DVD, volume_label="BLADE_RUNNER_1982")
        hit = await dispatcher.identify(scan, _config(tmdb_api_key=None, omdb_api_key=None))
    assert hit is not None and hit.title == "movie:BLADE RUNNER" and hit.provider == "omdb"
    assert dispatcher.sources["omdb"].id == "omdb"


def _recording_source(sid, calls, media_types=frozenset({"movie", "tv"})):

    class Fake:
        id = sid
        requires_key = None

        def configured(self, cfg):
            return None

        async def search_title(self, cfg, kind, title, year):
            calls.append(f"{sid}:{kind}")
            return None

    Fake.media_types = media_types
    return Fake()


async def test_movie_order_follows_movie_sources():
    calls: list[str] = []
    reg = {"tmdb": _recording_source("tmdb", calls), "omdb": _recording_source("omdb", calls)}
    scan = ScanResult(disc_type=DiscType.DVD, volume_label="HEAT_1995")
    async with httpx.AsyncClient() as client:
        dispatcher = make_dispatcher(client, sources=reg)
        await dispatcher.identify(scan, _config(movie_sources=["omdb", "tmdb"]))
        movie_calls = [c for c in calls if c.endswith(":movie")]
        assert movie_calls == ["omdb:movie", "tmdb:movie"]
        calls.clear()
        await dispatcher.identify(scan, _config(movie_sources=[]))
    assert [c for c in calls if c.endswith(":movie")] == []
    assert calls == ["tmdb:tv"]


async def test_tv_order_follows_episode_sources():
    """The TV title walk reads the operator's episode list; ids with no adapter
    yet (tvmaze, tvdb) are skipped and OMDb is not in the list."""
    calls: list[str] = []

    def _source(sid: str):
        class S:
            id = sid
            media_types = frozenset({"movie", "tv"})
            requires_key = None

            def configured(self, cfg):
                return None

            async def search_title(self, cfg, kind, title, year):
                calls.append(f"{sid}:{kind}")
                return None

        return S()

    reg = {"tmdb": _source("tmdb"), "omdb": _source("omdb")}
    async with httpx.AsyncClient() as client:
        dispatcher = make_dispatcher(client, sources=reg)
        scan = ScanResult(disc_type=DiscType.DVD, volume_label="SHOW_DISC_1")
        cfg = _config(movie_sources=[], episode_sources=["tvmaze", "tmdb", "tvdb"])
        assert await dispatcher.identify(scan, cfg, prefer_tv=True) is None
    assert calls == ["tmdb:tv"]
    calls.clear()
    async with httpx.AsyncClient() as client:
        dispatcher = make_dispatcher(client, sources=reg)
        cfg = _config(movie_sources=["omdb"], episode_sources=["tvmaze"])
        assert await dispatcher.identify(scan, cfg) is None
    assert calls == ["omdb:movie"]


async def test_crc64_lookup_skipped_when_the_switch_is_off():
    from arm_backend.metadata.base import MetadataResult

    calls: list[str] = []

    class FakeArmServer:
        id = "arm_server"
        media_types = frozenset({"movie"})
        requires_key = None

        def configured(self, cfg):
            return None

        async def lookup_fingerprint(self, cfg, algo, value):
            calls.append(value)
            return MetadataResult(title="Iron Man", year=2008, kind="movie")

    reg = {"arm_server": FakeArmServer(), "tmdb": _recording_source("tmdb", [])}
    scan = ScanResult(disc_type=DiscType.DVD, volume_label="X", fingerprints=[{"algo": "crc64", "value": "abc"}])
    async with httpx.AsyncClient() as client:
        dispatcher = make_dispatcher(client, sources=reg)
        await dispatcher.identify(scan, _config(crc64service_enabled=False))
        assert calls == []
        hit = await dispatcher.identify(scan, _config())
    assert calls == ["abc"] and hit is not None and hit.title == "Iron Man"


async def test_fill_external_ids_adds_the_tmdb_id_to_a_tvmaze_hit():
    """A non-TMDb hit with an IMDb id gets its TMDb id from TMDb /find
    when TMDb is configured, so the episode stage can use every provider."""
    from arm_backend.metadata.base import MetadataResult

    calls: list[str] = []

    class Tmdb:
        id = "tmdb"
        media_types = frozenset({"movie", "tv"})
        requires_key = "tmdb_api_key"

        def configured(self, cfg):
            return None if cfg.tmdb_api_key else "no tmdb key"

        async def lookup_imdb(self, cfg, imdb_id):
            calls.append(imdb_id)
            return MetadataResult(
                title="Lost",
                year=2004,
                kind="tv",
                raw={"id": 4607},
                provider="tmdb",
                external_ids=ExternalIds(tmdb="4607", tmdb_kind="tv"),
            )

    async with httpx.AsyncClient() as client:
        d = make_dispatcher(client, sources={"tmdb": Tmdb()})
        hit = MetadataResult(
            title="Lost",
            year=2004,
            kind="tv",
            raw={"id": 1},
            provider="tvmaze",
            external_ids=ExternalIds(tvmaze="1", imdb="tt0411008"),
        )
        out = await d.fill_external_ids(hit, _config())
        assert out is hit and (out.external_ids.tmdb, out.external_ids.tmdb_kind) == ("4607", "tv")
        assert calls == ["tt0411008"]
        # Ids already present win; no second call for a hit that has tmdb_id.
        await d.fill_external_ids(hit, _config())
        assert calls == ["tt0411008"]
        # Unconfigured TMDb: nothing happens.
        other = MetadataResult(
            title="Lost", year=2004, kind="tv", provider="tvmaze", external_ids=ExternalIds(imdb="tt1")
        )
        assert (await d.fill_external_ids(other, _config(tmdb_api_key=None))).external_ids == ExternalIds(imdb="tt1")
        assert calls == ["tt0411008"]


async def test_enrichment_keeps_ids_already_present():
    """A hit with some ids gets only the missing ones: its imdb and tvdb win
    over what TMDb answers, and the TMDb id found by /find brings its kind."""

    class Tmdb:
        id = "tmdb"
        media_types = frozenset({"movie", "tv"})
        requires_key = "tmdb_api_key"

        def configured(self, cfg):
            return None

        async def lookup_imdb(self, cfg, imdb_id):
            return MetadataResult(
                title="Lost",
                year=2004,
                kind="tv",
                provider="tmdb",
                external_ids=ExternalIds(tmdb="42", tmdb_kind="tv", imdb="tt9", tvdb="222"),
            )

    async with httpx.AsyncClient() as client:
        hit = MetadataResult(
            title="Lost",
            year=2004,
            kind="tv",
            provider="tvmaze",
            external_ids=ExternalIds(tvmaze="5", imdb="tt1", tvdb="111"),
        )
        out = await make_dispatcher(client, sources={"tmdb": Tmdb()}).fill_external_ids(hit, _config())
    assert out is not None
    assert out.external_ids == ExternalIds(tvmaze="5", imdb="tt1", tvdb="111", tmdb="42", tmdb_kind="tv")


@respx.mock
async def test_enrichment_fills_only_the_missing_ids_on_a_tmdb_hit():
    respx.get("https://api.themoviedb.org/3/tv/5084/external_ids").mock(
        return_value=httpx.Response(200, json={"imdb_id": "tt9", "tvdb_id": 222})
    )
    async with httpx.AsyncClient() as client:
        d = make_dispatcher(client)
        bare = MetadataResult(
            title="K", year=1974, kind="tv", provider="tmdb", external_ids=ExternalIds(tmdb="5084", tmdb_kind="tv")
        )
        assert (await d.fill_external_ids(bare, _config())).external_ids == ExternalIds(
            tmdb="5084", tmdb_kind="tv", imdb="tt9", tvdb="222"
        )
        partial = MetadataResult(
            title="K",
            year=1974,
            kind="tv",
            provider="tmdb",
            external_ids=ExternalIds(tmdb="5084", tmdb_kind="tv", imdb="tt1"),
        )
        assert (await d.fill_external_ids(partial, _config())).external_ids == ExternalIds(
            tmdb="5084", tmdb_kind="tv", imdb="tt1", tvdb="222"
        )


@respx.mock
async def test_provider_id_follows_imdb_filled_by_enrichment():
    respx.get("https://api.themoviedb.org/3/tv/5084/external_ids").mock(
        return_value=httpx.Response(200, json={"imdb_id": "tt9"})
    )
    async with httpx.AsyncClient() as client:
        hit = MetadataResult(
            title="K",
            year=1974,
            kind="tv",
            provider="tmdb",
            external_ids=ExternalIds(tmdb="5084", tmdb_kind="tv"),
            provider_ref="5084",
        )
        assert hit.provider_id == "5084"
        out = await make_dispatcher(client).fill_external_ids(hit, _config())
    assert out is not None and out.provider_id == "tt9"


async def test_exact_imdb_identify_records_the_imdb_id_used():
    def _source(hit_ids: ExternalIds):
        class S:
            id = "omdb"
            media_types = frozenset({"movie"})
            requires_key = None

            def configured(self, cfg):
                return None

            async def lookup_imdb(self, cfg, imdb_id):
                return MetadataResult(title="T", year=None, kind="movie", external_ids=hit_ids)

        return S()

    async with httpx.AsyncClient() as client:
        bare = await make_dispatcher(client, sources={"omdb": _source(ExternalIds())}).identify_from_imdb(
            "tt0090557", _config(movie_sources=["omdb"])
        )
        known = await make_dispatcher(client, sources={"omdb": _source(ExternalIds(imdb="tt5"))}).identify_from_imdb(
            "tt0090557", _config(movie_sources=["omdb"])
        )
    assert bare is not None and bare.external_ids.imdb == "tt0090557"
    assert known is not None and known.external_ids.imdb == "tt5"


def test_fill_missing_ids_sets_a_tmdb_kind_only_for_movie_and_tv_hits():
    from arm_backend.metadata.dispatcher import _fill_missing_ids

    movie = MetadataResult(title="X", year=None, kind="movie")
    _fill_missing_ids(movie, tmdb="7", imdb=None)
    assert (movie.external_ids.tmdb, movie.external_ids.tmdb_kind, movie.external_ids.imdb) == ("7", "movie", None)
    music = MetadataResult(title="X", year=None, kind="music")
    _fill_missing_ids(music, tmdb="7")
    assert (music.external_ids.tmdb, music.external_ids.tmdb_kind) == ("7", None)


async def test_fill_external_ids_ignores_a_kind_mismatch_and_failures():
    from arm_backend.external_http import LookupError
    from arm_backend.metadata.base import MetadataResult

    class Tmdb:
        id = "tmdb"
        media_types = frozenset({"movie", "tv"})
        requires_key = "tmdb_api_key"
        mode = "mismatch"

        def configured(self, cfg):
            return None

        async def lookup_imdb(self, cfg, imdb_id):
            if self.mode == "mismatch":
                return MetadataResult(title="Lost (film)", year=1990, kind="movie", raw={"id": 99}, provider="tmdb")
            raise LookupError("down")

    tmdb = Tmdb()
    async with httpx.AsyncClient() as client:
        d = make_dispatcher(client, sources={"tmdb": tmdb})
        hit = MetadataResult(
            title="Lost", year=2004, kind="tv", provider="tvdb", external_ids=ExternalIds(imdb="tt0411008")
        )
        assert (await d.fill_external_ids(hit, _config())).external_ids.tmdb is None
        tmdb.mode = "raise"
        assert (await d.fill_external_ids(hit, _config())).external_ids.tmdb is None
        assert await d.fill_external_ids(None, _config()) is None


# --- Miss reasons: the attempts each identify call records -----------------


def _attempt_source(sid, behaviour, media_types=frozenset({"movie", "tv"}), *, configured=None):
    """A fake source whose search/lookup does `behaviour`: "hit", "miss",
    "timeout" (raises TimeoutError) or "error" (raises LookupError)."""
    import asyncio

    from arm_backend.external_http import LookupError as MetaLookupError
    from arm_backend.metadata.base import MetadataResult

    async def _act(kind, title):
        if behaviour == "hit":
            return MetadataResult(title=title, year=None, kind=kind)
        if behaviour == "timeout":
            raise asyncio.TimeoutError
        if behaviour == "error":
            raise MetaLookupError("boom")
        return None

    class Fake:
        id = sid
        requires_key = None

        def configured(self, cfg):
            return configured

        async def search_title(self, cfg, kind, title, year):
            return await _act(kind, title)

        async def lookup_imdb(self, cfg, imdb_id):
            return await _act("movie", imdb_id)

    Fake.media_types = media_types
    return Fake()


async def test_attempts_record_hit_and_miss_with_the_searched_title():
    reg = {"tmdb": _attempt_source("tmdb", "miss"), "omdb": _attempt_source("omdb", "hit")}
    scan = ScanResult(disc_type=DiscType.DVD, volume_label="HEAT_1995")
    async with httpx.AsyncClient() as client:
        dispatcher = make_dispatcher(client, sources=reg)
        hit = await dispatcher.identify(scan, _config(movie_sources=["tmdb", "omdb"], episode_sources=[]))
    assert hit is not None
    assert dispatcher.last_attempts == [
        {"source": "tmdb", "step": "title", "kind": "movie", "outcome": "miss", "detail": "HEAT"},
        {"source": "omdb", "step": "title", "kind": "movie", "outcome": "hit", "detail": "HEAT"},
    ]
    # The enums store as the same plain strings the JSON column always held.
    assert json.dumps(dispatcher.last_attempts[1]) == (
        '{"source": "omdb", "step": "title", "kind": "movie", "outcome": "hit", "detail": "HEAT"}'
    )


async def test_attempts_record_timeout_and_error():
    reg = {"tmdb": _attempt_source("tmdb", "timeout"), "omdb": _attempt_source("omdb", "error")}
    scan = ScanResult(disc_type=DiscType.DVD, volume_label="HEAT")
    async with httpx.AsyncClient() as client:
        dispatcher = make_dispatcher(client, sources=reg)
        assert await dispatcher.identify(scan, _config(movie_sources=["tmdb", "omdb"], episode_sources=[])) is None
    outcomes = [(a["source"], a["kind"], a["outcome"]) for a in dispatcher.last_attempts]
    assert ("tmdb", "movie", "timeout") in outcomes
    assert ("omdb", "movie", "error") in outcomes


async def test_attempts_reset_on_each_call():
    reg = {"tmdb": _attempt_source("tmdb", "miss")}
    scan = ScanResult(disc_type=DiscType.DVD, volume_label="HEAT")
    cfg = _config(movie_sources=["tmdb"], episode_sources=["tmdb"])
    async with httpx.AsyncClient() as client:
        dispatcher = make_dispatcher(client, sources=reg)
        await dispatcher.identify(scan, cfg)
        first = len(dispatcher.last_attempts)
        await dispatcher.identify(scan, cfg)
        assert len(dispatcher.last_attempts) == first
        await dispatcher.identify_from_imdb("tt0113277", cfg)
    assert dispatcher.last_attempts == [
        {"source": "tmdb", "step": "imdb", "kind": "movie", "outcome": "miss", "detail": "tt0113277"}
    ]


async def test_an_empty_tv_walk_records_no_sources():
    reg = {"tmdb": _attempt_source("tmdb", "miss")}
    scan = ScanResult(disc_type=DiscType.DVD, volume_label="SHOW_DISC_1")
    async with httpx.AsyncClient() as client:
        dispatcher = make_dispatcher(client, sources=reg)
        cfg = _config(movie_sources=["tmdb"], episode_sources=[])
        assert await dispatcher.identify(scan, cfg, prefer_tv=True) is None
    assert {"source": None, "step": "title", "kind": "tv", "outcome": "no_sources", "detail": "SHOW DISC 1"} in (
        dispatcher.last_attempts
    )
    # Recorded once per kind, however many candidates were searched.
    assert sum(1 for a in dispatcher.last_attempts if a["outcome"] == "no_sources") == 1


async def test_listed_sources_without_a_key_record_not_configured():
    reg = {
        "tmdb": _attempt_source("tmdb", "hit", configured="no tmdb key"),
        "omdb": _attempt_source("omdb", "hit", configured="no omdb key"),
    }
    scan = ScanResult(disc_type=DiscType.DVD, volume_label="HEAT")
    async with httpx.AsyncClient() as client:
        dispatcher = make_dispatcher(client, sources=reg)
        cfg = _config(movie_sources=["tmdb", "omdb"], episode_sources=["tmdb"])
        assert await dispatcher.identify(scan, cfg) is None
    assert dispatcher.last_attempts
    assert all(a["outcome"] == "not_configured" for a in dispatcher.last_attempts)
    assert {(a["source"], a["kind"]) for a in dispatcher.last_attempts} == {
        ("tmdb", "movie"),
        ("omdb", "movie"),
        ("tmdb", "tv"),
    }


async def test_cd_attempts_record_the_disc_id_step():
    from arm_backend.metadata.base import MetadataResult

    class Mb:
        id = "musicbrainz"
        media_types = frozenset({"music"})
        requires_key = None

        def configured(self, cfg):
            return None

        async def lookup_disc_id(self, cfg, disc_id, toc=None):
            return MetadataResult(title="Album", year=None, kind="music")

    scan = ScanResult(disc_type=DiscType.CD, musicbrainz_disc_id="abc")
    async with httpx.AsyncClient() as client:
        dispatcher = make_dispatcher(client, sources={"musicbrainz": Mb()})
        assert await dispatcher.identify(scan, _config()) is not None
    assert dispatcher.last_attempts == [
        {"source": "musicbrainz", "step": "disc_id", "kind": "music", "outcome": "hit", "detail": "abc"}
    ]


async def test_cd_passes_toc_and_records_a_fuzzy_match():
    from arm_backend.metadata.base import MetadataResult

    seen = []

    class Mb:
        id = "musicbrainz"
        media_types = frozenset({"music"})
        requires_key = None

        def configured(self, cfg):
            return None

        async def lookup_disc_id(self, cfg, disc_id, toc=None):
            seen.append(toc)
            return MetadataResult(title="Album", year=None, kind="music", match=MatchKind.TRACK_LAYOUT)

    scan = ScanResult(disc_type=DiscType.CD, musicbrainz_disc_id="abc", cd_toc="1 2 3 4 5")
    async with httpx.AsyncClient() as client:
        dispatcher = make_dispatcher(client, sources={"musicbrainz": Mb()})
        assert await dispatcher.identify(scan, _config()) is not None
    assert seen == ["1 2 3 4 5"]
    assert dispatcher.last_attempts == [
        {
            "source": "musicbrainz",
            "step": "disc_id",
            "kind": "music",
            "outcome": "hit",
            "detail": "matched by track layout",
        }
    ]


async def test_cd_fuzzy_toc_miss_records_a_miss_with_a_reason():
    class Mb:
        id = "musicbrainz"
        media_types = frozenset({"music"})
        requires_key = None

        def configured(self, cfg):
            return None

        async def lookup_disc_id(self, cfg, disc_id, toc=None):
            raise LookupNoMatch("no release fits the track layout")

    scan = ScanResult(disc_type=DiscType.CD, musicbrainz_disc_id="abc", cd_toc="1 2 3 4 5")
    async with httpx.AsyncClient() as client:
        dispatcher = make_dispatcher(client, sources={"musicbrainz": Mb()})
        await dispatcher.identify(scan, _config())
    assert dispatcher.last_attempts[0] == {
        "source": "musicbrainz",
        "step": "disc_id",
        "kind": "music",
        "outcome": "miss",
        "detail": "no release fits the track layout",
    }


async def test_overlapping_identifies_keep_their_own_attempts():
    """The dispatcher is shared by the app: two discs identified at once must
    not see each other's attempts (or suppress each other's skip entries)."""
    import asyncio

    class Interleaving:
        id = "tmdb"
        media_types = frozenset({"movie", "tv"})
        requires_key = None

        def configured(self, cfg):
            return None

        async def search_title(self, cfg, kind, title, year):
            await asyncio.sleep(0)
            return None

    async with httpx.AsyncClient() as client:
        dispatcher = make_dispatcher(client, sources={"tmdb": Interleaving()})
        cfg = _config(movie_sources=["tmdb"], episode_sources=[])

        async def run(label: str) -> list[dict]:
            await dispatcher.identify(ScanResult(disc_type=DiscType.DVD, volume_label=label), cfg)
            return dispatcher.last_attempts

        a, b = await asyncio.gather(run("ALPHA"), run("BRAVO"))
    assert a and {x["detail"] for x in a} == {"ALPHA"}
    assert b and {x["detail"] for x in b} == {"BRAVO"}
    # Each call records its own no_sources entry for the empty TV list.
    assert sum(1 for x in a if x["outcome"] == "no_sources") == 1
    assert sum(1 for x in b if x["outcome"] == "no_sources") == 1


# --- Deadline and attempt reason --------------------------------------------


def _one_source(sid, act, media_types=frozenset({"movie", "tv"})):
    class Fake:
        id = sid
        requires_key = None

        def configured(self, cfg):
            return None

        async def search_title(self, cfg, kind, title, year):
            return await act()

        async def lookup_imdb(self, cfg, imdb_id):
            return await act()

    Fake.media_types = media_types
    return Fake()


def _dispatcher(sources):
    client = httpx.AsyncClient()
    return make_dispatcher(client, sources=sources)


async def test_call_sets_deadline_to_provider_budget():
    from arm_backend.external_http import time_left

    seen = []

    async def act():
        seen.append(time_left())

    await _dispatcher({})._call("tmdb", act())
    assert seen and 0 < seen[0] <= 8


async def test_call_deadline_shrinks_to_dispatch_time_left():
    from arm_backend.external_http import call_deadline, time_left

    seen = []

    async def act():
        seen.append(time_left())

    with call_deadline(3):
        await _dispatcher({})._call("tmdb", act())
    assert seen and 0 < seen[0] <= 3


async def test_fill_external_ids_runs_under_the_provider_deadline(monkeypatch):
    from arm_backend.external_http import time_left
    from arm_backend.metadata import dispatcher as dispatcher_mod
    from arm_backend.metadata.base import MetadataResult

    seen = []

    class FakeTmdb:
        def __init__(self, key, http):
            pass

        async def get_external_id_map(self, tmdb_id, kind):
            seen.append(time_left())
            return {"imdb_id": "tt1"}

    monkeypatch.setattr(dispatcher_mod, "TMDBClient", FakeTmdb)
    hit = MetadataResult(
        title="Lost", year=2004, kind="tv", raw={"id": 7}, provider="tmdb", external_ids=ExternalIds(tmdb="7")
    )
    out = await _dispatcher({}).fill_external_ids(hit, _config())
    assert out.external_ids.imdb == "tt1"
    assert seen and 0 < seen[0] <= 8


async def test_error_attempt_records_reason():
    from arm_backend.external_http import LookupError as MetaLookupError

    async def act():
        raise MetaLookupError("musicbrainz status=503")

    d = _dispatcher({})
    assert await d._call("musicbrainz", act(), step="title", kind="music", detail="x") is None
    assert d.last_attempts == [
        {
            "source": "musicbrainz",
            "step": "title",
            "kind": "music",
            "outcome": "error",
            "detail": "x",
            "reason": "musicbrainz status=503",
        }
    ]


async def test_safety_net_timeout_records_reason(monkeypatch):
    import asyncio

    async def act():
        raise asyncio.TimeoutError

    d = _dispatcher({})
    await d._call("tmdb", act(), step="title", kind="movie", detail="x")
    assert d.last_attempts[0]["outcome"] == "timeout"
    assert d.last_attempts[0]["reason"] == "no answer within 8 s"


async def test_backing_off_is_an_error_with_reason():
    from arm_backend.external_http import LookupBackingOff

    async def act():
        raise LookupBackingOff("tmdb backing off, next try in 20 s", retry_in=20)

    d = _dispatcher({})
    await d._call("tmdb", act(), step="title", kind="movie", detail="x")
    assert d.last_attempts[0]["outcome"] == "error"
    assert d.last_attempts[0]["reason"] == "tmdb backing off, next try in 20 s"


@pytest.mark.parametrize(
    ("error_cls", "message"), [(LookupTimeout, "tmdb timeout"), (_BudgetSpent, "tmdb no time left")]
)
async def test_provider_timeout_records_a_timeout_with_reason(error_cls, message):
    async def act():
        raise error_cls(message)

    d = _dispatcher({})
    await d._call("tmdb", act(), step="title", kind="movie", detail="x")
    assert d.last_attempts == [
        {"source": "tmdb", "step": "title", "kind": "movie", "outcome": "timeout", "detail": "x", "reason": message}
    ]


async def test_plain_lookup_miss_is_a_miss_attempt_with_the_call_detail():
    async def act():
        raise LookupMiss("musicbrainz disc_id not found")

    d = _dispatcher({})
    await d._call("musicbrainz", act(), step="disc_id", kind="music", detail="abc")
    assert d.last_attempts == [
        {"source": "musicbrainz", "step": "disc_id", "kind": "music", "outcome": "miss", "detail": "abc"}
    ]


async def test_tmdb_no_results_is_a_miss_that_job_events_words_as_no_match():
    from arm_backend import job_events

    async def act():
        raise LookupMiss("tmdb: no results")

    d = _dispatcher({})
    await d._call("tmdb", act(), step="title", kind="movie", detail="HEAT")
    assert d.last_attempts[0]["outcome"] == "miss"
    assert job_events.miss_cause(d.last_attempts[0]) == ("tmdb", "no match for HEAT")


async def test_toc_not_found_still_a_miss_without_reason():
    async def act():
        raise LookupNoMatch("no release fits the track layout")

    d = _dispatcher({})
    await d._call("musicbrainz", act(), step="disc_id", kind="music", detail="abc")
    assert d.last_attempts == [
        {
            "source": "musicbrainz",
            "step": "disc_id",
            "kind": "music",
            "outcome": "miss",
            "detail": "no release fits the track layout",
        }
    ]


async def test_hit_and_miss_have_no_reason_key():
    from arm_backend.metadata.base import MetadataResult

    async def hit():
        return MetadataResult(title="A", year=None, kind="movie")

    async def miss():
        return None

    d = _dispatcher({})
    got = await d._call("tmdb", hit(), step="title", kind="movie", detail="a")
    assert got is not None and got.provider == "tmdb"
    await d._call("tmdb", miss(), step="title", kind="movie", detail="a")
    assert [a["outcome"] for a in d.last_attempts] == ["hit", "miss"]
    assert all("reason" not in a for a in d.last_attempts)


class _NoCapabilities:
    """A configured source that implements no lookup at all."""

    requires_key = None

    def __init__(self, sid, media_types=frozenset({"movie", "tv", "music"})):
        self.id = sid
        self.media_types = media_types

    def configured(self, cfg):
        return None


async def test_sources_without_the_capability_are_skipped_in_every_walk():
    """Each walk passes over a source that lacks its capability method."""
    reg = {sid: _NoCapabilities(sid) for sid in ("tmdb", "omdb", "arm_server", "musicbrainz")}
    cd = ScanResult(disc_type=DiscType.CD, musicbrainz_disc_id="abc")
    dvd = ScanResult(disc_type=DiscType.DVD, volume_label="HEAT", fingerprints=[{"algo": "crc64", "value": "abc"}])
    cfg = _config(movie_sources=["tmdb", "omdb"], episode_sources=[])
    async with httpx.AsyncClient() as client:
        dispatcher = make_dispatcher(client, sources=reg)
        assert await dispatcher.identify(cd, cfg) is None
        assert await dispatcher.identify(dvd, cfg) is None
        assert await dispatcher.identify_from_imdb("tt0113277", cfg) is None
    assert dispatcher.last_attempts == []


async def test_fill_external_ids_without_a_tmdb_lookup_leaves_the_hit_alone():
    reg = {"tmdb": _NoCapabilities("tmdb")}
    hit = MetadataResult(title="X", year=None, kind="movie", provider="omdb", external_ids=ExternalIds(imdb="tt1"))
    async with httpx.AsyncClient() as client:
        dispatcher = make_dispatcher(client, sources=reg)
        assert await dispatcher.fill_external_ids(hit, _config()) is hit
    assert hit.external_ids.tmdb is None
