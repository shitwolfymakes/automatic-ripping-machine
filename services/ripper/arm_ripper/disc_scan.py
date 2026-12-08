"""Scans the disc for its titles, retrying while a freshly-settled drive is not yet data-readable."""

import asyncio
import logging

from arm_common import DiscType, ScanFailureReason
from arm_common.disc_titles import is_structure_scan
from arm_common.schemas import ScanFailure, ScanResult
from arm_ripper.drive_poll import DriveErrorKind, DriveState, InsertDetector, classify_drive_error, read_drive_status
from arm_ripper.scan import MakemkvScanFailed, ScanError, scan as scan_disc
from arm_ripper.scan.makemkv import SCAN_MAX_SECONDS
from arm_ripper.source import is_file_source

# The moved code keeps the job controller's logger name so existing log filters and log text stay the same.
logger = logging.getLogger("arm_ripper.job_controller")

# A freshly-settled disc can report DISC_OK via the CDROM_DRIVE_STATUS ioctl
# before the medium is *data*-readable, so makemkvcon enumerates zero titles.
# The disc IS present (per ioctl), so a zero-title scan there means "not ready
# yet," not "genuinely empty" — retry, letting the drive finish spinning up /
# the TOC become readable. Generous budget (a quick 1-2s retry would miss a slow
# settle — the field report saw 4/4 discs fail); bounded so a genuinely
# unreadable disc resolves to a clear give-up in ~26s.
SCAN_NOT_READY_MAX_ATTEMPTS = 5
SCAN_NOT_READY_BACKOFFS = (2.0, 4.0, 8.0, 12.0)  # between attempts 1→2, 2→3, 3→4, 4→5


async def scan_or_none(
    device_path: str,
    min_title_length_seconds: int,
    *,
    timeout_seconds: float = SCAN_MAX_SECONDS,
    idle_seconds: float | None = None,
) -> ScanResult | None:
    """Scan the disc, listing titles down to `min_title_length_seconds`. A MakeMKV scan failure comes back as a
    result carrying `failure`, so the pipeline can fail a job with the reason; None after a log line when the scan
    fails otherwise or the drive goes absent mid-scan (which ends the pipeline). Any other OSError propagates."""
    try:
        return await _scan_with_ready_retry(device_path, min_title_length_seconds, timeout_seconds, idle_seconds)
    except MakemkvScanFailed as e:
        return _failed_scan_result(e)
    except ScanError as e:
        logger.error("scan failed device=%s err=%s", device_path, e)
        return None
    except OSError as e:
        if classify_drive_error(e) is not DriveErrorKind.ABSENT:
            raise
        logger.warning("drive went absent during scan device=%s — pipeline abandoned", device_path)
        return None


def _failed_scan_result(failure: MakemkvScanFailed) -> ScanResult:
    """Pure: the scan result that carries a MakeMKV failure to the backend, which fails a job with it. The disc
    type is what the failure learned (CINFO, or an ISO image's layout), else UNKNOWN."""
    return ScanResult(
        disc_type=failure.disc_type or DiscType.UNKNOWN,
        failure=ScanFailure(reason=failure.reason, detail=failure.detail, output_tail=list(failure.tail)),
    )


# Zero titles from these may be a drive still settling; DATA and CD have no titles by nature.
_RESCANNABLE_DISC_TYPES = frozenset({DiscType.BLURAY, DiscType.DVD, DiscType.UNKNOWN})

# MakeMKV failures a drive still spinning up produces: it could not open the disc, or makemkvcon gave up on it.
# The others (no key, read errors, timed out, expired) come out the same on a rescan.
_RESCANNABLE_FAILURES = frozenset({ScanFailureReason.DISC_OPEN_FAILED, ScanFailureReason.MAKEMKV_ERROR})


def _worth_rescanning(outcome: ScanResult | MakemkvScanFailed) -> bool:
    """Pure: whether a scan can come out differently on a retry: a video (or unidentified) disc with no titles, or
    a MakeMKV failure a settling drive produces. A data or audio-CD result is what the disc is, and so is a
    structure scan: it carries no MakeMKV titles by design, its playlists are the readable disc."""
    if isinstance(outcome, MakemkvScanFailed):
        return outcome.reason in _RESCANNABLE_FAILURES
    if outcome.titles or is_structure_scan(outcome):
        return False
    return outcome.disc_type in _RESCANNABLE_DISC_TYPES


def _settled(outcome: ScanResult | MakemkvScanFailed) -> ScanResult:
    """The scan's answer: its result, or its MakeMKV failure raised."""
    if isinstance(outcome, MakemkvScanFailed):
        raise outcome
    return outcome


async def _final_answer(device_path: str, outcome: ScanResult | MakemkvScanFailed) -> ScanResult:
    """The answer of a scan not worth repeating. A MakeMKV failure on a drive that no longer holds a disc is the
    tray opening mid-scan (makemkvcon can report the read errors and exit before the poller sees the eject), so it
    fails no job; an ISO file has no drive to ask."""
    if isinstance(outcome, MakemkvScanFailed) and not is_file_source(device_path):
        if not await _drive_holds_disc(device_path, "after a failed scan"):
            return _drive_left(device_path, outcome)
    return _settled(outcome)


def _drive_left(device_path: str, outcome: ScanResult | MakemkvScanFailed) -> ScanResult:
    """The answer of a scan whose drive no longer holds a readable disc: a zero-title result stands, but a MakeMKV
    failure is the drive's departure rather than the disc's fault, so it becomes a plain ScanError and fails no
    job."""
    if isinstance(outcome, MakemkvScanFailed):
        raise ScanError(f"disc left the drive after a failed scan device={device_path}") from outcome
    return outcome


async def _scan_once(
    device_path: str, min_title_length_seconds: int, timeout_seconds: float, idle_seconds: float | None
) -> ScanResult | MakemkvScanFailed:
    """One scan: its result, or the MakeMKV failure it raised."""
    try:
        return await scan_disc(
            device_path, min_title_length_seconds, timeout_seconds=timeout_seconds, idle_seconds=idle_seconds
        )
    except MakemkvScanFailed as e:
        return e


async def _scan_with_ready_retry(
    device_path: str,
    min_title_length_seconds: int,
    timeout_seconds: float = SCAN_MAX_SECONDS,
    idle_seconds: float | None = None,
) -> ScanResult:
    """Scan the disc, retrying when a DISC_OK drive yields zero titles on a video disc, or a MakeMKV failure a
    settling drive produces.

    A `DISC_OK` drive that scans to zero titles (or that MakeMKV cannot open)
    is almost certainly not data-ready yet (the medium reports present via
    ioctl before the first SCSI read succeeds). Retry with backoff to wait out
    the settle. If the disc leaves the drive (`_drive_holds_disc`: tray
    opened / disc pulled), stop: a zero-title result is returned, a MakeMKV failure
    becomes a ScanError. On exhaustion, return the last (empty) result or
    raise the last MakeMKV failure — the caller handles the give-up.

    Note: `read_drive_status` (os.open + ioctl) may raise OSError if the
    device node vanishes mid-retry (USB autosuspend / passthrough teardown);
    that propagates to the pipeline task boundary by design — the task ends
    and the drive poller re-arms on the next disc-insert event.
    """
    last: ScanResult | MakemkvScanFailed | None = None
    for attempt in range(1, SCAN_NOT_READY_MAX_ATTEMPTS + 1):
        last = await _scan_once(device_path, min_title_length_seconds, timeout_seconds, idle_seconds)
        if not _worth_rescanning(last):
            return await _final_answer(device_path, last)

        # An ISO file has no drive to settle: the CDROM_DRIVE_STATUS ioctl
        # below is invalid on a regular file (ENOTTY) and would crash the
        # one-shot source pipeline. Zero titles from a file is final.
        if is_file_source(device_path):
            logger.warning("scan: 0 titles from ISO source %s — nothing to retry", device_path)
            return _settled(last)

        if not await _drive_holds_disc(device_path, "after the scan"):
            return _drive_left(device_path, last)

        if attempt < SCAN_NOT_READY_MAX_ATTEMPTS:
            await _back_off_before_rescan(device_path, attempt)
            if not await _drive_holds_disc(device_path, "during backoff"):
                return _drive_left(device_path, last)

    logger.error(
        "DISC_UNREADABLE_AFTER_RETRIES device=%s drive_state=DISC_OK attempts=%d — "
        "disc present per ioctl but no readable titles after retries; check disc/drive "
        "readiness (dirty/damaged disc, drive spin-up, or container device passthrough)",
        device_path,
        SCAN_NOT_READY_MAX_ATTEMPTS,
    )
    assert last is not None
    return _settled(last)


async def _drive_holds_disc(device_path: str, when: str) -> bool:
    """Whether the drive still holds the disc this scan was started for, by the insert detector's disc-left rule:
    TRAY_OPEN, NO_DISC or a sustained NOT_READY run means it left; a single NOT_READY (a seated disc's spin
    transition) is read again a poll interval later until the reading settles. Logged when the disc left."""
    from arm_ripper.config import settings  # lazy: avoid import-time Settings() construction

    detector = InsertDetector(not_ready_rearm_polls=settings.ARM_NOT_READY_REARM_POLLS)
    detector.update(DriveState.DISC_OK)  # the disc the scan was started for
    while True:
        state = read_drive_status(device_path)
        detector.update(state)
        if detector.disc_left:
            logger.info("scan: disc left the drive %s (state=%s) device=%s — stopping", when, state.name, device_path)
            return False
        if state is not DriveState.NOT_READY:
            return True
        await asyncio.sleep(settings.POLL_INTERVAL_SECONDS)


async def _back_off_before_rescan(device_path: str, attempt: int) -> None:
    """Wait out this attempt's back-off before the next scan."""
    backoff = SCAN_NOT_READY_BACKOFFS[attempt - 1]
    logger.warning(
        "scan returned 0 titles while drive=DISC_OK (data not ready?) device=%s titles=0 retry=%d/%d backoff=%.0fs",
        device_path,
        attempt,
        SCAN_NOT_READY_MAX_ATTEMPTS,
        backoff,
    )
    await asyncio.sleep(backoff)
