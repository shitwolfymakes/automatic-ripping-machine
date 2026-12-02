import os

os.environ.setdefault("ARM_DRIVE_DEV", "/dev/sr0")
os.environ.setdefault("ARM_DRIVE_ID", "drv_test")
os.environ.setdefault("ARM_BACKEND_URL", "https://backend")
os.environ.setdefault("ARM_SERVICE_TOKEN", "tok")

from arm_common import DiscType, JobStatus  # noqa: E402
from arm_common.schemas import JobView, RipStartResponse  # noqa: E402
from arm_ripper import eject as eject_module  # noqa: E402
from arm_ripper import disc_rip as disc_rip_module  # noqa: E402
from arm_ripper import raw_dir as raw_dir_module  # noqa: E402
from arm_ripper.drive_handle import DriveHandle  # noqa: E402
from arm_ripper.job_controller import JobController  # noqa: E402


class _Client:  # the controller only stores it in these tests
    pass


def test_controller_follows_a_shared_handle() -> None:
    h = DriveHandle("/dev/sr0")
    c = JobController(_Client(), "drv_1", device_path=h)  # type: ignore[arg-type]
    assert c._device_path == "/dev/sr0"
    h.set("/dev/sr2")
    assert c._device_path == "/dev/sr2"  # no copy was taken
    h.set(None)
    assert c._device_path is None


def test_a_plain_string_still_works_as_a_fixed_handle() -> None:
    c = JobController(_Client(), "drv_1", device_path="/tmp/disc.iso")  # type: ignore[arg-type]
    assert c._device_path == "/tmp/disc.iso"


def test_none_is_an_absent_handle() -> None:
    c = JobController(_Client(), "drv_1")  # type: ignore[arg-type]
    assert c._device_path is None


class _RipClient:
    async def rip_complete(self, job_id: str) -> JobView:
        return JobView(
            id=job_id,
            drive_id="drv_1",
            disc_type=DiscType.DVD,
            status=JobStatus.RIPPED,
            title=None,
            year=None,
            metadata_json={},
            resumed_from_crash=False,
            wait_start_time=None,
            manual_pause=False,
        )


async def test_eject_skipped_when_drive_is_absent(monkeypatch, caplog) -> None:
    """If the drive vanished (handle.current is None) by the time eject runs,
    don't bother retrying against a dead node — skip straight to a clear log
    line and never touch the subprocess layer."""
    monkeypatch.setattr(eject_module, "EJECT_RETRY_DELAYS", ())
    monkeypatch.setattr(disc_rip_module, "EJECT_GRACE_SECONDS", 0.0)
    subprocess_calls: list[tuple[str, ...]] = []

    async def _create_subprocess_exec(*argv, **kwargs):  # pragma: no cover - must not be called
        subprocess_calls.append(argv)
        raise AssertionError("subprocess must not be invoked while the drive is absent")

    monkeypatch.setattr(eject_module.asyncio, "create_subprocess_exec", _create_subprocess_exec)

    handle = DriveHandle("/dev/sr0")
    c = JobController(_Client(), "drv_1", device_path=handle)  # type: ignore[arg-type]
    handle.set(None)

    with caplog.at_level("INFO", logger="arm_ripper.job_controller"):
        await c._ejector.eject("/dev/sr0")

    assert subprocess_calls == []
    assert any("eject skipped" in r.message and "absent" in r.message for r in caplog.records)


async def test_post_rip_eject_uses_the_handles_current_node(monkeypatch, tmp_path) -> None:
    """The node captured at rip start is stale after a mid-rip renumbering;
    eject must follow the handle."""
    monkeypatch.setattr(raw_dir_module, "RAW_ROOT", tmp_path)
    monkeypatch.setattr(disc_rip_module, "EJECT_GRACE_SECONDS", 0.0)
    ejected: list[str] = []

    async def _rip_all(**kw):  # the rip itself is not under test
        handle.set("/dev/sr1")  # drive renumbered mid-rip

    async def _eject(self, device_path: str) -> None:
        ejected.append(device_path)

    monkeypatch.setattr(disc_rip_module, "rip_all", _rip_all)
    monkeypatch.setattr(eject_module.Ejector, "eject", _eject)
    handle = DriveHandle("/dev/sr0")
    c = JobController(_RipClient(), "drv_1", device_path=handle)  # type: ignore[arg-type]
    await c._execute_rip(
        job_id="job_1",
        disc_type=DiscType.DVD,
        device_path="/dev/sr0",
        rip_start=RipStartResponse(
            rip_invocation=None,
            end_on_completion_message=False,
            job_id="job_1",
            rip_preset_id="rp_1",
            tracks=[],
            min_length_seconds=None,
        ),
    )
    assert ejected == ["/dev/sr1"]
