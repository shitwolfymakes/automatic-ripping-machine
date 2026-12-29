"""Read one `DiscFacts` from a scan: the disc's texts, set position, title structure, ids and TV likelihood."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime
from statistics import median
from types import MappingProxyType

from arm_common.disc_shape import (
    EPISODE_MAX_SECONDS,
    EPISODE_MIN_SECONDS,
    FEATURE_MIN_SECONDS,
    SIMILARITY,
    looks_episodic,
)
from arm_common.disc_titles import is_structure_scan, main_clip, scan_candidates, track_ref
from arm_common.schemas import ScanResult, ScanTitle
from arm_common.title_classes import KEPT_CLASSES, MAIN_FEATURE_MIN_SECONDS, classify_titles, m2ts_clip_number

from arm_backend.identify.facts.model import (
    DiscFacts,
    DiscIds,
    DiscStructure,
    DiscText,
    DiscSetPosition,
    StructureTitle,
    TEXT_ORDER,
    TextSource,
)
from arm_backend.identify.facts.parse import parse_disc_text
from arm_backend.identity.episodes.matcher import PLAY_ALL_PAIR_WINDOW_S

P_TV_EPISODIC = 0.90
P_TV_SEASON = 0.80
P_TV_FEATURE = 0.15
P_TV_DISC_MARKER = 0.60
P_TV_NONE = 0.40

# A kept title counts as a version of the feature only from this share of the longest kept title's length.
FEATURE_VERSION_SHARE = 0.7


def _raw_texts(scan: ScanResult, source_name: str | None) -> dict[TextSource, str | None]:
    return {
        "bd_title": scan.bd_meta.name if scan.bd_meta else None,
        "iso_name": source_name,
        "volume_label": scan.volume_label,
    }


def _read_texts(
    scan: ScanResult, source_name: str | None, enabled: frozenset[TextSource], now_year: int
) -> tuple[DiscText, ...]:
    """The parsed texts of the enabled sources the disc has, in `bd_title`, `iso_name`, `volume_label` order."""
    raw = _raw_texts(scan, source_name)
    return tuple(
        parse_disc_text(text, source=source, now_year=now_year)
        for source in TEXT_ORDER
        if source in enabled and (text := raw[source]) and text.strip()
    )


def _bdmt_position(scan: ScanResult) -> DiscSetPosition | None:
    meta = scan.bd_meta
    if meta is None or meta.set_number is None:
        return None
    return DiscSetPosition(meta.set_number, meta.num_sets, "bd_title")


def _set_position(scan: ScanResult, texts: Sequence[DiscText]) -> DiscSetPosition | None:
    """The studio's set numbers first, else the first text that carries a disc marker."""
    from_bdmt = _bdmt_position(scan)
    if from_bdmt is not None:
        return from_bdmt
    marked = next((t for t in texts if t.disc is not None), None)
    if marked is None or marked.disc is None:
        return None
    return DiscSetPosition(marked.disc, marked.disc_total, marked.source)


def _episode_seconds(titles: Sequence[ScanTitle]) -> list[int]:
    """The episode-length titles within `SIMILARITY` of their median (call only for an episodic disc)."""
    durations = [t.duration_seconds for t in titles if EPISODE_MIN_SECONDS <= t.duration_seconds <= EPISODE_MAX_SECONDS]
    mid = median(durations)
    return [d for d in durations if abs(d - mid) <= SIMILARITY * mid]


def _structured_feature_seconds(titles: Sequence[ScanTitle], classes: dict[int, str]) -> list[int]:
    kept = [t for t in titles if classes[t.index] in KEPT_CLASSES]
    seconds = [t.duration_seconds for t in kept if t.duration_seconds >= MAIN_FEATURE_MIN_SECONDS]
    # A long extra (a documentary) is kept next to the film but is not a version of it.
    return [d for d in seconds if d >= FEATURE_VERSION_SHARE * max(seconds)]


def _feature_seconds(titles: Sequence[ScanTitle], classes: dict[int, str] | None) -> tuple[int, ...]:
    if classes is not None:
        return tuple(sorted(set(_structured_feature_seconds(titles, classes))))
    longest = max((t.duration_seconds for t in titles), default=0)
    return (longest,) if longest >= MAIN_FEATURE_MIN_SECONDS else ()


def _is_play_all(seconds: int, others: Sequence[int]) -> bool:
    """True when a run of two or more consecutive other titles adds up to `seconds`."""
    for start in range(len(others)):
        total = 0
        for end in range(start, len(others)):
            total += others[end]
            if end > start and abs(seconds - total) < PLAY_ALL_PAIR_WINDOW_S:
                return True
    return False


def _play_all_refs(titles: Sequence[StructureTitle]) -> tuple[str, ...]:
    refs = []
    for i, title in enumerate(titles):
        others = [t.seconds for j, t in enumerate(titles) if j != i]
        if _is_play_all(title.seconds, others):
            refs.append(title.ref)
    return tuple(refs)


def _classes(scan: ScanResult, titles: Sequence[ScanTitle]) -> dict[int, str] | None:
    if not is_structure_scan(scan):
        return None
    return {index: verdict.title_class for index, verdict in classify_titles(titles).items()}


def _play_clip(title: ScanTitle, clip_seconds: Mapping[int, float]) -> int | None:
    """The clip that places the title in disc play order: its main clip, else its first, else a raw stream's. A
    structure scan always knows its clips' lengths; only a scan without them (MakeMKV's own segment maps) falls back
    to the first clip, so one disc's titles are keyed the same way."""
    found = main_clip(title.segment_map, clip_seconds)
    if found is not None:
        return found
    return title.segment_map[0] if title.segment_map else m2ts_clip_number(title.source_file)


def _structure_title(scan: ScanResult, title: ScanTitle, classes: dict[int, str] | None) -> StructureTitle:
    return StructureTitle(
        ref=track_ref(scan, title),
        index=title.index,
        seconds=title.duration_seconds,
        chapters=title.chapter_count,
        source_file=title.source_file,
        playlist=title.playlist_name,
        angle=title.angle,
        segment_map=tuple(title.segment_map or ()),
        main_clip=_play_clip(title, {clip.number: clip.seconds for clip in scan.clips}),
        title_class=None if classes is None else str(classes[title.index]),
    )


def _read_structure(scan: ScanResult) -> DiscStructure:
    candidates = scan_candidates(scan)
    classes = _classes(scan, candidates)
    titles = tuple(_structure_title(scan, t, classes) for t in candidates)
    episodic = looks_episodic(candidates)
    return DiscStructure(
        titles=titles,
        episodic=episodic,
        episode_seconds=int(median(_episode_seconds(candidates))) if episodic else None,
        feature_seconds=_feature_seconds(candidates, classes),
        play_all_refs=_play_all_refs(titles),
        structured=classes is not None,
    )


def _has_disc_marker(texts: Sequence[DiscText], set_position: DiscSetPosition | None) -> bool:
    if set_position is not None:
        return True
    return any(t.disc is not None for t in texts)


def tv_likelihood(
    structure: DiscStructure, texts: Sequence[DiscText], set_position: DiscSetPosition | None = None
) -> float:
    """How likely the disc holds a TV series. The first signal that matches decides; a feature outranks a disc
    marker. `set_position` is the studio's, when the texts alone do not carry it."""
    if structure.episodic:
        return P_TV_EPISODIC
    if any(t.season is not None for t in texts):
        return P_TV_SEASON
    if max((t.seconds for t in structure.titles), default=0) >= FEATURE_MIN_SECONDS:
        return P_TV_FEATURE
    if _has_disc_marker(texts, set_position):
        return P_TV_DISC_MARKER
    return P_TV_NONE


def _read_ids(scan: ScanResult) -> DiscIds:
    return DiscIds(
        musicbrainz_disc_id=scan.musicbrainz_disc_id,
        cd_toc=scan.cd_toc,
        fingerprints=MappingProxyType({f.algo: f.value for f in scan.fingerprints}),
    )


def read_disc_facts(
    scan: ScanResult, *, source_name: str | None, enabled_texts: frozenset[TextSource], now: datetime
) -> DiscFacts:
    """Everything the disc says about itself. `source_name` is the ISO's file name without `.iso`;
    `enabled_texts` are the text sources that may be read."""
    texts = _read_texts(scan, source_name, enabled_texts, now.year)
    structure = _read_structure(scan)
    position = _set_position(scan, texts)
    return DiscFacts(
        disc_type=scan.disc_type,
        source_name=source_name,
        scan_at=now,
        texts=texts,
        set_position=position,
        structure=structure,
        ids=_read_ids(scan),
        p_tv=tv_likelihood(structure, texts, position),
    )
