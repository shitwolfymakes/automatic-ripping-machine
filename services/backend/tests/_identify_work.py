"""Builders for disc facts and work candidates in the identify scoring tests."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Literal

from arm_common.enums import DiscType
from arm_common.schemas.job_metadata import IdentityFacts
from arm_common.schemas.video_extension import VideoExtension

from arm_backend.identify.facts.model import DiscFacts, DiscIds, DiscStructure, DiscText, TextSource
from arm_backend.identify.facts.parse import parse_disc_text
from arm_backend.identify.work.model import CandidateMember, WorkCandidate
from arm_backend.metadata.base import ProviderRecord

Kind = Literal["movie", "tv", "music"]


def text(raw: str, source: TextSource = "volume_label") -> DiscText:
    return parse_disc_text(raw, source=source, now_year=2026)


def disc(
    *texts: DiscText,
    p_tv: float = 0.5,
    disc_type: DiscType = DiscType.DVD,
    episodic: bool = False,
    episode_seconds: int | None = None,
    feature_seconds: tuple[int, ...] = (),
    structured: bool = False,
) -> DiscFacts:
    structure = DiscStructure(
        titles=(),
        episodic=episodic,
        episode_seconds=episode_seconds,
        feature_seconds=feature_seconds,
        play_all_refs=(),
        structured=structured,
    )
    return DiscFacts(
        disc_type=disc_type,
        source_name=None,
        scan_at=datetime(2026, 12, 10, tzinfo=UTC),
        texts=texts,
        set_position=None,
        structure=structure,
        ids=DiscIds(musicbrainz_disc_id=None, cd_toc=None, fingerprints={}),
        p_tv=p_tv,
    )


def cand(
    title: str,
    *,
    kind: Kind = "movie",
    titles: tuple[str, ...] = (),
    year: int | None = None,
    end_year: int | None = None,
    runtimes: tuple[float, ...] = (),
    providers: tuple[str, ...] = ("tmdb",),
    origin_countries: tuple[str, ...] = (),
    facts: IdentityFacts | None = None,
) -> WorkCandidate:
    result = ProviderRecord(
        title=title,
        year=year,
        kind=kind,
        titles=titles,
        extension=None
        if kind == "music"
        else VideoExtension(kind="video", origin_countries=origin_countries, facts=facts),
    )
    members = tuple(CandidateMember(p, f"{p}-1", title, rank) for rank, p in enumerate(providers))
    return WorkCandidate(
        kind=kind,
        title=title,
        titles=titles,
        year=year,
        end_year=end_year,
        ids={},
        runtimes=runtimes,
        members=members,
        origin_countries=origin_countries,
        result=result,
    )
