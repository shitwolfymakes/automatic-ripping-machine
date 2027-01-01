"""In-memory episode-list providers and placement contexts for the episode-placement tests."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from arm_common import Config
from arm_common.enums import DiscType, TrackRole
from arm_common.schemas import ExternalIds

from arm_backend.external_http import LookupMiss
from arm_backend.identify.facts.model import DiscFacts, DiscIds, DiscStructure, DiscText
from arm_backend.identify.place.model import PlacementContext, PlacementTrack
from arm_backend.identity.episodes.model import Episode

# Keys for the keyed episode providers, so every provider is usable unless a test takes its key away.
CFG = Config(id=1, provider_settings={"tmdb": {"api_key": "tk"}, "tvdb": {"api_key": "vk"}})


def keyed(**fields: Any) -> Config:
    """A config with `fields` and the keyed episode providers' keys."""
    return Config(**{"provider_settings": CFG.provider_settings, **fields})


# A season whose runtimes are distinct enough that a 4-title disc fits one place only.
DISTINCT = [1320, 2580, 1500, 2880, 1800, 2220, 3060, 1980, 2400, 1680]
# The disc: E3-E6 of DISTINCT.
DISC = [1500, 2880, 1800, 2220]
# Realistic 44-minute episodes, close enough together that a shifted mapping still fits.
REALISTIC = [2640, 2610, 2700, 2580, 2655, 2620, 2690, 2600, 2670, 2630]


def make_season(
    number: int, runtimes: list[int | None], *, names: dict[int, str | None] | None = None
) -> list[Episode]:
    names = names or {}
    return [
        Episode(season=number, number=i, name=names.get(i, f"Name {i}"), runtime_s=rt)
        for i, rt in enumerate(runtimes, start=1)
    ]


class FakeHttp:
    def __init__(self, backing_off: bool = False) -> None:
        self._backing_off = backing_off

    def backing_off(self) -> bool:
        return self._backing_off

    def backing_off_detail(self) -> str:
        return "svc backing off, next try in 5 s"


class FakeProvider:
    """In-memory EpisodeSource: canned seasons, records every call. `provider_id` is the provider it stands
    in for (the key `episode_ctx` holds it under)."""

    def __init__(
        self,
        provider_id: str = "tmdb",
        *,
        seasons: dict[int, list[Episode]] | None = None,
        season_list: list[int] | None = None,
        backing_off: bool = False,
        error: Exception | None = None,
    ) -> None:
        self.provider_id = provider_id
        self.http = FakeHttp(backing_off)
        self._seasons = seasons or {}
        self._season_list = season_list
        self.error = error
        self.calls: list[tuple[str, Any]] = []

    async def resolve_show_id(self, ids: ExternalIds) -> str | None:  # pragma: no cover - never called
        raise AssertionError("the method must not resolve show ids")

    async def seasons(self, show_id: str) -> list[int]:
        self.calls.append(("seasons", show_id))
        return self._season_list if self._season_list is not None else sorted(self._seasons)

    async def season(self, show_id: str, number: int) -> list[Episode]:
        self.calls.append(("season", number))
        if self.error is not None:
            raise self.error
        if number not in self._seasons:
            raise LookupMiss(f"no season {number}")
        return self._seasons[number]

    def network_calls(self) -> list[str]:
        return [name for name, _ in self.calls]

    def seasons_fetched(self) -> list[int]:
        return [n for name, n in self.calls if name == "season"]


SHOW_IDS = {"tmdb": "100", "tvmaze": "200", "tvdb": "300", "tmdb_kind": "tv"}


def track_view(
    index: int,
    seconds: int | None,
    *,
    clip: int | None = None,
    role: TrackRole | None = None,
    placed: bool = False,
    excluded: bool = False,
    role_source: str | None = None,
) -> PlacementTrack:
    return PlacementTrack(str(index), index, seconds, role, placed, excluded, clip, role_source)


def track_views(lengths: list[int]) -> tuple[PlacementTrack, ...]:
    return tuple(track_view(i, s) for i, s in enumerate(lengths))


def episode_ctx(
    tracks: tuple[PlacementTrack, ...] | list[int] = tuple(DISC),
    providers: list[FakeProvider] | None = None,
    *,
    cfg: Config = CFG,
    **kw: Any,
) -> PlacementContext:
    views = track_views(list(tracks)) if tracks and isinstance(tracks[0], int) else tuple(tracks)  # type: ignore[arg-type]
    fields: dict[str, Any] = {
        "cfg": cfg,
        "job_id": "job_1",
        "tracks": views,
        "season": 1,
        "disc_number": None,
        "disc_total": None,
        "show_ids": SHOW_IDS,
        "siblings": {},
        "operator_placed": {},
        "pinned": None,
        "only_source": None,
        "episode_providers": {p.provider_id: p for p in providers or []},
    }
    fields.update(kw)
    return PlacementContext(**fields)


def episode_facts(*seasons: int | None) -> DiscFacts:
    texts = tuple(
        _text(source, s) for source, s in zip(("bd_title", "iso_name", "volume_label"), seasons, strict=False)
    )
    return DiscFacts(
        disc_type=DiscType.BLURAY,
        source_name=None,
        scan_at=datetime(2026, 1, 1, tzinfo=UTC),
        texts=texts,
        set_position=None,
        structure=DiscStructure((), True, None, (), (), True),
        ids=DiscIds(None, None, {}),
        p_tv=1.0,
    )


def _text(source: Any, season: int | None) -> DiscText:
    return DiscText(source, "SHOW", "show", (), ("show",), season, None, None, (), None, 0.0, None, (), False)
