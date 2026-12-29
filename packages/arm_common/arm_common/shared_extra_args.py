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
_FFMPEG_OPTIONS = frozenset(
    {
        "i",
        "attach",
        "dump_attachment",
        "filter_complex_script",
        "filter_script",
        "passlogfile",
        "progress",
        "report",
        "sdp_file",
        "vstats",
        "vstats_file",
    }
)
# ffmpeg options without a value: a plain word after one is another output file.
_FFMPEG_FLAGS = frozenset({"an", "vn", "sn", "dn", "y", "n", "shortest", "stats", "nostats", "hide_banner"})
# A ratio such as 24000/1001, the one use of a slash that is not a path.
_RATIO = re.compile(r"(?<![\w./])\d+/\d+(?![\w./])")


def names_a_path(text: str) -> bool:
    """Whether the text has a slash outside a ratio."""
    return "/" in _RATIO.sub("", text)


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
    takes_value = False
    for token in tokens:
        option = _ffmpeg_option(token)
        if option in _FFMPEG_OPTIONS or (option is None and not takes_value):
            return True
        takes_value = option is not None and option not in _FFMPEG_FLAGS
    return False


def reaches_files(text: str, engine: str) -> bool:
    """Whether extra arguments for `engine` (`handbrake` or `ffmpeg_vaapi`) could reach files other than the encode's."""
    tokens = text.split()
    if any(names_a_path(token) for token in tokens):
        return True
    return _handbrake_reaches(tokens) if engine == "handbrake" else _ffmpeg_reaches(tokens)
