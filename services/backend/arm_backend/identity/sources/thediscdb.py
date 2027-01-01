"""TheDiscDB disc-map source: join a snapshot match to the MakeMKV scan and
propose per-title identity (tier 2).

Join keys, in order: SourceFile == ScanTitle.source_file (case-insensitive);
else duration within +-2s IF exactly one scan title with source_file=None is
in the window (ambiguity -> no join; a wrong label is worse than no label).
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from datetime import datetime
from typing import Any, Literal

from arm_common.enums import TrackRole
from arm_common.disc_titles import scan_candidates, track_ref
from arm_common.schemas import ScanResult, ScanTitle
from arm_common.schemas.identity import JobClaim, SourceClaims, TrackClaim

from arm_backend.identity.sources.thediscdb_snapshot import DiscMatch
from arm_backend.metadata.base import MetadataResult

SOURCE_ID = "thediscdb"
DURATION_WINDOW_SECONDS = 2
_SELECT_TYPES = {"MainMovie", "Episode"}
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


def role_for_disc_type(type_name: str) -> TrackRole:
    """A TheDiscDB item type's role; `Extra` and any type it adds later are EXTRA."""
    return _ROLE_BY_DISC_TYPE.get(type_name, TrackRole.EXTRA)


def parse_duration(text: str) -> int | None:
    """ "H:MM:SS" or "MM:SS" -> seconds; None on anything else."""
    if not text:
        return None
    parts = text.split(":")
    if not 2 <= len(parts) <= 3:
        return None
    try:
        nums = [int(p) for p in parts]
    except ValueError:
        return None
    if len(nums) == 2:
        return nums[0] * 60 + nums[1]
    return nums[0] * 3600 + nums[1] * 60 + nums[2]


def _int_or_none(value: Any) -> int | None:
    try:
        return int(value) if value is not None and str(value).strip() != "" else None
    except TypeError, ValueError:
        return None


def _valid_entries(match: DiscMatch) -> Iterator[tuple[dict[str, Any], dict[str, Any]]]:
    """Each dict entry of the disc's `Titles` with its `Item` (an empty dict
    when missing or not a dict)."""
    for entry in match.disc.get("Titles") or []:
        if not isinstance(entry, dict):
            continue
        item = entry.get("Item") or {}
        if not isinstance(item, dict):
            item = {}
        yield entry, item


def _join_scan_title(
    entry: dict[str, Any], titles: list[ScanTitle], by_source_file: dict[str, list[ScanTitle]]
) -> ScanTitle | None:
    """The scan title an entry describes: the one with its source file, else
    the one scan title without a source file within DURATION_WINDOW_SECONDS
    of its duration; None when neither joins. A source file shared by several
    titles (the angles of one playlist) is ambiguous and joins none."""
    with_source = by_source_file.get(str(entry.get("SourceFile") or "").lower())
    if with_source is not None:
        return with_source[0] if len(with_source) == 1 else None
    want = parse_duration(str(entry.get("Duration") or ""))
    if want is None:
        return None
    candidates = [
        t for t in titles if t.source_file is None and abs(t.duration_seconds - want) <= DURATION_WINDOW_SECONDS
    ]
    return candidates[0] if len(candidates) == 1 else None


def _type_name(item: dict[str, Any]) -> str:
    """The item's TheDiscDB type, `Unknown` when unset."""
    return str(item.get("Type") or "Unknown")


def _track_fields(entry: dict[str, Any], item: dict[str, Any]) -> dict[str, Any]:
    """The track-claim fields an entry proposes: role, episode name, season,
    episode, file name and selection."""
    type_name = _type_name(item)
    fields: dict[str, Any] = {"role": role_for_disc_type(type_name)}
    if item.get("Title"):
        fields["episode_name"] = str(item["Title"])
    season = _int_or_none(item.get("Season"))
    if season is not None:
        fields["season"] = season
    episode = _int_or_none(item.get("Episode"))
    if episode is not None:
        fields["episode"] = episode
    if entry.get("Comment"):
        fields["filename"] = str(entry["Comment"])
    if type_name in _SELECT_TYPES:
        fields["selected"] = True
    return fields


def _episode_season(item: dict[str, Any]) -> int | None:
    """The season of an `Episode` item, else None."""
    return _int_or_none(item.get("Season")) if _type_name(item) == "Episode" else None


def _job_claim(match: DiscMatch, episode_seasons: set[int]) -> JobClaim:
    """The job claim: the season when every matched episode shares one, and
    the disc number when the release has a single season."""
    job = JobClaim()
    if len(episode_seasons) == 1:
        job.season = next(iter(episode_seasons))
    disc_index = match.disc.get("Index")
    if match.release_seasons and len(match.release_seasons) == 1 and isinstance(disc_index, int):
        job.disc_number = disc_index
    return job


def _contributors(match: DiscMatch) -> list[str]:
    """The names of the release's contributors."""
    return [
        str(c.get("Name")) for c in (match.release.get("Contributors") or []) if isinstance(c, dict) and c.get("Name")
    ]


def _edition_text(item_title: str, film_title: str | None) -> str | None:
    """The edition a `MainMovie` item's title names: the title with the film's own name taken off the front
    ("Blade Runner: The Final Cut" is "The Final Cut"). None when nothing is left: the item is titled as the
    film is, which names no edition."""
    text = item_title.strip()
    own_name = re.match(rf"{re.escape(film_title)}(?!\w)", text, re.IGNORECASE) if film_title else None
    if own_name:
        text = text[own_name.end() :].strip(" :-()[]")
    return text or None


def _claim_editions(tracks: dict[str, TrackClaim], main_movies: list[str], film_title: str | None) -> None:
    """With two or more `MainMovie` items on a disc, each item's title ("Theatrical", "Director's Cut") is
    the edition of its track; an item titled as the film is claims none (see `_edition_text`). The resolver
    ranks the claim below an operator's edition, so it only fills."""
    if len(main_movies) < 2:
        return
    for ref in main_movies:
        edition = _edition_text(tracks[ref].episode_name or "", film_title)
        if edition:
            tracks[ref].edition = edition


def build_claims(match: DiscMatch, scan: ScanResult, *, now: datetime) -> SourceClaims:
    titles = scan_candidates(scan)
    by_source_file: dict[str, list[ScanTitle]] = {}
    for title in titles:
        if title.source_file:
            by_source_file.setdefault(title.source_file.lower(), []).append(title)
    tracks: dict[str, TrackClaim] = {}
    episode_seasons: set[int] = set()
    main_movies: list[str] = []
    for entry, item in _valid_entries(match):
        scan_title = _join_scan_title(entry, titles, by_source_file)
        if scan_title is None:
            continue
        ref = track_ref(scan, scan_title)
        if ref in tracks:
            continue  # first disc entry wins; don't flip-flop on dupes
        tracks[ref] = TrackClaim(**_track_fields(entry, item))
        season = _episode_season(item)
        if season is not None:
            episode_seasons.add(season)
        if _type_name(item) == "MainMovie" and item.get("Title"):
            main_movies.append(ref)
    _claim_editions(tracks, main_movies, release_identity(match)[0])
    return SourceClaims(
        run_at=now,
        status="ok",
        job=_job_claim(match, episode_seasons),
        tracks=tracks,
        extra={
            "release_slug": match.release_slug,
            "title_slug": match.title_slug,
            "kind": match.kind,
            # Community credit: who contributed this disc layout.
            "contributors": _contributors(match),
        },
    )


def external_imdb_id(match: DiscMatch) -> str | None:
    ids = match.metadata.get("ExternalIds")
    if not isinstance(ids, dict):
        return None
    imdb = ids.get("Imdb")
    return str(imdb) if imdb else None


def release_kind(match: DiscMatch) -> Literal["movie", "tv"]:
    """TheDiscDB's top-level directory names the kind (`movies` / `series`)."""
    return "movie" if str(match.kind or "").lower().startswith("movie") else "tv"


# A release-year suffix on a title slug (`round-midnight-1986`). Capped at
# 2029, the same bound and reasoning as the dispatcher's
# `_HINT_YEAR_SUFFIX_RE`: a title that genuinely ends in a later number
# (`blade-runner-2049`) must never be shortened to "Blade Runner".
_SLUG_YEAR_RE = re.compile(r"-(19\d{2}|20[0-2]\d)$")


def release_identity(match: DiscMatch) -> tuple[str | None, int | None]:
    """The release's own title and year: the title metadata when present,
    else derived from the title slug (`round-midnight-1986`)."""
    title = match.metadata.get("Title")
    year = _int_or_none(match.metadata.get("Year"))
    if isinstance(title, str) and title.strip():
        return title.strip(), year
    slug = str(match.title_slug or "").strip()
    if not slug:
        return None, None
    m = _SLUG_YEAR_RE.search(slug)
    # A trailing number is the release year only when it is not the tail of the
    # title itself. TheDiscDB's own Year settles it when the snapshot has one
    # (`blade-runner-2049` under Year=2017 keeps its 2049); without one the
    # suffix is read as the year, which is all the slug can tell us.
    if m and (year is None or int(m.group(1)) == year):
        year = year if year is not None else int(m.group(1))
        slug = slug[: m.start()]
    words = [w for w in slug.split("-") if w]
    return (" ".join(w.capitalize() for w in words) or None), year


def release_result(match: DiscMatch, imdb_id: str) -> MetadataResult | None:
    """The disc named by its TheDiscDB release alone (no online call);
    None when the release has no usable title."""
    title, year = release_identity(match)
    if not title:
        return None
    return MetadataResult(
        title=title,
        year=year,
        kind=release_kind(match),
        payload={"imdb_id": imdb_id, "thediscdb_release": match.release_slug},
        provider="thediscdb",
    )
