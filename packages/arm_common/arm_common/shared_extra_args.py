"""Which command-line arguments of a shared transcode profile could read or write other files.

Extra arguments go onto the encoder's command line as they are, and a shared profile's come from someone else.
Pure functions.
"""

from __future__ import annotations

import re

# HandBrakeCLI options that name a file or replace the preset. getopt also takes any shortened form of them.
_HANDBRAKE_LONG = (
    "--input",
    "--output",
    "--preset",
    "--preset-import-file",
    "--preset-import-gui",
    "--preset-export",
    "--preset-export-file",
    "--preset-export-description",
    "--queue-import-file",
    "--srt-file",
    "--ssa-file",
)
_HANDBRAKE_SHORT = frozenset("ioZ")
# HandBrakeCLI 1.11.1's short options without a value: another option may follow in the same word (`-Oo`).
_HANDBRAKE_SHORT_FLAGS = frozenset("hIOP2gTz")
# `-v` takes its value only when attached, and HandBrake reads a letter there as a level, so `-vo` is refused too.
_HANDBRAKE_LOOK_PAST = _HANDBRAKE_SHORT_FLAGS | {"v"}
# The ffmpeg options a shared profile may carry: encoder tuning that takes one value, and flags that take none. Any
# other option is refused, as is a word that is not the value of one of these: ffmpeg reads a stray word as another
# output (a file or a URL), and its options that name one are too many to list.
_FFMPEG_VALUE_OPTIONS = frozenset(
    {
        "b",
        "maxrate",
        "minrate",
        "bufsize",
        "qp",
        "q",
        "qmin",
        "qmax",
        "crf",
        "global_quality",
        "compression_level",
        "rc_mode",
        "g",
        "bf",
        "refs",
        "r",
        "preset",
        "profile",
        "level",
        "tune",
        "threads",
    }
)
_FFMPEG_FLAGS = frozenset({"an", "vn", "sn", "dn", "y", "n", "shortest", "stats", "nostats", "hide_banner"})
# Encoder options (x264, x265, SVT-AV1) that name a file to read or write. The encoders read `_` as `-`.
# `film-grain` is not here: it is SVT-AV1's grain level, and x265's file of that name is caught by its path.
_ENCODER_FILE_OPTIONS = (
    "stats",
    "qpfile",
    "qp-file",
    "cqmfile",
    "dump-yuv",
    "tcfile-in",
    "tcfile-out",
    "opencl-clbin",
    "csv",
    "analysis-save",
    "analysis-load",
    "analysis-reuse-file",
    "recon",
    "lambda-file",
    "zonefile",
    "scaling-list",
    "dhdr10-info",
    "dolby-vision-rpu",
    "nalu-file",
    "aom-film-grain",
    "fgs-table",
    "pred-struct-file",
    "roi-map-file",
    "errlog",
    "stat-file",
)
_ENCODER_FILE_OPTION = re.compile("(?:" + "|".join(_ENCODER_FILE_OPTIONS) + ")=")
# A ratio such as 24000/1001, the one use of a slash that is not a path.
_RATIO = re.compile(r"(?<![\w./])\d+/\d+(?![\w./])")


def names_a_path(text: str) -> bool:
    """Whether the text has a slash outside a ratio."""
    return "/" in _RATIO.sub("", text)


def encoder_options_reach_files(text: str) -> bool:
    """Whether encoder options (`name=value` pairs, as in `--encopts`) name a path, or an option that reads or
    writes a file whatever it is called (`dump-yuv=x.yuv`)."""
    return names_a_path(text) or _ENCODER_FILE_OPTION.search(text.lower().replace("_", "-")) is not None


def _handbrake_short_reaches(token: str) -> bool:
    """Whether a `-xyz` word holds a file option, read up to the first option that takes the rest as its value."""
    for letter in token[1:]:
        if letter in _HANDBRAKE_SHORT:
            return True
        if letter not in _HANDBRAKE_LOOK_PAST:
            return False
    return False


def _handbrake_reaches(tokens: list[str]) -> bool:
    for token in tokens:
        if token.startswith("--"):
            name = token.split("=", 1)[0]
            if any(option.startswith(name) for option in _HANDBRAKE_LONG):
                return True
        elif token.startswith("-") and _handbrake_short_reaches(token):
            return True
    return False


def _ffmpeg_option(token: str) -> str | None:
    """The option's name without its stream (`b` for `-b:v`); None for a value."""
    return token[1:].split(":", 1)[0] if token.startswith("-") else None


def _ffmpeg_reaches(tokens: list[str]) -> bool:
    """Whether a word is anything but an allowed flag, or an allowed option and the value after it."""
    is_value = False
    for token in tokens:
        if is_value:
            is_value = False
            continue
        option = _ffmpeg_option(token)
        is_value = option in _FFMPEG_VALUE_OPTIONS
        if not is_value and option not in _FFMPEG_FLAGS:
            return True
    return False


def reaches_files(text: str, engine: str) -> bool:
    """Whether extra arguments for `engine` (`handbrake` or `ffmpeg_vaapi`) could reach files other than the encode's."""
    tokens = text.split()
    if any(encoder_options_reach_files(token) for token in tokens):
        return True
    return _handbrake_reaches(tokens) if engine == "handbrake" else _ffmpeg_reaches(tokens)
