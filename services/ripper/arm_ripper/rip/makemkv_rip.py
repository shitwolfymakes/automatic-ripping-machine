"""Single-invocation MakeMKV rip.

`rip_disc` shells out to `makemkvcon mkv ... all <outdir>` exactly once
per disc. The drive stays open for the entire rip, so
there is no between-titles gap for SCSI NOT_READY or USB autosuspend
to hit.

Per-title attribution is reconstructed from the robot stream:
  - PRGC:5017 ("Saving to MKV file") lines fire once at the start of
    every title save; the second field is the *output position* (0-based)
    that matches the `_tNN.mkv` filename suffix and indexes into
    `eligible_source_indexes` to recover the source title index. This
    is the primary per-title milestone in `mkv all` mode (confirmed
    empirically against MakeMKV 1.18.3 — the older PRGT "Saving title
    #N" milestone never fires in this mode).
  - PRGV gives [0..1] fractional progress; its disc-overall `total/max`
    drives `on_disc_progress` for the whole save phase, and the saving title's `current/max` drives
    `on_title_progress` just before it.
  - MSG:5003 lines tell us a title failed (with reason). Its "title N"
    is the same output number as the `_tNN.mkv` suffix.
  - Post-exit, we walk `output_dir` for `title_tNN.mkv` files: the file
    numbered NN belongs to `eligible_source_indexes[NN]` and means
    success; an attempted title with no file means failure (reason from
    MSG:5003 if any, otherwise "no .mkv produced").

Tracks that were *not* attempted by makemkvcon (below `--minlength`)
never appear in the result map; the dispatcher decides what to do
with them (typically: mark FAILED with "skipped: below minlength").
"""

import asyncio
import contextlib
import logging
import re
from dataclasses import dataclass
from pathlib import Path

from arm_ripper.rip.makemkv_process import run_makemkvcon
from arm_ripper.rip.makemkv_selection import keep_mvc_environment
from arm_ripper.rip.makemkv_settle import RunWatch
from arm_ripper.rip.makemkv_stream import (
    OnDiscProgress,
    OnTitleDone,
    OnTitleProgress,
    OnTitleStart,
    ParserState,
    RipCallbacks,
    finish_pending_titles,
)
from arm_ripper.rip.result import RipResult
from arm_ripper.source import makemkv_source_url

logger = logging.getLogger("arm_ripper.rip.makemkv")

OUTPUT_FILE_RE = re.compile(r"_t(\d+)\.mkv$", re.IGNORECASE)


def output_files_by_number(output_dir: Path) -> dict[int, Path]:
    """Return the `.mkv` files MakeMKV produced, keyed by their `_tNN`
    suffix (the per-rip output number).

    MakeMKV in `mkv ... all <outdir>` mode writes files named
    `<volume_label>_tNN.mkv` (or `<custom_template>_tNN.mkv` if the
    user has tweaked their MakeMKV profile). The suffix `NN` is the
    *position in the eligible-rip output*, not the source title index.
    Example: a Blu-ray with source titles {0, 1, 2, ...} where only
    titles 0 and 2 met `--minlength` produces `<label>_t00.mkv`
    (= source 0) and `<label>_t01.mkv` (= source 2).

    Files without a parseable `_tNN.mkv` suffix (legacy strays, partial
    writes from a crashed earlier run, etc.) are skipped.
    """
    files: dict[int, Path] = {}
    for f in output_dir.glob("*.mkv"):
        m = OUTPUT_FILE_RE.search(f.name)
        if m:
            files[int(m.group(1))] = f
    return files


@dataclass
class RipDiscResult:
    """Outcome of one `rip_disc` invocation.

    `overall_error` is set when makemkvcon itself failed (non-zero exit,
    timeout, exec error). When `overall_error` is None the rip ran to
    completion; per-title outcomes live in `titles` and the dispatcher
    looks them up to attribute success/failure to track records.
    """

    overall_error: str | None
    titles: dict[int, RipResult]


def _mkv_all_command(device_path: str, output_dir: Path, minlength_seconds: int) -> list[str]:
    """The `makemkvcon mkv … all` argv: every title at or above `minlength_seconds`, in one invocation."""
    return [
        "makemkvcon",
        "mkv",
        "--robot",
        "--progress=-stdout",
        f"--minlength={minlength_seconds}",
        makemkv_source_url(device_path),
        "all",
        str(output_dir),
    ]


def _mkv_title_command(device_path: str, output_dir: Path, title: int, minlength_seconds: int) -> list[str]:
    """The `makemkvcon mkv … <title>` argv for one source title.

    `minlength_seconds` is the minimum the scan's `info` listed titles with: MakeMKV numbers titles after its
    minimum-length filter, so any other minimum would number them differently from the scan, and `title` would name
    another title. The caller has already picked `title` by the rip's minimum, which is never below it.
    """
    return [
        "makemkvcon",
        "mkv",
        "--robot",
        "--progress=-stdout",
        f"--minlength={minlength_seconds}",
        makemkv_source_url(device_path),
        str(title),
        str(output_dir),
    ]


def _attribute_outputs(output_dir: Path, eligible: list[int], first_output_number: int = 0) -> dict[int, RipResult]:
    """Credit each eligible source index with its output file: `_tNN` with NN = `first_output_number` + its
    position in the eligible list (0 for `mkv all`, the title itself for a run of one title).

    An eligible title without its file gets no entry; files numbered past the eligible list stay unclaimed
    (stragglers MakeMKV picked up that we didn't expect) and remain on disk for inspection.
    """
    titles_out: dict[int, RipResult] = {}
    output_files = output_files_by_number(output_dir)

    for position, source_idx in enumerate(eligible):
        file_path = output_files.get(first_output_number + position)
        if file_path is None:
            continue
        size = file_path.stat().st_size
        titles_out[source_idx] = RipResult(
            ok=True,
            output_path=file_path,
            size_bytes=size,
        )
    return titles_out


def _failed_titles(state: ParserState, eligible: list[int], ripped: dict[int, RipResult]) -> dict[int, RipResult]:
    """Failures for titles without a file.

    A captured MSG:5003 reason comes first, then a generic "produced no .mkv" for each eligible title left over.
    """
    failed: dict[int, RipResult] = {}
    # A title MSG:5003 named, with no file, fails with that reason.
    for title_idx, ts in state.titles.items():
        if title_idx in ripped:
            continue
        if ts.fail_reason:
            failed[title_idx] = RipResult(ok=False, error=ts.fail_reason)

    # Eligible source indexes that didn't get a file *and* don't have
    # a captured failure reason are surfaced as a generic "produced no
    # .mkv" failure so the dispatcher can mark the track FAILED rather
    # than silently dropping it.
    for source_idx in eligible:
        if source_idx in ripped or source_idx in failed:
            continue
        failed[source_idx] = RipResult(
            ok=False,
            error="makemkvcon exited 0 but produced no .mkv for this title",
        )
    return failed


async def rip_disc(
    device_path: str,
    output_dir: Path,
    *,
    minlength_seconds: int = 120,
    eligible_source_indexes: list[int] | None = None,
    on_title_start: OnTitleStart | None = None,
    on_title_progress: OnTitleProgress | None = None,
    on_disc_progress: OnDiscProgress | None = None,
    on_title_done: OnTitleDone | None = None,
    stop: asyncio.Event | None = None,
    title: int | None = None,
    end_on_completion: bool = False,
    keep_3d: bool = False,
) -> RipDiscResult:
    """Rip every title with duration ≥ `minlength_seconds` from the disc
    in `device_path` to `output_dir`. Single makemkvcon invocation; the
    drive stays open for the duration of the rip.

    `eligible_source_indexes` is the list of *source* title indexes
    the dispatcher expects MakeMKV to rip — i.e. those whose duration
    is ≥ `minlength_seconds`, sorted ascending. Required for correct
    attribution because MakeMKV's `mkv all` output filenames carry an
    output-position suffix (`_t00`, `_t01`, ...) rather than the
    source title index, and the robot stream emits no per-title MSG /
    PRGT we can rely on (empirically silent on MakeMKV 1.17.5+ in
    `mkv all` mode). We pair `eligible_source_indexes[i]` with the
    file whose suffix is `_t{i:02d}` to get back to source-index
    keys. Pass `None` (or `[]`) only if the caller will handle
    attribution itself; the result will have an empty `titles` dict.

    `stop`, when set mid-rip, kills makemkvcon and returns STOPPED_ERROR as
    the overall error (see run_makemkvcon).

    `title` rips only that source title (`mkv … <title>`) instead of `all`,
    numbered as the scan numbered it (see `_mkv_title_command`); the caller passes
    `eligible_source_indexes=[title]`. MakeMKV names that run's one file after
    the title (`_t{title}`), not `_t00`, so it is credited by that number.

    `end_on_completion` ends makemkvcon once it has said the copy is complete and its output files are closed, instead
    of waiting for it to exit (see run_makemkvcon); the titles are attributed as for any other end.

    `keep_3d` runs makemkvcon with a selection that includes MVC video, so a 3D title keeps its dependent view
    (see makemkv_selection); otherwise MakeMKV's own default selection applies.

    Returns a `RipDiscResult` whose `titles` dict maps source title
    index to a RipResult. The dispatcher cross-references this with
    the user's track selection: titles in the dict with ok=True got
    their files; titles absent (despite being eligible) didn't render
    and are FAILED.
    """
    output_dir.mkdir(parents=True, exist_ok=True)
    if title is None:
        cmd = _mkv_all_command(device_path, output_dir, minlength_seconds)
        logger.debug("makemkvcon mkv all device=%s outdir=%s minlength=%ds", device_path, output_dir, minlength_seconds)
    else:
        cmd = _mkv_title_command(device_path, output_dir, title, minlength_seconds)
        logger.debug(
            "makemkvcon mkv title %d device=%s outdir=%s minlength=%ds",
            title,
            device_path,
            output_dir,
            minlength_seconds,
        )

    eligible = eligible_source_indexes or []
    # `mkv all` numbers the eligible titles' files from 0; a run of one title numbers its file after that title.
    first_output_number = 0 if title is None else title
    watch = RunWatch(
        output_dir=output_dir,
        outputs=lambda: list(output_files_by_number(output_dir).values()),
        expected_files=len(eligible),
        end_on_completion=end_on_completion and bool(eligible),
    )
    state = ParserState()
    callbacks = RipCallbacks(
        on_title_start=on_title_start,
        on_title_progress=on_title_progress,
        on_disc_progress=on_disc_progress,
        on_title_done=on_title_done,
    )
    with keep_mvc_environment() if keep_3d else contextlib.nullcontext() as env:
        error = await run_makemkvcon(
            cmd,
            state,
            callbacks=callbacks,
            eligible_source_indexes=eligible_source_indexes,
            first_output_number=first_output_number,
            stop=stop,
            watch=watch,
            env=env,
        )
    if error is not None:
        return RipDiscResult(overall_error=error, titles={})

    await finish_pending_titles(state, on_title_done)

    titles_out = _attribute_outputs(output_dir, eligible, first_output_number)

    titles_out.update(_failed_titles(state, eligible, titles_out))

    return RipDiscResult(overall_error=None, titles=titles_out)
