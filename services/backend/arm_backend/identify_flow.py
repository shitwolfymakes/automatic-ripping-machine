"""One identify request, from scan to a saved job: the flow behind the ripper identify route. It finds the job
for the scanned disc (a re-scan reuses it, a disc ARM already ripped follows the previously-ripped policy) or
creates one, and hands a new disc to the identify orchestrator."""

import logging

from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from arm_backend import iso_prepare, job_events
from arm_backend.constants import CONFIG_SINGLETON_ID
from arm_backend.disc_dedupe import find_previous_rips, find_reusable_job_for_disc
from arm_backend.identify.facts.source_name import drive_source_name
from arm_backend.identify.intake import adopt_pending_session, persist_fingerprints, record_scan
from arm_backend.identify.orchestrator import IdentifyOrchestrator
from arm_backend.job_abandon import abandon_jobs_whose_disc_was_replaced
from arm_backend.job_failure import fail_job, scan_failure_text
from arm_backend.rip_settings import resolve_rip_method
from arm_backend.ws import WSHub
from arm_common import Config, Drive, Job, JobStatus
from arm_common.enums import VIDEO_DISC_TYPES, DriveKind, PreviouslyRippedAction
from arm_common.logging import with_log_context
from arm_common.schemas import IdentifyRequest, ScanFailure, ScanResult, flag_is_set, with_flags

logger = logging.getLogger("arm_backend.identify_flow")


class UnknownDriveError(Exception):
    """The request names no enrolled drive."""

    def __init__(self, drive_id: str) -> None:
        super().__init__(drive_id)
        self.drive_id = drive_id


def pause_refuses_new_jobs(cfg: Config | None) -> bool:
    """Whether the global pause turns a new job away. With the timed review gate on, a
    paused machine still scans + identifies + PARKS the disc for review (pause only
    suppresses auto-start at expiry); with it off, pause means reject outright.
    Shared by disc insertion, Start rip and ISO rips so the three never disagree."""
    return cfg is not None and bool(cfg.ripping_paused) and not cfg.hold_for_review


class RippingPausedError(Exception):
    """Ripping is paused and the review gate is off, so no new job is accepted."""


class DiscAlreadyRippedError(Exception):
    """on_previously_ripped=reject refused a disc that an earlier job already ripped."""

    def __init__(self, previous_job_id: str) -> None:
        super().__init__(previous_job_id)
        self.previous_job_id = previous_job_id


async def _record_duplicate_rejection(
    session: AsyncSession, hub: WSHub, drive: Drive, previous: Job, scan: ScanResult
) -> None:
    """on_previously_ripped=reject: create no job, record the refusal against
    the earlier rip (event + inbox) and leave a note on the drive. The caller
    raises the refusal once this is committed."""
    title = previous.title or scan.volume_label or "an untitled disc"
    when = f" on {previous.ripped_at.date().isoformat()}" if previous.ripped_at else ""
    drive.notice = f"Ejected a disc already ripped as {title}{when}."
    session.add(drive)
    await hub.emit(
        topic="ripper.events",
        event_type="rip.duplicate_rejected",
        payload={
            "drive_id": drive.id,
            "volume_label": scan.volume_label,
            "disc_type": scan.disc_type.value,
            "previous_job_id": previous.id,
        },
        job_id=previous.id,
        session=session,
    )
    await session.commit()
    logger.info("identify drive_id=%s: disc already ripped as %s; rejecting it", drive.id, previous.id)


class IdentifyFlow:
    """One identify request, from scan to a saved job: finds or creates the job and has a new disc identified."""

    def __init__(
        self,
        *,
        req: IdentifyRequest,
        session: AsyncSession,
        hub: WSHub,
        orchestrator: IdentifyOrchestrator,
    ) -> None:
        self.req = req
        self.session = session
        self.hub = hub
        self.orchestrator = orchestrator
        self.fps: list[tuple[str, str]] = []
        self.reuse_job: Job | None = None
        # Waiting jobs this identify abandoned because their disc was replaced; logged once committed.
        self.replaced: list[Job] = []

    async def _load_drive(self) -> Drive:
        drive = (
            await self.session.execute(select(Drive).where(col(Drive.id) == self.req.drive_id))
        ).scalar_one_or_none()
        if drive is None:
            raise UnknownDriveError(self.req.drive_id)
        return drive

    def _mark_new_disc(self, drive: Drive) -> None:
        # An ISO rip's job exists from here on; its "preparing" status is done.
        iso_prepare.clear(drive.id)
        # A new disc: the note about the last one no longer applies.
        drive.notice = None

    async def _load_config(self) -> Config:
        return (await self.session.execute(select(Config).where(col(Config.id) == CONFIG_SINGLETON_ID))).scalar_one()

    def _reject_if_paused(self, cfg: Config) -> None:
        if pause_refuses_new_jobs(cfg):
            raise RippingPausedError()

    async def _apply_previously_ripped_policy(self, drive: Drive, cfg: Config, scan: ScanResult) -> Job | None:
        """Returns the earlier rip to hold the disc against, or None; raises the 409 on reject."""
        # A disc ARM already ripped (on any drive) is held, rejected or ripped
        # again per on_previously_ripped. A reused job was already through this.
        previous: Job | None = None
        action = cfg.on_previously_ripped or PreviouslyRippedAction.HOLD
        if self.reuse_job is None and action != PreviouslyRippedAction.RIP:
            earlier = await find_previous_rips(self.session, fingerprints=self.fps)
            armed = [j for j in earlier if flag_is_set(j.metadata_json, "rerip_allowed")]
            if armed:
                # The operator chose "Rip again" on an earlier rip of this disc
                # (any of them, not only the newest): let this one through, once.
                for j in armed:
                    j.metadata_json = with_flags(j.metadata_json, rerip_allowed=False)
                    self.session.add(j)
                logger.info("identify drive_id=%s: rip again of %s allowed once", drive.id, armed[0].id)
            elif earlier:
                previous = earlier[0]
            if previous is not None and action == PreviouslyRippedAction.REJECT:
                await _record_duplicate_rejection(self.session, self.hub, drive, previous, scan)
                raise DiscAlreadyRippedError(previous.id)
        return previous

    async def _reuse_or_create_job(self, drive: Drive, cfg: Config, scan: ScanResult) -> Job:
        if self.reuse_job is not None:
            return self.reuse_job
        # Not a disc any waiting job on this drive knows: those jobs' disc is gone. A failed scan says nothing
        # about which disc is in the drive, so it leaves them alone.
        if scan.failure is None:
            self.replaced = await abandon_jobs_whose_disc_was_replaced(self.session, self.hub, drive.id)
        video = scan.disc_type in VIDEO_DISC_TYPES
        job = Job(
            drive_id=self.req.drive_id,
            drive_serial=drive.serial,
            disc_type=scan.disc_type,
            status=JobStatus.CREATED,
            # The method is snapshotted here: what the review shows is what Start does, whatever the settings say
            # by then.
            rip_method=resolve_rip_method(cfg, drive) if video else None,
            rip_auto_full_disc_percent=cfg.rip_auto_full_disc_percent if video else None,
            tick_one_version=True if video else None,
        )
        self.session.add(job)
        await self.session.flush()
        return job

    async def _fail_scan(self, job: Job, failure: ScanFailure) -> None:
        """The disc could not be scanned: fail the job with the reason; there is nothing to fingerprint or identify."""
        await fail_job(self.session, self.hub, job, scan_failure_text(failure))
        await self.session.refresh(job)

    def _log_replaced_jobs(self) -> None:
        """Say in each replaced job's log why it was abandoned, once the commit has made the abandon durable."""
        for replaced in self.replaced:
            job_events.log_disc_replaced(replaced)

    async def run(self) -> Job:
        drive = await self._load_drive()
        self._mark_new_disc(drive)

        cfg = await self._load_config()

        self._reject_if_paused(cfg)

        scan = self.req.scan_result
        self.fps = [(fp.algo.lower(), fp.value) for fp in scan.fingerprints if fp.algo and fp.value]
        # A virtual drive holds one source for its whole life: its parked job is this disc's. A failed scan has
        # nothing to match it to any job by, and failing it must never fail another job, so it always gets its own.
        decision = (
            None
            if scan.failure is not None
            else await find_reusable_job_for_disc(
                self.session,
                drive_id=self.req.drive_id,
                scan=scan,
                fingerprints=self.fps,
                same_source=drive.kind == DriveKind.VIRTUAL,
            )
        )
        if decision is not None and decision.action == "in_flight":
            # Disc re-scanned while its rip is in flight (restart race) — return the
            # live job; in-flight recovery owns it. No new job, no re-identify.
            return decision.job
        self.reuse_job = decision.job if decision is not None and decision.action == "reuse" else None

        previous = await self._apply_previously_ripped_policy(drive, cfg, scan)

        job = await self._reuse_or_create_job(drive, cfg, scan)
        with with_log_context(job_id=job.id):
            return await self._identify_job(job, drive, previous, scan)

    async def _identify_job(self, job: Job, drive: Drive, previous: Job | None, scan: ScanResult) -> Job:
        if scan.failure is not None:
            await self._fail_scan(job, scan.failure)
            return job
        if self.reuse_job is not None:
            await self._refresh_reused(job, drive, scan)
        else:
            await self.orchestrator.identify(
                self.session,
                job,
                scan,
                drive,
                pending_session_id=self.req.pending_session_id,
                previous_job_id=previous.id if previous is not None else None,
            )
        self._log_replaced_jobs()
        await self.session.refresh(job)
        return job

    async def _refresh_reused(self, job: Job, drive: Drive, scan: ScanResult) -> None:
        """A re-scan of a disc its job already identified: only the stored scan, the fingerprints and the chosen
        session are refreshed. The identity is never identified again here, so an operator's edits stand."""
        record_scan(job, scan, drive_source_name(drive))
        await persist_fingerprints(self.session, job, scan)
        await adopt_pending_session(self.session, job, self.req.pending_session_id)
        await self.session.commit()
