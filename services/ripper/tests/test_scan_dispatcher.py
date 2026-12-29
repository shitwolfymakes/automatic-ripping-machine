"""The scan dispatcher reads an audio CD straight away, hands the minimum title length to every MakeMKV scan and
falls back to CD, then data; which scan outcomes may fall back to blkid / the data-copy rip, and which stop."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

os.environ.setdefault("ARM_DRIVE_DEV", "/dev/sr0")
os.environ.setdefault("ARM_DRIVE_ID", "drv_test")
os.environ.setdefault("ARM_BACKEND_URL", "https://backend.invalid")
os.environ.setdefault("ARM_SERVICE_TOKEN", "test-token")

import arm_ripper.scan.dispatcher as scan_dispatcher  # noqa: E402
from arm_common import DiscType  # noqa: E402
from arm_common.schemas import ScanResult, ScanTitle  # noqa: E402
from arm_common.enums import ScanFailureReason  # noqa: E402
from arm_ripper.drive_poll import DiscContent  # noqa: E402
from arm_ripper.scan.bd_structure import BdStructure  # noqa: E402
from arm_ripper.scan.makemkv import MakemkvScanFailed, ScanError  # noqa: E402

_TITLE = ScanTitle(index=0, duration_seconds=3600)


def _patch(
    monkeypatch: pytest.MonkeyPatch,
    *,
    makemkv: list[ScanResult | Exception],
    cd: ScanResult | None = None,
    data: ScanResult | None = None,
    extracted: Path | None = None,
    content: DiscContent | OSError = DiscContent.NO_INFO,
) -> dict[str, list]:
    seen: dict[str, list] = {
        "minimums": [],
        "timeouts": [],
        "idles": [],
        "discarded": [],
        "content_reads": [],
        "cd_reads": [],
        "structure_reads": [],
    }

    async def _structure(p: str) -> BdStructure:
        seen["structure_reads"].append(p)
        return BdStructure()

    def _content(p: str) -> DiscContent:
        seen["content_reads"].append(p)
        if isinstance(content, OSError):
            raise content
        return content

    async def _makemkv(
        _p: str,
        min_title_length_seconds: int,
        *,
        timeout_seconds: float | None = None,
        idle_seconds: float | None = None,
    ) -> ScanResult:
        seen["minimums"].append(min_title_length_seconds)
        seen["timeouts"].append(timeout_seconds)
        seen["idles"].append(idle_seconds)
        answer = makemkv.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    async def _cd(p: str) -> ScanResult | None:
        seen["cd_reads"].append(p)
        return cd

    async def _data(_p: str) -> ScanResult:
        return data or ScanResult(disc_type=DiscType.DATA)

    async def _extract(_p: str) -> Path | None:
        return extracted

    async def _discard() -> None:
        seen["discarded"].append("all")

    monkeypatch.setattr(scan_dispatcher, "read_disc_content", _content)
    monkeypatch.setattr(scan_dispatcher, "scan_makemkv", _makemkv)
    monkeypatch.setattr(scan_dispatcher, "scan_cd", _cd)
    monkeypatch.setattr(scan_dispatcher, "scan_data", _data)
    monkeypatch.setattr(scan_dispatcher, "scan_structure", _structure)
    monkeypatch.setattr(scan_dispatcher.iso_extract, "extract", _extract)
    monkeypatch.setattr(scan_dispatcher.iso_extract, "discard_all", _discard)
    return seen


async def test_a_titled_makemkv_scan_gets_the_minimum_and_wins(monkeypatch: pytest.MonkeyPatch) -> None:
    found = ScanResult(disc_type=DiscType.DVD, titles=[_TITLE])
    seen = _patch(monkeypatch, makemkv=[found])

    assert await scan_dispatcher.scan("/dev/sr0", 60) is found
    assert seen["minimums"] == [60]


async def test_the_drive_scan_timeout_reaches_makemkv(monkeypatch: pytest.MonkeyPatch) -> None:
    found = ScanResult(disc_type=DiscType.DVD, titles=[_TITLE])
    seen = _patch(monkeypatch, makemkv=[found])

    assert await scan_dispatcher.scan("/dev/sr0", 60, timeout_seconds=900) is found
    assert seen["timeouts"] == [900]


async def test_the_drive_scan_idle_limit_reaches_makemkv(monkeypatch: pytest.MonkeyPatch) -> None:
    found = ScanResult(disc_type=DiscType.DVD, titles=[_TITLE])
    seen = _patch(monkeypatch, makemkv=[found])

    assert await scan_dispatcher.scan("/dev/sr0", 60, idle_seconds=45) is found
    assert seen["idles"] == [45]


async def test_the_drive_scan_idle_limit_reaches_the_rescan_of_an_unpacked_image(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    iso = tmp_path / "m.iso"
    iso.write_bytes(b"\0")
    found = ScanResult(disc_type=DiscType.BLURAY, titles=[_TITLE])
    seen = _patch(monkeypatch, makemkv=[ScanError("exit -11"), found], extracted=tmp_path / "m")

    await scan_dispatcher.scan(str(iso), 60, idle_seconds=45)

    assert seen["idles"] == [45, 45]


async def test_the_drive_scan_timeout_reaches_the_rescan_of_an_unpacked_image(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    iso = tmp_path / "m.iso"
    iso.write_bytes(b"\0")
    found = ScanResult(disc_type=DiscType.BLURAY, titles=[_TITLE])
    seen = _patch(monkeypatch, makemkv=[ScanError("exit -11"), found], extracted=tmp_path / "m")

    result = await scan_dispatcher.scan(str(iso), 60, timeout_seconds=900)

    assert result.titles == [_TITLE]
    assert seen["timeouts"] == [900, 900]


async def test_an_image_that_cannot_be_unpacked_falls_through_to_data(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    iso = tmp_path / "m.iso"
    iso.write_bytes(b"\0")
    seen = _patch(monkeypatch, makemkv=[ScanError("exit -11")], extracted=None)

    result = await scan_dispatcher.scan(str(iso), 60)

    assert result.disc_type == DiscType.DATA
    assert seen["minimums"] == [60]


async def test_a_failed_rescan_of_the_unpacked_image_drops_the_extraction(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    iso = tmp_path / "m.iso"
    iso.write_bytes(b"\0")
    seen = _patch(monkeypatch, makemkv=[ScanError("exit -11"), ScanError("exit -11")], extracted=tmp_path / "m")

    result = await scan_dispatcher.scan(str(iso), 45)

    assert result.disc_type == DiscType.DATA
    assert seen["minimums"] == [45, 45]
    assert seen["discarded"] == ["all"]


async def test_an_untitled_disc_with_a_cd_toc_is_a_cd(monkeypatch: pytest.MonkeyPatch) -> None:
    cd = ScanResult(disc_type=DiscType.CD, musicbrainz_disc_id="mb", raw={"track_count": 9})
    _patch(monkeypatch, makemkv=[ScanResult(disc_type=DiscType.DVD)], cd=cd)

    assert await scan_dispatcher.scan("/dev/sr0", 120) is cd


async def test_an_untitled_disc_with_a_data_label_is_data(monkeypatch: pytest.MonkeyPatch) -> None:
    data = ScanResult(disc_type=DiscType.DATA, volume_label="BACKUP")
    _patch(monkeypatch, makemkv=[ScanResult(disc_type=DiscType.DVD)], data=data)

    assert await scan_dispatcher.scan("/dev/sr0", 120) is data


async def test_an_untitled_disc_without_a_data_label_is_unknown(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch(monkeypatch, makemkv=[ScanResult(disc_type=DiscType.DVD, volume_label="MKV_LABEL")])

    result = await scan_dispatcher.scan("/dev/sr0", 120)

    assert result.disc_type == DiscType.UNKNOWN
    assert result.volume_label == "MKV_LABEL"


_KEY_UNKNOWN = MakemkvScanFailed(
    ScanFailureReason.VOLUME_KEY_UNKNOWN, "volume key unknown", ("MSG:3303,key",), DiscType.BLURAY
)
_TITLES = [ScanTitle(index=0, duration_seconds=3600)]


class _Calls:
    """Records which fallbacks ran and answers each from the test's arrangement."""

    def __init__(
        self,
        monkeypatch: pytest.MonkeyPatch,
        *,
        makemkv: ScanResult | Exception,
        cd: ScanResult | None = None,
        data: ScanResult | None = None,
    ) -> None:
        self.cd_calls = 0
        self.data_calls = 0

        async def _makemkv(
            _p: str, _min: int, *, timeout_seconds: float | None = None, idle_seconds: float | None = None
        ) -> ScanResult:
            if isinstance(makemkv, Exception):
                raise makemkv
            return makemkv

        async def _cd(_p: str) -> ScanResult | None:
            self.cd_calls += 1
            return cd

        async def _data(_p: str) -> ScanResult:
            self.data_calls += 1
            assert data is not None, "blkid / data fallback must not run"
            return data

        monkeypatch.setattr(scan_dispatcher, "scan_makemkv", _makemkv)
        monkeypatch.setattr(scan_dispatcher, "scan_cd", _cd)
        monkeypatch.setattr(scan_dispatcher, "scan_data", _data)


async def test_undecryptable_disc_is_not_a_data_disc(monkeypatch: pytest.MonkeyPatch) -> None:
    """The #700 sequence: makemkvcon fails with the volume key unknown, blkid would read a UDF label."""
    calls = _Calls(monkeypatch, makemkv=_KEY_UNKNOWN, data=ScanResult(disc_type=DiscType.DATA, volume_label="UDF"))

    with pytest.raises(MakemkvScanFailed) as excinfo:
        await scan_dispatcher.scan("/dev/sr0", 120)

    assert excinfo.value is _KEY_UNKNOWN
    assert calls.cd_calls == 1
    assert calls.data_calls == 0


async def test_a_drive_read_error_disc_is_never_a_data_job(monkeypatch: pytest.MonkeyPatch) -> None:
    failure = MakemkvScanFailed(ScanFailureReason.DRIVE_READ_ERROR, "read errors", ("MSG:2003,x",), DiscType.DVD)
    calls = _Calls(monkeypatch, makemkv=failure, data=ScanResult(disc_type=DiscType.DATA, volume_label="UDF"))

    with pytest.raises(MakemkvScanFailed) as excinfo:
        await scan_dispatcher.scan("/dev/sr0", 120)

    assert excinfo.value.reason is ScanFailureReason.DRIVE_READ_ERROR
    assert calls.data_calls == 0


async def test_makemkv_failure_still_tries_cd_and_returns_it(monkeypatch: pytest.MonkeyPatch) -> None:
    cd = ScanResult(disc_type=DiscType.CD, musicbrainz_disc_id="abc")
    calls = _Calls(monkeypatch, makemkv=_KEY_UNKNOWN, cd=cd)

    result = await scan_dispatcher.scan("/dev/sr0", 120)

    assert result is cd
    assert calls.data_calls == 0


async def test_titles_return_without_fallbacks(monkeypatch: pytest.MonkeyPatch) -> None:
    found = ScanResult(disc_type=DiscType.DVD, volume_label="MOVIE", titles=_TITLES)
    calls = _Calls(monkeypatch, makemkv=found)

    assert await scan_dispatcher.scan("/dev/sr0", 120) is found
    assert (calls.cd_calls, calls.data_calls) == (0, 0)


async def test_makemkv_ran_with_no_titles_and_a_label_is_data(monkeypatch: pytest.MonkeyPatch) -> None:
    data = ScanResult(disc_type=DiscType.DATA, volume_label="BACKUP")
    _Calls(monkeypatch, makemkv=ScanResult(disc_type=DiscType.UNKNOWN), data=data)

    assert await scan_dispatcher.scan("/dev/sr0", 120) is data


async def test_makemkv_ran_with_no_titles_and_no_label_is_unknown(monkeypatch: pytest.MonkeyPatch) -> None:
    _Calls(
        monkeypatch,
        makemkv=ScanResult(disc_type=DiscType.UNKNOWN, volume_label="MKV_LABEL"),
        data=ScanResult(disc_type=DiscType.UNKNOWN),
    )

    result = await scan_dispatcher.scan("/dev/sr0", 120)

    assert result.disc_type is DiscType.UNKNOWN
    assert result.volume_label == "MKV_LABEL"


async def test_makemkv_that_cannot_run_still_falls_back_to_data(monkeypatch: pytest.MonkeyPatch) -> None:
    data = ScanResult(disc_type=DiscType.DATA, volume_label="BACKUP")
    _Calls(monkeypatch, makemkv=ScanError("makemkvcon binary not found on PATH"), data=data)

    assert await scan_dispatcher.scan("/dev/sr0", 120) is data


async def test_a_disc_makemkv_cannot_open_falls_through_to_a_data_copy(monkeypatch: pytest.MonkeyPatch) -> None:
    """A data DVD: makemkvcon can't open it, blkid reads its label."""
    failure = MakemkvScanFailed(ScanFailureReason.DISC_OPEN_FAILED, "failed to open disc", ("MSG:5010,x",))
    data = ScanResult(disc_type=DiscType.DATA, volume_label="BACKUP")
    calls = _Calls(monkeypatch, makemkv=failure, data=data)

    assert await scan_dispatcher.scan("/dev/sr0", 120) is data
    assert calls.data_calls == 1


async def test_a_disc_neither_makemkv_nor_blkid_can_read_keeps_the_open_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    failure = MakemkvScanFailed(ScanFailureReason.DISC_OPEN_FAILED, "failed to open disc", ("MSG:5010,x",))
    calls = _Calls(monkeypatch, makemkv=failure, data=ScanResult(disc_type=DiscType.DATA))

    with pytest.raises(MakemkvScanFailed) as excinfo:
        await scan_dispatcher.scan("/dev/sr0", 120)

    assert excinfo.value is failure
    assert calls.data_calls == 1


async def test_an_image_makemkv_cannot_open_with_a_video_layout_keeps_the_open_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The layout check finds a BDMV tree: a Blu-ray image MakeMKV could not open is no data disc."""
    failure = MakemkvScanFailed(
        ScanFailureReason.DISC_OPEN_FAILED, "failed to open disc", ("MSG:5010,x",), DiscType.BLURAY
    )
    _Calls(monkeypatch, makemkv=failure, data=ScanResult(disc_type=DiscType.BLURAY, volume_label="MOVIE"))

    with pytest.raises(MakemkvScanFailed) as excinfo:
        await scan_dispatcher.scan("/dev/sr0", 120)

    assert excinfo.value is failure


_CD = ScanResult(disc_type=DiscType.CD, musicbrainz_disc_id="mb", raw={"track_count": 12})


@pytest.mark.parametrize("content", [DiscContent.AUDIO, DiscContent.MIXED])
async def test_a_disc_the_kernel_reports_as_audio_is_read_as_a_cd_without_makemkv(
    monkeypatch: pytest.MonkeyPatch, content: DiscContent
) -> None:
    seen = _patch(monkeypatch, makemkv=[], cd=_CD, content=content)

    assert await scan_dispatcher.scan("/dev/sr0", 120) is _CD
    assert seen["minimums"] == []
    # The disc-status check comes before the Blu-ray structure read too: an audio CD has no BDMV to extract.
    assert seen["structure_reads"] == []


async def test_an_audio_disc_without_readable_tracks_falls_back_to_makemkv(monkeypatch: pytest.MonkeyPatch) -> None:
    found = ScanResult(disc_type=DiscType.DVD, titles=[_TITLE])
    seen = _patch(monkeypatch, makemkv=[found], cd=None, content=DiscContent.AUDIO)

    assert await scan_dispatcher.scan("/dev/sr0", 120) is found
    assert seen["minimums"] == [120]


async def test_a_data_disc_is_scanned_by_makemkv_before_any_cd_read(monkeypatch: pytest.MonkeyPatch) -> None:
    found = ScanResult(disc_type=DiscType.BLURAY, titles=[_TITLE])
    seen = _patch(monkeypatch, makemkv=[found], cd=_CD, content=DiscContent.DATA_1)

    assert await scan_dispatcher.scan("/dev/sr0", 120) is found
    assert seen["cd_reads"] == []
    assert seen["structure_reads"] == ["/dev/sr0"]


async def test_an_audio_disc_without_readable_tracks_still_gets_the_structure_read(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    found = ScanResult(disc_type=DiscType.DVD, titles=[_TITLE])
    seen = _patch(monkeypatch, makemkv=[found], cd=None, content=DiscContent.AUDIO)

    await scan_dispatcher.scan("/dev/sr0", 120)
    assert seen["cd_reads"] == ["/dev/sr0"]
    assert seen["structure_reads"] == ["/dev/sr0"]


async def test_an_unreadable_disc_status_keeps_makemkv_first(monkeypatch: pytest.MonkeyPatch) -> None:
    found = ScanResult(disc_type=DiscType.DVD, titles=[_TITLE])
    seen = _patch(monkeypatch, makemkv=[found], cd=_CD, content=OSError(5, "I/O error"))

    assert await scan_dispatcher.scan("/dev/sr0", 120) is found
    assert seen["cd_reads"] == []


async def test_an_image_source_never_asks_for_a_disc_status(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    iso = tmp_path / "m.iso"
    iso.write_bytes(b"\0")
    found = ScanResult(disc_type=DiscType.DVD, titles=[_TITLE])
    seen = _patch(monkeypatch, makemkv=[found], content=DiscContent.AUDIO)

    assert await scan_dispatcher.scan(str(iso), 120) is found
    assert seen["content_reads"] == []


async def test_a_disc_folder_source_never_asks_for_a_disc_status(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    (tmp_path / "BDMV").mkdir()
    found = ScanResult(disc_type=DiscType.BLURAY, titles=[_TITLE])
    seen = _patch(monkeypatch, makemkv=[found], content=DiscContent.AUDIO)

    assert await scan_dispatcher.scan(str(tmp_path), 120) is found
    assert seen["content_reads"] == []
