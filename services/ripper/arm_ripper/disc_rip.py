"""One disc's rip across its resumes: rip every title, resume after a lost drive, report rip-complete and eject."""

import asyncio
import functools
import logging
import shutil
from pathlib import Path

import httpx

from arm_common import DiscType, RipInvocation, TrackKind, TrackStatus, with_log_context
from arm_common.enums import UNRIPPED_TRACK_STATUSES
from arm_common.rip_route import keeps_settled_titles
from arm_common.schemas import RipStartResponse, TrackView
from arm_ripper.backend_retry import BackendRetry
from arm_ripper.drive_handle import DriveHandle
from arm_ripper.makemkv_minlength import rip_min_length_seconds
from arm_ripper.drive_poll import DriveErrorKind, DriveState, classify_drive_error, read_drive_status
from arm_ripper.eject import Ejector
from arm_ripper.rip import RipResult, rip_all
from arm_ripper.rip.options import RipOptions
from arm_ripper.rip.title_cancel import TitleCancels
from arm_ripper.rip.track_callbacks import TrackTransfer, TransferStats
from arm_ripper.source import is_file_source
from arm_ripper.ws_client import WSClient

# The moved code keeps the job controller's logger name so existing log filters and log text stay the same.
logger = logging.getLogger("arm_ripper.job_controller")

EJECT_GRACE_SECONDS = 3.0
# A DVD/BD drive that drops off the bus mid-rip (a USB enclosure reset; it
# often re-enumerates under a new srN): how long the rip waits for it to come
# back with the disc readable before finishing the job as partial, how often
# it looks, and how many times one rip may resume.
DEVICE_RETURN_WAIT_SECONDS = 180.0
DEVICE_WATCH_INTERVAL_SECONDS = 1.0
MAX_DEVICE_RESUMES = 3


def _disconnect_reason(resumes: int) -> str:
    """Why the titles a lost drive left are failed: it did not come back in time, or it dropped more often than a
    rip may resume."""
    return (
        f"the drive disconnected mid-rip and did not come back within {DEVICE_RETURN_WAIT_SECONDS:.0f}s"
        if resumes < MAX_DEVICE_RESUMES
        else f"the drive disconnected mid-rip {resumes + 1} times; giving up"
    )


def _resumable(disc_type: DiscType, device_path: str, tracks: list[TrackView]) -> bool:
    """Whether a rip can wait out its drive dropping off the bus and resume on the drive's new node: a DVD or BD read
    from a real drive, unless every track is a full-disc backup or dump."""
    # A DVD/BD rip whose drive drops off the bus mid-rip stops makemkvcon
    # and resumes on the drive's new node instead of failing every
    # remaining title. ISO and folder sources have no bus to drop.
    return (
        disc_type in (DiscType.DVD, DiscType.BLURAY)
        and not is_file_source(device_path)
        and not all(t.kind in (TrackKind.DISC_BACKUP, TrackKind.DATA_DUMP) for t in tracks)
    )


def _skipped_ids(tracks: list[TrackView]) -> set[str]:
    """The ids of the tracks the backend holds SKIPPED or CANCELLED: never to be read, so settled from the first
    pass."""
    return {t.id for t in tracks if t.status in UNRIPPED_TRACK_STATUSES}


def _done_fields(result: RipResult) -> dict[str, object]:
    """The track patch for a finished title: DONE, plus each of its output path, size and duration that the
    rip reported."""
    fields: dict[str, object] = {"status": TrackStatus.DONE}
    if result.output_path is not None:
        fields["output_path"] = str(result.output_path)
    if result.size_bytes is not None:
        fields["size_bytes"] = result.size_bytes
    if result.duration_seconds is not None:
        fields["duration_seconds"] = result.duration_seconds
    return fields


def _progress_payload(
    track_id: str,
    fraction: float,
    stats: TransferStats | None,
    track_transfer: TrackTransfer | None = None,
    *,
    attempts: int,
) -> dict[str, object]:
    """The WS progress payload for a track: its (disc-wide) percentage, plus the byte detail and rounded rate of a
    copy when the rip reports them.

    `track_transfer` adds the active track's own figures: `track_pct` (0-100, 1 dp), `track_attempts` (the track's
    `attempts`, so the UI can drop a figure from an earlier attempt) and, when its size is known, `track_bytes_done`,
    `track_bytes_total`, `track_rate_bps` (rounded) and `track_eta_seconds` (None when nothing is moving)."""
    payload: dict[str, object] = {
        "track_id": track_id,
        "progress_pct": round(fraction * 100, 1),
    }
    if stats is not None:
        # Byte detail for a copy (the full-disc dump): the UI shows
        # "X of Y GB at R MB/s" and derives the ETA from the rate.
        payload["bytes_done"] = stats["bytes_done"]
        payload["bytes_total"] = stats["bytes_total"]
        payload["rate_bps"] = round(stats["rate_bps"]) if stats["rate_bps"] is not None else None
    if track_transfer is not None:
        payload.update(_track_fields(track_transfer, attempts))
    return payload


def _track_fields(transfer: TrackTransfer, attempts: int) -> dict[str, object]:
    """The `track_*` payload keys for the active track's figures; the byte, rate and ETA keys only when its size is
    known."""
    fields: dict[str, object] = {
        "track_pct": round(transfer["track_fraction"] * 100, 1),
        "track_attempts": attempts,
    }
    if "track_bytes_total" in transfer:
        fields["track_bytes_done"] = transfer["track_bytes_done"]
        fields["track_bytes_total"] = transfer["track_bytes_total"]
        fields["track_rate_bps"] = round(transfer["track_rate_bps"])
        fields["track_eta_seconds"] = transfer["track_eta_seconds"]
    return fields


class DiscRip:
    """One disc's rip across its resumes: rip every title, leave the titles a lost drive cut short for one more pass
    on the drive's new node, then report rip-complete and eject."""

    def __init__(
        self,
        *,
        backend: BackendRetry,
        ws: WSClient | None,
        ejector: Ejector,
        device: DriveHandle,
        default_min_length_seconds: int,
        output_dir: Path,
        job_id: str,
        disc_type: DiscType,
        device_path: str,
        rip_start: RipStartResponse,
        restart_resume: bool = False,
    ) -> None:
        self._backend = backend
        self._ws = ws
        self._ejector = ejector
        self._device = device
        self._job_id = job_id
        self._disc_type = disc_type
        # The node at rip start; the shared handle's `current` is the live one.
        self._start_path = device_path
        self._output_dir = output_dir
        self._tracks = list(rip_start.tracks)
        self._title_numbers = rip_start.title_numbers
        self._resumable = _resumable(disc_type, device_path, self._tracks)
        self._lost = asyncio.Event()
        # Track ids whose title the lost drive left unfinished, and the files
        # of every title that finished (kept across a resume). A rip resumed
        # after a restart starts with the titles the backend kept DONE; a rip
        # that reads the whole disc again (CD, data, backup) keeps none of
        # their files, since its settled tracks get new ones.
        self._unfinished: set[str] = set()
        self._restart_resume = restart_resume
        settled = [t for t in self._tracks if t.status == TrackStatus.DONE]
        self._settled_at_start = len(settled)
        keeps = keeps_settled_titles(disc_type, [t.kind for t in self._tracks])
        self._kept: set[Path] = {Path(t.output_path) for t in settled if keeps and t.output_path is not None}
        # IN_PROGRESS is sent once per track across every pass.
        self._started: set[str] = set()
        # Each track's current `attempts`: the rip-start's figure, replaced
        # when a track starts by the backend's bumped one.
        self._attempts = {t.id: t.attempts for t in self._tracks}
        # The scan's minimum comes back on rip-start; an older backend sends
        # none, and the host minimum stands in for it.
        floor = (
            rip_start.min_title_length_seconds
            if rip_start.min_title_length_seconds is not None
            else default_min_length_seconds
        )
        self._min_length_seconds = rip_min_length_seconds(rip_start.min_length_seconds, floor)
        self._rip_path = device_path
        self._rip_dir = self._output_dir
        self._skip: set[str] = {t.id for t in settled} | _skipped_ids(self._tracks)
        self._options = RipOptions(
            per_title=rip_start.rip_invocation is RipInvocation.PER_TITLE,
            end_on_completion=rip_start.end_on_completion_message,
            scan_min_length_seconds=floor,
            keep_3d_refs=frozenset(rip_start.keep_3d_refs),
        )
        self._resumes = 0
        # The titles the operator dropped mid-rip. The lock keeps a drop and a title's own report from crossing on
        # the backend: whichever lands first settles the track, and the other stands down.
        self._cancels = TitleCancels()
        self._report_lock = asyncio.Lock()
        self._settled: set[str] = set(self._skip)
        # What dropped titles' reads left in the current pass, removed once it ends (`_discard_after_pass`).
        self._dropped_outputs: list[Path] = []

    async def cancel_title(self, track_id: str, outcome: TrackStatus) -> None:
        """Drop a title from the rip with `outcome` (CANCELLED or SKIPPED): mark the track so, and stop or skip its
        read. A per-title run of the title is stopped; a queued title is skipped when the loop reaches it; in one
        `mkv all` run the read goes on and the title's output is discarded once the pass ends. A title already settled
        is left alone, as is a skip (an untick) of a title whose read has begun. The backend is asked first: a
        mark it refuses drops nothing here, so the title rips on as the backend still has it."""
        with with_log_context(track_id=track_id):
            async with self._report_lock:
                if track_id not in {t.id for t in self._tracks} or track_id in self._settled:
                    logger.info("track %s is not in this rip or already settled; not dropping it", track_id)
                    return
                if outcome is TrackStatus.SKIPPED and track_id in self._started:
                    logger.info("track %s was unticked after its read began; it is ripped", track_id)
                    return
                try:
                    await self._backend.patch_track(track_id, status=outcome)
                except httpx.HTTPStatusError as exc:
                    logger.warning(
                        "track %s: the backend refused the %s mark (%s); it rips on", track_id, outcome.value, exc
                    )
                    return
                self._cancels.cancel(track_id)
                self._settled.add(track_id)
                self._unfinished.discard(track_id)
                logger.info("track %s %s by the operator", track_id, outcome.value)

    async def _on_track_start(self, track: TrackView) -> None:
        """Mark a queued track IN_PROGRESS, once across every pass, and keep the attempt number the backend gave it; a
        dropped title stays as dropped."""
        async with self._report_lock:
            if track.status != TrackStatus.QUEUED or track.id in self._started or self._cancels.cancelled(track.id):
                return
            self._started.add(track.id)
            with with_log_context(track_id=track.id):
                started = await self._backend.patch_track(track.id, status=TrackStatus.IN_PROGRESS)
            self._attempts[track.id] = started.attempts

    async def _on_track_done(self, track: TrackView, result: RipResult) -> None:
        """Record a finished title as done, left for a resume, or failed; a dropped title's output is discarded."""
        async with self._report_lock:
            with with_log_context(track_id=track.id):
                if self._cancels.cancelled(track.id):
                    self._discard_after_pass(track, result)
                elif result.ok:
                    await self._record_ripped(track, result)
                elif self._drive_left_under_it():
                    self._leave_for_resume(track, result)
                else:
                    await self._record_failed(track, result)

    def _drive_left_under_it(self) -> bool:
        """Whether a failed title's drive went away under it (so it is left for a resume): only a resumable rip whose
        drive is already marked lost, or has left its node."""
        return self._resumable and (self._lost.is_set() or self._drive_gone(self._rip_path))

    async def _record_ripped(self, track: TrackView, result: RipResult) -> None:
        """Keep a ripped title's file and patch the track DONE."""
        if result.output_path is not None:
            self._kept.add(Path(result.output_path))
        self._settled.add(track.id)
        await self._backend.patch_track(track.id, **_done_fields(result))
        logger.debug(
            "track %s done size=%s duration=%s",
            track.id,
            result.size_bytes,
            result.duration_seconds,
        )

    def _leave_for_resume(self, track: TrackView, result: RipResult) -> None:
        """Mark the drive lost and leave the title unfinished for the resume pass."""
        # Not this title's fault: the drive went away under it.
        # Leave it for the resume rather than failing it.
        self._lost.set()
        self._unfinished.add(track.id)
        logger.info("track %s left for a resume: the drive disconnected (%s)", track.id, result.error)

    async def _record_failed(self, track: TrackView, result: RipResult) -> None:
        """Patch the track FAILED with the rip's error."""
        self._settled.add(track.id)
        await self._backend.patch_track(
            track.id,
            status=TrackStatus.FAILED,
            last_error=result.error or "unknown error",
        )
        logger.warning("track %s failed err=%s", track.id, result.error)

    async def _on_track_progress(
        self,
        track: TrackView,
        fraction: float,
        stats: TransferStats | None = None,
        track_transfer: TrackTransfer | None = None,
        /,
    ) -> None:
        """Publish a track's progress to the websocket hub, when one is connected."""
        with with_log_context(track_id=track.id):
            logger.debug("track %s progress=%.2f", track.id, fraction)
            if self._ws is not None:
                await self._ws.publish(
                    topic=f"ripper.progress.{self._job_id}",
                    event_type="ripper.progress",
                    payload=_progress_payload(
                        track.id, fraction, stats, track_transfer, attempts=self._attempts[track.id]
                    ),
                )

    def _drive_gone(self, path: str) -> bool:
        """The drive this rip runs on has left `path`: the poll loop moved the
        handle (absent, or a new node), or the node no longer answers."""
        if self._device.current != path:
            return True
        try:
            read_drive_status(path)
        except OSError as exc:
            return classify_drive_error(exc) is DriveErrorKind.ABSENT
        return False

    async def _watch_drive(self, path: str) -> None:
        """Set the lost event (which stops makemkvcon) once the drive leaves `path`.
        The poll loop keeps the handle current; this only reads it."""
        while not self._lost.is_set():
            if self._device.current != path:
                logger.warning("drive left %s mid-rip; stopping makemkvcon", path)
                self._lost.set()
                return
            await asyncio.sleep(DEVICE_WATCH_INTERVAL_SECONDS)

    async def _await_drive_return(self) -> str | None:
        """The node the drive came back on once it reports a readable disc,
        or None when it does not within DEVICE_RETURN_WAIT_SECONDS."""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + DEVICE_RETURN_WAIT_SECONDS
        while True:
            path = self._device.current
            if path is not None:
                try:
                    if read_drive_status(path) == DriveState.DISC_OK:
                        return path
                except OSError:
                    pass
            if loop.time() >= deadline:
                return None
            await asyncio.sleep(DEVICE_WATCH_INTERVAL_SECONDS)

    async def _fail_unfinished(self) -> None:
        """The drive did not come back: fail what it left, saying why."""
        reason = _disconnect_reason(self._resumes)
        logger.error("%s; %d title(s) not ripped", reason, len(self._unfinished))
        for track in self._tracks:
            async with self._report_lock:
                if track.id not in self._unfinished:
                    continue
                self._settled.add(track.id)
                with with_log_context(track_id=track.id):
                    if track.id not in self._started:
                        self._started.add(track.id)
                        await self._backend.patch_track(track.id, status=TrackStatus.IN_PROGRESS)
                    await self._backend.patch_track(track.id, status=TrackStatus.FAILED, last_error=reason)

    async def run(self) -> None:
        """Rip the disc through its resumes, then finish it."""
        self._output_dir.mkdir(parents=True, exist_ok=True)
        # A restart the boot probe did not resume reaches here through plain rip-start (the idle heartbeat) with
        # settled titles and no flag; their files must stay all the same.
        if self._restart_resume or self._settled_at_start:
            self._prepare_restart_resume()
        while True:
            await self._run_pass()
            if not (self._lost.is_set() and self._unfinished):
                break
            # The drive dropped off the bus mid-rip. Keep the disc's finished
            # titles and, once it is back, rip the rest on its new node.
            logger.warning(
                "drive disconnected mid-rip on %s; %d title(s) unfinished; waiting up to %.0fs for it to return",
                self._rip_path,
                len(self._unfinished),
                DEVICE_RETURN_WAIT_SECONDS,
            )
            returned = await self._await_drive_return() if self._resumes < MAX_DEVICE_RESUMES else None
            if returned is None:
                await self._fail_unfinished()
                break
            self._prepare_resume(returned)

        await self._finish()

    async def _run_pass(self) -> None:
        """One pass over the disc on its current node (`mkv all`, or per title as the job's rip invocation says), with a
        watcher that stops makemkvcon if the drive leaves that node (resumable rips only)."""
        watcher = asyncio.create_task(self._watch_drive(self._rip_path)) if self._resumable else None
        try:
            await rip_all(
                disc_type=self._disc_type,
                device_path=self._rip_path,
                tracks=self._tracks,
                output_dir=self._rip_dir,
                on_track_start=self._on_track_start,
                on_track_done=self._on_track_done,
                on_track_progress=self._on_track_progress,
                min_length_seconds=self._min_length_seconds,
                title_numbers=self._title_numbers,
                stop=self._lost if self._resumable else None,
                skip_track_ids=self._skip,
                drive_lost=(functools.partial(self._drive_gone, self._rip_path) if self._resumable else None),
                options=self._options,
                cancels=self._cancels,
            )
        finally:
            if watcher is not None:
                watcher.cancel()
            _remove_dropped_outputs(self._dropped_outputs)

    def _discard_after_pass(self, track: TrackView, result: RipResult) -> None:
        """Note what a dropped title's read left, for removal once the pass ends. One `mkv all` run is watched
        against the files it is to leave (`RunWatch.expected_files`), and is ended on completion only when it has
        left exactly those: a file removed under it would keep the run from ever settling."""
        if result.output_path is not None:
            self._dropped_outputs.append(Path(result.output_path))
        logger.info("track %s was dropped by the operator; its output is discarded", track.id)

    def _prepare_restart_resume(self) -> None:
        """Set up the first pass of a rip resumed after a restart: drop everything no settled title owns (the title
        the crash cut short, and whatever else the crashed pass left), and rip into a fresh resume folder beside the
        kept files, or into the emptied job folder when none are kept."""
        _remove_unkept(self._output_dir, self._kept)
        if self._kept:
            self._rip_dir = _next_resume_dir(self._output_dir)
        logger.info("resuming after a restart; %d title(s) already settled", self._settled_at_start)

    def _prepare_resume(self, returned: str) -> None:
        """Set up the next pass on the node the drive came back on: drop the partial files, skip every title already
        settled, and rip into a fresh resume folder."""
        self._resumes += 1
        _remove_unkept(self._output_dir, self._kept)
        self._skip = {t.id for t in self._tracks} - self._unfinished
        self._unfinished.clear()
        self._lost.clear()
        self._rip_path = returned
        self._rip_dir = _next_resume_dir(self._output_dir)
        logger.info(
            "drive back at %s; resuming %d title(s) (resume %d)",
            self._rip_path,
            len(self._tracks) - len(self._skip),
            self._resumes,
        )

    async def _finish(self) -> None:
        """Report rip-complete, then eject the drive at the node it is on now and give it a moment to settle."""
        completed = await self._backend.rip_complete(self._job_id)
        logger.debug("rip-complete job_id=%s status=%s", self._job_id, completed.status.value)

        # Eject the node the drive is at NOW — it may have renumbered during
        # the rip (USB replug); the path captured at rip start is a hint only.
        await self._ejector.eject(self._device.current or self._start_path)
        await asyncio.sleep(EJECT_GRACE_SECONDS)


def _remove_dropped_outputs(paths: list[Path]) -> None:
    """Remove what dropped titles left in the pass that just ended, and forget it: a title's file, or the folder of
    a disc backup."""
    for path in paths:
        if path.is_dir():
            shutil.rmtree(path, ignore_errors=True)
        else:
            path.unlink(missing_ok=True)
    paths.clear()


def _next_resume_dir(output_dir: Path) -> Path:
    """The first `resume-N` folder under the job's raw folder not already used, by this run or one before a
    restart."""
    n = 1
    while (output_dir / f"resume-{n}").exists():
        n += 1
    return output_dir / f"resume-{n}"


def _remove_unkept(output_dir: Path, kept: set[Path]) -> None:
    """Before a resume: delete every file under the job's raw folder that no
    finished title owns (the title the drive dropped or the crash cut short
    mid-write, and anything a stopped pass left behind), then the folders left
    empty. The job folder itself stays."""
    entries = sorted(output_dir.rglob("*"), key=lambda p: len(p.parts), reverse=True)
    for entry in entries:
        if entry.is_dir() and not entry.is_symlink():
            if not any(entry.iterdir()):
                entry.rmdir()
        elif entry not in kept:
            entry.unlink(missing_ok=True)
