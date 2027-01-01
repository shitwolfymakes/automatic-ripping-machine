"""In-process provider fakes and disc builders for the work strategy and work identifier tests."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from typing import Any

from arm_common import Config
from arm_common.enums import DiscType
from arm_common.schemas import ExternalIds

from arm_backend.identify.facts.model import DiscFacts, DiscIds
from arm_backend.identify.work.provider_calls import ProviderCalls
from arm_backend.metadata.providers.thediscdb.snapshot import DiscMapMatch
from arm_backend.metadata.base import ProviderRecord
from arm_backend.metadata.sources import OnlineSource
from tests._identify_work import disc, text


class FakeSource:
    """An online source whose capabilities are the async functions given (each called with `cfg` first)."""

    page_size: int | None = None

    def __init__(self, source_id: str, media_types: set[str], **capabilities: Callable[..., Any]) -> None:
        self.id = source_id
        self.media_types = frozenset(media_types)
        for name, method in capabilities.items():
            setattr(self, name, method)


def cfg(**kw: Any) -> Config:
    """A config with TheDiscDB on and every keyed provider's key set; `provider_settings` in `kw` replaces single
    providers'."""
    keys = {p: {"api_key": "k"} for p in ("tmdb", "omdb", "tvdb")}
    settings = {**keys, "thediscdb": {"enabled": True}, **kw.pop("provider_settings", {})}
    base: dict[str, Any] = {
        "id": 1,
        "provider_settings": settings,
        "movie_sources": ["tmdb"],
        "episode_sources": ["tmdb"],
        "music_sources": ["musicbrainz"],
    }
    base.update(kw)
    return Config(**base)


def providers(*sources: FakeSource, **kw: Any) -> ProviderCalls:
    registry: dict[str, OnlineSource] = {s.id: s for s in sources}  # type: ignore[misc]
    return ProviderCalls.for_config(cfg(**kw), registry)


def result(title: str, kind: str = "movie", year: int | None = None, **kw: Any) -> ProviderRecord:
    return ProviderRecord(title=title, year=year, kind=kind, **kw)  # type: ignore[arg-type]


def returning(answer: Any, calls: list[tuple[Any, ...]] | None = None) -> Callable[..., Any]:
    """A capability answering `answer`, recording each call's arguments (after `cfg`) in `calls`."""

    async def capability(_cfg: Config, *args: Any, **kwargs: Any) -> Any:
        if calls is not None:
            calls.append(args)
        return answer

    return capability


def searching(rows: dict[str, list[ProviderRecord]]) -> Callable[..., Any]:
    """A `search_candidates` answering a copy of `rows[kind]`."""

    async def search(_cfg: Config, kind: str, title: str, limit: int = 10, **_kw: Any) -> list[ProviderRecord]:
        return [replace(r) for r in rows.get(kind, [])]

    return search


def video_disc(
    label: str = "THE_MATRIX", *, p_tv: float = 0.1, feature_seconds: tuple[int, ...] = (), **fingerprints: str
) -> DiscFacts:
    facts = disc(text(label), p_tv=p_tv, feature_seconds=feature_seconds)
    return replace(facts, ids=DiscIds(musicbrainz_disc_id=None, cd_toc=None, fingerprints=fingerprints))


def cd(disc_id: str | None = "mb-disc", toc: str | None = "1 3 1000 150 400 700") -> DiscFacts:
    facts = disc(disc_type=DiscType.CD)
    return replace(facts, ids=DiscIds(musicbrainz_disc_id=disc_id, cd_toc=toc, fingerprints={}))


def snapshot_entry(*, kind: str = "movies", imdb: str | None = "tt0133093", tmdb: str | None = "603") -> DiscMapMatch:
    ids = {k: v for k, v in (("Imdb", imdb), ("Tmdb", tmdb)) if v}
    return DiscMapMatch(
        kind=kind,
        title_slug="the-matrix-1999",
        release_slug="the-matrix-1999-blu-ray",
        disc={},
        metadata={"Title": "The Matrix", "Year": 1999, "ExternalIds": ids},
        release={},
    )


def ids(**kw: Any) -> ExternalIds:
    return dict(kw)
