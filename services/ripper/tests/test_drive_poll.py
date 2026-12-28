"""InsertDetector edge-detection tests.

The detector turns a stream of CDROM_DRIVE_STATUS readings into "start a
rip now" edges. The cases below mirror what real optical drives emit,
captured by probing the dev rig across an eject / manual-reclose cycle:

    DISC_OK -> (eject) -> TRAY_OPEN (~2s flash) -> NOT_READY (tray open)
            -> (manual close) -> NOT_READY (spin-up) -> DISC_OK

A genuine insertion therefore settles as NOT_READY -> DISC_OK, and at the
2s poll interval the TRAY_OPEN flash is frequently missed entirely.
"""

from __future__ import annotations

from arm_ripper.drive_poll import (
    DEFAULT_NOT_READY_REARM_POLLS,
    DriveState,
    InsertDetector,
    RemovalDetector,
    not_ready_removal_polls,
)


def _feed(detector: InsertDetector, states: list[DriveState]) -> list[bool]:
    return [detector.update(s) for s in states]


def test_boot_with_disc_present_fires_once_then_latches():
    det = InsertDetector()
    # Disc already seated at startup; subsequent steady DISC_OK polls must
    # not re-fire.
    assert _feed(det, [DriveState.DISC_OK] * 4) == [True, False, False, False]


def test_seated_disc_spin_flap_does_not_refire():
    det = InsertDetector()
    # A brief NOT_READY blip (≤ rearm threshold) is the drive re-reading a
    # seated disc, not a swap — must not start a second rip.
    out = _feed(
        det,
        [DriveState.DISC_OK, DriveState.NOT_READY, DriveState.NOT_READY, DriveState.DISC_OK],
    )
    assert out == [True, False, False, False]


def test_tray_open_flash_then_reinsert_refires():
    det = InsertDetector()
    # Flash caught: TRAY_OPEN re-arms immediately, close settles via
    # NOT_READY -> DISC_OK.
    out = _feed(
        det,
        [
            DriveState.DISC_OK,
            DriveState.TRAY_OPEN,
            DriveState.NOT_READY,
            DriveState.NOT_READY,
            DriveState.DISC_OK,
        ],
    )
    assert out[0] is True
    assert out[-1] is True
    assert out[1:-1] == [False, False, False]


def test_missed_tray_flash_sustained_not_ready_refires():
    # The exact real-world failure: at a 2s poll the TRAY_OPEN flash is
    # never sampled, so the swap looks like DISC_OK -> NOT_READY... -> DISC_OK.
    # A NOT_READY run past the rearm threshold must still re-arm.
    det = InsertDetector(not_ready_rearm_polls=3)
    out = _feed(
        det,
        [DriveState.DISC_OK]
        + [DriveState.NOT_READY] * 6  # tray sits open ~12s at a 2s interval
        + [DriveState.DISC_OK],
    )
    assert out[0] is True
    assert out[-1] is True


def test_no_disc_then_disc_refires():
    det = InsertDetector()
    out = _feed(det, [DriveState.DISC_OK, DriveState.NO_DISC, DriveState.DISC_OK])
    assert out == [True, False, True]


def test_no_info_is_neutral():
    # NO_INFO (ioctl busy/unknown, e.g. device held mid-rip) must neither
    # re-arm nor fire on its own.
    det = InsertDetector()
    out = _feed(det, [DriveState.DISC_OK, DriveState.NO_INFO, DriveState.DISC_OK])
    assert out == [True, False, False]


def test_no_info_does_not_reset_partial_not_ready_streak_into_refire():
    # A NO_INFO in the middle of a NOT_READY run resets the streak (it is
    # not a NOT_READY reading); the run must then re-accumulate before
    # re-arming, so a short NOT_READY / NO_INFO flap does not refire.
    det = InsertDetector(not_ready_rearm_polls=3)
    out = _feed(
        det,
        [
            DriveState.DISC_OK,
            DriveState.NOT_READY,
            DriveState.NOT_READY,
            DriveState.NO_INFO,
            DriveState.NOT_READY,
            DriveState.DISC_OK,
        ],
    )
    assert out == [True, False, False, False, False, False]


# --- RemovalDetector: the disc has left the drive -----------------------------


def _feed_removal(detector: RemovalDetector, states: list[DriveState]) -> list[bool]:
    return [detector.update(s) for s in states]


def test_removal_reports_after_the_debounce_and_keeps_reporting_while_empty():
    det = RemovalDetector(removed_polls=3, not_ready_polls=15)
    states = [DriveState.DISC_OK, DriveState.TRAY_OPEN, DriveState.NO_DISC, DriveState.NO_DISC, DriveState.TRAY_OPEN]
    assert _feed_removal(det, states) == [False, False, False, True, True]


def test_removal_streak_is_broken_by_any_other_reading():
    """A NOT_READY, an unreadable NO_INFO, a seated disc or an absent drive
    means the tray did not stay empty: the short count starts over."""
    for other in (DriveState.NOT_READY, DriveState.NO_INFO, DriveState.DISC_OK, DriveState.ABSENT):
        det = RemovalDetector(removed_polls=2, not_ready_polls=15)
        assert _feed_removal(det, [DriveState.NO_DISC, other, DriveState.NO_DISC]) == [False, False, False]


def test_removal_default_debounce_matches_the_not_ready_rearm():
    det = RemovalDetector(not_ready_polls=15)
    reports = _feed_removal(det, [DriveState.NO_DISC] * DEFAULT_NOT_READY_REARM_POLLS)
    assert reports == [False] * (DEFAULT_NOT_READY_REARM_POLLS - 1) + [True]


def test_removal_reports_a_tray_left_open():
    """A real drive flashes TRAY_OPEN for ~2 s, then reads NOT_READY for as
    long as the tray stays open: NOT_READY sustained past the long window
    counts as the disc gone."""
    det = RemovalDetector(removed_polls=3, not_ready_polls=5)
    states = [DriveState.DISC_OK, DriveState.TRAY_OPEN] + [DriveState.NOT_READY] * 5
    assert _feed_removal(det, states) == [False] * 5 + [True, True]


def test_removal_ignores_a_spin_up_shorter_than_the_window():
    """A spun-down drive waking reads NOT_READY for a few seconds with the disc seated."""
    det = RemovalDetector(removed_polls=3, not_ready_polls=5)
    states = [DriveState.DISC_OK] + [DriveState.NOT_READY] * 4 + [DriveState.DISC_OK] + [DriveState.NOT_READY] * 4
    assert not any(_feed_removal(det, states))


def test_not_ready_window_polls_cover_the_window_at_the_poll_interval():
    assert not_ready_removal_polls(2.0) == 15
    assert not_ready_removal_polls(7.0) == 5
    assert not_ready_removal_polls(60.0) == 1


def _left(detector: InsertDetector, states: list[DriveState]) -> list[bool]:
    out = []
    for s in states:
        detector.update(s)
        out.append(detector.disc_left)
    return out


def test_disc_left_marks_the_reading_that_re_arms_once():
    det = InsertDetector(not_ready_rearm_polls=3)
    ns = DriveState.NOT_READY
    out = _left(det, [DriveState.DISC_OK, ns, ns, ns, ns, DriveState.TRAY_OPEN])
    assert out == [False, False, False, True, False, False]


def test_disc_left_on_tray_open_or_no_disc_after_a_flap_or_no_info():
    for between, gone in [
        (DriveState.NOT_READY, DriveState.TRAY_OPEN),
        (DriveState.NOT_READY, DriveState.NO_DISC),
        (DriveState.NO_INFO, DriveState.TRAY_OPEN),
    ]:
        assert _left(InsertDetector(), [DriveState.DISC_OK, between, gone]) == [False, False, True]


def test_disc_left_needs_a_disc_to_have_been_seen():
    """No rip was started for any disc, so a no-media reading is not a disc leaving."""
    assert _left(InsertDetector(), [DriveState.NO_DISC, DriveState.TRAY_OPEN]) == [False, False]


def test_a_single_not_ready_flap_is_not_a_disc_leaving():
    det = InsertDetector()
    out = _left(det, [DriveState.DISC_OK, DriveState.NOT_READY, DriveState.DISC_OK])
    assert out == [False, False, False]
