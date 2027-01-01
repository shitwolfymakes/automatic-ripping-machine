"""The provider registry: each provider module's spec, lookups over them, and the clients built from them."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import httpx
import pytest
from arm_common.schemas.external_ids import CROSS_REFERENCE_ID
from arm_common import Config
from arm_common.schemas import ExternalIds

from arm_backend.metadata.providers import registry
from arm_backend.metadata.providers.arm_server import arm_server_enabled
from arm_backend.external_http import ServicePolicy
from arm_backend.metadata.providers.registry import ProviderSpec
from arm_backend.metadata.base import ProviderRef


def _bare(provider_id: str, **kw: Any) -> ProviderSpec:
    return ProviderSpec(id=provider_id, label=provider_id, service=provider_id, http_policy=ServicePolicy(0.0), **kw)


@pytest.fixture
def services() -> Iterator[dict[str, object]]:
    yield registry.build_service_http(httpx.AsyncClient())  # type: ignore[misc]


def test_providers_register_in_module_order() -> None:
    assert [s.id for s in registry.specs()] == [
        "tmdb",
        "omdb",
        "tvmaze",
        "tvdb",
        "musicbrainz",
        "arm_server",
        "thediscdb",
    ]


def test_lookups() -> None:
    assert registry.spec("tvdb") is not None and registry.spec("tvdb").label == "TVDB"  # type: ignore[union-attr]
    assert registry.spec("nope") is None
    assert registry.spec_for_key("imdb").id == "omdb"  # type: ignore[union-attr]
    assert registry.spec_for_key("nope") is None
    assert [s.id for s in registry.for_algo("crc64")] == ["arm_server"]
    assert registry.for_algo("md5") == ()
    assert [s.id for s in registry.for_kind("tv")] == ["tmdb", "omdb", "tvmaze", "tvdb"]
    assert [s.id for s in registry.with_capability("sessions_factory")] == ["tvdb"]
    assert [s.id for s in registry.with_capability("episode_provider")] == ["tmdb", "tvmaze", "tvdb"]
    assert registry.in_settings_list("episode_sources") == ("tmdb", "tvmaze", "tvdb", "thediscdb")
    assert registry.in_settings_list("movie_sources") == ("tmdb", "omdb")
    assert registry.in_settings_list("music_sources") == ("musicbrainz",)


def test_a_second_spec_under_one_id_is_refused() -> None:
    with pytest.raises(ValueError, match="already registered"):
        registry.register(_bare("tmdb", id_key="tmdb"))


def test_unregister_of_an_unknown_id_is_a_no_op() -> None:
    registry.unregister("nope")
    assert len(registry.specs()) == 7


def test_capabilities_each_provider_declares() -> None:
    assert [s.id for s in registry.with_capability("key_check")] == ["tmdb", "omdb", "tvdb"]
    assert [s.id for s in registry.with_capability("disc_map")] == ["thediscdb"]
    assert [s.id for s in registry.with_capability("router")] == ["thediscdb"]
    assert [s.id for s in registry.with_capability("image_fallback")] == ["musicbrainz"]
    assert [job.name for job in registry.scheduled_jobs()] == ["thediscdb refresh"]


def test_image_hosts_are_the_union_of_every_providers() -> None:
    assert registry.image_hosts() == {
        "image.tmdb.org",
        "m.media-amazon.com",
        "images-na.ssl-images-amazon.com",
        "ia.media-imdb.com",
        "static.tvmaze.com",
        "artworks.thetvdb.com",
        "coverartarchive.org",
    }
    assert registry.image_host_suffixes() == {"archive.org"}


def test_the_kind_tag_must_be_an_aux_key() -> None:
    with pytest.raises(ValueError, match="id_kind_key"):
        _bare("x", id_key="x", id_kind_key="x_kind")


def test_a_provider_is_usable_when_switched_on_with_its_key() -> None:
    off = Config(id=1, provider_settings={"arm_server": {"enabled": False}, "tmdb": {"api_key": "t"}})
    tmdb, arm_server, tvmaze = (registry.spec(p) for p in ("tmdb", "arm_server", "tvmaze"))
    assert tmdb is not None and arm_server is not None and tvmaze is not None
    assert (tmdb.configured(None), tmdb.unusable_reason(None)) == (False, "no tmdb key configured")
    assert (tmdb.configured(off), tmdb.unusable_reason(off)) == (True, None)
    assert (arm_server.configured(off), arm_server.unusable_reason(off)) == (False, "arm_server is switched off")
    assert arm_server.configured(None) and tvmaze.configured(None)
    assert registry.usable("tmdb", off) and not registry.usable("arm_server", off)
    assert not registry.usable("nope", off)


def test_arm_server_switch_defaults_on() -> None:
    assert arm_server_enabled(None) is True
    assert arm_server_enabled(Config(id=1, provider_settings={"arm_server": {"enabled": False}})) is False


def test_kind_scoped_ids() -> None:
    movie = {"imdb": "tt1", "tmdb": "603", "tmdb_kind": "movie"}
    show = {"tmdb": "5084", "tmdb_kind": "tv"}
    assert registry.kind_scoped_keys() == (("tmdb", "tmdb_kind"),)
    assert registry.movie_scoped_keys(movie) == ("tmdb", "tmdb_kind")
    assert registry.movie_scoped_keys(show) == ()
    assert registry.tagged_kind(show, "tv") and not registry.tagged_kind(movie, "tv")


def test_sessions_and_sources_are_built_from_the_specs(services: dict[str, object]) -> None:
    sessions = registry.build_sessions(services)  # type: ignore[arg-type]
    assert list(sessions) == ["tvdb"]
    sources = registry.build_online_sources(services, sessions)  # type: ignore[arg-type]
    assert list(sources) == ["tmdb", "omdb", "tvmaze", "tvdb", "musicbrainz", "arm_server"]
    assert sources["tvdb"]._sessions is sessions["tvdb"]  # type: ignore[attr-defined]


def test_build_episode_providers_wires_services_and_keys(services: dict[str, object]) -> None:
    sessions = registry.build_sessions(services)  # type: ignore[arg-type]
    cfg = Config(id=1, provider_settings={"tmdb": {"api_key": "tk"}, "tvdb": {"api_key": "vk"}})

    providers = registry.build_episode_providers(services, cfg, sessions)  # type: ignore[arg-type]

    assert list(providers) == ["tmdb", "tvmaze", "tvdb"]
    assert providers["tmdb"].http is services["tmdb"]
    assert providers["tvmaze"].http is services["tvmaze"]
    assert providers["tvdb"].http is services["tvdb"]
    assert providers["tvdb"]._session is sessions["tvdb"].for_key("vk")  # type: ignore[attr-defined]


def test_a_kind_tag_needs_an_id_key() -> None:
    with pytest.raises(ValueError, match="id_kind_key"):
        _bare("x", aux_id_keys=("x_kind",), id_kind_key="x_kind")


@pytest.fixture
def no_refs() -> Iterator[ProviderSpec]:
    """A TV provider with no refs of its own that would otherwise take part in every kind of id work."""
    spec = registry.register(
        _bare(
            "norefs",
            aux_id_keys=("norefs_aux",),
            kinds=frozenset({"tv"}),
            detail_key="norefs_detail",
            fills_ids=True,
            fillable=True,
        )
    )
    yield spec
    registry.unregister(spec.id)


async def test_a_spec_with_no_id_key_is_skipped_by_id_work(no_refs: ProviderSpec) -> None:
    from arm_backend.identify.resolve import show_ids
    from arm_backend.identify.work import retrieve
    from arm_backend.identify.work.ids import fill_ids
    from tests._strategy_fakes import FakeSource, providers, returning
    from arm_backend.identify.profiles import IdentifyProfileId
    from arm_backend.identify.work.model import ScoredCandidate, WorkMatchKind, WorkVerdict
    from arm_backend.identify.work.strategy import record_candidate
    from arm_backend.metadata.base import ProviderRecord

    def verdict(ids: ExternalIds) -> WorkVerdict:
        cand = record_candidate(
            ProviderRecord(title="K", year=1974, kind="tv", ids=ids, ref=ProviderRef(provider="tmdb"))
        )
        top = (ScoredCandidate(cand, (), 70.0),)
        return WorkVerdict(WorkMatchKind.ACCEPT, "weighted_search", IdentifyProfileId.TV, top, None, (), (), False)

    assert show_ids._show_ids() == ("imdb", "tmdb", "tvmaze", "tvdb")
    assert show_ids._editable_show_ids() == ("imdb", "tmdb", "tvdb")
    assert show_ids._match_ids() == ("imdb", "tmdb", "tvmaze", "tvdb", "tmdb_kind")
    assert show_ids._editable_ids() == ("imdb", "tmdb", "tvdb", "musicbrainz_release")
    assert no_refs.id not in [s.id for s in retrieve._detail_routes()]
    assert registry.kind_scoped_keys() == (("tmdb", "tmdb_kind"),)

    calls: list[tuple[object, ...]] = []
    source = FakeSource(no_refs.id, {"tv"}, external_ids=returning({"tvdb": "1"}, calls))
    full = {"imdb": "tt1", "tmdb": "2", "tmdb_kind": "tv", "tvdb": "3"}
    assert await fill_ids(verdict(full), providers(source)) == verdict(full)
    await fill_ids(verdict({"imdb": "tt1"}), providers(source, episode_sources=[no_refs.id]))
    assert calls == []


def test_labels_come_from_the_specs() -> None:
    assert registry.label("tmdb") == "TMDb"
    assert registry.label("arm_server") == "ARM community database"
    assert registry.label("nope") == "nope"


def test_service_handlers_follow_the_specs(services: dict[str, object]) -> None:
    # TheDiscDB downloads its snapshot over the shared client and calls no rate-limited service.
    assert set(services) == {s.service for s in registry.specs()} - {None}
    assert registry.spec("thediscdb").service is None  # type: ignore[union-attr]
    assert services["musicbrainz"]._policy is registry.spec("musicbrainz").http_policy  # type: ignore[attr-defined,union-attr]


def test_the_cross_reference_id_names_a_show_whatever_is_registered(monkeypatch: pytest.MonkeyPatch) -> None:
    from arm_backend.identify.resolve import show_ids

    monkeypatch.setattr(show_ids, "for_kind", lambda kind: ())
    assert show_ids._show_ids() == (CROSS_REFERENCE_ID,)
    assert show_ids.same_show({"imdb": "tt1", "tmdb": "1"}, {"imdb": "tt1", "tmdb": "2"})


def test_which_ids_name_a_show() -> None:
    assert registry.names_a_show({"tmdb": "1399", "tmdb_kind": "tv"})
    assert not registry.names_a_show({"tmdb": "603", "tmdb_kind": "movie"})
    assert not registry.names_a_show({"tmdb": "1399"})
    assert registry.names_a_show({"tvdb": "77170"}) and registry.names_a_show({"tvmaze": "1"})
    assert not registry.names_a_show({CROSS_REFERENCE_ID: "tt0071003", "musicbrainz_release": "mb"})
    assert not registry.names_a_show({})


def test_capabilities_name_what_a_provider_does() -> None:
    assert registry.capabilities(registry.spec("tvdb")) == ("search", "episodes", "key_check")  # type: ignore[arg-type]
    assert registry.capabilities(registry.spec("tvmaze")) == ("search", "episodes")  # type: ignore[arg-type]
    assert registry.capabilities(_bare("nothing")) == ()


def test_music_tag_ids_are_the_tags_provider_ids_fill() -> None:
    assert registry.music_tag_ids({"musicbrainz_release": "mb1", "imdb": "tt1"}) == {"musicbrainz_release_id": "mb1"}
    assert registry.music_tag_ids({"imdb": "tt1"}) == {}


def test_title_providers_search_movies_or_tv() -> None:
    assert registry.title_provider("tvmaze") is registry.spec("tvmaze")
    for not_titles in ("musicbrainz", "arm_server", "thediscdb", "nope"):
        assert registry.title_provider(not_titles) is None


def test_episode_sources_list_episodes() -> None:
    assert registry.episode_source("tvdb") is registry.spec("tvdb")
    for not_episodes in ("omdb", "musicbrainz", "nope"):
        assert registry.episode_source(not_episodes) is None


def test_has_capability_reads_a_registered_providers_spec() -> None:
    assert registry.has_capability("thediscdb", "disc_map")
    assert not registry.has_capability("tmdb", "disc_map")
    assert registry.has_capability("tmdb", "search")
    assert not registry.has_capability("nobody", "search")
