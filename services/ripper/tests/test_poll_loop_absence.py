# services/ripper/tests/test_poll_loop_absence.py
"""poll_loop: absence is a first-class, once-logged transition; reattach
re-arms insert detection and re-runs the boot probe; renumbering is followed
and reported to the backend."""

import os

os.environ.setdefault("ARM_DRIVE_DEV", "/dev/sr0")
os.environ.setdefault("ARM_DRIVE_ID", "drv_test")
os.environ.setdefault("ARM_BACKEND_URL", "https://backend")
os.environ.setdefault("ARM_SERVICE_TOKEN", "tok")

import asyncio  # noqa: E402
import errno  # noqa: E402
import logging  # noqa: E402
from typing import Any  # noqa: E402

import httpx  # noqa: E402
import arm_ripper.disc_scan as disc_scan_module  # noqa: E402
import pytest  # noqa: E402
from arm_ripper import drive_poller  # noqa: E402
from arm_ripper.drive_handle import DriveHandle  # noqa: E402
from arm_ripper.drive_poll import DriveState  # noqa: E402
from arm_ripper.drive_resolve import ResolvedDevice  # noqa: E402
from arm_ripper.job_controller import JobController  # noqa: E402

from tests.test_job_controller import FakeClient  # noqa: E402


class _Controller:
    def __init__(self) -> None:
        self.inserted: list[str] = []
        self.idle = True
        self.removed = 0
        self.scan_cancels = 0
        self.scan_running = True

    def is_idle(self) -> bool:
        return self.idle

    def cancel_scan(self) -> bool:
        self.scan_cancels += 1
        return self.scan_running

    async def handle_disc_inserted(self, device: str) -> None:
        self.inserted.append(device)

    def on_disc_removed(self) -> None:
        self.removed += 1


class _Client:
    def __init__(self, order: list[str] | None = None) -> None:
        self.device_path_updates: list[str] = []
        self.drive_device_path: str | None = None
        self.get_drive_calls = 0
        self.order = order if order is not None else []

    async def update_device_path(self, *, drive_id: str, device_path: str) -> None:
        self.device_path_updates.append(device_path)
        self.order.append("report_node")

    async def get_drive(self, drive_id: str):
        self.get_drive_calls += 1
        if self.drive_device_path is None:
            return None

        class _D:
            device_path = self.drive_device_path

        return _D()


class Script:
    """Feed poll_loop a scripted sequence of (resolution, drive status) per tick."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, ticks: list[tuple[ResolvedDevice | None, object]]) -> None:
        self.ticks = ticks
        self.i = 0
        self.boot_probes = 0
        self.order: list[str] = []
        self.client = _Client(self.order)
        self.controller = _Controller()
        # amain pre-resolves the handle before the loop starts, so
        # present-at-start is the realistic initial state.
        self.handle = DriveHandle("/dev/sr0")

        def fake_resolve(by_id, hint, *, disk_root, dev_root, sysfs_root):
            if self.i >= len(self.ticks):
                raise asyncio.CancelledError
            return self.ticks[self.i][0]

        def fake_status(device: str) -> DriveState:
            item = self.ticks[self.i][1]
            if isinstance(item, int) and not isinstance(item, DriveState):
                raise OSError(item, "x", device)
            assert isinstance(item, DriveState)
            return item

        async def fake_boot_probe(client, drive_id, device_path, controller) -> None:
            self.boot_probes += 1
            self.order.append("boot_probe")

        real_sleep = asyncio.sleep

        async def tick_sleep(_s: float) -> None:
            self.i += 1
            await real_sleep(0)  # yield so create_task()'d pipelines actually run

        monkeypatch.setattr(drive_poller, "resolve_drive_device", fake_resolve)
        # Every node is on this drive's port unless a test says otherwise; the
        # real /sys of the test host must not decide.
        monkeypatch.setattr(drive_poller, "node_port", lambda node, *, sysfs_root: "pci0/usb1/1-2")
        monkeypatch.setattr(drive_poller, "read_drive_status", fake_status)
        monkeypatch.setattr(drive_poller, "boot_probe", fake_boot_probe)
        monkeypatch.setattr(drive_poller.asyncio, "sleep", tick_sleep)

    async def run(self) -> None:
        controller: Any = self.controller
        client: Any = self.client
        with pytest.raises(asyncio.CancelledError):
            await drive_poller.poll_loop(controller, self.handle, client=client, drive_id="drv_1")


SR0 = ResolvedDevice(path="/dev/sr0", via="by_id")
SR2 = ResolvedDevice(path="/dev/sr2", via="by_id")


async def test_absence_is_logged_once_across_many_polls(monkeypatch, caplog) -> None:
    caplog.set_level(logging.INFO, logger="arm_ripper")
    s = Script(monkeypatch, [(SR0, DriveState.NO_DISC)] + [(None, None)] * 20)
    await s.run()
    absent = [r for r in caplog.records if "drive absent" in r.message]
    assert len(absent) == 1
    assert s.handle.absent


async def test_reattach_resets_detector_and_reruns_boot_probe(monkeypatch, caplog) -> None:
    caplog.set_level(logging.INFO, logger="arm_ripper")
    s = Script(
        monkeypatch,
        [
            (SR0, DriveState.DISC_OK),  # disc A rips
            (None, None),  # unplugged
            (None, None),
            (SR0, DriveState.DISC_OK),  # back, with (maybe) disc B seated: must rip again
        ],
    )
    await s.run()
    assert s.controller.inserted == ["/dev/sr0", "/dev/sr0"]
    assert s.boot_probes == 1
    assert sum("drive present" in r.message for r in caplog.records) == 1
    # The hint that found the drive is logged as such, and the node
    # is reported to the backend BEFORE the probe — _on_reattached can run a
    # whole resumed rip, and the UI must not sit on the stale node meanwhile.
    assert any("drive present at /dev/sr0 via by_id (reattached)" in r.message for r in caplog.records)
    assert s.order == ["report_node", "boot_probe"]


async def test_a_move_logs_the_resolution_hint(monkeypatch, caplog) -> None:
    caplog.set_level(logging.INFO, logger="arm_ripper")
    s = Script(monkeypatch, [(SR0, DriveState.NO_DISC), (SR2, DriveState.NO_DISC)])
    await s.run()
    assert any("drive node moved to /dev/sr2 via by_id" in r.message for r in caplog.records)


async def test_reattach_skips_boot_probe_while_a_rip_is_still_running(monkeypatch, caplog) -> None:
    """The drive was yanked mid-rip: makemkvcon is still running against the
    old node when it comes back. boot_probe would resume the same job, wipe
    the raw dir under the live process and start a second rip."""
    caplog.set_level(logging.INFO, logger="arm_ripper")
    s = Script(
        monkeypatch,
        [
            (SR0, DriveState.DISC_OK),  # disc A starts ripping
            (None, None),  # unplugged mid-rip
            (SR0, DriveState.DISC_OK),  # back — but the pipeline never stopped
        ],
    )
    s.controller.idle = False
    await s.run()
    assert s.boot_probes == 0
    assert sum("skipping boot probe" in r.message for r in caplog.records) == 1


async def test_renumbering_is_followed_and_reported(monkeypatch) -> None:
    s = Script(monkeypatch, [(SR0, DriveState.NO_DISC), (None, None), (SR2, DriveState.DISC_OK)])
    await s.run()
    assert s.handle.current == "/dev/sr2"
    assert s.controller.inserted == ["/dev/sr2"]
    assert s.client.device_path_updates == ["/dev/sr2"]


async def test_node_vanishing_between_resolve_and_open_becomes_absent(monkeypatch, caplog) -> None:
    caplog.set_level(logging.INFO, logger="arm_ripper")
    s = Script(monkeypatch, [(SR0, DriveState.NO_DISC), (SR0, errno.ENXIO), (SR0, errno.ENXIO)])
    await s.run()
    # resolve said present but open() said ENXIO: that's absence, logged once.
    assert sum("drive absent" in r.message for r in caplog.records) == 1
    assert not any("ioctl failed" in r.message for r in caplog.records)


async def test_permission_errors_log_once_as_misconfigured(monkeypatch, caplog) -> None:
    caplog.set_level(logging.INFO, logger="arm_ripper")
    s = Script(monkeypatch, [(SR0, errno.EPERM)] * 6)
    await s.run()
    mis = [r for r in caplog.records if "misconfigured" in r.message]
    assert len(mis) == 1
    assert not any("ioctl failed" in r.message for r in caplog.records)


async def test_misconfigured_logs_once_per_transition_not_once_ever(monkeypatch, caplog) -> None:
    """Once-per-transition: a drive that recovers and breaks again must say so
    the second time too."""
    caplog.set_level(logging.INFO, logger="arm_ripper")
    s = Script(monkeypatch, [(SR0, errno.EPERM), (SR0, DriveState.NO_DISC), (SR0, errno.EPERM)])
    await s.run()
    assert sum("misconfigured" in r.message for r in caplog.records) == 2


async def test_other_errors_still_log_every_poll(monkeypatch, caplog) -> None:
    caplog.set_level(logging.INFO, logger="arm_ripper")
    s = Script(monkeypatch, [(SR0, errno.EIO)] * 4)
    await s.run()
    assert sum("ioctl failed" in r.message for r in caplog.records) == 4


async def test_port_identity_refreshes_hint_from_backend_while_absent(monkeypatch) -> None:
    """No by-id link: the only way to follow a renumbering is the backend's
    scanner, which keeps device_path current by port. The loop must ask."""
    monkeypatch.setattr(drive_poller.settings, "ARM_DRIVE_BY_ID", None)
    seen_hints: list[str] = []

    s = Script(monkeypatch, [(None, None), (None, None), (SR2, DriveState.NO_DISC)])
    s.client.drive_device_path = "/dev/sr2"
    real = drive_poller.resolve_drive_device

    def spy(by_id, hint, **kw):
        seen_hints.append(hint)
        return real(by_id, hint, **kw)

    monkeypatch.setattr(drive_poller, "resolve_drive_device", spy)
    await s.run()
    assert "/dev/sr2" in seen_hints  # backend-supplied hint was used


async def test_port_identity_keeps_a_renumbered_node_once_it_resolves(monkeypatch, caplog) -> None:
    """The backend's node resolves on the refresh tick; the following
    ticks must keep using it, not go back to ARM_DRIVE_DEV (gone) and flap
    absent/present every other poll."""
    caplog.set_level(logging.INFO, logger="arm_ripper")
    monkeypatch.setattr(drive_poller.settings, "ARM_DRIVE_BY_ID", None)
    monkeypatch.setattr(drive_poller.settings, "ARM_DRIVE_DEV", "/dev/sr0")
    # Present on sr0, then sr0 disappears; the drive now lives at sr2 only.
    s = Script(monkeypatch, [(None, DriveState.NO_DISC)] + [(None, DriveState.DISC_OK)] * 12)
    s.client.drive_device_path = "/dev/sr2"

    def hint_aware(by_id, hint, *, disk_root, dev_root, sysfs_root):
        if s.i >= len(s.ticks):
            raise asyncio.CancelledError
        if s.i == 0:
            return ResolvedDevice(path="/dev/sr0", via="hint")
        return ResolvedDevice(path="/dev/sr2", via="hint") if hint == "/dev/sr2" else None

    monkeypatch.setattr(drive_poller, "resolve_drive_device", hint_aware)
    await s.run()
    absent = [r for r in caplog.records if "drive absent" in r.message]
    reattached = [r for r in caplog.records if "reattached" in r.message]
    assert len(absent) == 1
    assert len(reattached) == 1
    assert s.boot_probes == 1
    assert s.client.get_drive_calls == 1
    assert s.handle.current == "/dev/sr2"


async def test_absent_drive_back_on_its_configured_node_is_found_without_the_backend(monkeypatch, caplog) -> None:
    """A renumbered drive (sr0 -> sr2) is replugged and comes
    back as sr0 while the backend is unreachable. The kept sr2 hint must not
    be the only node tried; ARM_DRIVE_DEV is tried too while absent."""
    caplog.set_level(logging.INFO, logger="arm_ripper")
    monkeypatch.setattr(drive_poller.settings, "ARM_DRIVE_BY_ID", None)
    monkeypatch.setattr(drive_poller.settings, "ARM_DRIVE_DEV", "/dev/sr0")
    s = Script(monkeypatch, [(None, DriveState.NO_DISC)] * 12)
    s.client.drive_device_path = "/dev/sr2"
    real_get_drive = s.client.get_drive

    async def get_drive(drive_id: str):
        if s.i >= 4:
            raise httpx.ConnectError("backend down")
        return await real_get_drive(drive_id)

    s.client.get_drive = get_drive  # type: ignore[method-assign]

    def hint_aware(by_id, hint, *, disk_root, dev_root, sysfs_root):
        if s.i >= len(s.ticks):
            raise asyncio.CancelledError
        # sr0 until tick 1, then sr2 until tick 4, then sr0 again.
        node = "/dev/sr2" if 1 <= s.i < 4 else "/dev/sr0"
        if s.i == 1:
            node = None
        return ResolvedDevice(path=hint, via="hint") if hint == node else None

    monkeypatch.setattr(drive_poller, "resolve_drive_device", hint_aware)
    await s.run()
    reattached = [r for r in caplog.records if "reattached" in r.message]
    assert len(reattached) == 2
    assert s.handle.current == "/dev/sr0" and not s.handle.absent


async def test_absent_drive_never_takes_its_configured_node_from_another_port(monkeypatch, caplog) -> None:
    """On a multi-drive host the configured node may now be
    another drive's. While this drive is absent and the backend is down,
    sr0 on a different port must not be adopted (two rippers, one drive)."""
    caplog.set_level(logging.INFO, logger="arm_ripper")
    monkeypatch.setattr(drive_poller.settings, "ARM_DRIVE_BY_ID", None)
    monkeypatch.setattr(drive_poller.settings, "ARM_DRIVE_DEV", "/dev/sr0")
    s = Script(monkeypatch, [(None, DriveState.NO_DISC)] * 12)
    s.client.drive_device_path = "/dev/sr2"
    real_get_drive = s.client.get_drive

    async def get_drive(drive_id: str):
        if s.i >= 4:
            raise httpx.ConnectError("backend down")
        return await real_get_drive(drive_id)

    s.client.get_drive = get_drive  # type: ignore[method-assign]
    # This drive is on 1-2 (as sr0, then sr2); from tick 4 sr0 is drive B on 1-3.
    monkeypatch.setattr(
        drive_poller,
        "node_port",
        lambda node, *, sysfs_root: "pci0/usb1/1-3" if node == "/dev/sr0" and s.i >= 4 else "pci0/usb1/1-2",
    )

    def hint_aware(by_id, hint, *, disk_root, dev_root, sysfs_root):
        if s.i >= len(s.ticks):
            raise asyncio.CancelledError
        node = "/dev/sr2" if 1 < s.i < 4 else "/dev/sr0"
        return ResolvedDevice(path=hint, via="hint") if hint == node else None

    monkeypatch.setattr(drive_poller, "resolve_drive_device", hint_aware)
    await s.run()
    assert s.handle.absent  # sr0 (drive B) was never adopted


async def test_hint_refresh_is_throttled_while_the_drive_stays_absent(monkeypatch) -> None:
    """The backend's scanner republishes on its own cadence; asking it every
    POLL_INTERVAL adds nothing. Refresh on the first absent tick, then once per
    HEARTBEAT_INTERVAL's worth of ticks."""
    monkeypatch.setattr(drive_poller.settings, "ARM_DRIVE_BY_ID", None)
    every = drive_poller._hint_refresh_every_n_ticks()
    assert every > 1  # otherwise this test proves nothing
    # tick 0 present, then 2*every absent ticks.
    s = Script(monkeypatch, [(SR0, DriveState.NO_DISC)] + [(None, None)] * (2 * every))
    await s.run()
    # Ticks 1..2*every run with the previous state ABSENT: ticks 1 and 1+every
    # (and 1+2*every, which the script does not reach) consult the backend.
    assert s.client.get_drive_calls == 2


async def test_a_node_that_answers_enxio_still_refreshes_the_hint(monkeypatch) -> None:
    """The node resolves but open() says ENXIO. That is absence too,
    and the handle stays populated — so gating on handle.absent would never
    refresh here. Gate on the previous tick's state instead."""
    monkeypatch.setattr(drive_poller.settings, "ARM_DRIVE_BY_ID", None)
    s = Script(monkeypatch, [(SR0, errno.ENXIO), (SR0, errno.ENXIO)])
    await s.run()
    assert not s.handle.absent  # the handle kept the node
    assert s.client.get_drive_calls == 1  # ...and the hint was refreshed anyway


async def test_a_failing_boot_probe_after_reattach_is_logged_and_swallowed(monkeypatch, caplog) -> None:
    """Recovery is best-effort: a boot_probe crash is logged at ERROR and never propagates."""

    async def _boom(*_args, **_kwargs) -> None:
        raise RuntimeError("probe exploded")

    monkeypatch.setattr(drive_poller, "boot_probe", _boom)
    with caplog.at_level(logging.ERROR):
        await drive_poller._on_reattached(_Client(), "drv_1", DriveHandle("/dev/sr0"), _Controller())
    records = [r for r in caplog.records if r.levelno == logging.ERROR]
    assert [r.getMessage() for r in records] == ["boot probe after reattach failed: probe exploded"]


class _FailingNodeClient:
    def __init__(self, exc: Exception) -> None:
        self.exc = exc

    async def update_device_path(self, *, drive_id: str, device_path: str) -> None:
        raise self.exc


@pytest.mark.parametrize("exc", [httpx.ConnectError("boom"), OSError("disk gone")])
async def test_a_failed_device_path_update_is_logged_and_swallowed(exc, caplog) -> None:
    """An HTTP or OS error reporting the node is a WARNING, not a crash."""
    with caplog.at_level(logging.WARNING):
        await drive_poller._report_node(_FailingNodeClient(exc), "drv_1", "/dev/sr0")  # type: ignore[arg-type]
    records = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert [r.getMessage() for r in records] == [f"device-path update failed: {exc}"]


# --- the disc leaving the drive is reported to the controller ---------------


async def test_disc_removal_is_reported_once_the_tray_stays_empty(monkeypatch) -> None:
    """Debounced like the NOT_READY re-arm (3 polls by default), then reported
    on every empty poll; a disc going back in is picked up as a new insert."""
    monkeypatch.setattr(drive_poller.settings, "ARM_NOT_READY_REARM_POLLS", 3)
    s = Script(
        monkeypatch,
        [
            (SR0, DriveState.DISC_OK),
            (SR0, DriveState.TRAY_OPEN),
            (SR0, DriveState.NO_DISC),
            (SR0, DriveState.NO_DISC),  # third empty poll: reported
            (SR0, DriveState.NO_DISC),  # still empty: reported again
            (SR0, DriveState.NOT_READY),
            (SR0, DriveState.DISC_OK),  # a disc went back in
        ],
    )
    await s.run()
    assert s.controller.removed == 2
    assert s.controller.inserted == ["/dev/sr0", "/dev/sr0"]


async def test_brief_empty_readings_are_not_reported(monkeypatch) -> None:
    monkeypatch.setattr(drive_poller.settings, "ARM_NOT_READY_REARM_POLLS", 3)
    s = Script(
        monkeypatch,
        [
            (SR0, DriveState.DISC_OK),
            (SR0, DriveState.TRAY_OPEN),
            (SR0, DriveState.NO_DISC),
            (SR0, DriveState.NOT_READY),
            (SR0, DriveState.NO_DISC),
            (SR0, DriveState.NO_DISC),
            (SR0, DriveState.DISC_OK),
        ],
    )
    await s.run()
    assert s.controller.removed == 0


async def test_a_tray_left_open_is_reported_after_the_not_ready_window(monkeypatch) -> None:
    """TRAY_OPEN flash then NOT_READY while the tray stays open: reported once
    NOT_READY has lasted the long window (15 polls at the 2 s interval)."""
    monkeypatch.setattr(drive_poller.settings, "POLL_INTERVAL_SECONDS", 2.0)
    s = Script(
        monkeypatch, [(SR0, DriveState.DISC_OK), (SR0, DriveState.TRAY_OPEN)] + [(SR0, DriveState.NOT_READY)] * 14
    )
    await s.run()
    assert s.controller.removed == 1


async def test_a_spin_up_is_not_reported_as_a_removal(monkeypatch) -> None:
    monkeypatch.setattr(drive_poller.settings, "POLL_INTERVAL_SECONDS", 2.0)
    s = Script(
        monkeypatch, [(SR0, DriveState.DISC_OK)] + [(SR0, DriveState.NOT_READY)] * 14 + [(SR0, DriveState.DISC_OK)]
    )
    await s.run()
    assert s.controller.removed == 0


async def test_an_insert_while_the_last_pipeline_still_runs_reaches_the_controller(monkeypatch) -> None:
    """A disc swapped or re-seated while a pipeline is parked: the insert is
    handed to the controller, which decides (it ends a parked wait), instead
    of being dropped by the poller."""
    s = Script(
        monkeypatch,
        [
            (SR0, DriveState.DISC_OK),
            (SR0, DriveState.TRAY_OPEN),
            (SR0, DriveState.NOT_READY),
            (SR0, DriveState.DISC_OK),
        ],
    )
    parked = asyncio.Event()

    async def _parked_insert(device: str) -> None:
        s.controller.inserted.append(device)
        if len(s.controller.inserted) == 1:
            await parked.wait()

    s.controller.handle_disc_inserted = _parked_insert  # type: ignore[method-assign]
    await s.run()
    parked.set()
    assert s.controller.inserted == ["/dev/sr0", "/dev/sr0"]


@pytest.mark.parametrize("gone", [DriveState.TRAY_OPEN, DriveState.NO_DISC])
async def test_tray_leaving_disc_ok_cancels_the_scan(monkeypatch, caplog, gone) -> None:
    caplog.set_level(logging.INFO, logger="arm_ripper")
    s = Script(monkeypatch, [(SR0, DriveState.DISC_OK), (SR0, gone)])
    await s.run()
    assert s.controller.scan_cancels == 1
    assert "scan cancelled" in caplog.text


async def test_tray_left_with_no_scan_running_is_quiet(monkeypatch, caplog) -> None:
    caplog.set_level(logging.INFO, logger="arm_ripper")
    s = Script(monkeypatch, [(SR0, DriveState.DISC_OK), (SR0, DriveState.TRAY_OPEN)])
    s.controller.scan_running = False
    await s.run()
    assert s.controller.scan_cancels == 1
    assert "scan cancelled" not in caplog.text


@pytest.mark.parametrize(
    "ticks",
    [
        [DriveState.NO_DISC, DriveState.TRAY_OPEN],
        [DriveState.DISC_OK, DriveState.DISC_OK],
        [DriveState.DISC_OK, DriveState.NOT_READY],
    ],
)
async def test_other_transitions_do_not_cancel_the_scan(monkeypatch, ticks) -> None:
    s = Script(monkeypatch, [(SR0, t) for t in ticks])
    await s.run()
    assert s.controller.scan_cancels == 0


class _HangingScan:
    """A pre-job scan that never ends on its own; records whether it started and whether it was cancelled."""

    def __init__(self) -> None:
        self.started = False
        self.cancelled = False

    async def __call__(self, _device_path: str, _min_title_length_seconds: int, **_options: object) -> object:
        self.started = True
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            self.cancelled = True
            raise
        raise AssertionError("unreachable")


def _real_pipeline(monkeypatch: pytest.MonkeyPatch, s: Script) -> tuple[_HangingScan, JobController]:
    """Swap the script's stub controller for a real JobController whose scan hangs, and give each poll tick enough
    loop turns for the pipeline to reach the scan."""
    scan = _HangingScan()
    monkeypatch.setattr(disc_scan_module, "scan_disc", scan)
    controller = JobController(FakeClient(), "drv_test")  # type: ignore[arg-type]

    async def no_prepare() -> None:
        return None

    controller._makemkv.prepare = no_prepare  # type: ignore[method-assign]
    s.controller = controller  # type: ignore[assignment]
    tick_sleep = asyncio.sleep
    real_sleep = _REAL_SLEEP

    async def roomy_tick(_s: float) -> None:
        await tick_sleep(_s)
        for _ in range(20):
            await real_sleep(0)

    monkeypatch.setattr(drive_poller.asyncio, "sleep", roomy_tick)
    return scan, controller


_REAL_SLEEP = asyncio.sleep
NR = DriveState.NOT_READY


@pytest.mark.parametrize(
    "after",
    [
        [DriveState.TRAY_OPEN],
        [DriveState.NO_DISC],
        [NR, NR, NR],
        [NR, DriveState.TRAY_OPEN],
        [NR, DriveState.NO_DISC],
        [DriveState.NO_INFO, DriveState.TRAY_OPEN],
    ],
    ids=[
        "tray-open",
        "no-disc",
        "sustained-not-ready",
        "not-ready-tray-open",
        "not-ready-no-disc",
        "no-info-tray-open",
    ],
)
async def test_the_disc_leaving_cancels_a_hanging_pre_job_scan(monkeypatch, after) -> None:
    s = Script(monkeypatch, [(SR0, t) for t in [DriveState.DISC_OK, *after]])
    scan, controller = _real_pipeline(monkeypatch, s)
    await s.run()
    for _ in range(5):
        await _REAL_SLEEP(0)
    assert scan.started
    assert scan.cancelled
    assert controller.is_idle()


@pytest.mark.parametrize(
    "after",
    [[NR], [NR, NR], [NR, DriveState.DISC_OK], [DriveState.NO_INFO]],
    ids=["one-not-ready", "two-not-ready", "flap", "no-info"],
)
async def test_a_not_ready_flap_leaves_the_pre_job_scan_running(monkeypatch, after) -> None:
    s = Script(monkeypatch, [(SR0, t) for t in [DriveState.DISC_OK, *after]])
    scan, controller = _real_pipeline(monkeypatch, s)
    await s.run()
    for _ in range(5):
        await _REAL_SLEEP(0)
    assert scan.started
    assert not scan.cancelled
    task = controller._active_task
    assert task is not None and not task.done()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
