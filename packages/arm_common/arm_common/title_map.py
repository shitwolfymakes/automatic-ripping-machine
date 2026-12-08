"""Map the structure's title refs to MakeMKV title numbers (pure).

MakeMKV numbers its own titles. The structure read gives refs (`00334.mpls:2`); a MakeMKV title is
the same version when its source (TINFO 16) and angle (TINFO 15, 1 when absent) match and the
durations agree within `DURATION_TOLERANCE_SECONDS`. MakeMKV lists a playlist that plays one clip as
that clip's raw stream (`00006.m2ts`, no playlist name) rather than as the playlist, so a ref left over
after the exact match is paired with the unused MakeMKV title for its single clip, when the angle and
duration agree. Anything MakeMKV lists that maps to no ref
(raw-stream `00294.m2ts` titles, a title whose length disagrees) is MakeMKV-only; a ref MakeMKV does
not list at all is unexposed.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from arm_common.disc_titles import is_structure_scan, scan_candidates, title_ref
from arm_common.schemas import ScanResult, ScanTitle

DURATION_TOLERANCE_SECONDS = 2


@dataclass(frozen=True)
class TitleMap:
    numbers: dict[str, int]  # title ref -> MakeMKV title number
    makemkv_only: list[int]  # MakeMKV titles that map to no ref, in MakeMKV order
    unexposed: list[str]  # refs with no MakeMKV title, in ref order


def _key(title: ScanTitle) -> tuple[str, int] | None:
    """(lower-cased source, angle with None as 1) or None when the title has no source."""
    if not title.source_file:
        return None
    return title.source_file.lower(), title.angle or 1


def _ref(title: ScanTitle) -> str:
    return title_ref(title.source_file or "", title.angle)


def _matching_ref(title: ScanTitle, wanted: dict[tuple[str, int], ScanTitle]) -> str | None:
    """The ref of our title that MakeMKV's `title` is, or None."""
    key = _key(title)
    match = wanted.get(key) if key is not None else None
    if match is None or abs(match.duration_seconds - title.duration_seconds) > DURATION_TOLERANCE_SECONDS:
        return None
    return _ref(match)


def _single_clip(title: ScanTitle) -> int | None:
    """The clip number of a title whose playlist plays exactly one base clip, else None."""
    clips = title.segment_map
    return clips[0] if clips is not None and len(clips) == 1 else None


def _raw_stream_clip(title: ScanTitle) -> int | None:
    """The clip number of a MakeMKV title whose source is a raw `NNNNN.m2ts` stream, else None."""
    stem, dot, extension = (title.source_file or "").lower().rpartition(".")
    return int(stem) if dot and extension == "m2ts" and stem.isdigit() else None


def _single_clip_match(ref_title: ScanTitle, candidates: Sequence[ScanTitle]) -> ScanTitle | None:
    """The first of MakeMKV's `candidates` that is the raw stream of `ref_title`'s one clip, same angle and length."""
    clip = _single_clip(ref_title)
    if clip is None:
        return None
    for found in candidates:
        if (
            _raw_stream_clip(found) == clip
            and (found.angle or 1) == (ref_title.angle or 1)
            and abs(found.duration_seconds - ref_title.duration_seconds) <= DURATION_TOLERANCE_SECONDS
        ):
            return found
    return None


def map_titles(ours: Sequence[ScanTitle], makemkv: Sequence[ScanTitle]) -> TitleMap:
    """Match `ours` (from `titles_from_structure`) to MakeMKV's titles by source, angle and duration, then pair
    a leftover single-clip playlist with MakeMKV's raw-stream title for its clip.

    The first MakeMKV title for a ref wins; a later one for the same ref is MakeMKV-only. Exact matches are
    settled first, and each MakeMKV title is used once.
    """
    wanted = {key: title for title in ours if (key := _key(title)) is not None}
    numbers: dict[str, int] = {}
    leftover: list[ScanTitle] = []
    for title in makemkv:
        ref = _matching_ref(title, wanted)
        if ref is None or ref in numbers:
            leftover.append(title)
        else:
            numbers[ref] = title.index
    for ref_title in wanted.values():
        if _ref(ref_title) in numbers:
            continue
        found = _single_clip_match(ref_title, leftover)
        if found is not None:
            numbers[_ref(ref_title)] = found.index
            leftover.remove(found)
    makemkv_only = [title.index for title in leftover]
    unexposed = [_ref(title) for title in wanted.values() if _ref(title) not in numbers]
    return TitleMap(numbers, makemkv_only, unexposed)


def title_map_of(scan: ScanResult) -> TitleMap | None:
    """The map from the scan's refs to MakeMKV's title numbers; None until MakeMKV's titles are in (and for any
    scan that is not a structure scan)."""
    if not is_structure_scan(scan) or not scan.titles:
        return None
    return map_titles(scan_candidates(scan), scan.titles)


def rippable_refs(scan: ScanResult) -> frozenset[str] | None:
    """The refs MakeMKV can rip; None when nothing restricts them (no map yet, or not a structure scan)."""
    title_map = title_map_of(scan)
    return None if title_map is None else frozenset(title_map.numbers)


def unrippable_refs(scan: ScanResult) -> frozenset[str]:
    """The refs MakeMKV did not list."""
    title_map = title_map_of(scan)
    return frozenset() if title_map is None else frozenset(title_map.unexposed)
