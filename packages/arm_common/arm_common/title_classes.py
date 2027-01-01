"""Pure classifier for scanned Blu-ray titles.

MakeMKV lists every playlist and raw stream on a disc. Many are not distinct
content: exact copies, raw streams a playlist already covers, decoy playlists
that replay the feature's clips in another order, and variants that are the
feature plus a disclaimer. `classify_titles` gives every title a verdict; the
kept ones (`KEPT_CLASSES`) are the distinct titles worth selecting. The titles
that are the same film as a kept title (another angle, a copy without
chapters, a 2D/3D twin, a variant) are its alternates (`ALTERNATE_CLASSES`);
`version_sets` groups a pick with them.

No I/O. Each step is its own function over `classed`, the verdicts of the
titles demoted so far; a step returns an extended copy and never mutates its
argument.
"""

from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from collections import Counter
from dataclasses import dataclass
from itertools import combinations
from typing import TypeVar

from arm_common.disc_titles import m2ts_clip_number
from arm_common.enums import TitleClass
from arm_common.schemas.ripper import ScanTitle

# MakeMKV durations are whole seconds; allow for rounding.
SAME_RUNTIME_SECONDS = 2
# A variant is a kept title's clips plus one or two short extras.
VARIANT_MAX_EXTRA_CLIPS = 2
VARIANT_MAX_EXTRA_SECONDS = 180
# Feature-length: at least this share of the longest kept title.
EDITION_MIN_SHARE = 0.6
# At least half of the shorter cut's clips are shared.
EDITION_MIN_OVERLAP = 0.5
# Cuts closer than this are not called editions.
EDITION_MIN_DELTA_SECONDS = 180
MAIN_FEATURE_MIN_SECONDS = 45 * 60
# A title of at most this many distinct clips, one of them played this many times, is a menu or screensaver loop.
LOOP_MAX_DISTINCT_CLIPS = 2
LOOP_MIN_REPEATS = 3
# A clip shorter than this that a title plays on top of another's clips is filler (a spacer or a menu cut), not content.
FILLER_MAX_SECONDS = 10
# A menu loop's clips run seconds to a few minutes; a feature that replays a short logo clip plays a
# long clip too. Applied only when the disc's clip timings are known.
LOOP_MAX_CLIP_SECONDS = 300


@dataclass(frozen=True)
class TitleVerdict:
    index: int
    title_class: TitleClass
    # The kept title this one copies or is an alternate of, else None.
    of_index: int | None


KEPT_CLASSES = frozenset({TitleClass.PRIMARY, TitleClass.EDITION})
ALTERNATE_CLASSES = frozenset({TitleClass.ANGLE, TitleClass.SUBSET, TitleClass.VARIANT, TitleClass.VIEW})
# Classes that are no content of the disc: never kept, never an alternate version.
NOT_CONTENT_CLASSES = frozenset({TitleClass.LOOP, TitleClass.REPEAT})

_Classed = dict[int, TitleVerdict]


def _clips(title: ScanTitle) -> frozenset[int]:
    return frozenset(title.segment_map or ())


def decoy_pick(title: ScanTitle) -> tuple[frozenset[int], bool]:
    """What a decoy shares with the title kept over it: the clip set and the dimension."""
    return _clips(title), title.stereo_3d


def _is_playlist(title: ScanTitle) -> bool:
    return (title.source_file or "").lower().endswith(".mpls")


def pick_representative(group: Sequence[ScanTitle], preferred: Collection[int]) -> ScanTitle:
    """The title of a group that stays kept: the only one with a playlist name, else
    the only preferred one, else a playlist before a raw stream (the playlist
    carries the chapters), else the lowest index (MakeMKV lists its own pick
    first; never order by playlist number)."""
    for narrowed in (
        [t for t in group if t.playlist_name],
        [t for t in group if t.index in preferred],
    ):
        if len(narrowed) == 1:
            return narrowed[0]
    return min(group, key=lambda t: (not _is_playlist(t), t.index))


def _by_runtime(group: Sequence[ScanTitle]) -> list[list[ScanTitle]]:
    """`group` split into runs of titles within SAME_RUNTIME_SECONDS of the
    shortest in the run. MakeMKV's clip list has no in and out times, so
    titles that play different ranges of the same clips (several episodes
    stored in one stream) share a clip sequence; their runtimes tell them apart."""
    runs: list[list[ScanTitle]] = []
    for title in sorted(group, key=lambda t: (t.duration_seconds, t.index)):
        if runs and title.duration_seconds - runs[-1][0].duration_seconds <= SAME_RUNTIME_SECONDS:
            runs[-1].append(title)
        else:
            runs.append([title])
    return runs


def pick_version(group: Sequence[ScanTitle], preferred: Collection[int]) -> ScanTitle:
    """The title of a version group that stays kept: the only one with a playlist
    name, else the only preferred one (TheDiscDB's main movie), else the only one
    with more than one chapter, else the lowest angle, else the lowest index."""
    for narrowed in (
        [t for t in group if t.playlist_name],
        [t for t in group if t.index in preferred],
        [t for t in group if (t.chapter_count or 0) > 1],
    ):
        if len(narrowed) == 1:
            return narrowed[0]
    return min(group, key=lambda t: (t.angle or 1, t.index))


def _repoint(classed: _Classed, old: int, new: int) -> _Classed:
    """Copy of `classed` where verdicts that pointed at `old` point at `new`."""
    return {index: TitleVerdict(index, v.title_class, new) if v.of_index == old else v for index, v in classed.items()}


def _demote(classed: _Classed, title: int, title_class: TitleClass, of_index: int) -> _Classed:
    """Copy of `classed` with `title` demoted to a copy of `of_index`; whatever
    was a copy of `title` becomes a copy of `of_index`."""
    moved = _repoint(classed, title, of_index)
    moved[title] = TitleVerdict(title, title_class, of_index)
    return moved


def _pick_and_demote_groups(
    classed: _Classed,
    groups: Iterable[Sequence[ScanTitle]],
    title_class: TitleClass,
    pick: Callable[[Sequence[ScanTitle]], ScanTitle],
) -> _Classed:
    """Demote every other member of each group to `title_class` of the group's
    `pick`; whatever pointed at a demoted member follows it."""
    result = dict(classed)
    for group in groups:
        keeper = pick(group)
        for member in group:
            if member is not keeper:
                result = _demote(result, member.index, title_class, keeper.index)
    return result


def _is_loop(title: ScanTitle, clip_seconds: Mapping[int, float] | None) -> bool:
    counts = Counter(title.segment_map or [])
    if len(counts) > LOOP_MAX_DISTINCT_CLIPS or max(counts.values(), default=0) < LOOP_MIN_REPEATS:
        return False
    if clip_seconds is None:
        return True
    return all(clip_seconds.get(clip, 0.0) <= LOOP_MAX_CLIP_SECONDS for clip in counts)


def _loops(titles: Sequence[ScanTitle], classed: _Classed, clip_seconds: Mapping[int, float] | None) -> _Classed:
    """Structured titles of at most LOOP_MAX_DISTINCT_CLIPS clips, one played LOOP_MIN_REPEATS or more times,
    none of them longer than LOOP_MAX_CLIP_SECONDS when the clip timings are known."""
    result = dict(classed)
    for title in titles:
        if title.index not in result and _is_loop(title, clip_seconds):
            result[title.index] = TitleVerdict(title.index, TitleClass.LOOP, None)
    return result


def _runs(groups: Iterable[Sequence[ScanTitle]]) -> Iterable[Sequence[ScanTitle]]:
    """Each group split into runs of the same runtime."""
    return (run for group in groups for run in _by_runtime(group))


def _exact_duplicates(titles: Sequence[ScanTitle], preferred: Collection[int]) -> _Classed:
    """Step 1: structured titles with the identical clip sequence and runtime in the same dimension."""
    groups: dict[tuple[tuple[int, ...], bool], list[ScanTitle]] = {}
    for title in titles:
        groups.setdefault((tuple(title.segment_map or ()), title.stereo_3d), []).append(title)
    return _pick_and_demote_groups(
        {}, _runs(groups.values()), TitleClass.DUPLICATE, lambda g: pick_representative(g, preferred)
    )


def _playlist_covers_raw(
    playlist: ScanTitle,
    raw: ScanTitle,
    clip: int,
    clip_seconds: Mapping[int, float] | None,
) -> bool:
    if not _is_playlist(playlist) or clip not in _clips(playlist):
        return False
    longer = playlist.duration_seconds - raw.duration_seconds
    known = None if clip_seconds is None else clip_seconds.get(clip)
    if known is not None:
        # `known` is the longest any playlist plays the clip, not what this one
        # plays: a playlist shorter than the stream cannot play all of it.
        return known >= raw.duration_seconds - SAME_RUNTIME_SECONDS and longer >= -SAME_RUNTIME_SECONDS
    # Without clip timings, how long the playlist plays the clip is unknown: a
    # playlist at most a variant's extra longer than the stream is taken to
    # play all of it, even if it plays only a few seconds of the clip.
    return 0 <= longer <= VARIANT_MAX_EXTRA_SECONDS


def _raw_stream_duplicates(
    titles: Sequence[ScanTitle],
    classed: _Classed,
    preferred: Collection[int],
    clip_seconds: Mapping[int, float] | None,
) -> _Classed:
    """Step 2: a raw .m2ts a kept playlist already plays is a duplicate of it."""
    result = dict(classed)
    for raw in titles:
        clip = m2ts_clip_number(raw.source_file)
        if clip is None or raw.index in result:
            continue
        covering = [p for p in titles if p.index not in result and _playlist_covers_raw(p, raw, clip, clip_seconds)]
        if covering:
            keeper = pick_representative(covering, preferred)
            # Through _demote: a playlist that step 1 made a copy of this stream follows it to the keeper.
            result = _demote(result, raw.index, TitleClass.DUPLICATE, keeper.index)
    return result


def _decoy_groups(titles: Sequence[ScanTitle], classed: _Classed, preferred: Collection[int]) -> _Classed:
    """Step 3: titles with the same clip set (>= 2 distinct clips) and runtime in the same
    dimension, different order."""
    groups: dict[tuple[frozenset[int], bool], list[ScanTitle]] = {}
    for title in titles:
        if title.index not in classed and len(_clips(title)) >= 2:
            groups.setdefault(decoy_pick(title), []).append(title)
    return _pick_and_demote_groups(
        classed, _runs(groups.values()), TitleClass.DECOY, lambda g: pick_representative(g, preferred)
    )


def _extra_clip_seconds(
    base: ScanTitle, candidate: ScanTitle, clip_seconds: Mapping[int, float] | None
) -> float | None:
    """The lengths of the clips `candidate` has and `base` lacks, summed; None
    when any of them is unknown."""
    extra = _clips(candidate) - _clips(base)
    if clip_seconds is None or not extra.issubset(clip_seconds):
        return None
    return sum(clip_seconds[c] for c in extra)


def _is_variant_of(base: ScanTitle, candidate: ScanTitle, clip_seconds: Mapping[int, float] | None) -> bool:
    if not _clips(base) < _clips(candidate):
        return False
    if len(_clips(candidate) - _clips(base)) > VARIANT_MAX_EXTRA_CLIPS:
        return False
    # The runtimes decide: a title that runs much longer than the base plays
    # more of a shared clip, whatever its extra clips are.
    if not 0 < candidate.duration_seconds - base.duration_seconds <= VARIANT_MAX_EXTRA_SECONDS:
        return False
    # Known clip lengths can only keep a title: an extra clip that is long
    # somewhere on the disc is not a short extra.
    extra = _extra_clip_seconds(base, candidate, clip_seconds)
    return extra is None or extra <= VARIANT_MAX_EXTRA_SECONDS


def _best_base(
    candidate: ScanTitle,
    bases: Iterable[ScanTitle],
    clip_seconds: Mapping[int, float] | None,
) -> ScanTitle | None:
    """The base `candidate` is a variant of: largest clip set, then lowest index."""
    fits = [b for b in bases if _is_variant_of(b, candidate, clip_seconds)]
    return min(fits, key=lambda b: (-len(_clips(b)), b.index), default=None)


def _angles(titles: Sequence[ScanTitle], classed: _Classed, preferred: Collection[int]) -> _Classed:
    """Step 4: the angles of one playlist; the pick keeps, the others are ANGLE of it.
    A title without a source file belongs to no playlist and so to no angle group."""
    groups: dict[str, list[ScanTitle]] = {}
    for title in titles:
        if title.index not in classed and title.angle is not None and title.source_file:
            groups.setdefault(title.source_file, []).append(title)
    multi = [g for g in groups.values() if len({t.angle for t in g}) >= 2]
    return _pick_and_demote_groups(classed, multi, TitleClass.ANGLE, lambda g: pick_version(g, preferred))


def _view_pick(group: Sequence[ScanTitle], preferred: Collection[int], prefer_stereo_3d: bool | None) -> ScanTitle:
    """The view of a twin group that stays kept: the preferred dimension's
    pick, else the pick of the whole group."""
    if prefer_stereo_3d is None:
        return pick_version(group, preferred)
    return pick_version([t for t in group if t.stereo_3d == prefer_stereo_3d], preferred)


def _views(
    titles: Sequence[ScanTitle],
    classed: _Classed,
    preferred: Collection[int],
    prefer_stereo_3d: bool | None,
) -> _Classed:
    """Step 5: the same base clips and runtime in both dimensions; one is kept (the 2D/3D
    preference decides, `None` leaves it to `pick_version`), the other is its VIEW."""
    groups: dict[frozenset[int], list[ScanTitle]] = {}
    for title in titles:
        if title.index not in classed:
            groups.setdefault(_clips(title), []).append(title)
    # Split by runtime like steps 1 and 3: titles that play different ranges of
    # the same clips (episodes stored in one stream) are not twins.
    twins = [g for g in _runs(groups.values()) if len({t.stereo_3d for t in g}) == 2]
    return _pick_and_demote_groups(
        classed, twins, TitleClass.VIEW, lambda g: _view_pick(g, preferred, prefer_stereo_3d)
    )


def _is_chapterless_subset(base: ScanTitle, candidate: ScanTitle, preferred: Collection[int]) -> bool:
    """`base` has at most one chapter where the longer `candidate` has more, and
    nothing `pick_version` ranks above chapters (a playlist name, TheDiscDB's
    pick) singles `base` out."""
    chapterless = (base.chapter_count or 0) <= 1 < (candidate.chapter_count or 0)
    return chapterless and pick_version([base, candidate], preferred) is candidate


def _containment(
    titles: Sequence[ScanTitle],
    classed: _Classed,
    preferred: Collection[int],
    clip_seconds: Mapping[int, float] | None,
) -> _Classed:
    """Step 6: a kept title's clips plus one or two short extras. The shorter
    one stays kept and the longer is its VARIANT, unless the shorter is a copy
    without chapters: then the longer stays and the shorter is its SUBSET. A
    SUBSET still stands as the base of later titles, which become VARIANTs of
    the title that replaced it, so one film keeps one title.

    Candidates go from the smallest clip set to the largest: a base has fewer
    clips than its variant, so every base is settled before a title is measured
    against it, and no variant ends up further from its base than the limits allow."""
    result = dict(classed)
    for candidate in sorted(titles, key=lambda t: (len(_clips(t)), t.index)):
        if candidate.index in result:
            continue
        bases = [t for t in titles if t.index not in result or result[t.index].title_class is TitleClass.SUBSET]
        base = _best_base(candidate, bases, clip_seconds)
        if base is None:
            continue
        replaced_by = result[base.index].of_index if base.index in result else None
        if replaced_by is not None:
            result = _demote(result, candidate.index, TitleClass.VARIANT, replaced_by)
        elif _is_chapterless_subset(base, candidate, preferred):
            result = _demote(result, base.index, TitleClass.SUBSET, candidate.index)
        else:
            result = _demote(result, candidate.index, TitleClass.VARIANT, base.index)
    return result


def _is_filler(clip: int, clip_seconds: Mapping[int, float] | None) -> bool:
    """A clip of known length shorter than FILLER_MAX_SECONDS."""
    seconds = (clip_seconds or {}).get(clip)
    return seconds is not None and seconds < FILLER_MAX_SECONDS


def _repeats(
    titles: Sequence[ScanTitle],
    classed: _Classed,
    unlisted: Collection[int],
    clip_seconds: Mapping[int, float] | None,
) -> _Classed:
    """A title MakeMKV leaves out, whose clips the kept titles that MakeMKV lists
    already play between them (filler aside, `_is_filler`), is a REPEAT of the
    kept title that plays most of its clips (then the one with the most clips,
    then the lowest index). A title that a listed title is a version, decoy or
    copy of stays as it is: demoting it would take that listed title with it."""
    result = dict(classed)
    bases = [t for t in titles if t.index not in result and t.index not in unlisted]
    played = frozenset().union(*(_clips(t) for t in bases))
    held = {v.of_index for index, v in result.items() if index not in unlisted}
    for candidate in titles:
        if candidate.index not in unlisted or candidate.index in result or candidate.index in held:
            continue
        clips = _clips(candidate)
        if not clips & played or any(not _is_filler(c, clip_seconds) for c in clips - played):
            continue
        base = min(bases, key=lambda t: (-len(clips & _clips(t)), -len(_clips(t)), t.index))
        result[candidate.index] = TitleVerdict(candidate.index, TitleClass.REPEAT, base.index)
    return result


def _is_edition_pair(a: ScanTitle, b: ScanTitle) -> bool:
    shared = len(_clips(a) & _clips(b)) / min(len(_clips(a)), len(_clips(b)))
    apart = abs(a.duration_seconds - b.duration_seconds) > EDITION_MIN_DELTA_SECONDS
    return shared >= EDITION_MIN_OVERLAP and apart


def _edition_members(kept: Sequence[ScanTitle]) -> set[int]:
    """Step 7: indexes of feature-length kept titles that are distinct cuts of
    one another (a member of any pair belongs to a component of size >= 2)."""
    longest = max((t.duration_seconds for t in kept), default=0)
    floor = max(MAIN_FEATURE_MIN_SECONDS, EDITION_MIN_SHARE * longest)
    features = [t for t in kept if t.segment_map and t.duration_seconds >= floor]
    return {t.index for pair in combinations(features, 2) if _is_edition_pair(*pair) for t in pair}


def _kept_verdict(title: ScanTitle, editions: Collection[int]) -> TitleVerdict:
    title_class = TitleClass.EDITION if title.index in editions else TitleClass.PRIMARY
    return TitleVerdict(title.index, title_class, None)


def version_sets(verdicts: Collection[TitleVerdict]) -> list[tuple[int, ...]]:
    """The version sets of a verdict list: a kept title and the alternates that
    point at it, as sorted index tuples ordered by first index. Every edition and
    its alternates form one set; a title with no alternates is in no set."""
    editions = sorted(v.index for v in verdicts if v.title_class is TitleClass.EDITION)
    sets: dict[int, set[int]] = {}
    if len(editions) >= 2:
        sets[editions[0]] = set(editions)
    for v in verdicts:
        if v.title_class in ALTERNATE_CLASSES and v.of_index is not None:
            key = editions[0] if v.of_index in editions and len(editions) >= 2 else v.of_index
            sets.setdefault(key, set()).update({v.of_index, v.index})
    return sorted(tuple(sorted(members)) for members in sets.values())


def classify_titles(
    titles: Sequence[ScanTitle],
    *,
    preferred: frozenset[int] = frozenset(),
    clip_seconds: Mapping[int, float] | None = None,
    prefer_stereo_3d: bool | None = None,
    unlisted: Collection[int] = frozenset(),
) -> dict[int, TitleVerdict]:
    """A verdict for every title. Call only for Blu-ray scans. A title without
    a segment map takes part in no step and stays PRIMARY. `prefer_stereo_3d`
    is the 2D/3D rule's hook: which dimension of a twin pair stays kept (None:
    the `pick_version` order decides). `unlisted` are the indexes of titles
    MakeMKV's list leaves out."""
    ordered = sorted(titles, key=lambda t: t.index)
    structured = [t for t in ordered if t.segment_map]
    loops = _loops(structured, {}, clip_seconds)
    structured = [t for t in structured if t.index not in loops]
    classed = loops | _exact_duplicates(structured, preferred)
    classed = _raw_stream_duplicates(ordered, classed, preferred, clip_seconds)
    classed = _decoy_groups(structured, classed, preferred)
    classed = _angles(structured, classed, preferred)
    classed = _views(structured, classed, preferred, prefer_stereo_3d)
    classed = _containment(structured, classed, preferred, clip_seconds)
    classed = _repeats(structured, classed, unlisted, clip_seconds)
    editions = _edition_members([t for t in ordered if t.index not in classed])
    return {t.index: classed.get(t.index) or _kept_verdict(t, editions) for t in ordered}


K = TypeVar("K")


def promote(verdicts: Mapping[K, tuple[TitleClass, K | None]], ref: K) -> dict[K, tuple[TitleClass, K | None]]:
    """`verdicts` (title key -> class and the key of the kept title it points at; keys are `source_ref`s on
    tracks, indexes in the classifier) after the operator makes the decoy or copy at `ref` the kept title: it
    takes the old keeper's class and pointer, the old keeper becomes its decoy, and every title that pointed at
    the old keeper (a repeat of it included) points at `ref`. Nothing changes when `ref` is not classified or
    is not a decoy or a copy."""
    found = verdicts.get(ref)
    if found is None:
        return dict(verdicts)
    title_class, old = found
    if old is None or title_class not in (TitleClass.DECOY, TitleClass.DUPLICATE):
        return dict(verdicts)
    swapped = {other: (c, ref if of == old else of) for other, (c, of) in verdicts.items()}
    swapped[ref] = verdicts[old][0], verdicts[old][1]
    swapped[old] = TitleClass.DECOY, ref
    return swapped
