"""Parsers for makemkvcon's --robot output lines (PRGV, PRGT, PRGC and MSG)."""

import re
from dataclasses import dataclass

_PRGV_RE = re.compile(r"^PRGV:(\d+),(\d+),(\d+)$")
PRGT_RE = re.compile(r'^PRGT:(\d+),(\d+),"(.*)"$')
# PRGC:5017,N,"Saving to MKV file" fires once per title save start in
# `mkv all` mode. N is the 0-based *output position* (matches the
# `_tNN.mkv` filename suffix and `eligible_source_indexes[N]`).
_PRGC_SAVE_TITLE_RE = re.compile(r'^PRGC:5017,(\d+),"')
_MSG_HEADER_RE = re.compile(r"^MSG:(\d+),(\d+),(\d+),")
QUOTED_ARG_RE = re.compile(r'"((?:[^"\\]|\\.)*)"')
# PRGT text for the "now saving title N" milestone. Older MakeMKV builds
# in per-title invocation mode emit "Saving title #N to MKV file"; in
# `mkv all` mode on 1.18.3+ this never fires (PRGC:5017 is the per-title
# signal there). The PRGT path is kept for defensive compatibility.
_PRGT_SAVING_TITLE_RE = re.compile(r"\btitle\s+#?(\d+)\b", re.IGNORECASE)

# MakeMKV codes that name why a title or the whole run failed. Each comes
# just before the MSG:5003 of the title it stopped, or before a non-zero exit.
#  2003 — error while reading the disc (e.g. "Scsi error - MEDIUM ERROR")
#  2018 — error while writing an output file (e.g. disk full)
#  2019 — error while creating an output file (e.g. its folder is gone)
#  5010 — Failed to open disc (makemkvcon exits 11)
FAILURE_CAUSE_CODES = frozenset({2003, 2018, 2019, 5010})

# MSG codes we recognise for per-title outcomes. 5003 carries the
# failure reason; we don't need a success code because file existence
# in the output dir is the source of truth for "title saved ok".
TITLE_FAIL_CODE = 5003

# The end-of-run summary: 5036 "Copy complete. N titles saved." and 5037 "Copy complete. N titles saved, M failed."
# MakeMKV prints no per-title "saved" message, so this is the only completion message a run gives.
COPY_COMPLETE_CODES = frozenset({5036, 5037})

# MakeMKV codes worth surfacing in disc-level error text.
#  1002 — LIBMKV_TRACE Exception (e.g. "Error while reading input")
#  3032 — drive/disc region mismatch
#  5003 — Failed to save title N to file ... (per-title)
#  5037 — Copy complete. X titles saved, Y failed (final summary)
# plus every FAILURE_CAUSE_CODES entry.
# Reference: https://github.com/automatic-ripping-machine/automatic-ripping-machine/wiki/MakeMKV-Codes
_DIAGNOSTIC_MSG_CODES = frozenset({1002, 3032, TITLE_FAIL_CODE, 5037}) | FAILURE_CAUSE_CODES

# Codes logged at WARNING. The read/write/create errors carry no error bit in
# their flags field (MakeMKV sends them with 0 or 0x1000000, a bit it also sets
# on "Title #N was added"), so they are listed by code.
_ERROR_MSG_CODES = FAILURE_CAUSE_CODES | {3032, TITLE_FAIL_CODE}
# The flags field's dialog kind (makemkv-oss apdefs.h AP_UIMSG_BOX_MASK) and
# AP_UIMSG_BOXERROR: MakeMKV would show the message in an error box (e.g.
# MSG:5037 "Copy complete. 1 titles saved, 4 failed.").
_MSG_BOX_MASK = 3854
_MSG_BOX_ERROR = 516

# The longest MakeMKV cause appended to a title's failure reason.
MAX_CAUSE_CHARS = 200


def parse_progress_fractions(line: str) -> tuple[float, float] | None:
    """Return `(current/max, total/max)`, each clamped to [0, 1], from a PRGV line, or None.

    `current/max` is the current operation's progress, which resets at each
    title in `mkv ... all` mode; `total/max` is the whole disc's.
    """
    m = _PRGV_RE.match(line.strip())
    if not m:
        return None
    current, total, max_ = (int(g) for g in m.groups())
    if max_ <= 0:
        return None
    return min(1.0, max(0.0, current / max_)), min(1.0, max(0.0, total / max_))


def parse_msg_args(line: str) -> tuple[int, list[str]] | None:
    """Parse a MSG: line into (code, args). args is the list of trailing
    quoted strings *after* the rendered text and format string — i.e.
    the substitution arguments. Returns None if the line isn't a MSG.
    """
    header = _MSG_HEADER_RE.match(line.strip())
    if not header:
        return None
    code = int(header.group(1))
    quoted = [m.group(1) for m in QUOTED_ARG_RE.finditer(line)]
    # args[0] = rendered text, args[1] = format string, args[2:] = substitution values.
    args = [a.replace('\\"', '"') for a in quoted[2:]]
    return code, args


def _parse_rendered_msg(line: str) -> tuple[int, int, str] | None:
    """Return `(code, flags, rendered_text)` for a MSG: line that carries its rendered text, or None."""
    header = _MSG_HEADER_RE.match(line.strip())
    if not header:
        return None
    quoted = QUOTED_ARG_RE.search(line)
    if quoted is None:
        return None
    return int(header.group(1)), int(header.group(2)), quoted.group(1).replace('\\"', '"')


def parse_diagnostic_msg(line: str) -> tuple[int, str] | None:
    """If `line` is a MSG: line whose code is in _DIAGNOSTIC_MSG_CODES,
    return (code, rendered_text). Otherwise None.

    Used by `compose_error` to surface MakeMKV-side reasons when the
    overall rip exits non-zero (or exits 0 but produces no files).
    """
    msg = _parse_rendered_msg(line)
    if msg is None or msg[0] not in _DIAGNOSTIC_MSG_CODES:
        return None
    return msg[0], msg[2]


def parse_failure_cause(line: str) -> str | None:
    """The rendered text of a MSG: line whose code is in FAILURE_CAUSE_CODES, else None."""
    msg = _parse_rendered_msg(line)
    if msg is None or msg[0] not in FAILURE_CAUSE_CODES:
        return None
    return msg[2]


def parse_error_msg(line: str) -> tuple[int, str] | None:
    """`(code, rendered_text)` of a MSG: line that reports an error, by its code or its error-box flags; else None."""
    msg = _parse_rendered_msg(line)
    if msg is None:
        return None
    code, flags, text = msg
    if code in _ERROR_MSG_CODES or flags & _MSG_BOX_MASK == _MSG_BOX_ERROR:
        return code, text
    return None


def title_failure_reason(failure: str, failure_args: list[str], cause: str | None) -> str:
    """A MSG:5003 failure text followed by the MakeMKV cause that preceded it, when there was one.

    The output path the failure already names is written as "the file" in the cause, and the
    cause is cut to MAX_CAUSE_CHARS.
    """
    if cause is None:
        return failure
    for arg in failure_args:
        if "/" in arg:
            cause = cause.replace(f"'{arg}'", "the file")
    if len(cause) > MAX_CAUSE_CHARS:
        cause = cause[: MAX_CAUSE_CHARS - 3] + "..."
    return f"{failure}: {cause}"


def parse_prgt_title(line: str) -> int | None:
    """If `line` is a PRGT whose text announces "Saving title N to
    MKV file", return N. Otherwise None.

    Defensive — empirically silent in `mkv all` mode on MakeMKV 1.18.3
    (PRGC:5017 is the actual per-title signal there; see
    `parse_prgc_save_position`). Kept for older versions / per-title
    invocation modes that may still emit this milestone.
    """
    m = PRGT_RE.match(line.strip())
    if not m:
        return None
    text = m.group(3)
    # Filter on "saving" to avoid matching e.g. "Reading information for title 3".
    if "saving" not in text.lower():
        return None
    title_match = _PRGT_SAVING_TITLE_RE.search(text)
    if not title_match:
        return None
    return int(title_match.group(1))


def parse_prgc_save_position(line: str) -> int | None:
    """If `line` is a PRGC:5017 ("Saving to MKV file") line, return the
    0-based output position from its second field. Otherwise None.

    In `mkv all` mode MakeMKV emits one PRGC:5017 per title save start,
    with the second field stepping 0, 1, 2, … through the eligible
    titles in rip order. That position matches the `_tNN.mkv` filename
    suffix and indexes into the dispatcher's `eligible_source_indexes`.
    """
    m = _PRGC_SAVE_TITLE_RE.match(line.strip())
    if not m:
        return None
    return int(m.group(1))


def extract_output_number_from_msg5003(args: list[str]) -> int | None:
    """The "title N" of a MSG:5003 ("Failed to save title %1 to file %2").

    In `mkv ... all` mode N is the title's output number, the same as its
    `_tNN.mkv` suffix and its PRGC:5017 position, not the source title index.
    MSG:5003 args vary slightly across MakeMKV versions, so take the first
    arg that parses cleanly as an int."""
    for a in args:
        try:
            return int(a)
        except ValueError:
            continue
    return None


@dataclass(frozen=True)
class CopyComplete:
    """The counts in a makemkvcon end-of-run summary."""

    saved: int
    failed: int


def parse_copy_complete(line: str) -> CopyComplete | None:
    """The saved and failed counts of a MSG:5036/5037 end-of-run line; None for any other line, or when the counts
    cannot be read (a run that cannot be read as complete is not treated as one)."""
    parsed = parse_msg_args(line)
    if parsed is None or parsed[0] not in COPY_COMPLETE_CODES:
        return None
    code, args = parsed
    wanted = 2 if code == 5037 else 1
    try:
        counts = [int(a) for a in args[:wanted]]
    except ValueError:
        return None
    if len(counts) < wanted:
        return None
    return CopyComplete(saved=counts[0], failed=counts[1] if code == 5037 else 0)
