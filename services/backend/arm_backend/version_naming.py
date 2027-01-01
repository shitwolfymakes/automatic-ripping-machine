"""Names for the versions of one film that a job keeps: the `{edition?}` and `{plex_edition?}` tokens.

A version set is a kept title and the alternates that point at it (angles, a 2D/3D twin, a shorter cut,
every edition). A set with one kept member needs no name; with two or more, each kept member is named so
the files differ and Plex can group them. The name is built from the parts that tell the kept titles
apart: the cut (a typed or claimed edition, which is always kept in the name once any kept member has one),
the view and the angle ("Director's Cut 3D", "Theatrical", "Angle 2", "3D", "2D", "Shorter Cut"). Numbers in
a name ("Edition 2", a repeat's suffix) are the title's `{track}` number, counted from 1 as in the file name.
"""

from __future__ import annotations

from collections.abc import Collection, Sequence

from arm_backend.path_sanitize import sanitize_path_component
from arm_common.disc_titles import parse_title_ref
from arm_common.enums import TitleClass
from arm_common.models import Track
from arm_common.title_classes import TitleVerdict, version_sets

_BRACES = str.maketrans("", "", "{}")


def edition_name(text: str) -> str:
    """An edition as a file name carries it: braces gone (they would read as a token, or as part of Plex's
    `{edition-...}` tag), then made safe as one path segment."""
    return sanitize_path_component(text.translate(_BRACES))


def track_version_sets(tracks: Sequence[Track]) -> list[tuple[Track, ...]]:
    """The version sets of the job's tracks, derived from the classifier columns (a track without a
    `title_class` is in none)."""
    by_ref = {t.source_ref: t for t in tracks if t.title_class is not None}
    verdicts = [
        TitleVerdict(t.index, t.title_class, by_ref[t.title_class_ref].index if t.title_class_ref in by_ref else None)
        for t in by_ref.values()
        if t.title_class is not None
    ]
    by_index = {t.index: t for t in by_ref.values()}
    return [tuple(by_index[i] for i in members) for members in version_sets(verdicts)]


def _shown_number(track: Track) -> int:
    """The number a video title carries in a file name (`{track}`): its index, counted from 1."""
    return track.index + 1


def _angle(track: Track) -> int:
    """The angle a track plays: the number in its ref, 1 for the base angle."""
    try:
        return parse_title_ref(track.source_ref)[1] or 1
    except ValueError:
        return 1


def _has_angles(kept: Collection[Track]) -> bool:
    return any(t.title_class is TitleClass.ANGLE for t in kept)


def _has_views(kept: Collection[Track]) -> bool:
    return any(t.title_class is TitleClass.VIEW for t in kept)


def _view_name(track: Track, stereo_3d: Collection[str]) -> str:
    return "3D" if track.source_ref in stereo_3d else "2D"


def _cut_owner(track: Track, by_ref: dict[str, Track]) -> Track:
    """The title whose cut a track plays: the title a view or angle belongs to, else the track itself."""
    base = by_ref.get(track.title_class_ref or "")
    return base if base is not None and track.title_class in (TitleClass.VIEW, TitleClass.ANGLE) else track


def _typed_edition(track: Track, by_ref: dict[str, Track]) -> str | None:
    """The edition typed or claimed for a title's cut: its own, else the one on the title it is a view or
    angle of, else the one on a 2D/3D view of that title. Which title of a 2D/3D pair is the pick follows
    the session, so an edition on either one names both."""
    owner = _cut_owner(track, by_ref)
    views = [t for t in by_ref.values() if t.title_class is TitleClass.VIEW and t.title_class_ref == owner.source_ref]
    return next((t.edition for t in (track, owner, *views) if t.edition), None)


def _class_name(track: Track) -> str:
    if track.title_class is TitleClass.EDITION:
        return f"Edition {_shown_number(track)}"
    if track.title_class is TitleClass.SUBSET:
        return "Shorter Cut"
    if track.title_class is TitleClass.VARIANT:
        return "With Intro"
    return "Main"


def _cut(track: Track, by_ref: dict[str, Track]) -> str:
    """The cut a title is: the edition typed or claimed for it, else the name of its class. A view or angle
    of a title is the same cut as that title."""
    return _typed_edition(track, by_ref) or _class_name(_cut_owner(track, by_ref))


def _generated_name(
    track: Track, members: Collection[Track], kept: Collection[Track], stereo_3d: Collection[str]
) -> str:
    """The name a title takes from its place in the set, built from the parts that tell the kept titles
    apart: its cut, its view (2D/3D) and its angle. A set that differs only by view or angle is named by
    that part alone; an edition typed or claimed for any kept member stays in every name, so it reaches
    the file whatever else is kept."""
    if track.edition and track.title_class is TitleClass.ANGLE:
        return track.edition  # the operator named this very angle
    by_ref = {t.source_ref: t for t in members}
    cut = _cut(track, by_ref)
    parts: list[str] = []
    if len({_cut(t, by_ref) for t in kept}) > 1 or any(_typed_edition(t, by_ref) for t in kept):
        # The default 2D view is left off a named cut: `Director's Cut`, `Theatrical 3D`.
        parts.append(cut)
        if _has_views(kept) and track.source_ref in stereo_3d:
            parts.append("3D")
    elif _has_views(kept):
        parts.append(_view_name(track, stereo_3d))
    if _has_angles(kept):
        parts.append(f"Angle {_angle(track)}")
    return " ".join(parts) or cut


def _unique(names: dict[str, str], kept: Sequence[Track]) -> None:
    """Make the names of one set differ: a repeat takes its `{track}` number, and counts on from there when
    that name is taken too."""
    seen: set[str] = set()
    for t in kept:
        name = names[t.id]
        if name in seen:
            n = _shown_number(t)
            while (suffixed := sanitize_path_component(f"{name} {n}")) in seen:
                n += 1
            name = names[t.id] = suffixed
        seen.add(name)


def version_names(tracks: Sequence[Track], stereo_3d: Collection[str] = ()) -> dict[str, str]:
    """track id -> name, for every kept (not excluded) track of a version set with two or more kept members.
    A track that is not named has no entry. `stereo_3d` holds the `source_ref`s that play a 3D view."""
    names: dict[str, str] = {}
    for members in track_version_sets(tracks):
        kept = [t for t in members if not t.excluded]
        if len(kept) < 2:
            continue
        for t in kept:
            names[t.id] = edition_name(_generated_name(t, members, kept, stereo_3d))
        _unique(names, kept)
    return names


def filed_version_names(
    tracks: Sequence[Track], extras: Collection[str], stereo_3d: Collection[str] = ()
) -> dict[str, str]:
    """`version_names` for the titles filed with the film and, apart from them, for the ones filed as extras
    (`extras` holds their track ids). A version filed as an extra is no second copy of the film, so a film
    kept once beside it takes no name."""
    film = [t for t in tracks if t.id not in extras]
    filed_apart = [t for t in tracks if t.id in extras]
    return {**version_names(film, stereo_3d), **version_names(filed_apart, stereo_3d)}


def plex_edition(name: str) -> str:
    """Plex's edition tag for a name: `{edition-Director's Cut}`; empty for no name."""
    return f"{{edition-{name}}}" if name else ""
