"""TheDiscDB snapshot entries as identification reads them: the lookup by the disc's fingerprint, and the
release's own title, year, kind and ids. Shared by the disc-map placement and the work strategy."""

from __future__ import annotations

import re
from typing import Any, Literal

from arm_common.schemas import ExternalIds, present_ids
from arm_common.schemas.ripper import THEDISCDB_ALGO

from arm_backend.identify.facts.model import DiscFacts
from arm_backend.metadata.base import ProviderRecord, ProviderRef
from arm_backend.metadata.providers.thediscdb.settings import snapshot_path
from arm_backend.metadata.providers.thediscdb.snapshot import DiscMapMatch, SnapshotStore
from arm_backend.metadata.years import RELEASE_YEAR

PROVIDER_ID = "thediscdb"

# A release-year suffix on a title slug (`round-midnight-1986`), bounded as RELEASE_YEAR is: a title that genuinely
# ends in a later number (`blade-runner-2049`) must never be shortened to "Blade Runner".
_SLUG_YEAR_RE = re.compile(rf"-({RELEASE_YEAR})$")


def int_or_none(value: Any) -> int | None:
    """A snapshot number field as an int; None when it is empty or not a number."""
    try:
        return int(value) if value is not None and str(value).strip() != "" else None
    except TypeError, ValueError:
        return None


def disc_fingerprint(facts: DiscFacts) -> str | None:
    """The disc's TheDiscDB fingerprint, matched by algorithm name without regard to case."""
    for algo, value in facts.ids.fingerprints.items():
        if algo.lower() == THEDISCDB_ALGO and value:
            return value
    return None


def snapshot_lookup(facts: DiscFacts) -> DiscMapMatch | None:
    """The snapshot entry whose content hash is the disc's fingerprint."""
    fingerprint = disc_fingerprint(facts)
    if fingerprint is None:
        return None
    return SnapshotStore(snapshot_path()).lookup(fingerprint)


def external_imdb_id(match: DiscMapMatch) -> str | None:
    """The release's IMDb id, when the snapshot lists one."""
    ids = match.metadata.get("ExternalIds")
    if not isinstance(ids, dict):
        return None
    imdb = ids.get("Imdb")
    return str(imdb) if imdb else None


def release_kind(match: DiscMapMatch) -> Literal["movie", "tv"]:
    """TheDiscDB's top-level directory names the kind (`movies` / `series`)."""
    return "movie" if str(match.kind or "").lower().startswith("movie") else "tv"


def release_identity(match: DiscMapMatch) -> tuple[str | None, int | None]:
    """The release's own title and year: the title metadata when present, else derived from the title slug
    (`round-midnight-1986`)."""
    title = match.metadata.get("Title")
    year = int_or_none(match.metadata.get("Year"))
    if isinstance(title, str) and title.strip():
        return title.strip(), year
    slug = str(match.title_slug or "").strip()
    if not slug:
        return None, None
    m = _SLUG_YEAR_RE.search(slug)
    # A trailing number is the release year only when it is not the tail of the title itself. TheDiscDB's own Year
    # settles it when the snapshot has one (`blade-runner-2049` under Year=2017 keeps its 2049); without one the
    # suffix is read as the year, which is all the slug can tell us.
    if m and (year is None or int(m.group(1)) == year):
        year = year if year is not None else int(m.group(1))
        slug = slug[: m.start()]
    words = [w for w in slug.split("-") if w]
    return (" ".join(w.capitalize() for w in words) or None), year


def _release_ids(match: DiscMapMatch) -> ExternalIds:
    """The ids the release lists: its IMDb id, and its TMDb id with the kind it numbers."""
    imdb = external_imdb_id(match)
    listed = match.metadata.get("ExternalIds")
    tmdb = listed.get("Tmdb") if isinstance(listed, dict) else None
    if not tmdb:
        return present_ids({"imdb": imdb})
    return present_ids({"imdb": imdb, "tmdb": tmdb, "tmdb_kind": release_kind(match)})


def release_record(match: DiscMapMatch) -> ProviderRecord | None:
    """The work as the release names it; None when the release has no usable title."""
    title, year = release_identity(match)
    if not title:
        return None
    return ProviderRecord(
        title=title,
        year=year,
        kind=release_kind(match),
        ids=_release_ids(match),
        ref=ProviderRef(raw={"thediscdb_release": match.release_slug}, provider=PROVIDER_ID),
    )
