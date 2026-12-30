"""Parse `makemkvcon -r info` robot output into the volume label, titles and disc type."""

import re
from typing import Callable, Iterable

from arm_common import DiscType
from arm_common.schemas import ScanTitle

_DURATION_RE = re.compile(r"^(\d+):(\d{1,2}):(\d{1,2})$")
_QUOTED_RE = re.compile(r'^"(.*)"$')


def _strip_quotes(value: str) -> str:
    m = _QUOTED_RE.match(value.strip())
    return m.group(1) if m else value.strip()


def _parse_duration(value: str) -> int | None:
    m = _DURATION_RE.match(value.strip())
    if not m:
        return None
    h, mn, s = (int(g) for g in m.groups())
    return h * 3600 + mn * 60 + s


def _parse_segment_map(value: str) -> list[int] | None:
    """MakeMKV's segment map (`508,501,503`, or ranges like `1-3,7`) as clip
    numbers in play order; None when any part isn't a number or a rising range.
    A 3D title's parts are base/dependent pairs (`364/365,368/369`): the base clip counts."""
    clips: list[int] = []
    for part in value.split(","):
        base, pair, dependent = part.strip().partition("/")
        if pair and not dependent.isdigit():
            return None
        first, sep, last = base.partition("-")
        if not first.isdigit() or (sep and not last.isdigit()):
            return None
        if not sep:
            clips.append(int(first))
        elif int(first) <= int(last):
            clips.extend(range(int(first), int(last) + 1))
        else:
            return None
    return clips


def _has_dependent_views(segment_map: str) -> bool:
    """Whether a segment map names dependent-view clips (base/dependent pairs): the title is 3D."""
    return "/" in segment_map


def _to_int(value: str) -> int | None:
    """The value as an int, or None when it isn't one."""
    try:
        return int(value)
    except ValueError:
        return None


_SEGMENT_MAP_CODE = 26

# TINFO attribute code -> (title field, parser). A field is set only when its parser returns a value.
_TINFO_FIELDS: dict[int, tuple[str, Callable[[str], int | str | list[int] | None]]] = {
    8: ("chapter_count", _to_int),
    9: ("duration_seconds", _parse_duration),
    11: ("size_bytes", _to_int),
    15: ("angle", _to_int),
    16: ("source_file", str),
    25: ("segment_count", _to_int),
    26: ("segment_map", _parse_segment_map),
    49: ("playlist_name", str),
}


def _classify_from_cinfo(disc_type_text: str) -> DiscType | None:
    """Map MakeMKV's `CINFO:1` text value to our DiscType enum.

    Observed values vary across MakeMKV versions:
      - "DVD" (v1.17.x) and "DVD disc" (v1.18.x) for DVD-Video
      - "Blu-ray disc" for BD-Video
      - "Audio CD" for CDDA
      - "HD-DVD" / "HD DVD" for HD-DVD (no v3 enum yet — return None)
    Match HD-DVD before DVD because "hd-dvd" contains "dvd".
    """
    s = disc_type_text.strip().lower()
    if "blu-ray" in s or "bluray" in s or s == "bd":
        return DiscType.BLURAY
    if "hd-dvd" in s or "hd dvd" in s:
        return None
    if "dvd" in s:
        return DiscType.DVD
    if "audio cd" in s or s == "cd":
        return DiscType.CD
    return None


def _split_robot_line(raw: str) -> tuple[str, list[str]] | None:
    """A robot-mode line as (message type, stripped comma fields); None for a blank or colonless line."""
    line = raw.strip()
    if not line or ":" not in line:
        return None
    msg_type, _, rest = line.partition(":")
    return msg_type, [f.strip() for f in rest.split(",")]


def _scan_title(idx: int, entry: dict[str, object]) -> ScanTitle | None:
    """The ScanTitle for one title's collected TINFO fields; None when it has no duration."""
    duration_obj = entry.get("duration_seconds")
    if not isinstance(duration_obj, int):
        return None
    chapter_obj = entry.get("chapter_count")
    size_obj = entry.get("size_bytes")
    source_obj = entry.get("source_file")
    segment_count_obj = entry.get("segment_count")
    segment_map_obj = entry.get("segment_map")
    playlist_name_obj = entry.get("playlist_name")
    angle_obj = entry.get("angle")
    return ScanTitle(
        stereo_3d=entry.get("stereo_3d") is True,
        index=idx,
        duration_seconds=duration_obj,
        chapter_count=chapter_obj if isinstance(chapter_obj, int) else None,
        size_bytes=size_obj if isinstance(size_obj, int) else None,
        source_file=source_obj if isinstance(source_obj, str) else None,
        segment_count=segment_count_obj if isinstance(segment_count_obj, int) else None,
        segment_map=segment_map_obj if isinstance(segment_map_obj, list) else None,
        angle=angle_obj if isinstance(angle_obj, int) else None,
        playlist_name=playlist_name_obj if isinstance(playlist_name_obj, str) else None,
    )


class _InfoParser:
    """Accumulates the disc label, the disc type and each title's TINFO fields from robot-mode lines."""

    def __init__(self) -> None:
        self.volume_label: str | None = None
        self.mkv_disc_type: DiscType | None = None
        self.titles: dict[int, dict[str, object]] = {}

    def feed(self, raw: str) -> None:
        """Route one line to its handler; other lines are ignored."""
        split = _split_robot_line(raw)
        if split is None:
            return
        msg_type, fields = split
        if msg_type == "CINFO" and len(fields) >= 3:
            self.on_cinfo(fields)
        elif msg_type == "TINFO" and len(fields) >= 4:
            self.on_tinfo(fields)

    def on_cinfo(self, fields: list[str]) -> None:
        try:
            code = int(fields[0])
        except ValueError:
            return
        if code == 1 and self.mkv_disc_type is None:
            self.mkv_disc_type = _classify_from_cinfo(_strip_quotes(",".join(fields[2:])))
        elif code in (2, 30) and not self.volume_label:
            self.volume_label = _strip_quotes(",".join(fields[2:]))

    def on_tinfo(self, fields: list[str]) -> None:
        try:
            track_idx = int(fields[0])
            code = int(fields[1])
        except ValueError:
            return
        value = _strip_quotes(",".join(fields[3:]))
        entry = self.titles.setdefault(track_idx, {})
        field = _TINFO_FIELDS.get(code)
        if field is not None:
            name, parse = field
            field_value = parse(value)
            if field_value is not None:
                entry[name] = field_value
                if code == _SEGMENT_MAP_CODE and _has_dependent_views(value):
                    entry["stereo_3d"] = True

    def scan_titles(self) -> list[ScanTitle]:
        """The titles with a duration, in index order."""
        return [title for idx in sorted(self.titles) if (title := _scan_title(idx, self.titles[idx])) is not None]


def parse_makemkvcon_info(
    lines: Iterable[str],
) -> tuple[str | None, list[ScanTitle], DiscType | None]:
    """Parse the robot-mode output of `makemkvcon -r info`.

    Returns (volume_label, titles, mkv_disc_type).

    MakeMKV codes used:
    - CINFO:1,...    — disc-type text ("DVD" / "Blu-ray disc" / "HD-DVD" /
                       "Audio CD") — authoritative signal regardless of
                       region-locks or kernel-mount failures
    - CINFO:2,...    — disc name (volume label)
    - CINFO:30,...   — disc tree info (sometimes the only place with the label)
    - TINFO:t,9,...  — title duration (HH:MM:SS)
    - TINFO:t,8,...  — chapter count
    - TINFO:t,11,... — title size in bytes
    - TINFO:t,15,... — angle number of a multi-angle title (absent or 1 for a single-angle title)
    - TINFO:t,16,... — source playlist or stream (e.g. 00800.mpls; a title number on DVD)
    - TINFO:t,25,... — number of clips (segments)
    - TINFO:t,26,... — clip numbers in play order (e.g. 508,501,503); a 3D title's are base/dependent pairs
                       (364/365,368/369): the base clips are kept and the title is stereo_3d
    - TINFO:t,15,... — angle of a multi-angle playlist (1-based)
    - TINFO:t,49,... — playlist_name: the disc's own playlist name (e.g. FPL_MainFeature)
    TINFO 27 is the output file name and is not read.

    Reference: https://github.com/automatic-ripping-machine/automatic-ripping-machine/wiki/MakeMKV-Codes
    """
    parser = _InfoParser()
    for raw in lines:
        parser.feed(raw)
    return parser.volume_label, parser.scan_titles(), parser.mkv_disc_type
