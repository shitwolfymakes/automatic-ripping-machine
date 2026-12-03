import asyncio
import logging
import math
import re
import time
from collections import Counter
from collections.abc import Mapping, Sequence
from typing import Any
from urllib.parse import quote

import httpx

from arm_backend.config import settings
from arm_backend.metadata.base import LookupError, LookupTimeout, MetadataResult, json_object
from arm_backend.metadata.years import year_from

logger = logging.getLogger("arm_backend.metadata.musicbrainz")


def _base_url() -> str:
    return settings.ARM_MUSICBRAINZ_BASE_URL


_MIN_INTERVAL_SECONDS = 1.0

_lock = asyncio.Lock()
_last_call_at: float = 0.0


async def _rate_limit() -> None:
    """Hold the global MB semaphore + enforce 1 req/s minimum spacing.

    MusicBrainz blocks clients that exceed 1 req/s; the lock + min-interval
    guard keeps us compliant even if multiple identify handlers hit the
    dispatcher concurrently.
    """
    global _last_call_at
    async with _lock:
        delta = time.monotonic() - _last_call_at
        if delta < _MIN_INTERVAL_SECONDS:
            await asyncio.sleep(_MIN_INTERVAL_SECONDS - delta)
        _last_call_at = time.monotonic()


_DISC_NOT_FOUND = "musicbrainz disc_id not found"
_DISC_NO_RELEASES = "musicbrainz disc_id has no releases"
TOC_NOT_FOUND = "musicbrainz toc not found"
_TOC_CANDIDATES = 5


# The release-search filters, in the order search_releases ANDs them onto the
# query: (parameter, Lucene field, quoted, escaped).
_RELEASE_FILTERS: tuple[tuple[str, str, bool, bool], ...] = (
    ("artist", "artist", True, True),
    ("track_count", "tracks", False, False),
    ("release_type", "primarytype", False, True),
    ("format", "format", True, True),
    ("country", "country", False, True),
    ("status", "status", False, True),
)


def _lucene_query(query: str, filters: Mapping[str, str | int | None]) -> str:
    """`query` with each present filter AND-ed on as a Lucene term, in `_RELEASE_FILTERS` order.

    A filter is absent when it is None or the empty string, so a track count of 0 still counts.
    """
    lucene = query
    for name, field, quoted, escaped in _RELEASE_FILTERS:
        value = filters.get(name)
        if value is None or value == "":
            continue
        text = _escape_lucene(str(value)) if escaped else str(value)
        lucene = f'{lucene} AND {field}:"{text}"' if quoted else f"{lucene} AND {field}:{text}"
    return lucene


class MusicBrainzClient:
    def __init__(self, user_agent: str, http: httpx.AsyncClient) -> None:
        if not user_agent:
            raise ValueError("MusicBrainz requires a non-empty user-agent string")
        self._user_agent = user_agent
        self._http = http

    async def _get(self, path: str, params: dict[str, Any], *, not_found_detail: str | None = None) -> dict[str, Any]:
        """Rate-limit, execute GET, handle transport errors and bad statuses.

        Enforces the 1 req/s rate limit, sets the required User-Agent header,
        and converts transport failures and non-200 HTTP statuses into the
        appropriate LookupError / LookupTimeout. Returns the parsed JSON body.

        `not_found_detail`, when set, gives a 404 a caller-specific message
        (e.g. "disc_id not found" — an expected miss, not a generic HTTP error).
        """
        await _rate_limit()

        try:
            r = await self._http.get(
                f"{_base_url()}{path}",
                params=params,
                headers={"User-Agent": self._user_agent, "Accept": "application/json"},
            )
        except httpx.TimeoutException as e:
            raise LookupTimeout("musicbrainz timeout") from e
        except httpx.HTTPError as e:
            raise LookupError(f"musicbrainz transport error: {e}") from e

        if not_found_detail is not None and r.status_code == 404:
            raise LookupError(not_found_detail)
        if r.status_code >= 500:
            raise LookupError(f"musicbrainz 5xx status={r.status_code}")
        if r.status_code != 200:
            raise LookupError(f"musicbrainz status={r.status_code}")

        return json_object(r, "musicbrainz")

    async def lookup_disc_id(self, disc_id: str, toc: str | None = None) -> MetadataResult:
        """Exact disc-ID lookup. When that disc isn't listed (404 or no
        releases) and `toc` is given, fall back to MusicBrainz's fuzzy TOC
        match (track count and lengths): other pressings of a listed album."""
        inc = "artists+recordings+release-groups+genres"
        try:
            body = await self._get(
                f"/discid/{disc_id}",
                # release-groups: so extract_poster_url can carry the album's
                # release-group cover as the fallback when this release has none.
                # genres: the release's, its release group's and each recording's, for the genre tag.
                params={"inc": inc, "fmt": "json"},
                not_found_detail=_DISC_NOT_FOUND,
            )
            releases = body.get("releases") or []
            if not releases:
                raise LookupError(_DISC_NO_RELEASES)
        except LookupError as e:
            if not toc or str(e) not in (_DISC_NOT_FOUND, _DISC_NO_RELEASES):
                raise
            return await self._lookup_toc(toc, inc)
        return self._project_disc(releases, disc_id, None)

    async def _lookup_toc(self, toc: str, inc: str) -> MetadataResult:
        body = await self._get(
            "/discid/-",
            # Space-separated: httpx encodes a space as the "+" MusicBrainz documents
            # (toc=1+12+...); a pre-joined "+" would go out as a literal %2B.
            params={"toc": " ".join(toc.split()), "cdstubs": "no", "inc": inc, "fmt": "json"},
            not_found_detail=TOC_NOT_FOUND,
        )
        releases = body.get("releases") or []
        if not releases:
            raise LookupError(TOC_NOT_FOUND)
        # Closest fit first (best medium per release); a stable sort keeps
        # MusicBrainz's order among equal fits.
        lengths = _toc_track_lengths(toc)
        if lengths is not None:
            releases = sorted(releases, key=lambda r: _best_toc_distance(r.get("media") or [], lengths))
        return self._project_disc(releases, None, toc)

    def _project_disc(self, releases: list[dict[str, Any]], disc_id: str | None, toc: str | None) -> MetadataResult:
        top = releases[0]
        title_val = top.get("title")
        year_val = year_from(top.get("date") or "")
        if not title_val:
            raise LookupError("musicbrainz top release missing title")

        # Parse fields the path-template tokens look for at the top level of
        # job.metadata_json. The raw release dict is spread in alongside so
        # extract_poster_url() can still derive the Cover Art Archive URL
        # from release["id"], and downstream debugging has the full payload.
        artist = _join_artist_credit(top.get("artist-credit") or [])
        if disc_id is not None:
            medium, disc_number = _pick_medium_for_disc(top.get("media") or [], disc_id)
        else:
            medium, disc_number = _pick_medium_for_toc(top.get("media") or [], toc)
        tracks = _extract_tracks(medium, disc_number, album_genre_lists(top))

        payload: dict[str, Any] = {
            "artist": artist,
            "album": title_val,
            "tracks": tracks,
            "genre_votes": release_genres(top),
            **top,
        }
        # The matched medium's position IS this disc's number — plumb it so
        # the {disc} naming token resolves at apply time (transcode_apply
        # reads job.disc_number and falls back to metadata_json["disc"]; without
        # this fallback the token validates at save yet fails every real music
        # apply of a job whose disc_number is unset).
        if medium is not None and medium.get("position"):
            payload["disc"] = medium["position"]

        if toc is not None:
            payload["toc_match"] = "fuzzy"
            if len(releases) > 1:
                payload["toc_candidates"] = [
                    {
                        "id": r.get("id"),
                        "title": r.get("title"),
                        "date": r.get("date"),
                        "artist": _join_artist_credit(r.get("artist-credit") or []),
                    }
                    for r in releases[:_TOC_CANDIDATES]
                ]

        return MetadataResult(title=title_val, year=year_val, kind="music", payload=payload)

    async def get_release(self, release_id: str) -> MetadataResult:
        """Fetch a single MusicBrainz release by MBID for interactive detail.

        Mirrors lookup_disc_id's projection (artist/album/tracks spread over the
        raw release dict) but keyed on a known release MBID instead of a disc-id
        lookup. A 404 (unknown MBID) surfaces as the not-found LookupError.
        """
        body = await self._get(
            f"/release/{quote(release_id, safe='')}",
            # release-groups: so extract_poster_url can carry the album's
            # release-group cover as the fallback when this release has none.
            # genres: the release's, its release group's and each recording's, for the genre tag.
            params={"inc": "artists+recordings+labels+release-groups+genres", "fmt": "json"},
            not_found_detail="musicbrainz release not found",
        )
        title_val = body.get("title")
        if not title_val:
            raise LookupError("musicbrainz release missing title")
        year_val = year_from(body.get("date") or "")
        artist = _join_artist_credit(body.get("artist-credit") or [])
        media = body.get("media") or []
        tracks: list[dict[str, Any]] = []
        for i, medium in enumerate(media):
            tracks.extend(_extract_tracks(medium, i + 1, album_genre_lists(body)))
        label_info = body.get("label-info") or []
        catalog_number = None
        if label_info and isinstance(label_info[0], dict):
            catalog_number = label_info[0].get("catalog-number")
        fmt = _first_medium_format(media)
        payload: dict[str, Any] = {
            "artist": artist,
            "album": title_val,
            "tracks": tracks,
            "catalog_number": catalog_number,
            "format": fmt,
            "disc_count": len(media),
            "track_count": len(tracks),
            "genre_votes": release_genres(body),
            **body,
        }
        return MetadataResult(title=title_val, year=year_val, kind="music", payload=payload)

    async def search_releases(
        self,
        query: str,
        limit: int = 10,
        *,
        artist: str | None = None,
        track_count: int | None = None,
        release_type: str | None = None,
        format: str | None = None,
        country: str | None = None,
        status: str | None = None,
    ) -> list[MetadataResult]:
        """Lucene release search for interactive lookup. Returns up to `limit`.
        Each present filter is AND-ed into the Lucene query."""
        lucene = _lucene_query(
            query,
            {
                "artist": artist,
                "track_count": track_count,
                "release_type": release_type,
                "format": format,
                "country": country,
                "status": status,
            },
        )
        body = await self._get(
            "/release",
            params={"query": lucene, "fmt": "json", "limit": limit},
        )
        results: list[MetadataResult] = []
        for rel in (body.get("releases") or [])[:limit]:
            result = _release_to_result(rel)
            if result is not None:
                results.append(result)
        return results


def _first_medium_format(media: list[Any]) -> Any:
    """The first medium's `format` (e.g. "CD"), or None without a dict medium."""
    return media[0].get("format") if media and isinstance(media[0], dict) else None


def _release_to_result(rel: dict[str, Any]) -> MetadataResult | None:
    """One search-result release as a music MetadataResult, or None without a title."""
    title = rel.get("title")
    if not title:
        return None
    year = year_from(rel.get("date") or "")
    artist_name = _join_artist_credit(rel.get("artist-credit") or [])
    media = rel.get("media") or []
    fmt = _first_medium_format(media)
    payload: dict[str, Any] = {"artist": artist_name, "album": title, "format": fmt, **rel}
    return MetadataResult(title=title, year=year, kind="music", payload=payload)


# A letter that starts a word: at the start, or after anything but a letter,
# digit or apostrophe ("r&b" -> "R&B", "rock 'n' roll" keeps its "n").
_WORD_START = re.compile(r"(^|[^\w'\u2019])([^\W\d_])")


def _genre_votes(genres: Any) -> Counter[str]:
    """Votes per genre name in a MusicBrainz `genres` list; an entry without a count is one vote."""
    votes: Counter[str] = Counter()
    for genre in genres if isinstance(genres, list) else []:
        name = genre.get("name") if isinstance(genre, dict) else None
        if isinstance(name, str) and name.strip():
            count = genre.get("count")
            votes[name.strip()] += count if isinstance(count, int) and not isinstance(count, bool) else 1
    return votes


def _title_case(name: str) -> str:
    """`name` with each word's first letter in capitals and the rest as MusicBrainz wrote it."""
    return _WORD_START.sub(lambda m: m.group(1) + m.group(2).upper(), name)


def _ranked_genres(*genre_lists: Any) -> list[dict[str, Any]]:
    """The genres in MusicBrainz `genres` lists, most votes first, each as
    {name, votes} (`GenreVote`).

    Votes for the same genre are added together across the lists, as Picard
    counts them; a genre with no votes left is dropped. Ties go
    alphabetically. Every one, title-cased the way Picard writes them, with
    its votes: the session picks which to write.
    """
    votes: Counter[str] = Counter()
    for genres in genre_lists:
        votes.update(_genre_votes(genres))
    ranked = sorted((name for name, count in votes.items() if count > 0), key=lambda name: (-votes[name], name))
    return [{"name": _title_case(name), "votes": votes[name]} for name in ranked]


def _dict_or_empty(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, dict) else {}


def album_genre_lists(release: Mapping[str, Any]) -> tuple[Any, Any]:
    """A MusicBrainz release's raw `genres` lists: its own and its release group's (where most are voted)."""
    return release.get("genres"), _dict_or_empty(release.get("release-group")).get("genres")


def release_genres(release: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The genres a MusicBrainz release carries with their votes, most first:
    the release's own and its release group's, counted together."""
    return _ranked_genres(*album_genre_lists(release))


def track_genres(track: Mapping[str, Any], album_genres: Sequence[Any]) -> list[dict[str, Any]]:
    """The genres a MusicBrainz track carries with their votes, most first:
    its recording's votes and the album's (`album_genre_lists`) counted
    together, as Picard counts a track's genres."""
    return _ranked_genres(_dict_or_empty(track.get("recording")).get("genres"), *album_genres)


def _escape_lucene(term: str) -> str:
    """Escape Lucene double-quotes/backslashes so a quoted phrase term is safe."""
    return term.replace("\\", "\\\\").replace('"', '\\"')


def _join_artist_credit(credit: list[dict[str, Any]]) -> str:
    """Render a MusicBrainz `artist-credit` list as a single display string.

    Each entry has `name` and an optional `joinphrase` that follows it (e.g.
    `" & "`, `" feat. "`). MB places the join AFTER the entry it follows; the
    last entry's joinphrase is usually empty.
    """
    parts: list[str] = []
    for entry in credit:
        name = entry.get("name")
        if not isinstance(name, str) or not name:
            continue
        parts.append(name)
        join = entry.get("joinphrase")
        if isinstance(join, str) and join:
            parts.append(join)
    return "".join(parts).strip()


def _pick_medium_for_disc(media: list[dict[str, Any]], disc_id: str) -> tuple[dict[str, Any] | None, int]:
    """Return (medium, 1-based disc_number) for the medium whose discs[].id matches
    disc_id; fall back to (media[0], 1). (None, 1) when media is empty."""
    for i, medium in enumerate(media):
        for disc in medium.get("discs") or []:
            if isinstance(disc, dict) and disc.get("id") == disc_id:
                return medium, i + 1
    if media:
        return media[0], 1
    return None, 1


def _toc_track_count(toc: str | None) -> int | None:
    """Track count of a libdiscid TOC string ("first last leadout offsets…")."""
    try:
        first, last = (int(x) for x in (toc or "").split()[:2])
    except ValueError:
        return None
    return last - first + 1


# CD sectors per second: libdiscid TOC offsets are sector addresses.
_SECTORS_PER_SECOND = 75
# Distance charged for a track whose MusicBrainz length is unknown, in seconds.
_MISSING_LENGTH_PENALTY_S = 3600.0


def _toc_track_lengths(toc: str | None) -> list[float] | None:
    """Per-track lengths in seconds from a TOC string, or None when malformed."""
    try:
        first, last, leadout, *offsets = (int(x) for x in (toc or "").split())
    except ValueError:
        return None
    if last < first or len(offsets) != last - first + 1:
        return None
    bounds = [*offsets, leadout]
    return [(bounds[i + 1] - bounds[i]) / _SECTORS_PER_SECOND for i in range(len(offsets))]


def _medium_track_count(medium: dict[str, Any]) -> int:
    count = medium.get("track-count")
    return count if isinstance(count, int) else len(medium.get("tracks") or [])


def _toc_distance(medium: dict[str, Any], lengths: list[float]) -> float:
    """Total |MusicBrainz length - TOC length| in seconds over the disc's
    tracks; a missing length (or track) costs a large flat penalty."""
    tracks = medium.get("tracks") or []
    total = 0.0
    for i, seconds in enumerate(lengths):
        ms = tracks[i].get("length") if i < len(tracks) else None
        total += abs(ms / 1000 - seconds) if isinstance(ms, (int, float)) else _MISSING_LENGTH_PENALTY_S
    return total


def _best_toc_distance(media: list[dict[str, Any]], lengths: list[float]) -> float:
    """Distance of a release's closest medium with the TOC's track count;
    infinity when none has it."""
    return min(
        (_toc_distance(m, lengths) for m in media if _medium_track_count(m) == len(lengths)),
        default=math.inf,
    )


def _pick_medium_for_toc(media: list[dict[str, Any]], toc: str | None) -> tuple[dict[str, Any] | None, int]:
    """Fuzzy hit: among the media with the TOC's track count, the one whose
    track lengths fit the TOC best (the first on a tie or when the lengths
    can't be read); else media[0]."""
    track_count = _toc_track_count(toc)
    lengths = _toc_track_lengths(toc)
    matching = [
        (i, m) for i, m in enumerate(media) if track_count is not None and _medium_track_count(m) == track_count
    ]
    if matching:
        if lengths is not None:
            i, medium = min(matching, key=lambda im: _toc_distance(im[1], lengths))
        else:
            i, medium = matching[0]
        return medium, i + 1
    if media:
        return media[0], 1
    return None, 1


def _extract_tracks(
    medium: dict[str, Any] | None, disc_number: int, album_genres: Sequence[Any] = ()
) -> list[dict[str, Any]]:
    """Build `metadata_json["tracks"]` entries for one medium (disc). Each entry
    is {title, position?, length_ms, disc_number, genres}: `length` from MB is
    already ms, and `genres` count the recording's votes with `album_genres`."""
    if medium is None:
        return []
    out: list[dict[str, Any]] = []
    for raw in medium.get("tracks") or []:
        title = raw.get("title")
        if not isinstance(title, str):
            continue
        entry: dict[str, Any] = {"title": title}
        position = raw.get("position")
        if isinstance(position, str) and position.isdigit():
            entry["position"] = int(position)
        elif isinstance(position, int):
            entry["position"] = position
        length = raw.get("length")
        entry["length_ms"] = length if isinstance(length, int) else None
        entry["disc_number"] = disc_number
        entry["genres"] = track_genres(raw, album_genres)
        out.append(entry)
    return out
