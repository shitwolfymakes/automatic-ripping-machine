"""Map the structure's title refs to MakeMKV title numbers (pure).

MakeMKV numbers its own titles. The structure read gives refs (`00334.mpls:2`); a MakeMKV title is
the same version when its source (TINFO 16, without the `(1)` copy suffix MakeMKV adds to a second
title of one playlist) and angle (TINFO 15, 1 when absent) match and the lengths agree within
`DURATION_TOLERANCE_SECONDS`. MakeMKV can leave a playlist's short filler clips out of its title: the
lengths then agree when MakeMKV's length is that of the playlist's clips it kept (its `segment_map`),
as long as every clip it left out is shorter than `MAKEMKV_MIN_TITLE_SECONDS`. MakeMKV lists a playlist
whose main clip is all it keeps as that clip's raw stream (`00014.m2ts`, no playlist name) rather than
as the playlist, so a ref left over after the source match is paired with the unused MakeMKV title for
its main clip (its longest), when the angle and length agree. Anything MakeMKV lists that maps to no ref
(raw-stream `00294.m2ts` titles, a title whose length disagrees) is MakeMKV-only; a ref MakeMKV does
not list at all is unexposed.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from arm_common.disc_titles import MAKEMKV_MIN_TITLE_SECONDS, title_ref
from arm_common.schemas import ScanTitle

DURATION_TOLERANCE_SECONDS = 2

_COPY_SUFFIX = re.compile(r"\(\d+\)$")


@dataclass(frozen=True)
class TitleMap:
    numbers: dict[str, int]  # title ref -> MakeMKV title number
    makemkv_only: list[int]  # MakeMKV titles that map to no ref, in MakeMKV order
    unexposed: list[str]  # refs with no MakeMKV title, in ref order


def _key(title: ScanTitle) -> tuple[str, int] | None:
    """(lower-cased source without a `(1)` copy suffix, angle with None as 1) or None when the title has no source."""
    if not title.source_file:
        return None
    return _COPY_SUFFIX.sub("", title.source_file.lower()), title.angle or 1


def _ref(title: ScanTitle) -> str:
    return title_ref(title.source_file or "", title.angle)


def _kept_seconds(ours: ScanTitle, makemkv: ScanTitle, clip_seconds: Mapping[int, float]) -> float | None:
    """The length of `ours`'s play items whose clips MakeMKV's title kept; None when MakeMKV names no clips, names
    one `ours` does not play, left out a clip as long as a title, or a clip's length is unknown."""
    kept = set(makemkv.segment_map or ())
    played = ours.segment_map or []
    if not kept or not kept <= set(played) or any(number not in clip_seconds for number in played):
        return None
    if any(clip_seconds[number] >= MAKEMKV_MIN_TITLE_SECONDS for number in played if number not in kept):
        return None
    return sum(clip_seconds[number] for number in played if number in kept)


def _lengths_agree(ours: ScanTitle, makemkv: ScanTitle, clip_seconds: Mapping[int, float]) -> bool:
    """Whether MakeMKV's title is as long as ours, or as long as the part of ours it kept."""
    if abs(ours.duration_seconds - makemkv.duration_seconds) <= DURATION_TOLERANCE_SECONDS:
        return True
    kept = _kept_seconds(ours, makemkv, clip_seconds)
    return kept is not None and abs(kept - makemkv.duration_seconds) <= DURATION_TOLERANCE_SECONDS


def _matching_ref(
    title: ScanTitle, wanted: dict[tuple[str, int], ScanTitle], clip_seconds: Mapping[int, float]
) -> str | None:
    """The ref of our title that MakeMKV's `title` is, or None."""
    key = _key(title)
    match = wanted.get(key) if key is not None else None
    if match is None or not _lengths_agree(match, title, clip_seconds):
        return None
    return _ref(match)


def _main_clip(title: ScanTitle, clip_seconds: Mapping[int, float]) -> int | None:
    """The clip a title's playlist is mostly made of: its only clip, else its longest; None when unknown."""
    clips = title.segment_map
    if not clips:
        return None
    if len(set(clips)) == 1:
        return clips[0]
    if any(number not in clip_seconds for number in clips):
        return None
    return max(clips, key=lambda number: clip_seconds[number])


def _raw_stream_clip(title: ScanTitle) -> int | None:
    """The clip number of a MakeMKV title whose source is a raw `NNNNN.m2ts` stream, else None."""
    stem, dot, extension = (title.source_file or "").lower().rpartition(".")
    return int(stem) if dot and extension == "m2ts" and stem.isdigit() else None


def _main_clip_match(
    ref_title: ScanTitle, candidates: Sequence[ScanTitle], clip_seconds: Mapping[int, float]
) -> ScanTitle | None:
    """The first of MakeMKV's `candidates` that is the raw stream of `ref_title`'s main clip, same angle and length."""
    clip = _main_clip(ref_title, clip_seconds)
    if clip is None:
        return None
    for found in candidates:
        if (
            _raw_stream_clip(found) == clip
            and (found.angle or 1) == (ref_title.angle or 1)
            and _lengths_agree(ref_title, found, clip_seconds)
        ):
            return found
    return None


def map_titles(ours: Sequence[ScanTitle], makemkv: Sequence[ScanTitle], clip_seconds: Mapping[int, float]) -> TitleMap:
    """Match `ours` (from `titles_from_structure`) to MakeMKV's titles by source, angle and length, then pair
    a leftover playlist with MakeMKV's raw-stream title for its main clip. `clip_seconds` is each clip's length
    (`BdClip.seconds` by clip number).

    The first MakeMKV title for a ref wins; a later one for the same ref is MakeMKV-only. Source matches are
    settled first, and each MakeMKV title is used once.
    """
    wanted = {key: title for title in ours if (key := _key(title)) is not None}
    numbers: dict[str, int] = {}
    leftover: list[ScanTitle] = []
    for title in makemkv:
        ref = _matching_ref(title, wanted, clip_seconds)
        if ref is None or ref in numbers:
            leftover.append(title)
        else:
            numbers[ref] = title.index
    for ref_title in wanted.values():
        if _ref(ref_title) in numbers:
            continue
        found = _main_clip_match(ref_title, leftover, clip_seconds)
        if found is not None:
            numbers[_ref(ref_title)] = found.index
            leftover.remove(found)
    makemkv_only = [title.index for title in leftover]
    unexposed = [_ref(title) for title in wanted.values() if _ref(title) not in numbers]
    return TitleMap(numbers, makemkv_only, unexposed)
