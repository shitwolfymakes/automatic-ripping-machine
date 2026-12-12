"""Map the structure's title refs to MakeMKV title numbers (pure).

MakeMKV numbers its own titles. The structure read gives refs (`00334.mpls:2`); a MakeMKV title is
the same version when its source (TINFO 16, without the `(1)` copy suffix MakeMKV adds to a second
title of one playlist) and angle (TINFO 15, 1 when absent) match and the lengths agree within
`DURATION_TOLERANCE_SECONDS`. MakeMKV can leave a playlist's short filler clips out of its title: the
lengths then agree when MakeMKV's length is that of the playlist's clips it kept (its `segment_map`),
as long as every clip it left out is shorter than `MAKEMKV_MIN_TITLE_SECONDS`. MakeMKV lists a playlist
whose main clip is all it keeps as that clip's raw stream (`00014.m2ts`, no playlist name) rather than
as the playlist, so a raw stream is paired with a playlist whose main clip (its longest) it is, when the
angle and length agree. The best fit wins: an exact length over one that allows for dropped filler, a
source match over a raw stream, and for a raw stream a single-clip playlist over one that plays more
clips. Anything MakeMKV lists that maps to no ref
(raw-stream `00294.m2ts` titles, a title whose length disagrees) is MakeMKV-only; a ref MakeMKV does
not list at all is unexposed.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from arm_common.disc_titles import MAKEMKV_MIN_TITLE_SECONDS, main_clip, title_ref
from arm_common.schemas import ScanTitle
from arm_common.title_classes import m2ts_clip_number

DURATION_TOLERANCE_SECONDS = 2

_COPY_SUFFIX = re.compile(r"\(\d+\)$")


@dataclass(frozen=True)
class TitleMap:
    numbers: dict[str, int]  # title ref -> MakeMKV title number
    makemkv_only: list[int]  # MakeMKV titles that map to no ref, in MakeMKV order
    unexposed: list[str]  # refs with no MakeMKV title, in ref order


def _source(title: ScanTitle) -> str:
    """The lower-cased source without MakeMKV's `(1)` copy suffix; empty when the title has none."""
    return _COPY_SUFFIX.sub("", (title.source_file or "").lower())


def _key(title: ScanTitle) -> tuple[str, int] | None:
    """(source as `_source` gives it, angle with None as 1) or None when the title has no source."""
    if not title.source_file:
        return None
    return _source(title), title.angle or 1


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


def _length_rank(ours: ScanTitle, makemkv: ScanTitle, clip_seconds: Mapping[int, float]) -> int | None:
    """0 when MakeMKV's title is as long as ours, 1 when it is as long as the part of ours it kept, else None."""
    if abs(ours.duration_seconds - makemkv.duration_seconds) <= DURATION_TOLERANCE_SECONDS:
        return 0
    kept = _kept_seconds(ours, makemkv, clip_seconds)
    return 1 if kept is not None and abs(kept - makemkv.duration_seconds) <= DURATION_TOLERANCE_SECONDS else None


def _raw_stream_rank(ours: ScanTitle, makemkv: ScanTitle, clip_seconds: Mapping[int, float]) -> int | None:
    """2 when MakeMKV's title is the raw stream of our single-clip playlist's clip, 3 when it is the raw stream of our
    playlist's main clip, lengths agreeing either way; else None."""
    clip = main_clip(ours.segment_map, clip_seconds)
    if clip is None or m2ts_clip_number(_source(makemkv)) != clip:
        return None
    if _length_rank(ours, makemkv, clip_seconds) is None:
        return None
    return 2 if len(set(ours.segment_map or ())) == 1 else 3


def _rank(ours: ScanTitle, makemkv: ScanTitle, clip_seconds: Mapping[int, float]) -> int | None:
    """How well MakeMKV's title fits our title, lower is better: 0 same source and length, 1 same source once the
    filler clips MakeMKV left out are allowed for, 2-3 a raw stream (`_raw_stream_rank`); None when it does not fit.
    The angles must agree."""
    if (makemkv.angle or 1) != (ours.angle or 1) or not makemkv.source_file:
        return None
    if _key(makemkv) == _key(ours):
        return _length_rank(ours, makemkv, clip_seconds)
    return _raw_stream_rank(ours, makemkv, clip_seconds)


def map_titles(ours: Sequence[ScanTitle], makemkv: Sequence[ScanTitle], clip_seconds: Mapping[int, float]) -> TitleMap:
    """Match `ours` (from `titles_from_structure`) to MakeMKV's titles, best fit first (`_rank`), each title of
    either side used once. `clip_seconds` is each clip's length (`BdClip.seconds` by clip number).

    Fits of one rank go in our order, then MakeMKV's: the first MakeMKV title for a ref wins, and a later one for
    the same ref is MakeMKV-only.
    """
    wanted = list({key: title for title in ours if (key := _key(title)) is not None}.values())
    fits = sorted(
        (rank, i, j)
        for i, ref_title in enumerate(wanted)
        for j, title in enumerate(makemkv)
        if (rank := _rank(ref_title, title, clip_seconds)) is not None
    )
    numbers: dict[str, int] = {}
    used: set[int] = set()
    for _, i, j in fits:
        ref = _ref(wanted[i])
        if ref not in numbers and j not in used:
            numbers[ref] = makemkv[j].index
            used.add(j)
    makemkv_only = [title.index for j, title in enumerate(makemkv) if j not in used]
    unexposed = [_ref(title) for title in wanted if _ref(title) not in numbers]
    return TitleMap(numbers, makemkv_only, unexposed)
