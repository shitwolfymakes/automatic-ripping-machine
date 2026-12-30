import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

import httpx

from arm_common import DiscType, Job, JobStatus, ScanFailureReason, TrackStatus, log_event, with_log_context
from arm_common.disc_titles import awaits_makemkv_titles, is_structure_scan
from arm_common.enums import UNRIPPED_TRACK_STATUSES
from arm_common.schemas.drives import DEFAULT_PROBE_TIMEOUT_SECONDS
from arm_common.schemas import JobView, RipStartResponse, ScanFailure, ScanResult, TitlesReport, WSEnvelope
from arm_ripper import raw_dir
from arm_ripper.backend_client import BackendClient
from arm_ripper.background_tasks import spawn_tracked
from arm_ripper.backend_retry import BackendRetry
from arm_ripper.disc_rip import DiscRip
from arm_ripper.drive_handle import DriveHandle
from arm_ripper.eject import Ejector
from arm_ripper.makemkv_prep import MakeMKVPrep
from arm_ripper.makemkv_minlength import DEFAULT_MIN_TITLE_LENGTH_SECONDS
from arm_ripper.ripper_config import ripper_config_or_none
from arm_ripper.scan.makemkv import SCAN_IDLE_TIMEOUT_SECONDS, SCAN_MAX_SECONDS
from arm_ripper.resolution_wait import IDENTIFY_WAIT, RESOLUTION_TIMEOUT_UNSET, REVIEW_WAIT, ResolutionWaiter, WaitSpec
from arm_ripper.rip.dispatcher import NO_RIP_TOOL, rip_tool
from arm_ripper.rip_events import disc_type_label, rip_started_message
from arm_ripper.disc_scan import scan_or_none
from arm_ripper.drive_poll import DriveState, read_drive_status
from arm_ripper.source import is_file_source
from arm_ripper.titles_read import TitlesRead
from arm_ripper.ws_client import WSClient

logger = logging.getLogger("arm_ripper.job_controller")


def probe_timeout_failure(limit_seconds: float) -> ScanFailure:
    """Pure: the failure of a pre-job scan that ran past the overall probe limit."""
    return ScanFailure(reason=ScanFailureReason.PROBE_TIMEOUT, detail=f"disc probe exceeded {limit_seconds:g}s")


# Why a retried title read did not run, as the card shows it.
_NO_DISC_FAILURE = ScanFailure(reason=ScanFailureReason.NO_DISC, detail="the disc is no longer in the drive")
_DRIVE_BUSY_FAILURE = ScanFailure(
    reason=ScanFailureReason.DRIVE_BUSY, detail="the drive is busy with another job; the title read did not run"
)


def _command_payload(envelope: WSEnvelope) -> dict[str, Any]:
    """A WS command's payload, or an empty dict when it isn't one."""
    return envelope.payload if isinstance(envelope.payload, dict) else {}


def _previously_ripped(response: httpx.Response) -> bool:
    """identify's 409 for a disc the backend refused because it was ripped
    before (on_previously_ripped=reject)."""
    if response.status_code != 409:
        return False
    try:
        detail = response.json().get("detail")
    except ValueError:
        return False
    return isinstance(detail, dict) and detail.get("reason") == "previously_ripped"


def _log_rip_started(disc_type: DiscType, rip_start: RipStartResponse, **extra_fields: Any) -> None:
    """Log the `rip.started` event for the rip about to run."""
    track_count = len(rip_start.tracks)
    tool = rip_tool(disc_type, rip_start.tracks)
    if tool == NO_RIP_TOOL:
        logger.warning("rip cannot start: no rip path for %s", disc_type_label(disc_type))
        return
    log_event(
        logger,
        "rip.started",
        rip_started_message(disc_type_label(disc_type), track_count, rip_start.rip_preset_id, tool),
        disc_type=disc_type.value,
        track_count=track_count,
        preset=rip_start.rip_preset_id,
        tool=tool,
        **extra_fields,
    )


class JobController:
    """Drives one disc through scan → identify → rip → eject."""

    def __init__(
        self,
        client: BackendClient,
        drive_id: str,
        *,
        ws: WSClient | None = None,
        device_path: str | DriveHandle | None = None,
        default_min_length_seconds: int = DEFAULT_MIN_TITLE_LENGTH_SECONDS,
        probe_timeout_seconds: float = float(DEFAULT_PROBE_TIMEOUT_SECONDS),
        resolution_timeout: float | None = RESOLUTION_TIMEOUT_UNSET,  # type: ignore[assignment]
    ) -> None:
        self._client = client
        # The retried backend calls a rip makes (rip-start, rip-complete, track PATCH, identify).
        self._backend = BackendRetry(client, drive_id)
        # Getting MakeMKV ready for a disc: key refresh plus the background KEYDB/SDF refreshes.
        self._makemkv = MakeMKVPrep(client)
        self._wipe_tasks: set[asyncio.Task[None]] = set()
        # The most time the pre-job scan may take in all, its rescans and 7-Zip and fingerprint reads included.
        self._probe_timeout_seconds = probe_timeout_seconds
        # MakeMKV's title read for a disc whose card came from the playlist structure: runs while the operator
        # reviews, and a rip waits for it.
        self._titles = TitlesRead(self._backend)
        self._drive_id = drive_id
        self._ws = ws
        # Each ripper container owns exactly one optical drive. The node it
        # occupies can change while we run (replug under a new srN), so we
        # hold the shared DriveHandle rather than a copy of the path — the
        # poll loop keeps it current and every read here sees the move. A
        # plain str (ISO source, tests) is wrapped as a fixed handle.
        if isinstance(device_path, DriveHandle):
            self._device = device_path
        elif device_path is None:
            self._device = DriveHandle()
        else:
            self._device = DriveHandle.fixed(device_path)
        # Umount/eject is its own job; it reads the same shared handle.
        self._ejector = Ejector(self._device)
        # Host minimum title length, injected by `main.py` from
        # `ARM_MIN_LENGTH_SECONDS`: it stands in for the backend's minimum
        # title length setting when the config can't be read before a scan,
        # or rip-start comes from a backend that sends none.
        self._default_min_length_seconds = default_min_length_seconds
        # Parks a held job until it leaves its gate. `resolution_timeout` is the ceiling on an
        # AWAITING_USER_ID park, in seconds (an AWAITING_REVIEW park has none); None means wait
        # indefinitely — source mode's one-shot container must not exit (and have the backend watchdog
        # mark the job FAILED) while the operator is still identifying.
        self._waiter = ResolutionWaiter(client, resolution_timeout)
        # Single-flight gate: only one rip pipeline (insert-driven OR manual-
        # trigger) runs at a time per drive. Ensures the WS-triggered manual
        # path can't race with an in-progress disc-inserted task.
        self._active_lock = asyncio.Lock()
        # Backend abandons a job by emitting `job.abandoned` over WS; the
        # handler cancels this task to kill the running makemkvcon and free
        # the raw dir for cleanup. Set by `_claim` and `_start_pipeline` only.
        self._active_task: asyncio.Task[None] | None = None
        self._active_job_id: str | None = None
        # True from the moment the claimed pipeline sends identify: the backend may have made the job before the
        # id comes back, so the scan phase is over and `cancel_scan` must leave the task alone. Cleared by `_claim`.
        self._identify_sent = False
        # Abandon-triggered eject runs fire-and-forget (the WS handler is
        # sync); kept here so overlapping abandon signals don't stack
        # umount/eject subprocess retries. Set inside `_spawn_eject` only.
        self._eject_task: asyncio.Task[None] | None = None
        # The disc rip under way, which a `track.cancel_rip` command drops a title from; and those drops, which run
        # off the WS handler.
        self._disc_rip: DiscRip | None = None
        self._drop_tasks: set[asyncio.Task[None]] = set()
        # Title-read retries run off the WS handler, which is sync.
        self._retry_tasks: set[asyncio.Task[None]] = set()

    @property
    def _device_path(self) -> str | None:
        """Read-only view of the shared DriveHandle. Only the poll loop writes
        the handle — a controller-side write would let a stale
        pickup path override the node the loop just resolved."""
        return self._device.current

    @property
    def is_active(self) -> bool:
        """True while a pipeline owns the drive, including a pipeline task that has claimed it and not yet run."""
        return not self.is_idle()

    def is_idle(self) -> bool:
        """True when no rip pipeline is running (no active task claimed the lock).

        Used by the heartbeat idle re-probe to decide whether to attempt pickup.
        """
        return self._active_task is None

    def is_scanning(self) -> bool:
        """True while the claimed task is still in its pre-job scan phase: a live task with no job yet that has not
        sent identify (the backend may have made the job before the id comes back)."""
        task = self._active_task
        return task is not None and self._active_job_id is None and not self._identify_sent and not task.done()

    def cancel_scan(self) -> bool:
        """Cancel the pre-job scan phase (`is_scanning`). Returns whether a task was cancelled."""
        task = self._active_task
        if task is None or not self.is_scanning():
            return False
        task.cancel()
        return True

    @contextlib.asynccontextmanager
    async def _claim(self, job_id: str | None) -> AsyncIterator[None]:
        """Hold the single-flight gate for this task and job: is_idle() is False, and job.abandoned can cancel the
        task, until the block exits. A pipeline claims with None, before identify has made the job, and records the
        id itself once it has one."""
        async with self._active_lock:
            self._active_task = asyncio.current_task()
            self._active_job_id = job_id
            try:
                yield
            finally:
                self._active_task = None
                self._active_job_id = None
                self._identify_sent = False

    def _start_pipeline(self, job_id: str, body: Callable[[], Awaitable[None]], what: str) -> asyncio.Task[None] | None:
        """Run `body` for `job_id` as the drive's pipeline in a task of its own and return that task, or None while
        another pipeline owns the drive.

        The callers (the heartbeat loop, and boot recovery from amain or the poll loop) must keep running while the
        rip does. Running `body` in its own task keeps the caller's loop (and its heartbeats) going for the whole rip,
        and lets job.abandoned cancel only the rip, never the heartbeat loop or amain. The task is the active one from
        the moment it is created, so a heartbeat or manual trigger before it first runs neither starts a second
        pipeline nor misses an abandon of this job. An error ends only the task, logged.
        """
        if not self.is_idle():
            logger.info("%s skipped for job_id=%s: controller already busy", what, job_id)
            return None

        async def run() -> None:
            try:
                async with self._claim(job_id):
                    with with_log_context(job_id=job_id):
                        await body()
            except Exception:
                logger.exception("%s failed for job_id=%s", what, job_id)

        task = asyncio.create_task(run(), name=f"{what}:{job_id}")
        self._active_task = task
        self._active_job_id = job_id
        task.add_done_callback(self._release_unstarted)
        return task

    def _release_unstarted(self, task: asyncio.Task[None]) -> None:
        """Release a pipeline task's claim when the task ends still holding it: an abandon that cancels the task
        before its first step means `_claim` is never entered, so its `finally` never clears the claim. A task
        that ran releases in `_claim`, and a newer pipeline's claim is left alone."""
        if self._active_task is task:
            self._active_task = None
            self._active_job_id = None

    async def pickup(self, job: JobView, device_path: str) -> asyncio.Task[None] | None:
        """Re-acquire a rip-ready job from a heartbeat reprobe; returns the rip's task without waiting for it, or
        None when the controller is busy.

        The actual rip runs via _run_rip, which follows the same path as a normal pipeline (rip-start → execute →
        complete → eject) but skips scan/identify since the job already exists.
        """
        if not self.is_idle():
            logger.debug("pickup ignored: controller already busy")
            return None

        async def body() -> None:
            logger.info("pickup: re-acquiring job %s status=%s", job.id, job.status.value)
            await self._readopt_titles_read(job, device_path)
            try:
                await self._run_rip(job, device_path)
            finally:
                await self._titles.cancel(job.id)

        return self._start_pipeline(job.id, body, "pickup")

    async def _readopt_titles_read(self, job: JobView, device_path: str) -> None:
        """A re-adopted job whose MakeMKV title read died with the previous process (a structure scan with no titles
        reported and no failure recorded) gets the read again, so Start is not left waiting for a map. The read
        lists titles down to the minimum the scan recorded, within the drive's scan timeout and idle limit."""
        if not awaits_makemkv_titles(job.metadata_json):
            return
        logger.info("re-adopted job_id=%s has no MakeMKV titles yet; reading them again", job.id)
        min_title_length, scan_timeout, scan_idle = await self._scan_settings()
        scan = job.metadata_json.scan_result
        recorded = None if scan is None else scan.min_title_length_seconds
        minimum = min_title_length if recorded is None else recorded
        self._titles.start(job.id, device_path, minimum, scan_timeout, scan_idle)

    async def on_ws_command(self, envelope: WSEnvelope) -> None:
        """Handler registered for `ripper.commands.{drive_id}` topic: runs the handler for the command's event
        type and ignores any other type."""
        handlers: dict[str, Callable[[WSEnvelope], None]] = {
            "identify.resolved": self._on_wake_command,
            "rip.start": self._on_wake_command,
            "review.pause": self._on_wake_command,
            "manual.trigger": self._on_manual_trigger,
            "job.abandoned": self._on_job_abandoned,
            "scan.cancel": self._on_scan_cancel,
            "track.cancel_rip": self._on_track_cancel_rip,
            "titles.retry": self._on_titles_retry,
        }
        handler = handlers.get(envelope.event_type)
        if handler is None:
            logger.debug("ws command ignored: type=%s", envelope.event_type)
            return
        handler(envelope)

    def _on_wake_command(self, envelope: WSEnvelope) -> None:
        """Wake the pipeline parked on the payload's job so it re-fetches the job and re-evaluates:
        identify.resolved -> identified, rip.start -> ripping, review.pause -> re-read
        manual_pause / wait_start_time so a per-job pause or resume applies promptly instead of
        on the next periodic poll."""
        job_id = _command_payload(envelope).get("job_id")
        if not isinstance(job_id, str):
            logger.warning("%s without job_id payload: %s", envelope.event_type, envelope.payload)
            return
        if self._waiter.wake(job_id):
            logger.info("ws %s received for job_id=%s", envelope.event_type, job_id)
        else:
            logger.debug("%s for job_id=%s but no waiter registered", envelope.event_type, job_id)

    def _on_manual_trigger(self, envelope: WSEnvelope) -> None:
        """Start a manual rip for the payload's session, or with no session when it doesn't name one as a string."""
        payload = _command_payload(envelope)
        session_id = payload.get("session_id")
        if session_id is not None and not isinstance(session_id, str):
            logger.warning("manual.trigger with non-string session_id: %r", session_id)
            session_id = None
        asyncio.create_task(self.handle_manual_trigger(session_id))

    def _on_scan_cancel(self, envelope: WSEnvelope) -> None:
        """Cancel the pre-job scan, when the drive is in one."""
        if self.cancel_scan():
            logger.info("scan.cancel: scan cancelled")
        else:
            logger.debug("scan.cancel: no scan to cancel")

    def _on_track_cancel_rip(self, envelope: WSEnvelope) -> None:
        """Drop the payload's track from the rip under way, when that rip is of the payload's job: cancelled by the
        operator, or skipped when it was unticked before a per-title rip reached it."""
        payload = _command_payload(envelope)
        job_id, track_id = payload.get("job_id"), payload.get("track_id")
        outcome = payload.get("outcome")
        if not isinstance(job_id, str) or not isinstance(track_id, str) or outcome not in UNRIPPED_TRACK_STATUSES:
            logger.warning("track.cancel_rip with a bad payload: %s", envelope.payload)
            return
        disc_rip = self._disc_rip
        if disc_rip is None or self._active_job_id != job_id:
            logger.info("track.cancel_rip for job_id=%s, which this drive is not ripping; ignored", job_id)
            return
        spawn_tracked(
            disc_rip.cancel_title(track_id, TrackStatus(outcome)),
            self._drop_tasks,
            what=f"track.cancel_rip job_id={job_id} track_id={track_id}",
        )

    def _on_titles_retry(self, envelope: WSEnvelope) -> None:
        """Read the titles of the payload's job again, MakeMKV having failed to read them (the operator's Retry)."""
        job_id = _command_payload(envelope).get("job_id")
        if not isinstance(job_id, str):
            logger.warning("titles.retry without job_id payload: %s", envelope.payload)
            return
        spawn_tracked(self.retry_titles_read(job_id), self._retry_tasks, what=f"titles.retry job_id={job_id}")

    async def retry_titles_read(self, job_id: str) -> None:
        """Start the job's MakeMKV title read again, on this drive and down to the minimum its scan recorded.

        A read already running for the job is left alone. With the disc gone from the drive the read is not
        started and the backend is told why, so the card does not wait on it. A job this controller no longer holds
        (its pipeline ended, e.g. after the review countdown ran out) is re-adopted as reboot recovery re-adopts a
        held disc: parked for an explicit Start, its titles read again.
        """
        with with_log_context(job_id=job_id):
            if self._titles.running(job_id):
                logger.info("titles.retry: a title read is already running")
                return
            device_path = self._device_path
            if device_path is None or self._disc_gone(device_path):
                logger.warning("titles.retry: no disc in the drive; the title read is not started")
                await self._backend.post_titles(job_id, TitlesReport(failure=_NO_DISC_FAILURE))
                return
            job = await self._client.get_job(job_id)
            if self._active_job_id == job_id:
                logger.info("titles.retry: reading the titles again")
                await self._readopt_titles_read(job, device_path)
            elif await self.recover_held_job(job, device_path) is None:
                logger.warning("titles.retry: the drive is busy with another job; the title read is not started")
                await self._backend.post_titles(job_id, TitlesReport(failure=_DRIVE_BUSY_FAILURE))

    def _disc_gone(self, device_path: str) -> bool:
        """Whether the drive no longer holds a seated disc. A file source (an ISO) is never gone."""
        return not is_file_source(device_path) and not self._disc_seated()

    def _on_job_abandoned(self, envelope: WSEnvelope) -> None:
        """Abandon the payload's job, then wake a pipeline parked on it so it sees the new status. The payload's
        `eject` is the backend's word that the abandoned job is the drive's current job."""
        payload = _command_payload(envelope)
        job_id = payload.get("job_id")
        delete_raw = bool(payload.get("delete_raw"))
        eject = payload.get("eject") is True
        if not isinstance(job_id, str):
            logger.warning("job.abandoned without job_id payload: %s", payload)
            return
        self._handle_abandon(job_id, delete_raw=delete_raw, eject=eject)
        # Also wake any `ResolutionWaiter.await_resolution` waiter — abandoning a parked
        # job needs to unstick the pipeline the same way `identify.resolved`
        # does. The waiter polls and decides based on the new job status.
        self._waiter.wake(job_id)

    def _handle_abandon(self, job_id: str, *, delete_raw: bool, eject: bool) -> None:
        """Cancel the active pipeline if it owns this job, optionally wipe
        `/raw/<job_id>/`, then give the disc back. Runs synchronously from
        the WS handler, so the slow parts (the raw-dir wipe and the eject)
        are spawned as tasks: deleting a 50-100 GB rip can take seconds on
        NFS, and the WS receive loop must not stall behind it.

        rmtree on Linux is safe even if makemkvcon still has file handles
        open: the directory entries are removed, existing fds keep working
        (writing to nowhere) until the cancelled subprocess dies.
        """
        active = self._active_task
        owns = self._active_job_id == job_id and active is not None and not active.done()
        if active is not None and owns:
            logger.info("job.abandoned: cancelling active task for job_id=%s", job_id)
            active.cancel()
        spawn_tracked(self._titles.cancel(job_id), self._wipe_tasks)
        if delete_raw:
            spawn_tracked(raw_dir.wipe_raw_dir(job_id), self._wipe_tasks)
        if self._abandon_ejects(owns, eject):
            self._spawn_eject()

    def _abandon_ejects(self, owns: bool, drives_current_job: bool) -> bool:
        """Whether an abandon gives the disc back: "done with this disc, give it back".

        The lifecycle's post-rip eject (end of _run_rip) never runs on an abandon exit, so eject here: when this
        job owns the drive's pipeline (ripping or parked; Ejector.eject's EBUSY retries absorb the cancelled
        makemkvcon's teardown), or when the backend says the job is the drive's current job and the drive is idle
        with a disc still seated (pipeline already exited, e.g. after a rip-start abort). Abandoning any other
        job never ejects: the seated disc belongs to a later job, and a stale abandon while a DIFFERENT job's rip
        owns the drive must not pop the tray mid-rip.
        """
        if owns:
            return True
        active = self._active_task
        idle = active is None or active.done()
        return drives_current_job and idle and self._disc_seated()

    def _disc_seated(self) -> bool:
        """True when the drive currently reports a seated disc (DISC_OK) —
        guards abandon-eject so abandoning an old job from history with an
        empty (or already-ejected) drive doesn't pop the tray."""
        if self._device_path is None or is_file_source(self._device_path):
            return False
        try:
            return read_drive_status(self._device_path) == DriveState.DISC_OK
        except OSError:
            return False

    def _spawn_eject(self) -> None:
        """Fire-and-forget eject for the sync abandon handler; deduped so
        overlapping abandon signals don't stack umount/eject retries."""
        if self._device_path is None:
            return
        if self._eject_task is not None and not self._eject_task.done():
            return
        self._eject_task = asyncio.create_task(self._ejector.eject(self._device_path))

    def on_disc_removed(self) -> None:
        """The drive has read empty past the poller's debounce: end a wait parked on the disc that left. A rip in
        progress is left alone (the rip path handles drive loss itself), and an ISO or disc folder has no tray."""
        if self._device_path is None or is_file_source(self._device_path):
            return
        for job_id in self._waiter.end_parked(report_removal=True):
            logger.info("disc removed while job %s waited to rip; ending the wait", job_id)

    async def handle_manual_trigger(self, session_id: str | None) -> None:
        """Run the normal scan→identify→rip flow on demand, threading
        `session_id` (if any) into identify so it lands on the Job's
        metadata as `pending_session_id`. Caller is the WS dispatcher,
        which fires-and-forgets; we own all error handling.
        """
        if self._device_path is None:
            logger.warning("manual.trigger ignored: no device_path bound to controller")
            return
        await self._run_pipeline(self._device_path, pending_session_id=session_id, trigger="manual.trigger")

    async def handle_disc_inserted(self, device_path: str) -> None:
        """Run the pipeline for the disc just inserted. With a pipeline parked on a held job, the insert may be a
        swapped disc, the same disc re-seated or a spin-up: end the parked wait and identify the disc now seated,
        so the backend hands back the same held job or abandons it for the new disc's job. A rip in progress
        ignores the insert."""
        # Skips the config lookup while busy; `_run_pipeline` checks again, since a pipeline can claim the drive
        # during the lookup.
        if self.is_active and not self._waiter.is_parked():
            logger.debug("disc-inserted ignored: drive already busy")
            return
        # Auto-rip-on-insert is the global Config switch; default true so
        # this is a no-op on standard deployments.
        if not await self._auto_rip_enabled():
            logger.info("disc-inserted ignored: auto_rip_on_insert=false; trigger via UI to start a rip")
            return
        parked_task = self._active_task if self._waiter.is_parked() else None
        ended = self._waiter.end_parked(report_removal=False)
        for job_id in ended:
            logger.info("disc inserted while job %s waited to rip; identifying the disc now seated", job_id)
        if parked_task is not None:
            # The woken pipeline still owns the drive until it unwinds; `_run_pipeline` would ignore the insert.
            await asyncio.wait({parked_task})
        await self._run_pipeline(
            device_path, pending_session_id=None, trigger="disc-inserted", after_parked=bool(ended)
        )

    async def _auto_rip_enabled(self) -> bool:
        """Whether a disc insert should start a rip: the auto_rip_on_insert switch, or True when the config can't be
        read (fail-open, so a flapping backend never silently halts ripping)."""
        cfg = await ripper_config_or_none(self._client, "auto-rip config lookup", "proceeding fail-open")
        return cfg is None or cfg.auto_rip_on_insert

    async def _scan_settings(self) -> tuple[int, float, float]:
        """The minimum title length the scan lists titles down to and this drive's scan timeout and idle limit, or
        the host minimum and the default timeout and idle limit when the config can't be read."""
        fallback = self._default_min_length_seconds
        cfg = await ripper_config_or_none(
            self._client,
            "scan settings lookup",
            f"using {fallback}s minimum, {SCAN_MAX_SECONDS:.0f}s timeout and {SCAN_IDLE_TIMEOUT_SECONDS:.0f}s idle limit",
        )
        if cfg is None:
            return fallback, SCAN_MAX_SECONDS, SCAN_IDLE_TIMEOUT_SECONDS
        return cfg.min_title_length_seconds, float(cfg.scan_timeout_seconds), float(cfg.scan_idle_timeout_seconds)

    async def _scan_within_probe_limit(
        self, device_path: str, min_title_length: int, scan_timeout: float, scan_idle: float
    ) -> ScanResult | None:
        """The scan, rescans and 7-Zip and fingerprint reads included, stopped at the probe limit. On cancel
        makemkvcon, the image-unpacking 7z and the folder-tree layout check are killed; the fingerprint and BD-meta reads run in worker threads,
        so a 7z already started there runs to its own timeout. A scan the limit stopped comes back as a failed
        result, so the backend fails a job with probe_timeout and the pipeline ejects the disc; nothing retries
        it."""
        limit = asyncio.timeout(self._probe_timeout_seconds)
        try:
            async with limit:
                return await scan_or_none(
                    device_path, min_title_length, timeout_seconds=scan_timeout, idle_seconds=scan_idle
                )
        except TimeoutError:
            if not limit.expired():
                raise
            logger.error(
                "disc probe exceeded %gs device=%s; stopping the scan", self._probe_timeout_seconds, device_path
            )
            return ScanResult(disc_type=DiscType.UNKNOWN, failure=probe_timeout_failure(self._probe_timeout_seconds))

    async def _run_pipeline(
        self, device_path: str, *, pending_session_id: str | None, trigger: str, after_parked: bool = False
    ) -> None:
        """Scan, identify and rip the disc in `device_path` as the drive's pipeline, or log and return while another
        pipeline owns the drive. Nothing awaits between the busy check and the claim, so a pipeline that claimed the
        drive first (a pickup's task that has not run yet included) keeps its claim and stays abandonable.
        `after_parked`: the caller just ended the drive's parked wait, so this queues behind that pipeline's exit
        instead of returning."""
        if self.is_active and not after_parked:
            logger.info("%s ignored: drive busy with another rip", trigger)
            return
        async with self._claim(None):
            # Refresh the MakeMKV key before makemkvcon first touches
            # the disc (the scan probe runs it for every disc), so a
            # container up across a beta-key rotation doesn't scan/rip
            # protected discs with a stale key.
            await self._makemkv.prepare()
            min_title_length, scan_timeout, scan_idle = await self._scan_settings()
            scan_result = await self._scan_within_probe_limit(device_path, min_title_length, scan_timeout, scan_idle)
            if scan_result is None:
                return

            self._identify_sent = True
            job = await self._identify_or_none(scan_result, device_path, pending_session_id=pending_session_id)
            if job is None:
                return
            if scan_result.failure is not None:
                await self._end_failed_scan(job, scan_result.failure, device_path)
                return
            self._active_job_id = job.id
            if is_structure_scan(scan_result):
                # The card is up from the playlists; MakeMKV names its title numbers while the operator reviews.
                self._titles.start(job.id, device_path, min_title_length, scan_timeout, scan_idle)
            try:
                await self._after_identify(job, device_path)
            finally:
                await self._titles.cancel(job.id)

    async def _after_identify(self, job: Job, device_path: str) -> None:
        """Park the identified job at its gates, then rip it."""
        # Every log line below carries job_id once identify lands.
        with with_log_context(job_id=job.id):
            if not await self._pass_gate(job, IDENTIFY_WAIT):
                return

            # Timed review gate: the backend parks an identified disc here
            # when hold_for_review is on. Wait for Start (-> ripping) or the
            # auto-start path (-> identified); either proceeds to the rip.
            if not await self._pass_gate(job, REVIEW_WAIT):
                return

            # Proceed for: identified (normal / operator Start landed),
            # ripping (operator Start already transitioned), or
            # awaiting_review (timed auto-start — rip-start transitions it).
            if job.status not in (JobStatus.IDENTIFIED, JobStatus.RIPPING, JobStatus.AWAITING_REVIEW):
                logger.info("job %s in unexpected status %s; not ripping", job.id, job.status.value)
                return

            await self._run_rip_guarded(job, device_path)

    async def _end_failed_scan(self, job: Job, failure: ScanFailure, device_path: str) -> None:
        """The backend failed this job for a MakeMKV scan failure: write why, and MakeMKV's last output, to the
        job's log, then give the disc back."""
        with with_log_context(job_id=job.id):
            logger.error(
                "scan failed device=%s reason=%s detail=%s",
                device_path,
                failure.reason.value,
                failure.detail,
            )
            for line in failure.output_tail:
                logger.error("makemkvcon: %s", line)
        await self._ejector.eject(device_path)

    async def _pass_gate(self, job: Job, spec: WaitSpec) -> bool:
        """Wait a job parked at `spec`'s gate until it leaves, recording the status it left in; True unless it left
        the gate some other way (abandoned). A job not parked there passes straight through."""
        if job.status != spec.parked:
            return True
        resolved = await self._waiter.await_resolution(job.id, spec)
        if resolved is None:
            return False
        job.status = resolved.status
        return True

    async def _run_rip_guarded(self, job: Job, device_path: str) -> None:
        """Run the rip. A backend rejection of a state transition is logged and ends the pipeline; a cancel (abandon)
        is logged and propagates."""
        try:
            await self._run_rip(job, device_path)
        except httpx.HTTPStatusError as e:
            # Backend rejected a state transition (e.g. rip-start
            # 422 because identify produced an empty scan_result).
            # Retrying won't fix it — log clearly and let the
            # pipeline exit so the operator can abandon the job.
            logger.error(
                "rip pipeline aborted: backend returned %s for %s — abandon job_id=%s manually",
                e.response.status_code,
                e.request.url,
                job.id,
            )
            return
        except asyncio.CancelledError:
            # Backend abandon → WS `job.abandoned` → task cancel.
            # makemkvcon (or the abcde/dd subprocess) gets killed
            # by its own finally-block subprocess cleanup; we just
            # log and let the cancellation propagate so the lock
            # releases without calling rip-complete.
            logger.info("rip cancelled job_id=%s", job.id)
            raise

    async def _identify_or_none(
        self, scan_result: ScanResult, device_path: str, *, pending_session_id: str | None
    ) -> Job | None:
        """Identify the scanned disc, or None when the backend refuses it: a disc ripped before is ejected, and any
        other rejection parks the pipeline."""
        try:
            return await self._backend.identify(scan_result, pending_session_id=pending_session_id)
        except httpx.HTTPStatusError as e:
            if _previously_ripped(e.response):
                # on_previously_ripped=reject: the backend made no job
                # and told the operator; give the disc back.
                logger.info("disc already ripped (on_previously_ripped=reject); ejecting %s", device_path)
                await self._ejector.eject(device_path)
                return None
            # Non-retriable identify rejection (e.g. 409 ripping-paused). Park
            # the pipeline quietly; the caller's claim releases the drive.
            logger.info(
                "rip pipeline not started: identify rejected (%s) for drive %s",
                e.response.status_code,
                self._drive_id,
            )
            return None

    async def _run_rip(self, job: Job | JobView, device_path: str) -> None:
        # Start waits for MakeMKV's title map: the rip names its titles by MakeMKV number. Without one the backend
        # decides: it refuses a rip of titles, and starts a whole-disc dump the operator chose instead.
        titles_read = await self._titles.wait(job.id)
        try:
            rip_start = await self._backend.rip_start(job.id)
        except httpx.HTTPStatusError as e:
            if titles_read or e.response.status_code != 409:
                raise
            logger.error("MakeMKV cannot read the disc; the rip of job_id=%s does not start", job.id)
            return
        _log_rip_started(job.disc_type, rip_start)
        await self._execute_rip(
            job_id=job.id,
            disc_type=job.disc_type,
            device_path=device_path,
            rip_start=rip_start,
        )

    async def recover_held_job(self, job: JobView, device_path: str) -> asyncio.Task[None] | None:
        """Reboot recovery for a disc that was PAUSED in the review gate.
        Re-park the review wait so the operator can still Start it; on Start
        (-> ripping) or auto-start (-> identified), run the rip. Unlike
        resume_inflight_job there is nothing to resume —
        the disc never ripped. A re-parked disc waits for an explicit Start; it
        does not auto-rip on boot even if its countdown had expired.

        Returns the pipeline's task without waiting for it (the wait for Start
        can last indefinitely), or None when the controller is busy.
        """

        async def body() -> None:
            logger.info("reboot recovery: re-parking held job %s", job.id)
            await self._readopt_titles_read(job, device_path)
            try:
                await self._rip_once_resolved(job.id, device_path)
            finally:
                await self._titles.cancel(job.id)

        return self._start_pipeline(job.id, body, "reboot recovery")

    async def _rip_once_resolved(self, job_id: str, device_path: str) -> None:
        """Wait for the re-parked job's Start (or auto-start), then rip it."""
        resolved = await self._waiter.await_resolution(job_id, REVIEW_WAIT)
        if resolved is None:
            return
        if resolved.status not in (JobStatus.IDENTIFIED, JobStatus.RIPPING):
            logger.info("recovered job %s in status %s; not ripping", resolved.id, resolved.status.value)
            return
        await self._run_rip(resolved, device_path)

    async def resume_inflight_job(self, job: JobView, device_path: str) -> asyncio.Task[None] | None:
        """Drive a crash-recovered rip from the boot probe.

        The backend's `/resume` endpoint resets the unsettled tracks to
        QUEUED (a DONE track whose file is intact stays DONE) and sets
        `resumed_from_crash=True`; the rip then runs as a restart resume:
        it removes what no settled title owns from `/raw/<job_id>/` and
        rips the rest.

        Holds the single-flight gate like `recover_held_job`, so a crash-resumed
        rip is abandonable via `job.abandoned` and makes `is_idle()` False (no
        double-rip from the heartbeat re-probe or from a reattach boot probe).
        Returns the rip's task without waiting for it, or None when the
        controller is busy.
        """

        async def body() -> None:
            # Crash-resume skips the scan path, so refresh the key here too —
            # a rip resumed days after a crash must not run on a stale key.
            await self._makemkv.prepare()
            rip_start = await self._client.resume(job.id)
            _log_rip_started(job.disc_type, rip_start, resumed=True)
            await self._execute_rip(
                job_id=job.id,
                disc_type=job.disc_type,
                device_path=device_path,
                rip_start=rip_start,
                restart_resume=True,
            )

        return self._start_pipeline(job.id, body, "crash resume")

    async def _execute_rip(
        self,
        *,
        job_id: str,
        disc_type: DiscType,
        device_path: str,
        rip_start: RipStartResponse,
        restart_resume: bool = False,
    ) -> None:
        """Rip every title of the disc, report rip-complete and eject. `restart_resume` is a rip the boot probe
        resumed after a ripper restart."""
        self._disc_rip = DiscRip(
            backend=self._backend,
            ws=self._ws,
            ejector=self._ejector,
            device=self._device,
            default_min_length_seconds=self._default_min_length_seconds,
            output_dir=raw_dir.RAW_ROOT / job_id,
            job_id=job_id,
            disc_type=disc_type,
            device_path=device_path,
            rip_start=rip_start,
            restart_resume=restart_resume,
        )
        try:
            await self._disc_rip.run()
        finally:
            self._disc_rip = None
