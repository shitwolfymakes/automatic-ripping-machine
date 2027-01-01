"""The background MakeMKV title read of a structure-scan disc: what it posts, and what waiting on it answers."""

import asyncio
import logging
from pathlib import Path
from typing import Any

import httpx
import pytest

import arm_ripper.titles_read as titles_read_module
from arm_common import IsoPreparePhase, ScanFailureReason
from arm_common.schemas import ScanFailure, ScanTitle, TitlesReport
from arm_ripper.scan.makemkv import MakemkvScanFailed, ScanError
from arm_ripper.titles_read import NO_TITLES_DETAIL, TitlesRead

JOB = "job_test"


class _Backend:
    def __init__(self, error: Exception | None = None) -> None:
        self.reports: list[tuple[str, TitlesReport]] = []
        self.error = error

    async def post_titles(self, job_id: str, report: TitlesReport) -> None:
        if self.error is not None:
            raise self.error
        self.reports.append((job_id, report))


def _scan_titles(
    monkeypatch: pytest.MonkeyPatch, result: list[ScanTitle] | Exception
) -> list[tuple[str, int, float, float | None]]:
    runs: list[tuple[str, int, float, float | None]] = []

    async def _fake(
        device_path: str, min_title_length_seconds: int, *, timeout_seconds: float, idle_seconds: float | None
    ) -> list[ScanTitle]:
        runs.append((device_path, min_title_length_seconds, timeout_seconds, idle_seconds))
        if isinstance(result, Exception):
            raise result
        return result

    monkeypatch.setattr(titles_read_module, "scan_titles", _fake)
    return runs


async def test_the_titles_makemkv_lists_are_posted(monkeypatch: pytest.MonkeyPatch) -> None:
    titles = [ScanTitle(index=0, duration_seconds=7200, source_file="00001.mpls")]
    runs = _scan_titles(monkeypatch, titles)
    backend = _Backend()
    read = TitlesRead(backend)  # type: ignore[arg-type]
    read.start(JOB, "/dev/sr0", 120, 300.0)
    assert await read.wait(JOB) is True
    assert runs == [("/dev/sr0", 120, 300.0, None)]
    assert backend.reports == [(JOB, TitlesReport(titles=titles))]


async def test_the_read_gives_up_after_the_idle_limit_it_was_started_with(monkeypatch: pytest.MonkeyPatch) -> None:
    runs = _scan_titles(monkeypatch, [ScanTitle(index=0, duration_seconds=7200, source_file="00001.mpls")])
    read = TitlesRead(_Backend())  # type: ignore[arg-type]
    read.start(JOB, "/dev/sr0", 120, 300.0, 45.0)
    assert await read.wait(JOB) is True
    assert runs == [("/dev/sr0", 120, 300.0, 45.0)]


async def test_a_failed_read_posts_makemkvs_typed_reason(monkeypatch: pytest.MonkeyPatch) -> None:
    error = MakemkvScanFailed(
        ScanFailureReason.VOLUME_KEY_UNKNOWN, "makemkvcon reported volume_key_unknown", ("a", "b")
    )
    _scan_titles(monkeypatch, error)
    backend = _Backend()
    read = TitlesRead(backend)  # type: ignore[arg-type]
    read.start(JOB, "/dev/sr0", 120, 300.0)
    assert await read.wait(JOB) is False
    failure = ScanFailure(
        reason=ScanFailureReason.VOLUME_KEY_UNKNOWN,
        detail="makemkvcon reported volume_key_unknown",
        output_tail=["a", "b"],
    )
    assert backend.reports == [(JOB, TitlesReport(failure=failure))]


@pytest.mark.parametrize("error", [ScanError("makemkvcon binary not found on PATH"), OSError("device gone")])
async def test_a_read_that_never_ran_posts_a_makemkv_error(monkeypatch: pytest.MonkeyPatch, error: Exception) -> None:
    _scan_titles(monkeypatch, error)
    backend = _Backend()
    read = TitlesRead(backend)  # type: ignore[arg-type]
    read.start(JOB, "/dev/sr0", 120, 300.0)
    assert await read.wait(JOB) is False
    failure = ScanFailure(reason=ScanFailureReason.MAKEMKV_ERROR, detail=str(error))
    assert backend.reports == [(JOB, TitlesReport(failure=failure))]


async def test_a_disc_makemkv_lists_nothing_on_is_a_no_titles_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    _scan_titles(monkeypatch, [])
    backend = _Backend()
    read = TitlesRead(backend)  # type: ignore[arg-type]
    read.start(JOB, "/dev/sr0", 120, 300.0)
    assert await read.wait(JOB) is False
    failure = ScanFailure(reason=ScanFailureReason.NO_TITLES, detail=NO_TITLES_DETAIL)
    assert backend.reports == [(JOB, TitlesReport(failure=failure))]


_UNREADABLE = MakemkvScanFailed(ScanFailureReason.DISC_OPEN_FAILED, "makemkvcon exited -11", ("tail",))
_UNREADABLE_REPORT = TitlesReport(
    failure=ScanFailure(reason=ScanFailureReason.DISC_OPEN_FAILED, detail="makemkvcon exited -11", output_tail=["tail"])
)
_FOLDER_TITLES = [ScanTitle(index=0, duration_seconds=7200, source_file="00800.mpls")]


class _Unpack:
    """The ISO unpack and the preparing reports around it, recorded in the order the read makes them."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, *, unpacks: bool = True) -> None:
        self.image = tmp_path / "movie.iso"
        self.image.write_bytes(b"0")
        self.folder = tmp_path / "movie"
        self.unpacks = unpacks
        self.calls: list[str] = []
        monkeypatch.setattr(titles_read_module.extraction_routes, "_extracted", {})
        monkeypatch.setattr(titles_read_module.iso_extract, "extract", self._extract)
        monkeypatch.setattr(titles_read_module.iso_extract, "discard_all", self._discard_all)
        monkeypatch.setattr(titles_read_module.prepare, "report", self._report)
        monkeypatch.setattr(titles_read_module.prepare, "finish", self._finish)

    async def _extract(self, image_path: str) -> Path | None:
        self.calls.append(f"extract {image_path}")
        if not self.unpacks:
            return None
        titles_read_module.extraction_routes.route(image_path, self.folder)
        return self.folder

    async def _discard_all(self) -> None:
        self.calls.append("discard")
        titles_read_module.extraction_routes.drop_all()

    async def _report(self, phase: IsoPreparePhase) -> None:
        self.calls.append(f"report {phase.value}")

    async def _finish(self) -> None:
        self.calls.append("finish")


def _scan_titles_once_unpacked(monkeypatch: pytest.MonkeyPatch, unpacked: list[ScanTitle] | Exception) -> list[str]:
    """MakeMKV cannot read the image itself and answers `unpacked` for its extracted folder. Returns what each run
    read: "image" or "folder"."""
    runs: list[str] = []

    async def _fake(device_path: str, _min_length: int, **_: Any) -> list[ScanTitle]:
        routed = titles_read_module.extraction_routes.extracted_dir(device_path) is not None
        runs.append("folder" if routed else "image")
        result = unpacked if routed else _UNREADABLE
        if isinstance(result, Exception):
            raise result
        return result

    monkeypatch.setattr(titles_read_module, "scan_titles", _fake)
    return runs


async def test_an_image_makemkv_cannot_read_is_unpacked_and_read_from_its_folder(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    unpack = _Unpack(monkeypatch, tmp_path)
    runs = _scan_titles_once_unpacked(monkeypatch, _FOLDER_TITLES)
    backend = _Backend()
    read = TitlesRead(backend)  # type: ignore[arg-type]
    read.start(JOB, str(unpack.image), 120, 300.0)
    assert await read.wait(JOB) is True
    assert runs == ["image", "folder"]
    assert unpack.calls == [f"extract {unpack.image}", "report scanning", "finish"]
    assert backend.reports == [(JOB, TitlesReport(titles=_FOLDER_TITLES))]


async def test_an_image_that_cannot_be_unpacked_posts_the_failed_read(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    unpack = _Unpack(monkeypatch, tmp_path, unpacks=False)
    runs = _scan_titles_once_unpacked(monkeypatch, _FOLDER_TITLES)
    backend = _Backend()
    read = TitlesRead(backend)  # type: ignore[arg-type]
    read.start(JOB, str(unpack.image), 120, 300.0)
    assert await read.wait(JOB) is False
    assert runs == ["image"]
    assert unpack.calls == [f"extract {unpack.image}", "finish"]
    assert backend.reports == [(JOB, _UNREADABLE_REPORT)]


async def test_an_unpacked_image_that_reads_no_better_is_removed_and_posts_the_first_failure(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    unpack = _Unpack(monkeypatch, tmp_path)
    runs = _scan_titles_once_unpacked(monkeypatch, [])
    backend = _Backend()
    read = TitlesRead(backend)  # type: ignore[arg-type]
    read.start(JOB, str(unpack.image), 120, 300.0)
    assert await read.wait(JOB) is False
    assert runs == ["image", "folder"]
    assert unpack.calls == [f"extract {unpack.image}", "report scanning", "finish", "discard"]
    assert backend.reports == [(JOB, _UNREADABLE_REPORT)]


async def test_an_image_already_read_from_its_folder_is_not_unpacked_again(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    unpack = _Unpack(monkeypatch, tmp_path)
    titles_read_module.extraction_routes.route(str(unpack.image), unpack.folder)
    runs = _scan_titles_once_unpacked(monkeypatch, [])
    backend = _Backend()
    read = TitlesRead(backend)  # type: ignore[arg-type]
    read.start(JOB, str(unpack.image), 120, 300.0)
    assert await read.wait(JOB) is False
    assert runs == ["folder"]
    assert unpack.calls == []
    assert backend.reports == [
        (JOB, TitlesReport(failure=ScanFailure(reason=ScanFailureReason.NO_TITLES, detail=NO_TITLES_DETAIL)))
    ]


async def test_a_disc_in_a_drive_is_never_unpacked(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    unpack = _Unpack(monkeypatch, tmp_path)
    _scan_titles(monkeypatch, _UNREADABLE)
    backend = _Backend()
    read = TitlesRead(backend)  # type: ignore[arg-type]
    read.start(JOB, "/dev/sr0", 120, 300.0)
    assert await read.wait(JOB) is False
    assert unpack.calls == []
    assert backend.reports == [(JOB, _UNREADABLE_REPORT)]


async def test_a_read_cancelled_while_the_image_unpacks_ends_the_preparing_reports(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    unpack = _Unpack(monkeypatch, tmp_path)
    _scan_titles_once_unpacked(monkeypatch, _FOLDER_TITLES)
    unpacking = asyncio.Event()

    async def _hang(_image_path: str) -> Path | None:
        unpacking.set()
        await asyncio.Event().wait()
        return None  # pragma: no cover - the wait above never ends

    monkeypatch.setattr(titles_read_module.iso_extract, "extract", _hang)
    backend = _Backend()
    read = TitlesRead(backend)  # type: ignore[arg-type]
    read.start(JOB, str(unpack.image), 120, 300.0)
    await unpacking.wait()
    await read.cancel(JOB)
    assert unpack.calls == ["finish"]
    assert backend.reports == []


async def test_a_post_the_backend_rejects_is_a_failed_read(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    _scan_titles(monkeypatch, [ScanTitle(index=0, duration_seconds=7200)])
    request = httpx.Request("POST", "https://bk/api/ripper/jobs/job_test/titles")
    rejected = httpx.HTTPStatusError("409", request=request, response=httpx.Response(409, request=request))
    read = TitlesRead(_Backend(rejected))  # type: ignore[arg-type]
    with caplog.at_level(logging.WARNING):
        read.start(JOB, "/dev/sr0", 120, 300.0)
        assert await read.wait(JOB) is False
    assert "titles post for job_test rejected" in caplog.text


async def test_waiting_with_no_read_in_flight_is_a_no_op() -> None:
    assert await TitlesRead(_Backend()).wait(JOB) is True  # type: ignore[arg-type]


async def test_the_answer_is_kept_for_a_second_wait(monkeypatch: pytest.MonkeyPatch) -> None:
    _scan_titles(monkeypatch, ScanError("no key"))
    read = TitlesRead(_Backend())  # type: ignore[arg-type]
    read.start(JOB, "/dev/sr0", 120, 300.0)
    assert await read.wait(JOB) is False
    assert await read.wait(JOB) is False


async def test_start_replaces_a_read_still_running(monkeypatch: pytest.MonkeyPatch) -> None:
    release = asyncio.Event()
    calls: list[int] = []

    async def _slow(_device: str, *_args: object, **_kwargs: object) -> list[ScanTitle]:
        calls.append(len(calls))
        await release.wait()
        return [ScanTitle(index=0, duration_seconds=7200)]

    monkeypatch.setattr(titles_read_module, "scan_titles", _slow)
    backend = _Backend()
    read = TitlesRead(backend)  # type: ignore[arg-type]
    read.start(JOB, "/dev/sr0", 120, 300.0)
    await asyncio.sleep(0)
    first = read._tasks[JOB]
    read.start(JOB, "/dev/sr0", 120, 300.0)
    await asyncio.sleep(0)
    assert first.cancelled() or first.cancelling()
    release.set()
    assert await read.wait(JOB) is True
    assert len(backend.reports) == 1


async def test_cancel_stops_a_running_read(monkeypatch: pytest.MonkeyPatch) -> None:
    started = asyncio.Event()
    cancelled: list[bool] = []

    async def _hang(_device: str, *_args: object, **_kwargs: object) -> list[ScanTitle]:
        started.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            cancelled.append(True)
            raise
        return []  # pragma: no cover

    monkeypatch.setattr(titles_read_module, "scan_titles", _hang)
    read = TitlesRead(_Backend())  # type: ignore[arg-type]
    read.start(JOB, "/dev/sr0", 120, 300.0)
    await started.wait()
    await read.cancel(JOB)
    assert cancelled == [True]
    assert await read.wait(JOB) is True  # nothing in flight any more


async def test_cancel_with_nothing_running_is_a_no_op() -> None:
    await TitlesRead(_Backend()).cancel(JOB)  # type: ignore[arg-type]


async def test_wait_raises_when_the_waiting_task_is_cancelled(monkeypatch: pytest.MonkeyPatch) -> None:
    release = asyncio.Event()

    async def _hang(_device: str, *_args: object, **_kwargs: object) -> list[ScanTitle]:
        await release.wait()
        return [ScanTitle(index=0, duration_seconds=7200)]

    monkeypatch.setattr(titles_read_module, "scan_titles", _hang)
    read = TitlesRead(_Backend())  # type: ignore[arg-type]
    read.start(JOB, "/dev/sr0", 120, 300.0)
    waiter: asyncio.Task[Any] = asyncio.create_task(read.wait(JOB))
    await asyncio.sleep(0)
    waiter.cancel()
    with pytest.raises(asyncio.CancelledError):
        await waiter
    await read.cancel(JOB)
