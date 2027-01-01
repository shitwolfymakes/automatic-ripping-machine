"""Placement from TheDiscDB's disc map: the snapshot entry for the disc names each title's role, episode and
edition, joined to the scanned titles by source file (or by length when a title has none)."""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import replace
from typing import Any

from arm_common.enums import TrackRole

from arm_backend.identify.facts.model import DiscFacts, StructureTitle
from arm_backend.identify.place.model import JobPlacement, TrackPlacement
from arm_backend.metadata.providers.thediscdb.lookup import int_or_none, release_identity
from arm_backend.metadata.providers.thediscdb.snapshot import DiscMapMatch

DURATION_WINDOW_SECONDS = 2
_SELECT_TYPES = frozenset({"MainMovie", "Episode"})
_ROLE_BY_DISC_TYPE: dict[str, TrackRole] = {
    "MainMovie": TrackRole.MAIN,
    "Episode": TrackRole.EPISODE,
    "Trailer": TrackRole.TRAILER,
    "Featurette": TrackRole.FEATURETTE,
    "DeletedScene": TrackRole.DELETED_SCENE,
    "BehindTheScenes": TrackRole.BEHIND_THE_SCENES,
    "Interview": TrackRole.INTERVIEW,
    "Short": TrackRole.SHORT,
}


def parse_duration(text: str) -> int | None:
    """ "H:MM:SS" or "MM:SS" to seconds; None on anything else."""
    parts = text.split(":") if text else []
    if not 2 <= len(parts) <= 3:
        return None
    try:
        nums = [int(p) for p in parts]
    except ValueError:
        return None
    seconds = 0
    for num in nums:
        seconds = seconds * 60 + num
    return seconds


def _valid_entries(match: DiscMapMatch) -> Iterator[tuple[dict[str, Any], dict[str, Any]]]:
    """Each dict entry of the disc's `Titles` with its `Item` (an empty dict when missing or not a dict)."""
    for entry in match.disc.get("Titles") or []:
        if not isinstance(entry, dict):
            continue
        item = entry.get("Item")
        yield entry, item if isinstance(item, dict) else {}


def _base_angle(titles: list[StructureTitle]) -> StructureTitle | None:
    """The one title playing the base angle of a source file's titles, else None."""
    base = [t for t in titles if t.angle in (None, 1)]
    return base[0] if len(base) == 1 else None


def _join_title(
    entry: dict[str, Any], titles: tuple[StructureTitle, ...], by_source_file: dict[str, list[StructureTitle]]
) -> StructureTitle | None:
    """The scanned title an entry describes: the one with its source file (the base angle when several
    titles play it), else the one title without a source file within DURATION_WINDOW_SECONDS of its
    length. Ambiguity joins nothing: a wrong label is worse than none."""
    with_source = by_source_file.get(str(entry.get("SourceFile") or "").lower())
    if with_source is not None:
        return with_source[0] if len(with_source) == 1 else _base_angle(with_source)
    want = parse_duration(str(entry.get("Duration") or ""))
    if want is None:
        return None
    near = [t for t in titles if t.source_file is None and abs(t.seconds - want) <= DURATION_WINDOW_SECONDS]
    return near[0] if len(near) == 1 else None


def _type_name(item: dict[str, Any]) -> str:
    return str(item.get("Type") or "Unknown")


def _placement(item: dict[str, Any]) -> TrackPlacement:
    """What an entry's item says of its title: role, episode name, season, episode and selection. The entry's `Comment`
    is the submitter's MakeMKV output name (often one name for every title), never a name for the title's file."""
    type_name = _type_name(item)
    return TrackPlacement(
        role=_ROLE_BY_DISC_TYPE.get(type_name, TrackRole.EXTRA),
        episode_name=str(item["Title"]) if item.get("Title") else None,
        season=int_or_none(item.get("Season")),
        episode=int_or_none(item.get("Episode")),
        selected=True if type_name in _SELECT_TYPES else None,
    )


def _edition_text(item_title: str, film_title: str | None) -> str | None:
    """The edition a `MainMovie` item's title names: the title with the film's own name taken off the front
    ("Blade Runner: The Final Cut" is "The Final Cut"). None when nothing is left: the item is titled as the
    film is, which names no edition."""
    text = item_title.strip()
    own_name = re.match(rf"{re.escape(film_title)}(?!\w)", text, re.IGNORECASE) if film_title else None
    if own_name:
        text = text[own_name.end() :].strip(" :-()[]")
    return text or None


def _name_editions(tracks: dict[str, TrackPlacement], main_movies: list[str], film_title: str | None) -> None:
    """With two or more `MainMovie` items on a disc, each item's title ("Theatrical", "Director's Cut")
    is the edition of its track; an item titled as the film is names none (see `_edition_text`)."""
    if len(main_movies) < 2:
        return
    for ref in main_movies:
        edition = _edition_text(tracks[ref].episode_name or "", film_title)
        if edition:
            tracks[ref] = replace(tracks[ref], edition=edition)


def _job_placement(match: DiscMapMatch, episode_seasons: set[int]) -> JobPlacement:
    """The season when every matched episode shares one, and the disc number when the release has a
    single season."""
    season = next(iter(episode_seasons)) if len(episode_seasons) == 1 else None
    disc_index = match.disc.get("Index")
    single_season = bool(match.release_seasons) and len(match.release_seasons or []) == 1
    disc_number = disc_index if single_season and isinstance(disc_index, int) else None
    return JobPlacement(season=season, disc_number=disc_number)


def _evidence(match: DiscMapMatch) -> dict[str, Any]:
    contributors = [
        str(c.get("Name")) for c in (match.release.get("Contributors") or []) if isinstance(c, dict) and c.get("Name")
    ]
    return {
        "release_slug": match.release_slug,
        "title_slug": match.title_slug,
        "kind": match.kind,
        "contributors": contributors,
    }


def build_placements(match: DiscMapMatch, facts: DiscFacts) -> tuple[dict[str, TrackPlacement], JobPlacement]:
    """The per-title placements and the job placement a snapshot entry gives the scanned titles."""
    titles = facts.structure.titles
    by_source_file: dict[str, list[StructureTitle]] = {}
    for title in titles:
        if title.source_file:
            by_source_file.setdefault(title.source_file.lower(), []).append(title)
    tracks: dict[str, TrackPlacement] = {}
    episode_seasons: set[int] = set()
    main_movies: list[str] = []
    for entry, item in _valid_entries(match):
        joined = _join_title(entry, titles, by_source_file)
        if joined is None or joined.ref in tracks:
            continue  # first disc entry wins; don't flip-flop on dupes
        tracks[joined.ref] = placement = _placement(item)
        if _type_name(item) == "Episode" and placement.season is not None:
            episode_seasons.add(placement.season)
        if _type_name(item) == "MainMovie" and placement.episode_name:
            main_movies.append(joined.ref)
    _name_editions(tracks, main_movies, release_identity(match)[0])
    return tracks, _job_placement(match, episode_seasons)


def placements(match: DiscMapMatch, facts: DiscFacts) -> tuple[dict[str, TrackPlacement], JobPlacement, dict[str, Any]]:
    """`build_placements` with the release the entry belongs to as evidence."""
    tracks, job = build_placements(match, facts)
    return tracks, job, _evidence(match)
