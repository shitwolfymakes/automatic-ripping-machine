"""The background MakeMKV title read of a disc whose review card was posted from the playlist structure.

The structure read gives the card in seconds; `makemkvcon info` then runs while the operator reviews, to name
MakeMKV's own title numbers and to prove it can decrypt the disc. Its outcome goes to the backend either way
(`POST /api/ripper/jobs/{id}/titles`), and a rip waits for it (`wait`). An ISO image MakeMKV cannot read is
unpacked and read from its disc folder before the read counts as failed.
"""

import asyncio
import contextlib
import logging

import httpx

from arm_common import IsoPreparePhase, ScanFailureReason
from arm_common.schemas import ScanFailure, TitlesReport
from arm_ripper import extraction_routes, iso_extract, prepare
from arm_ripper.backend_retry import BackendRetry
from arm_ripper.scan.makemkv import MakemkvScanFailed, ScanError, scan_titles
from arm_ripper.source import is_iso_source

logger = logging.getLogger("arm_ripper.titles_read")

NO_TITLES_DETAIL = "makemkvcon listed no titles"


class TitlesRead:
    """One background title read per job: started after identify, awaited before the rip."""

    def __init__(self, backend: BackendRetry) -> None:
        self._backend = backend
        self._tasks: dict[str, asyncio.Task[bool]] = {}

    def start(
        self,
        job_id: str,
        device_path: str,
        min_title_length_seconds: int,
        timeout_seconds: float,
        idle_seconds: float | None = None,
    ) -> None:
        """Begin reading MakeMKV's titles for the job, down to `min_title_length_seconds`, within `timeout_seconds`
        and giving up after `idle_seconds` of silence; a read still running for it is replaced."""
        previous = self._tasks.get(job_id)
        if previous is not None:
            previous.cancel()
        self._tasks[job_id] = asyncio.create_task(
            self._read(job_id, device_path, min_title_length_seconds, timeout_seconds, idle_seconds)
        )

    def running(self, job_id: str) -> bool:
        """Whether a read for the job is in flight."""
        task = self._tasks.get(job_id)
        return task is not None and not task.done()

    async def wait(self, job_id: str) -> bool:
        """True when MakeMKV's titles are posted or no read is in flight for the job; False when the read failed (its
        reason is already on the job)."""
        task = self._tasks.get(job_id)
        return True if task is None else await task

    async def cancel(self, job_id: str) -> None:
        """Stop the job's read (killing its makemkvcon) and forget it."""
        task = self._tasks.pop(job_id, None)
        if task is None:
            return
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task

    async def _read(
        self,
        job_id: str,
        device_path: str,
        min_title_length_seconds: int,
        timeout_seconds: float,
        idle_seconds: float | None,
    ) -> bool:
        report = await self._report(device_path, min_title_length_seconds, timeout_seconds, idle_seconds)
        try:
            await self._backend.post_titles(job_id, report)
        except httpx.HTTPStatusError as e:
            logger.warning("titles post for %s rejected by the backend (%s)", job_id, e)
            return False
        return report.failure is None

    @staticmethod
    async def _report(
        device_path: str, min_title_length_seconds: int, timeout_seconds: float, idle_seconds: float | None
    ) -> TitlesReport:
        report = await _read_titles(device_path, min_title_length_seconds, timeout_seconds, idle_seconds)
        if report.failure is None or not _can_unpack(device_path):
            return report
        return await _read_unpacked(device_path, min_title_length_seconds, timeout_seconds, idle_seconds, report)


async def _read_titles(
    device_path: str, min_title_length_seconds: int, timeout_seconds: float, idle_seconds: float | None
) -> TitlesReport:
    """One `makemkvcon info` run as the report the backend takes: the titles, or why there are none."""
    try:
        titles = await scan_titles(
            device_path, min_title_length_seconds, timeout_seconds=timeout_seconds, idle_seconds=idle_seconds
        )
    except MakemkvScanFailed as e:
        logger.warning("makemkv title read failed device=%s reason=%s err=%s", device_path, e.reason, e)
        return TitlesReport(failure=ScanFailure(reason=e.reason, detail=e.detail, output_tail=list(e.tail)))
    except (ScanError, OSError) as e:
        logger.warning("makemkv title read failed device=%s err=%s", device_path, e)
        return TitlesReport(failure=ScanFailure(reason=ScanFailureReason.MAKEMKV_ERROR, detail=str(e)))
    if not titles:
        logger.warning("makemkv listed no titles device=%s", device_path)
        return TitlesReport(failure=ScanFailure(reason=ScanFailureReason.NO_TITLES, detail=NO_TITLES_DETAIL))
    return TitlesReport(titles=titles)


def _can_unpack(device_path: str) -> bool:
    """Whether a failed read has an unpack left to try: the source is an ISO image MakeMKV still reads directly."""
    return is_iso_source(device_path) and extraction_routes.extracted_dir(device_path) is None


async def _read_unpacked(
    device_path: str,
    min_title_length_seconds: int,
    timeout_seconds: float,
    idle_seconds: float | None,
    failed: TitlesReport,
) -> TitlesReport:
    """MakeMKV could not read the image itself: unpack it (`iso_extract`) and read the disc folder instead, as the
    scan does for an image with no playlist structure. `failed`, with the extraction removed, when the image cannot
    be unpacked or the folder reads no better. The unpack reports its progress as the ISO's preparing phase, which
    ends with it."""
    try:
        if await iso_extract.extract(device_path) is None:
            return failed
        await prepare.report(IsoPreparePhase.SCANNING)
        report = await _read_titles(device_path, min_title_length_seconds, timeout_seconds, idle_seconds)
    finally:
        await prepare.finish()
    if report.failure is not None:
        logger.warning("extracted image %s reads no better; dropping the extraction", device_path)
        await iso_extract.discard_all()
        return failed
    logger.info("makemkv read %s from its extracted folder", device_path)
    return report
