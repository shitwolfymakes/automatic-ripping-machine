import logging
import math
import re
from collections import Counter
from collections.abc import Mapping, Sequence
from typing import Any
from urllib.parse import quote

from arm_backend.metadata.providers.musicbrainz.settings import api_base_url
from arm_backend.external_http import ExternalHttp, LookupError, LookupMiss
from arm_backend.metadata.base import ProviderRecord, ProviderRef, first_str, object_body
from arm_backend.metadata.providers.musicbrainz.cover_art import COVERART_RELEASE_FRONT_URL_TEMPLATE
from arm_backend.metadata.years import year_from
from arm_common.schemas import present_ids, GenreVote, MusicMeta, MusicTrackMeta
from arm_common.schemas.identify import ReportTocCandidate
from arm_common.schemas.music_extension import MusicExtension, MusicRelease

logger = logging.getLogger(__name__)


def _cover_art_url(release: dict[str, Any]) -> str | None:
    """The Cover Art Archive front cover of a release, or None without a release id.

    The per-release cover is the primary, with the album's release-group id
    appended as `fallback_group` (the image proxy falls back to the group cover
    on a release-level 404). Both endpoints may 404; the UI shows its
    placeholder only when neither has art."""
    release_id = release.get("id")
    if not (isinstance(release_id, str) and release_id):
        return None
    url = COVERART_RELEASE_FRONT_URL_TEMPLATE.format(mbid=release_id)
    group = release.get("release-group")
    if isinstance(group, dict):
        group_id = group.get("id")
        if isinstance(group_id, str) and group_id:
            url = f"{url}?fallback_group={group_id}"
    return url


_TOC_CANDIDATES = 5
_NO_TRACK_LAYOUT_MATCH = "no release fits the track layout"
# release-groups: so the cover art URL can carry the album's release-group id as the fallback when this release has
# none. genres: the release's, its release group's and each recording's, for the genre tag.
_DISC_INC = "artists+recordings+release-groups+genres"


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
    def __init__(self, user_agent: str, service: ExternalHttp) -> None:
        if not user_agent:
            raise ValueError("MusicBrainz requires a non-empty user-agent string")
        self._user_agent = user_agent
        self._service = service

    async def _get(self, path: str, params: dict[str, Any], *, not_found_detail: str | None = None) -> dict[str, Any]:
        """GET through the shared MusicBrainz handler (1 req/s spacing, retries,
        deadline) with the required User-Agent. Returns the parsed JSON object.

        `not_found_detail`, when set, gives a 404 a caller-specific message
        (e.g. "disc_id not found": an expected miss, not a generic HTTP error).
        """
        try:
            body = await self._service.get_json(
                f"{api_base_url()}{path}",
                params=params,
                headers={"User-Agent": self._user_agent, "Accept": "application/json"},
            )
        except LookupMiss as e:
            if not_found_detail is None:
                raise
            raise LookupMiss(not_found_detail, status=e.status) from e
        return object_body(body, self._service.name)

    async def lookup_disc_id(self, disc_id: str, toc: str | None = None) -> ProviderRecord:
        """Exact disc-ID lookup. When that disc isn't listed (404 or no
        releases) and `toc` is given, fall back to MusicBrainz's fuzzy TOC
        match (track count and lengths): other pressings of a listed album."""
        try:
            body = await self._get(
                f"/discid/{disc_id}",
                params={"inc": _DISC_INC, "fmt": "json"},
                not_found_detail="musicbrainz disc_id not found",
            )
            releases = body.get("releases") or []
            if not releases:
                raise LookupMiss("musicbrainz disc_id has no releases")
        except LookupMiss:
            if not toc:
                raise
            return await self.lookup_toc(toc)
        return self._project_disc(releases, disc_id, None)

    async def lookup_toc(self, toc: str) -> ProviderRecord:
        """MusicBrainz's fuzzy TOC match alone (track count and lengths), closest fit first; several fitting
        releases are listed in `toc_candidates`."""
        try:
            body = await self._get(
                "/discid/-",
                # Space-separated: httpx encodes a space as the "+" MusicBrainz documents
                # (toc=1+12+...); a pre-joined "+" would go out as a literal %2B.
                params={"toc": " ".join(toc.split()), "cdstubs": "no", "inc": _DISC_INC, "fmt": "json"},
            )
        except LookupMiss as e:
            raise LookupMiss(_NO_TRACK_LAYOUT_MATCH, status=e.status) from e
        releases = body.get("releases") or []
        if not releases:
            raise LookupMiss(_NO_TRACK_LAYOUT_MATCH)
        # Closest fit first (best medium per release); a stable sort keeps
        # MusicBrainz's order among equal fits.
        lengths = _toc_track_lengths(toc)
        if lengths is not None:
            releases = sorted(releases, key=lambda r: _best_toc_distance(_media_of(r), lengths))
        return self._project_disc(releases, None, toc)

    def _project_disc(self, releases: list[dict[str, Any]], disc_id: str | None, toc: str | None) -> ProviderRecord:
        top = releases[0]
        title_val = top.get("title")
        year_val = year_from(top.get("date") or "")
        if not title_val:
            raise LookupError("musicbrainz top release missing title")

        # The payload stays the raw release dict; the typed fields carry what callers read.
        artist = _join_artist_credit(top.get("artist-credit") or [])
        if disc_id is not None:
            medium, media_index = _pick_medium_for_disc(_media_of(top), disc_id)
        else:
            medium, media_index = _pick_medium_for_toc(_media_of(top), toc)
        # The matched medium's position IS this disc's number, so the {disc}
        # naming token resolves for a job whose disc_number is unset. Its
        # tracks carry the same number (the media index only without one).
        medium_disc = _medium_position(medium) if medium is not None else None
        tracks = _extract_tracks(medium, medium_disc or media_index, album_genre_lists(top))

        payload: dict[str, Any] = dict(top)

        toc_candidates: list[ReportTocCandidate] = []
        if toc is not None and len(releases) > 1:
            toc_candidates = [
                ReportTocCandidate(
                    id=_str_or_none(r.get("id")),
                    title=_str_or_none(r.get("title")),
                    date=_str_or_none(r.get("date")),
                    artist=_join_artist_credit(r.get("artist-credit") or []),
                )
                for r in releases[:_TOC_CANDIDATES]
            ]

        return ProviderRecord(
            title=title_val,
            year=year_val,
            kind="music",
            ids=present_ids({"musicbrainz_release": first_str(top.get("id"))}),
            poster_url=_cover_art_url(top),
            ref=ProviderRef(raw=payload, ref=first_str(top.get("id"))),
            extension=MusicExtension(
                kind="music",
                release=_music_release(top, track_count=None, disc_count=None, catalog_number=None),
                music=_music_of(artist, title_val, tracks, release_genres(top)),
                disc_number=medium_disc,
                toc_candidates=toc_candidates,
            ),
        )

    async def get_release(self, release_id: str) -> ProviderRecord:
        """Fetch a single MusicBrainz release by MBID for interactive detail.

        Mirrors lookup_disc_id (typed `music` section, raw release as the
        payload) but keyed on a known release MBID instead of a disc-id
        lookup. A 404 (unknown MBID) surfaces as the not-found LookupError.
        """
        body = await self._get(
            f"/release/{quote(release_id, safe='')}",
            # release-groups: so the cover art URL can carry the album's
            # release-group id as the fallback when this release has none.
            # genres: the release's, its release group's and each recording's, for the genre tag.
            params={"inc": "artists+recordings+labels+release-groups+genres", "fmt": "json"},
            not_found_detail="musicbrainz release not found",
        )
        title_val = body.get("title")
        if not title_val:
            raise LookupError("musicbrainz release missing title")
        year_val = year_from(body.get("date") or "")
        artist = _join_artist_credit(body.get("artist-credit") or [])
        media = _media_of(body)
        tracks: list[MusicTrackMeta] = []
        for i, medium in enumerate(media):
            tracks.extend(_extract_tracks(medium, _medium_position(medium) or i + 1, album_genre_lists(body)))
        label_info = body.get("label-info")
        catalog_number = None
        if isinstance(label_info, list) and label_info and isinstance(label_info[0], dict):
            catalog_number = label_info[0].get("catalog-number")
        return ProviderRecord(
            title=title_val,
            year=year_val,
            kind="music",
            ids=present_ids({"musicbrainz_release": first_str(body.get("id"))}),
            poster_url=_cover_art_url(body),
            ref=ProviderRef(raw=dict(body), ref=first_str(body.get("id"))),
            extension=MusicExtension(
                kind="music",
                release=_music_release(
                    body, track_count=len(tracks), disc_count=len(media), catalog_number=catalog_number
                ),
                music=_music_of(artist, title_val, tracks, release_genres(body)),
            ),
        )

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
        page: int = 1,
    ) -> list[ProviderRecord]:
        """Lucene release search for interactive lookup. Returns up to `limit`
        results from page `page` (an offset of (page-1)*limit).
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
            params={"query": lucene, "fmt": "json", "limit": limit, "offset": (page - 1) * limit},
        )
        results: list[ProviderRecord] = []
        for rel in (body.get("releases") or [])[:limit]:
            result = _release_to_result(rel)
            if result is not None:
                results.append(result)
        return results


def _str_or_none(value: Any) -> str | None:
    return value if isinstance(value, str) else None


def _int_or_none(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _media_of(release: dict[str, Any]) -> list[dict[str, Any]]:
    """The release's media: [] unless `media` is a list; non-dict entries skipped."""
    media = release.get("media")
    return [m for m in media if isinstance(m, dict)] if isinstance(media, list) else []


def _medium_position(medium: dict[str, Any]) -> int | None:
    """The medium's own 1-based `position`, or None unless it is a positive int."""
    position = _int_or_none(medium.get("position"))
    return position if position is not None and position > 0 else None


def _first_medium_format(media: Any) -> str | None:
    """The first medium's `format` (e.g. "CD"), or None without a dict medium or a str format."""
    if isinstance(media, list) and media and isinstance(media[0], dict):
        return _str_or_none(media[0].get("format"))
    return None


def _music_release(release: dict[str, Any], *, track_count: Any, disc_count: Any, catalog_number: Any) -> MusicRelease:
    """The typed release facts of a MusicBrainz release dict. A value of the
    wrong type (a dict `status`, a string count) becomes None, never an error.
    Callers pass the raw provider values for `track_count`, `disc_count` and
    `catalog_number`; each is type-checked here."""
    group = release.get("release-group")
    return MusicRelease(
        release_type=_str_or_none(group.get("primary-type")) if isinstance(group, dict) else None,
        format=_first_medium_format(release.get("media")),
        country=_str_or_none(release.get("country")),
        status=_str_or_none(release.get("status")),
        track_count=_int_or_none(track_count),
        disc_count=_int_or_none(disc_count),
        catalog_number=_str_or_none(catalog_number),
        barcode=_str_or_none(release.get("barcode")),
    )


def _release_to_result(rel: dict[str, Any]) -> ProviderRecord | None:
    """One search-result release as a music ProviderRecord, or None without a title."""
    title = rel.get("title")
    if not title:
        return None
    year = year_from(rel.get("date") or "")
    artist_name = _join_artist_credit(rel.get("artist-credit") or [])
    return ProviderRecord(
        title=title,
        year=year,
        kind="music",
        ids=present_ids({"musicbrainz_release": first_str(rel.get("id"))}),
        poster_url=_cover_art_url(rel),
        ref=ProviderRef(raw=dict(rel), ref=first_str(rel.get("id"))),
        extension=MusicExtension(
            kind="music",
            release=_music_release(rel, track_count=rel.get("track-count"), disc_count=None, catalog_number=None),
            music=_music_of(artist_name, title, [], []),
        ),
    )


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


def _ranked_genres(*genre_lists: Any) -> list[GenreVote]:
    """The genres in MusicBrainz `genres` lists, most votes first, each with
    its votes.

    Votes for the same genre are added together across the lists, as Picard
    counts them; a genre with no votes left is dropped. Ties go
    alphabetically. Every one, title-cased the way Picard writes them, with
    its votes: the session picks which to write.
    """
    votes: Counter[str] = Counter()
    for genres in genre_lists:
        votes.update(_genre_votes(genres))
    ranked = sorted((name for name, count in votes.items() if count > 0), key=lambda name: (-votes[name], name))
    return [GenreVote(name=_title_case(name), votes=votes[name]) for name in ranked]


def _dict_or_empty(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, dict) else {}


def album_genre_lists(release: Mapping[str, Any]) -> tuple[Any, Any]:
    """A MusicBrainz release's raw `genres` lists: its own and its release group's (where most are voted)."""
    return release.get("genres"), _dict_or_empty(release.get("release-group")).get("genres")


def release_genres(release: Mapping[str, Any]) -> list[GenreVote]:
    """The genres a MusicBrainz release carries with their votes, most first:
    the release's own and its release group's, counted together."""
    return _ranked_genres(*album_genre_lists(release))


def track_genres(track: Mapping[str, Any], album_genres: Sequence[Any]) -> list[GenreVote]:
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
    """Return (medium, 1-based media index) for the medium whose discs[].id matches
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


def _music_of(artist: str, album: Any, tracks: list[MusicTrackMeta], genres: list[GenreVote]) -> MusicMeta:
    """The typed music section; an empty artist credit is no artist, and a
    non-string album is dropped rather than failing validation."""
    return MusicMeta(
        artist=artist or None,
        album=album if isinstance(album, str) else None,
        tracks=tracks,
        genres=genres,
    )


def _extract_tracks(
    medium: dict[str, Any] | None, disc_number: int, album_genres: Sequence[Any] = ()
) -> list[MusicTrackMeta]:
    """One medium's (disc's) tracks. `length` from MB is already ms, and each
    track's `genres` count its recording's votes with `album_genres`."""
    if medium is None:
        return []
    out: list[MusicTrackMeta] = []
    for raw in medium.get("tracks") or []:
        title = raw.get("title")
        if not isinstance(title, str):
            continue
        position = raw.get("position")
        # isdecimal, not isdigit: "²" is a digit int() rejects.
        if isinstance(position, str) and position.isdecimal():
            position = int(position)
        out.append(
            MusicTrackMeta(
                title=title,
                position=_int_or_none(position),
                length_ms=_int_or_none(raw.get("length")),
                disc_number=disc_number,
                genres=track_genres(raw, album_genres),
            )
        )
    return out
