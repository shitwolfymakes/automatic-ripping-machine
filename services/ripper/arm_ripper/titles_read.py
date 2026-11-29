"""The background MakeMKV title read of a disc whose review card was posted from the playlist structure.

The structure read gives the card in seconds; `makemkvcon info` then runs while the operator reviews, to name
MakeMKV's own title numbers and to prove it can decrypt the disc. Its outcome goes to the backend either way
(`POST /api/ripper/jobs/{id}/titles`), and a rip waits for it (`wait`).
"""

import asyncio
import contextlib
import logging

import httpx

from arm_common import ScanFailureReason
from arm_common.schemas.drives import DEFAULT_PROBE_TIMEOUT_SECONDS
from arm_common.schemas import ScanFailure, TitlesReport
from arm_ripper.backend_retry import BackendRetry
from arm_ripper.scan.makemkv import MakemkvScanFailed, ScanError, scan_titles

logger = logging.getLogger("arm_ripper.titles_read")

NO_TITLES_FAILURE = "MakeMKV listed no titles on this disc"


def probe_timeout_failure(limit_seconds: float) -> ScanFailure:
    """The failure of a disc probe (scan or title read) that ran past its overall limit."""
    return ScanFailure(reason=ScanFailureReason.PROBE_TIMEOUT, detail=f"disc probe exceeded {limit_seconds:g}s")


class TitlesRead:
    """One background title read per job: started after identify, awaited before the rip."""

    def __init__(
        self, backend: BackendRetry, probe_timeout_seconds: float = float(DEFAULT_PROBE_TIMEOUT_SECONDS)
    ) -> None:
        self._backend = backend
        # The most time one read may take in all, on top of the scan ceiling and idle limit it runs with.
        self._probe_timeout_seconds = probe_timeout_seconds
        self._tasks: dict[str, asyncio.Task[bool]] = {}

    def start(
        self, job_id: str, device_path: str, min_title_length_seconds: int, timeout_seconds: float, idle_seconds: float
    ) -> None:
        """Begin reading MakeMKV's titles for the job, down to the minimum its scan recorded and within the drive's
        scan ceiling and idle limit; a read still running for it is replaced."""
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
        self, job_id: str, device_path: str, min_title_length_seconds: int, timeout_seconds: float, idle_seconds: float
    ) -> bool:
        report = await self._report(device_path, min_title_length_seconds, timeout_seconds, idle_seconds)
        try:
            await self._backend.post_titles(job_id, report)
        except httpx.HTTPStatusError as e:
            logger.warning("titles post for %s rejected by the backend (%s)", job_id, e)
            return False
        return report.failure is None

    async def _report(
        self, device_path: str, min_title_length_seconds: int, timeout_seconds: float, idle_seconds: float
    ) -> TitlesReport:
        """What the read found, or why it failed; a read still going at the probe limit is stopped (makemkvcon
        killed) and reported as a probe timeout, which nothing retries on its own."""
        try:
            async with asyncio.timeout(self._probe_timeout_seconds):
                return await self._read_report(device_path, min_title_length_seconds, timeout_seconds, idle_seconds)
        except TimeoutError:
            logger.warning("makemkv title read exceeded the probe limit device=%s", device_path)
            return TitlesReport(failure=probe_timeout_failure(self._probe_timeout_seconds))

    @staticmethod
    async def _read_report(
        device_path: str, min_title_length_seconds: int, timeout_seconds: float, idle_seconds: float
    ) -> TitlesReport:
        try:
            titles = await scan_titles(
                device_path, min_title_length_seconds, timeout_seconds=timeout_seconds, idle_seconds=idle_seconds
            )
        except MakemkvScanFailed as e:
            logger.warning("makemkv title read failed device=%s reason=%s err=%s", device_path, e.reason.value, e)
            return TitlesReport(failure=ScanFailure(reason=e.reason, detail=e.detail, output_tail=list(e.tail)))
        except (ScanError, OSError) as e:
            logger.warning("makemkv title read failed device=%s err=%s", device_path, e)
            return TitlesReport(failure=ScanFailure(reason=ScanFailureReason.MAKEMKV_ERROR, detail=str(e)))
        if not titles:
            logger.warning("makemkv listed no titles device=%s", device_path)
            return TitlesReport(failure=ScanFailure(reason=ScanFailureReason.MAKEMKV_ERROR, detail=NO_TITLES_FAILURE))
        return TitlesReport(titles=titles)
