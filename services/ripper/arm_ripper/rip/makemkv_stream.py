"""The makemkvcon robot-stream state machine.

Reads each output line, keeps per-title state and fires the rip callbacks.
"""

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from arm_common import log_event
from arm_common.log_format import quarter_crossed
from arm_ripper.rip.makemkv_robot import (
    PRGT_RE,
    QUOTED_ARG_RE,
    TITLE_FAIL_CODE,
    CopyComplete,
    extract_output_number_from_msg5003,
    parse_copy_complete,
    parse_diagnostic_msg,
    parse_error_msg,
    parse_failure_cause,
    parse_msg_args,
    parse_prgc_save_position,
    parse_prgt_title,
    parse_progress_fractions,
    title_failure_reason,
)
from arm_ripper.rip_events import title_progress_message, title_started_message

logger = logging.getLogger("arm_ripper.rip.makemkv")

# A damaged disc sends one MSG:2003 per bad sector; the first few of a code name the cause.
MAX_DIAGNOSTICS_PER_CODE = 3

OnTitleStart = Callable[[int], Awaitable[None]]
# Fired the instant title N's save phase is known to be complete:
# either when PRGC:5017,N+1 transitions us off title N (MakeMKV has
# moved to the next title — N's file is finalised) or, for the last
# title in the rip, when makemkvcon exits cleanly. The dispatcher uses
# this to PATCH each Track DONE with size + output_path as it finishes
# instead of waiting for the whole `mkv all` invocation to end.
OnTitleDone = Callable[[int], Awaitable[None]]
# Fired with the disc-overall PRGV `total/max` fraction for every PRGV
# line of the save phase, so the dashboard bar fills once from 0 to
# 100 % across the whole disc. See `_OpticalRip._on_disc_progress` for
# the track id each report names.
OnDiscProgress = Callable[[float], Awaitable[None]]
# Fired with the source index of the title MakeMKV is saving (None when none has
# been announced) and its own PRGV `current/max` fraction, just before
# `on_disc_progress` for the same PRGV line, so a listener can report both
# figures together and tell which title they belong to.
OnTitleProgress = Callable[[int | None, float], None]


@dataclass(frozen=True)
class RipCallbacks:
    """The progress callbacks a makemkvcon run reports through; each is optional."""

    on_title_start: OnTitleStart | None = None
    on_title_progress: OnTitleProgress | None = None
    on_disc_progress: OnDiscProgress | None = None
    on_title_done: OnTitleDone | None = None


@dataclass
class _TitleState:
    """Per-title state reconstructed from the stream."""

    fail_reason: str | None = None
    started_emitted: bool = False
    done_emitted: bool = False


@dataclass
class ParserState:
    """Shared mutable state for the stream parser. Callbacks fire from
    inside the streamer task; the dispatcher resolves title_index →
    TrackView upstream of us."""

    titles: dict[int, _TitleState] = field(default_factory=dict)
    current_title: int | None = None
    diagnostics: list[str] = field(default_factory=list)
    # Flips True when MakeMKV emits PRGT:5024 "Saving all titles to MKV
    # files" (the save phase boundary). Pre-rip PRGV events have a
    # `total/max` channel that reaches ~70-80% during analyse/decrypt
    # but isn't *rip* progress; firing the disc-overall fallback for
    # those would publish a misleading 70-80% to the dashboard then
    # snap to 0% when the save phase starts, breaking the ETA
    # baseline (rips store sees a sustained negative pctDelta and
    # holds ETA null until the bar climbs back past the pre-rip peak).
    save_phase_started: bool = False
    # The highest quarter (25/50/75/100) of the current title's own
    # progress already logged; reset when PRGC:5017 or PRGT starts a new title.
    title_logged_pct: int = 0
    # Set when MakeMKV emits MSG:5021 (the binary's hard-coded 60-day
    # beta kill-switch). The streamer kills the subprocess as soon as
    # this is seen so a 6-hour RIP_TIMEOUT_SECONDS doesn't run out.
    # See docs/user/MakeMKV-Ripper.md § Failure modes.
    binary_expired: bool = False
    # The last MakeMKV failure cause (read/write/create error, see
    # FAILURE_CAUSE_CODES) seen since the current title started; a MSG:5003
    # names it after its own text.
    pending_cause: str | None = None
    # How many diagnostics of each MSG code were kept (at most
    # MAX_DIAGNOSTICS_PER_CODE) and how many error MSG lines of each code were
    # seen (the first is logged at warning, the rest counted in one summary).
    diagnostic_counts: dict[int, int] = field(default_factory=dict)
    error_counts: dict[int, int] = field(default_factory=dict)
    # When each line arrived, on `clock`, so a run can tell how long its output has been quiet and when it said it was
    # complete. `completed` is set the first time the run says so, by MSG:5036/5037 or by the save reaching 100 %.
    clock: Callable[[], float] = field(default=time.monotonic, compare=False)
    last_line_at: float | None = field(default=None, compare=False)
    copy_complete: CopyComplete | None = None
    copy_complete_at: float | None = None
    save_full_at: float | None = None
    completed: asyncio.Event = field(default_factory=asyncio.Event, compare=False)


async def _call_safely(label: str, callback: Callable[..., Awaitable[None]], *args: Any) -> None:
    """Await `callback(*args)`; a raise is logged at debug as "<label> callback raised: <exc>" and swallowed."""
    try:
        await callback(*args)
    except Exception as exc:
        logger.debug("%s callback raised: %s", label, exc)


async def _emit_title_start(
    state: ParserState,
    title_idx: int,
    on_title_start: OnTitleStart | None,
) -> None:
    """Set current_title and fire on_title_start exactly once per title."""
    state.current_title = title_idx
    ts = state.titles.setdefault(title_idx, _TitleState())
    if ts.started_emitted:
        return
    ts.started_emitted = True
    if on_title_start is not None:
        await _call_safely("title start", on_title_start, title_idx)


async def _emit_title_done(
    state: ParserState,
    title_idx: int,
    on_title_done: OnTitleDone | None,
) -> None:
    """Fire on_title_done exactly once per title."""
    ts = state.titles.setdefault(title_idx, _TitleState())
    if ts.done_emitted:
        return
    ts.done_emitted = True
    if on_title_done is not None:
        await _call_safely("title done", on_title_done, title_idx)


class _LineParser:
    """Applies makemkvcon robot lines one at a time to the parser state, firing the rip callbacks."""

    def __init__(
        self,
        proc: asyncio.subprocess.Process,
        state: ParserState,
        callbacks: RipCallbacks,
        eligible: list[int],
        gate_disc_progress: bool,
        first_output_number: int = 0,
    ) -> None:
        self._proc = proc
        self._state = state
        self._callbacks = callbacks
        self._eligible = eligible
        self._first_output_number = first_output_number
        self._gate_disc_progress = gate_disc_progress

    async def feed(self, line: str) -> None:
        """Apply one non-blank robot line through the first handler that takes it.

        Order matters: MSG:5021 is checked before everything else, and a PRGT title line before a generic milestone.
        """
        for apply in (
            self._apply_expiry,
            self._apply_progress,
            self._apply_save_position,
            self._apply_title_line,
            self._apply_milestone,
            self._apply_copy_complete,
            self._apply_msg,
        ):
            if await apply(line):
                return

    async def _apply_expiry(self, line: str) -> bool:
        """MSG:5021 (the binary's kill switch), the first time it appears: record it and kill makemkvcon."""
        # Hard-coded 60-day kill-switch in the makemkv-bin blob. Kill the
        # subprocess so the 6-hour RIP_TIMEOUT_SECONDS doesn't fire — the
        # caller checks state.binary_expired to surface a distinct error.
        # See docs/user/MakeMKV-Ripper.md § Failure modes.
        if not self._state.binary_expired and line.startswith("MSG:5021,"):
            self._state.binary_expired = True
            self._state.diagnostics.append(line)
            self._proc.kill()
            return True
        return False

    async def _apply_progress(self, line: str) -> bool:
        """PRGV: log the title's quarter steps and report the disc-overall fraction, once the save phase has begun."""
        # PRGV carries two channels: `current/max` for the current
        # operation (it resets at each title) and `total/max` for the
        # whole disc. The bar shows the whole disc, so only `total/max`
        # is reported; `current/max` is read only to log each title's
        # own quarter steps. The pre-rip analyse phase can reach 70-80 %
        # before the save phase resets it to 0, so PRGV before the save
        # phase (PRGT:5024, or a title announced by PRGC:5017) is dropped.
        fractions = parse_progress_fractions(line)
        if fractions is None:
            return False
        self._note_save_full(*fractions)
        if self._saving():
            await self._report_progress(*fractions)
        return True

    async def _report_progress(self, title_fraction: float, disc_fraction: float) -> None:
        """Log the title's quarter step, then send the title's own fraction and the disc-overall fraction to their
        callbacks, in that order; the title's goes with its source index."""
        self._log_title_progress(title_fraction)
        if self._callbacks.on_title_progress is not None:
            self._notify_title_progress(self._callbacks.on_title_progress, title_fraction)
        if self._callbacks.on_disc_progress is not None:
            await _call_safely("disc progress", self._callbacks.on_disc_progress, disc_fraction)

    def _notify_title_progress(self, callback: OnTitleProgress, title_fraction: float) -> None:
        """Call the synchronous title-progress listener; a raise is logged at debug and swallowed, so the disc report
        that follows still goes."""
        try:
            callback(self._state.current_title, title_fraction)
        except Exception as exc:
            logger.debug("title progress callback raised: %s", exc)

    def _log_title_progress(self, title_fraction: float) -> None:
        """Log `title.progress` when the current title's own progress crosses a 25 % step."""
        title_idx = self._state.current_title
        if title_idx is None:
            return
        quarter = quarter_crossed(self._state.title_logged_pct, title_fraction * 100)
        if quarter is None:
            return
        self._state.title_logged_pct = quarter
        log_event(
            logger,
            "title.progress",
            title_progress_message(title_idx, quarter),
            title_index=title_idx,
            percent=quarter,
        )

    def _saving(self) -> bool:
        """The save phase has begun (or this run has no analyse phase to skip)."""
        return self._state.save_phase_started or self._state.current_title is not None or not self._gate_disc_progress

    def _note_save_full(self, cur_frac: float, total_frac: float) -> None:
        """The first PRGV of the save phase with both `current` and `total` at `max`: record when the whole run's save
        reached 100 %. `current` alone reaches `max` at the end of every title of an `mkv all` run."""
        in_save_phase = self._state.save_phase_started or self._state.current_title is not None
        if cur_frac >= 1.0 and total_frac >= 1.0 and in_save_phase and self._state.save_full_at is None:
            self._state.save_full_at = self._state.last_line_at
            self._state.completed.set()

    async def _apply_save_position(self, line: str) -> bool:
        """PRGC:5017: map the output position to its source title and start it, ending the previous one."""
        # PRGC:5017 — primary per-title signal in `mkv all` mode. The
        # second field is the output position (0-based) which we map
        # back to a source title index via the eligible list.
        out_pos = parse_prgc_save_position(line)
        if out_pos is not None:
            if 0 <= out_pos < len(self._eligible):
                source_idx = self._eligible[out_pos]
                # Transition signal: the previous title (if any) is now
                # finalised on disk — MakeMKV has closed its file and
                # moved on. Fire on_title_done before the next start so
                # the dispatcher can PATCH N=DONE before N+1 goes
                # IN_PROGRESS, keeping the lifecycle ordering clean.
                if self._state.current_title is not None and self._state.current_title != source_idx:
                    await _emit_title_done(self._state, self._state.current_title, self._callbacks.on_title_done)
                if self._state.current_title != source_idx:
                    self._log_title_started(source_idx)
                await _emit_title_start(self._state, source_idx, self._callbacks.on_title_start)
            else:
                logger.warning(
                    "PRGC:5017 output position %d out of range (eligible has %d entries)",
                    out_pos,
                    len(self._eligible),
                )
            return True
        return False

    def _log_title_started(self, source_idx: int) -> None:
        """Reset the per-title quarter tracking and failure cause for a new title and log its `title.started`.

        The line names the title's file position, so a title outside the eligible list logs none.
        """
        self._state.title_logged_pct = 0
        self._state.pending_cause = None
        if source_idx not in self._eligible:
            return
        position = self._eligible.index(source_idx) + 1
        log_event(
            logger,
            "title.started",
            title_started_message(source_idx, position, len(self._eligible)),
            title_index=source_idx,
            file_position=position,
            file_count=len(self._eligible),
        )

    async def _apply_title_line(self, line: str) -> bool:
        """A PRGT "Saving title N" line: start that title."""
        # PRGT — defensive fallback for older MakeMKV / per-title mode
        # which sometimes emits "Saving title N" instead of (or in
        # addition to) PRGC:5017. Guarded by `started_emitted` so a
        # late PRGT doesn't reset progress on a title PRGC already
        # opened.
        title_idx = parse_prgt_title(line)
        if title_idx is None:
            return False
        if not self._started(title_idx):
            self._log_title_started(title_idx)
        await _emit_title_start(self._state, title_idx, self._callbacks.on_title_start)
        return True

    def _started(self, title_idx: int) -> bool:
        """The title has already been started by an earlier PRGC:5017 or PRGT line."""
        title = self._state.titles.get(title_idx)
        return title is not None and title.started_emitted

    async def _apply_milestone(self, line: str) -> bool:
        """Any other PRGT: log the milestone, noting the save phase start (5024)."""
        # Generic PRGT (other milestones) — log; also detect the save
        # phase boundary (PRGT:5024 "Saving all titles to MKV files")
        # which gates the disc-overall PRGV fallback.
        prgt = PRGT_RE.match(line.strip())
        if prgt:
            if prgt.group(1) == "5024":
                self._state.save_phase_started = True
            logger.info("makemkvcon milestone: %s", prgt.group(3))
            return True
        return False

    async def _apply_copy_complete(self, line: str) -> bool:
        """MSG:5036/5037, the first time it appears: record the run's own word that it is complete. Never takes the
        line (5037 is also a diagnostic), so the MSG handler still sees it."""
        done = parse_copy_complete(line)
        if done is not None and self._state.copy_complete is None:
            self._state.copy_complete = done
            self._state.copy_complete_at = self._state.last_line_at
            self._state.completed.set()
        return False

    async def _apply_msg(self, line: str) -> bool:
        """A MSG line: keep diagnostics and the pending failure cause, capture a MSG:5003 title failure, and log it."""
        if not line.startswith("MSG:"):
            return False
        diag = parse_diagnostic_msg(line)
        if diag is not None:
            self._keep_diagnostic(*diag)
        cause = parse_failure_cause(line)
        if cause is not None:
            self._state.pending_cause = cause
        attributed = self._capture_title_failure(line)
        warned = self._log_msg(line)
        if not attributed:
            _log_unattributed_failure(line, already_warned=warned)
        return True

    def _keep_diagnostic(self, code: int, text: str) -> None:
        """Add a diagnostic to the state unless MAX_DIAGNOSTICS_PER_CODE of its code are already kept."""
        kept = self._state.diagnostic_counts.get(code, 0)
        if kept < MAX_DIAGNOSTICS_PER_CODE:
            self._state.diagnostic_counts[code] = kept + 1
            self._state.diagnostics.append(text)

    def _log_msg(self, line: str) -> bool:
        """Log a MSG line: the first error of its code as rendered text at warning, anything else raw at debug.
        True when it logged the warning."""
        error = parse_error_msg(line)
        if error is None:
            logger.debug("makemkvcon: %s", line)
            return False
        code, text = error
        seen = self._state.error_counts.get(code, 0) + 1
        self._state.error_counts[code] = seen
        if seen == 1:
            logger.warning("makemkvcon error: %s", text)
            return True
        logger.debug("makemkvcon: %s", line)
        return False

    def _capture_title_failure(self, line: str) -> bool:
        """Record a MSG:5003 failure on its title. False only for a MSG:5003 with no eligible title to carry it."""
        parsed = parse_msg_args(line)
        if parsed is None or parsed[0] != TITLE_FAIL_CODE:
            return True
        return self._record_title_failure(line, parsed[1])

    def _record_title_failure(self, line: str, args: list[str]) -> bool:
        """Store a MSG:5003 failure reason, with the pending MakeMKV cause, on the eligible title at its output
        number. False when the failure has no eligible title number, so nothing was stored."""
        number = extract_output_number_from_msg5003(args)
        if number is None:
            return False
        position = number - self._first_output_number
        if not 0 <= position < len(self._eligible):
            return False
        rendered = next(iter(QUOTED_ARG_RE.finditer(line)), None)
        failure = rendered.group(1).replace('\\"', '"') if rendered else "save failed"
        ts = self._state.titles.setdefault(self._eligible[position], _TitleState())
        ts.fail_reason = title_failure_reason(failure, args, self._state.pending_cause)
        return True


def _log_unattributed_failure(line: str, *, already_warned: bool) -> None:
    """Log a MSG:5003 that no eligible title carries, so the job log shows it once at warning: at debug when its
    line was already warned as the first error of its code, at warning otherwise."""
    level = logging.DEBUG if already_warned else logging.WARNING
    logger.log(level, "MSG:5003 without an eligible title number: %s", line)


def _log_repeated_errors(state: ParserState) -> None:
    """Log one warning per MSG code whose errors came more than once, counting those after the first."""
    for code, seen in state.error_counts.items():
        if seen > 1:
            logger.warning("makemkvcon: %d more MSG %d errors after the first", seen - 1, code)


async def stream_output(
    proc: asyncio.subprocess.Process,
    state: ParserState,
    callbacks: RipCallbacks,
    eligible_source_indexes: list[int] | None = None,
    gate_disc_progress: bool = True,
    first_output_number: int = 0,
) -> None:
    """Stream makemkvcon's robot output into `state`.

    MakeMKV numbers each output file `_tNN` and names that number in MSG:5003: in an `mkv all` run the eligible titles
    are numbered from 0 in order, and a run of one title numbers its file after that title. `first_output_number` is
    the first eligible title's number, so number NN belongs to eligible entry NN - `first_output_number`.
    """
    assert proc.stdout is not None
    parser = _LineParser(proc, state, callbacks, eligible_source_indexes or [], gate_disc_progress, first_output_number)
    # The count of repeated errors is logged however the stream ends: stdout closing, or the streamer cancelled on
    # a timeout, a stop or a cancelled caller.
    try:
        while True:
            raw = await proc.stdout.readline()
            if not raw:
                return
            line = raw.decode(errors="replace").rstrip()
            if not line:
                continue
            # Raw makemkvcon line → DEBUG service log, then per-job log via
            # the backend's tailer. ~30 k lines per BD rip; gated on
            # ARM_LOG_LEVEL=debug so it's free in INFO-mode operation.
            logger.debug("makemkv-raw: %s", line)
            state.last_line_at = state.clock()
            await parser.feed(line)
    finally:
        _log_repeated_errors(state)


async def finish_pending_titles(state: ParserState, on_title_done: OnTitleDone | None) -> None:
    """Emit on_title_done for every title that started but never got its done, in source-index order."""
    # Final title's on_title_done — the streamer fires done at PRGC
    # transitions, but the last title in the rip never gets a follow-up
    # PRGC:5017,N+1. Catch any started-but-not-yet-done title here so
    # the dispatcher PATCHes it DONE before rip_disc returns.
    for source_idx in sorted(state.titles):
        ts = state.titles[source_idx]
        if ts.started_emitted and not ts.done_emitted:
            await _emit_title_done(state, source_idx, on_title_done)
