"""Dispatcher routing rules — uses respx to mock all three providers."""

import json
import re
from datetime import date

import httpx
import pytest
import respx

from tests._services import make_dispatcher
from arm_backend.metadata.base import LookupNoMatch, MatchKind, MetadataResult
from arm_backend.metadata.dispatcher import MetadataDispatcher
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


async def _identify(dispatcher: MetadataDispatcher, *args, **kwargs):
    """The hit `identify` found (None for a shortlist or a miss)."""
    return (await dispatcher.identify(*args, **kwargs)).result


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
async def test_dispatcher_all_miss_returns_none():
    respx.get("https://api.themoviedb.org/3/search/movie").mock(return_value=httpx.Response(200, json={"results": []}))
    respx.get("https://api.themoviedb.org/3/search/tv").mock(return_value=httpx.Response(200, json={"results": []}))
    respx.get("https://www.omdbapi.com/").mock(
        return_value=httpx.Response(200, json={"Response": "False", "Error": "no"})
    )
    async with httpx.AsyncClient() as client:
        dispatcher = make_dispatcher(client)
        scan = ScanResult(disc_type=DiscType.DVD, volume_label="NOPE")
        result = await _identify(dispatcher, scan, _config(episode_sources=["tmdb"]))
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
        result = await _identify(dispatcher, scan, _config())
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
        result = await _identify(dispatcher, scan, _config(episode_sources=["tmdb"]))
    assert result is None
    assert ("omdb", "error") in [(a["source"], a["outcome"]) for a in dispatcher.last_attempts]


async def test_dispatcher_data_short_circuits():
    async with httpx.AsyncClient() as client:
        dispatcher = make_dispatcher(client)
        scan = ScanResult(disc_type=DiscType.DATA, volume_label="WHATEVER")
        result = await _identify(dispatcher, scan, _config())
    assert result is None


async def test_dispatcher_unknown_short_circuits():
    async with httpx.AsyncClient() as client:
        dispatcher = make_dispatcher(client)
        scan = ScanResult(disc_type=DiscType.UNKNOWN)
        result = await _identify(dispatcher, scan, _config())
    assert result is None


@respx.mock
async def test_dispatcher_cd_uses_only_musicbrainz():
    respx.get("https://musicbrainz.org/ws/2/discid/some-disc").mock(
        return_value=httpx.Response(200, json={"releases": [{"title": "Album", "date": "1990-05-01"}]})
    )
    async with httpx.AsyncClient() as client:
        dispatcher = make_dispatcher(client)
        scan = ScanResult(disc_type=DiscType.CD, musicbrainz_disc_id="some-disc")
        result = await _identify(dispatcher, scan, _config())
    assert result is not None
    assert result.kind == "music"


async def test_dispatcher_cd_without_disc_id_misses():
    async with httpx.AsyncClient() as client:
        dispatcher = make_dispatcher(client)
        scan = ScanResult(disc_type=DiscType.CD)
        result = await _identify(dispatcher, scan, _config())
    assert result is None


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
        result = await _identify(dispatcher, scan, _config(omdb_api_key=None, episode_sources=["tmdb"]))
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


async def test_dispatcher_accepts_an_injected_registry():
    from arm_backend.metadata.base import MetadataResult

    class OnlyOmdb:
        id = "omdb"
        media_types = frozenset({"movie", "tv"})
        requires_key = "omdb_api_key"

        def configured(self, cfg):
            return None

        async def search_candidates(self, cfg, kind, title, limit=10, *, enrich=True, year=None):
            ids = ExternalIds(imdb="tt0083658")
            return [
                MetadataResult(title="Blade Runner", year=1982, kind=kind, external_ids=ids, provider_ref="tt0083658")
            ]

    async with httpx.AsyncClient() as client:
        dispatcher = make_dispatcher(client, sources={"omdb": OnlyOmdb()})
        scan = ScanResult(disc_type=DiscType.DVD, volume_label="BLADE_RUNNER_1982")
        found = await dispatcher.identify(scan, _config(tmdb_api_key=None, omdb_api_key=None))
    # A label alone is thin evidence: the injected source's only candidate is offered, not applied.
    assert found.result is None and found.match is not None
    assert found.match.decision == "shortlist"
    assert [(c.title, c.provider) for c in found.match.candidates] == [("Blade Runner", "omdb")]
    assert dispatcher.sources["omdb"].id == "omdb"


def _recording_source(sid, calls, media_types=frozenset({"movie", "tv"})):

    class Fake:
        id = sid
        requires_key = None

        def configured(self, cfg):
            return None

        async def search_candidates(self, cfg, kind, title, limit=10, *, enrich=True, year=None):
            calls.append(f"{sid}:{kind}")
            return []

    Fake.media_types = media_types
    return Fake()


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
        await _identify(dispatcher, scan, _config(crc64service_enabled=False))
        assert calls == []
        hit = await _identify(dispatcher, scan, _config())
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

        async def search_candidates(self, cfg, kind, title, limit=10, *, enrich=True, year=None):
            found = await _act(kind, title)
            return [] if found is None else [found]

        async def lookup_imdb(self, cfg, imdb_id):
            return await _act("movie", imdb_id)

    Fake.media_types = media_types
    return Fake()


async def test_attempts_record_hit_and_miss_with_the_searched_title():
    reg = {"tmdb": _attempt_source("tmdb", "miss"), "omdb": _attempt_source("omdb", "hit")}
    scan = ScanResult(disc_type=DiscType.DVD, volume_label="HEAT")
    async with httpx.AsyncClient() as client:
        dispatcher = make_dispatcher(client, sources=reg)
        found = await dispatcher.identify(scan, _config(movie_sources=["tmdb", "omdb"], episode_sources=[]))
    assert found.match is not None and found.match.decision == "shortlist"
    attempts = dispatcher.last_attempts
    assert {"source": "tmdb", "step": "title", "kind": "movie", "outcome": "miss", "detail": "HEAT"} in attempts
    assert {"source": "omdb", "step": "title", "kind": "movie", "outcome": "hit", "detail": "HEAT"} in attempts
    hit_attempt = next(a for a in attempts if a["outcome"] == "hit")
    # The enums store as the same plain strings the JSON column always held.
    assert json.dumps(hit_attempt) == (
        '{"source": "omdb", "step": "title", "kind": "movie", "outcome": "hit", "detail": "HEAT"}'
    )


async def test_the_movie_sources_setting_decides_which_sources_are_searched():
    calls: list[str] = []
    reg = {"tmdb": _recording_source("tmdb", calls), "omdb": _recording_source("omdb", calls)}
    scan = ScanResult(disc_type=DiscType.DVD, volume_label="HEAT_1995")
    async with httpx.AsyncClient() as client:
        dispatcher = make_dispatcher(client, sources=reg)
        await _identify(dispatcher, scan, _config(movie_sources=["omdb", "tmdb"]))
        assert {c for c in calls if c.endswith(":movie")} == {"omdb:movie", "tmdb:movie"}
        calls.clear()
        await _identify(make_dispatcher(client, sources=reg), scan, _config(movie_sources=[]))
    assert [c for c in calls if c.endswith(":movie")] == []
    assert set(calls) == {"tmdb:tv"}


async def test_the_episode_sources_setting_decides_which_sources_search_tv():
    """The TV search reads the operator's episode list; ids with no adapter in the registry are skipped and OMDb
    is not in the list."""
    calls: list[str] = []
    reg = {"tmdb": _recording_source("tmdb", calls), "omdb": _recording_source("omdb", calls)}
    scan = ScanResult(disc_type=DiscType.DVD, volume_label="SHOW_DISC_1")
    async with httpx.AsyncClient() as client:
        dispatcher = make_dispatcher(client, sources=reg)
        cfg = _config(movie_sources=[], episode_sources=["tvmaze", "tmdb", "tvdb"])
        assert await _identify(dispatcher, scan, cfg) is None
        assert calls == ["tmdb:tv"]
        calls.clear()
        cfg = _config(movie_sources=["omdb"], episode_sources=["tvmaze"])
        assert await _identify(dispatcher, scan, cfg) is None
    assert calls == ["omdb:movie"]


async def test_an_empty_tv_search_records_no_sources():
    reg = {"tmdb": _attempt_source("tmdb", "miss")}
    scan = ScanResult(disc_type=DiscType.DVD, volume_label="SHOW_DISC_1")
    async with httpx.AsyncClient() as client:
        dispatcher = make_dispatcher(client, sources=reg)
        cfg = _config(movie_sources=["tmdb"], episode_sources=[])
        assert await _identify(dispatcher, scan, cfg) is None
    assert {"source": None, "step": "title", "kind": "tv", "outcome": "no_sources", "detail": "SHOW"} in (
        dispatcher.last_attempts
    )
    # Recorded once per kind, however many queries were searched.
    assert sum(1 for a in dispatcher.last_attempts if a["outcome"] == "no_sources") == 1


async def test_attempts_record_timeout_and_error():
    reg = {"tmdb": _attempt_source("tmdb", "timeout"), "omdb": _attempt_source("omdb", "error")}
    scan = ScanResult(disc_type=DiscType.DVD, volume_label="HEAT")
    async with httpx.AsyncClient() as client:
        dispatcher = make_dispatcher(client, sources=reg)
        assert await _identify(dispatcher, scan, _config(movie_sources=["tmdb", "omdb"], episode_sources=[])) is None
    outcomes = [(a["source"], a["kind"], a["outcome"]) for a in dispatcher.last_attempts]
    assert ("tmdb", "movie", "timeout") in outcomes
    assert ("omdb", "movie", "error") in outcomes


async def test_attempts_reset_on_each_call():
    reg = {"tmdb": _attempt_source("tmdb", "miss")}
    scan = ScanResult(disc_type=DiscType.DVD, volume_label="HEAT")
    cfg = _config(movie_sources=["tmdb"], episode_sources=["tmdb"])
    async with httpx.AsyncClient() as client:
        dispatcher = make_dispatcher(client, sources=reg)
        await _identify(dispatcher, scan, cfg)
        first = len(dispatcher.last_attempts)
        await _identify(dispatcher, scan, cfg)
        assert len(dispatcher.last_attempts) == first
        await dispatcher.identify_from_imdb("tt0113277", cfg)
    assert dispatcher.last_attempts == [
        {"source": "tmdb", "step": "imdb", "kind": "movie", "outcome": "miss", "detail": "tt0113277"}
    ]


async def test_listed_sources_without_a_key_record_not_configured():
    reg = {
        "tmdb": _attempt_source("tmdb", "hit", configured="no tmdb key"),
        "omdb": _attempt_source("omdb", "hit", configured="no omdb key"),
    }
    scan = ScanResult(disc_type=DiscType.DVD, volume_label="HEAT")
    async with httpx.AsyncClient() as client:
        dispatcher = make_dispatcher(client, sources=reg)
        cfg = _config(movie_sources=["tmdb", "omdb"], episode_sources=["tmdb"])
        assert await _identify(dispatcher, scan, cfg) is None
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
        assert await _identify(dispatcher, scan, _config()) is not None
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
        assert await _identify(dispatcher, scan, _config()) is not None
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
        await _identify(dispatcher, scan, _config())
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
            await _identify(dispatcher, ScanResult(disc_type=DiscType.DVD, volume_label=label), cfg)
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

        async def search_candidates(self, cfg, kind, title, limit=10, *, enrich=True, year=None):
            found = await act()
            return [] if found is None else [found]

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
        assert await _identify(dispatcher, cd, cfg) is None
        assert await _identify(dispatcher, dvd, cfg) is None
        assert await dispatcher.identify_from_imdb("tt0113277", cfg) is None
    assert dispatcher.last_attempts == []


async def test_fill_external_ids_without_a_tmdb_lookup_leaves_the_hit_alone():
    reg = {"tmdb": _NoCapabilities("tmdb")}
    hit = MetadataResult(title="X", year=None, kind="movie", provider="omdb", external_ids=ExternalIds(imdb="tt1"))
    async with httpx.AsyncClient() as client:
        dispatcher = make_dispatcher(client, sources=reg)
        assert await dispatcher.fill_external_ids(hit, _config()) is hit
    assert hit.external_ids.tmdb is None


def _detail_source(sid: str, reason: str | None, hit, calls: list[str]):
    class S:
        id = sid
        media_types = frozenset({"movie", "tv"})
        requires_key = None

        def configured(self, cfg):
            return reason

        async def details(self, cfg, kind, provider_id):
            calls.append(f"{sid}:{kind}:{provider_id}")
            return hit

    return S()


async def test_refetch_asks_the_best_provider_by_the_id_its_details_take():
    from arm_backend.metadata.base import MetadataResult
    from arm_common.schemas import SuggestionCandidate

    calls: list[str] = []
    recall = MetadataResult(title="Total Recall", year=1990, kind="movie", external_ids=ExternalIds(tmdb="861"))
    reg = {"tmdb": _detail_source("tmdb", None, recall, calls), "omdb": _detail_source("omdb", None, recall, calls)}
    row = SuggestionCandidate(
        title="Total Recall",
        year=1990,
        kind="movie",
        provider="tmdb",
        providers=["omdb", "tmdb"],
        ids={"tmdb": "861", "imdb": "tt0100802"},
        score=71.0,
    )
    async with httpx.AsyncClient() as client:
        hit = await make_dispatcher(client, sources=reg).refetch(row, _config())
    assert hit is not None and hit.provider == "tmdb" and hit.title == "Total Recall"
    assert calls == ["tmdb:movie:861"]


async def test_refetch_falls_through_an_unreachable_provider_to_the_next_that_returned_it():
    from arm_backend.metadata.base import MetadataResult
    from arm_common.schemas import SuggestionCandidate

    calls: list[str] = []
    recall = MetadataResult(title="Total Recall", year=1990, kind="movie", external_ids=ExternalIds(imdb="tt0100802"))
    reg = {
        "tmdb": _detail_source("tmdb", "no tmdb key", None, calls),
        "omdb": _detail_source("omdb", None, recall, calls),
    }
    row = SuggestionCandidate(
        title="Total Recall",
        year=1990,
        kind="movie",
        provider="tmdb",
        providers=["tmdb", "omdb"],
        ids={"tmdb": "861", "imdb": "tt0100802"},
        score=71.0,
    )
    async with httpx.AsyncClient() as client:
        hit = await make_dispatcher(client, sources=reg).refetch(row, _config())
    # OMDb takes the IMDb id.
    assert hit is not None and hit.provider == "omdb" and calls == ["omdb:movie:tt0100802"]


async def test_refetch_is_none_when_no_provider_can_answer():
    from arm_common.schemas import SuggestionCandidate

    calls: list[str] = []
    reg = {"omdb": _detail_source("omdb", None, None, calls)}
    row = SuggestionCandidate(
        title="X", kind="movie", provider="tmdb", providers=["tmdb", "omdb"], ids={"tmdb": "1", "imdb": "tt1"}, score=50
    )
    async with httpx.AsyncClient() as client:
        assert await make_dispatcher(client, sources=reg).refetch(row, _config()) is None
    assert calls == ["omdb:movie:tt1"]
