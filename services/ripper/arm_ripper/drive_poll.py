import errno
import math
import fcntl
import os
from enum import IntEnum, StrEnum

# <linux/cdrom.h>
CDROM_DRIVE_STATUS = 0x5326
CDROM_DISC_STATUS = 0x5327

CDS_NO_INFO = 0
CDS_NO_DISC = 1
CDS_TRAY_OPEN = 2
CDS_DRIVE_NOT_READY = 3
CDS_DISC_OK = 4


class DriveState(IntEnum):
    NO_INFO = CDS_NO_INFO
    NO_DISC = CDS_NO_DISC
    TRAY_OPEN = CDS_TRAY_OPEN
    NOT_READY = CDS_DRIVE_NOT_READY
    DISC_OK = CDS_DISC_OK
    # Not a kernel value. The device node is missing or has no hardware behind
    # it (drive unplugged, or not yet enumerated). Neutral for InsertDetector,
    # like NO_INFO; the poll loop resets the detector explicitly on reattach.
    ABSENT = -1


class DiscContent(IntEnum):
    """What the kernel reads from the loaded disc's table of contents (CDROM_DISC_STATUS). DVDs and Blu-rays
    report DATA_1."""

    NO_INFO = 0
    NO_DISC = 1
    AUDIO = 100
    DATA_1 = 101
    DATA_2 = 102
    XA_2_1 = 103
    XA_2_2 = 104
    MIXED = 105  # audio tracks plus a data track (enhanced CD)


AUDIO_CONTENT = frozenset({DiscContent.AUDIO, DiscContent.MIXED})


class DriveErrorKind(StrEnum):
    """Why open()/ioctl on the drive node failed. Drives the poll loop's
    log-once-per-transition behaviour: each kind is one event, not a
    per-poll signal."""

    ABSENT = "absent"  # ENOENT / ENXIO / ENODEV — plug it in
    MISCONFIGURED = "misconfigured"  # EPERM / EACCES — cgroup rule or group is wrong
    OTHER = "other"  # EIO and friends — a real per-poll signal, keep logging


_ABSENT_ERRNOS = frozenset({errno.ENOENT, errno.ENXIO, errno.ENODEV})
_MISCONFIGURED_ERRNOS = frozenset({errno.EPERM, errno.EACCES})


def classify_drive_error(exc: OSError) -> DriveErrorKind:
    if exc.errno in _ABSENT_ERRNOS:
        return DriveErrorKind.ABSENT
    if exc.errno in _MISCONFIGURED_ERRNOS:
        return DriveErrorKind.MISCONFIGURED
    return DriveErrorKind.OTHER


def _query_drive(device_path: str, request: int) -> int:
    """One argument-less ioctl on the drive node, opened non-blocking so it answers without waiting for the medium."""
    fd = os.open(device_path, os.O_RDONLY | os.O_NONBLOCK)
    try:
        return fcntl.ioctl(fd, request)
    finally:
        os.close(fd)


def read_drive_status(device_path: str) -> DriveState:
    raw = _query_drive(device_path, CDROM_DRIVE_STATUS)
    try:
        return DriveState(raw)
    except ValueError:
        return DriveState.NO_INFO


def read_disc_content(device_path: str) -> DiscContent:
    raw = _query_drive(device_path, CDROM_DISC_STATUS)
    try:
        return DiscContent(raw)
    except ValueError:
        return DiscContent.NO_INFO


# A real drive only reports TRAY_OPEN for a ~2s flash when the tray opens,
# then reports NOT_READY for as long as the tray sits open. With the 2s
# poll interval that flash routinely lands between polls, so the only
# reliable "the tray was opened" signal is a sustained NOT_READY run. This
# is the number of consecutive NOT_READY readings (≈ this × POLL_INTERVAL
# seconds) past which we assume the disc was swapped and re-arm. A seated
# disc's spin-up can last longer than this and re-arms too; see
# NOT_READY_REMOVAL_SECONDS.
# default fallback; production passes settings.ARM_NOT_READY_REARM_POLLS
DEFAULT_NOT_READY_REARM_POLLS = 3


class InsertDetector:
    """Edge-detects 'a disc just became available to rip' from a stream of
    CDROM_DRIVE_STATUS readings.

    A naive `prev != DISC_OK and now == DISC_OK` edge does not work on real
    optical drives. On insertion the tray flashes TRAY_OPEN for ~2s, sits
    in NOT_READY while open, then spins up straight to DISC_OK — so a
    genuine insertion settles as `NOT_READY -> DISC_OK`. Excluding
    NOT_READY from the edge (the previous behaviour) swallowed every real
    insertion; including it double-fired on a seated disc's brief spin-flap.

    Instead we latch ``_handled`` when a rip is kicked off for the disc
    currently in the drive, and re-arm only once the disc has demonstrably
    left:

    * an unambiguous no-media reading (NO_DISC / TRAY_OPEN), or
    * NOT_READY sustained past ``not_ready_rearm_polls`` consecutive
      readings — the fallback for when the brief TRAY_OPEN flash falls
      between polls (the common case at a 2s interval).

    NO_INFO (ioctl failure / unknown, e.g. the device held busy mid-rip)
    is treated as neutral: it neither re-arms nor fires.
    """

    def __init__(self, *, not_ready_rearm_polls: int = DEFAULT_NOT_READY_REARM_POLLS) -> None:
        self._handled = False
        self._disc_left = False
        self._not_ready_streak = 0
        self._not_ready_rearm_polls = not_ready_rearm_polls

    @property
    def disc_left(self) -> bool:
        """True when the last reading re-armed the detector: the disc a rip was started for has left the drive."""
        return self._disc_left

    def reset(self) -> None:
        """Forget the current disc. Called when the drive reattaches after an
        ABSENT run: whatever is in the tray now may be a different disc, so
        the next DISC_OK must fire."""
        self._handled = False
        self._not_ready_streak = 0

    def update(self, state: DriveState) -> bool:
        """Feed one reading; return True exactly once per insertion, when a
        rip pipeline should start for the disc now in the drive."""
        reads_out = self._reads_disc_out(state)
        self._disc_left = self._handled and reads_out
        if reads_out:
            self._handled = False

        if state == DriveState.DISC_OK and not self._handled:
            self._handled = True
            return True
        return False

    def _reads_disc_out(self, state: DriveState) -> bool:
        """Count this reading into the NOT_READY streak and report whether it says the drive holds no disc: NO_DISC,
        TRAY_OPEN, or a NOT_READY run past `not_ready_rearm_polls`."""
        if state == DriveState.NOT_READY:
            self._not_ready_streak += 1
            return self._not_ready_streak >= self._not_ready_rearm_polls
        self._not_ready_streak = 0
        return state in (DriveState.NO_DISC, DriveState.TRAY_OPEN)


# A tray left open reads NOT_READY for as long as it stays open (after the
# ~2s TRAY_OPEN flash), so NOT_READY sustained this long also means the disc
# is gone. A seated disc waking from spin-down reads NOT_READY ("becoming
# ready") too, for the few seconds the spin-up takes (typically 2-10 s, a
# slow Blu-ray drive up to ~15 s); 30 s is twice the slowest of those, so a
# held disc's spin-up never counts as a removal, while an open tray is
# noticed within half a minute. At the default 2 s poll that is 15 polls.
# A spin-up that outlasts the insert re-arm (ARM_NOT_READY_REARM_POLLS polls,
# 6 s at the defaults) does count as an insert: the disc is identified again,
# and the backend hands back the job it already holds when the disc matches
# it by fingerprint or, for a CD, by MusicBrainz disc id.
NOT_READY_REMOVAL_SECONDS = 30.0


def not_ready_removal_polls(poll_interval_seconds: float) -> int:
    """The consecutive NOT_READY polls that span NOT_READY_REMOVAL_SECONDS at this poll interval (at least one)."""
    return max(1, math.ceil(NOT_READY_REMOVAL_SECONDS / poll_interval_seconds))


class RemovalDetector:
    """Tells, from a stream of CDROM_DRIVE_STATUS readings, that the disc has left the drive: the drive read
    NO_DISC or TRAY_OPEN for ``removed_polls`` consecutive polls, or stayed empty-or-NOT_READY (a tray left open)
    for ``not_ready_polls``. Level-triggered: it keeps reporting on every further such poll, so a pipeline that
    parks after the disc already left is still released. A seated disc's reading (DISC_OK), an unreadable NO_INFO
    or an absent drive starts both counts over."""

    def __init__(self, *, removed_polls: int = DEFAULT_NOT_READY_REARM_POLLS, not_ready_polls: int) -> None:
        self._removed_polls = removed_polls
        self._not_ready_polls = not_ready_polls
        self._empty_streak = 0
        self._open_streak = 0

    def update(self, state: DriveState) -> bool:
        """Feed one reading; True while the readings since the last seated disc say the disc is gone."""
        empty = state in (DriveState.NO_DISC, DriveState.TRAY_OPEN)
        self._empty_streak = self._empty_streak + 1 if empty else 0
        self._open_streak = self._open_streak + 1 if empty or state == DriveState.NOT_READY else 0
        return self._empty_streak >= self._removed_polls or self._open_streak >= self._not_ready_polls
