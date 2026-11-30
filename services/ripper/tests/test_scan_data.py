"""scan_data: blkid label fallback plus the video-layout check of the image or disc."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from arm_common import DiscType

from arm_ripper.scan import data as data_module


class _Proc:
    returncode = 0

    def __init__(self, stdout: bytes) -> None:
        self._stdout = stdout

    async def communicate(self) -> tuple[bytes, bytes]:
        return self._stdout, b""

    def kill(self) -> None:  # pragma: no cover - only reached on timeout
        pass

    async def wait(self) -> None:  # pragma: no cover - only reached on timeout
        pass


@pytest.fixture
def blkid_label(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _exec(*_args: object, **_kwargs: object) -> _Proc:
        return _Proc(b"Half_Baked\n")

    monkeypatch.setattr(data_module.asyncio, "create_subprocess_exec", _exec)


@pytest.fixture
def layout(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Stand in for the layout check: a path naming `bluray` or `dvd` carries that layout. Returns the checked
    paths."""
    checked: list[str] = []

    async def _probe(path: str) -> DiscType | None:
        checked.append(path)
        return next((kind for kind in (DiscType.BLURAY, DiscType.DVD) if kind.value in path), None)

    monkeypatch.setattr(data_module, "probe_layout", _probe)
    return checked


@pytest.mark.usefixtures("blkid_label")
def test_scan_data_iso_with_a_blu_ray_layout_is_bluray(layout: list[str]) -> None:
    out = asyncio.run(data_module.scan_data("/iso/bluray.iso"))
    assert out.disc_type is DiscType.BLURAY
    assert out.volume_label == "Half_Baked"
    assert out.titles == []


@pytest.mark.usefixtures("blkid_label")
def test_scan_data_without_a_layout_is_data(layout: list[str]) -> None:
    out = asyncio.run(data_module.scan_data("/iso/backup.iso"))
    assert out.disc_type is DiscType.DATA
    assert out.volume_label == "Half_Baked"


@pytest.mark.usefixtures("blkid_label")
def test_scan_data_checks_a_physical_disc_for_a_layout(layout: list[str], monkeypatch: pytest.MonkeyPatch) -> None:
    """A physical Blu-ray MakeMKV found nothing on is a Blu-ray with no titles, not a data disc to dd."""

    async def _probe(path: str) -> DiscType | None:
        layout.append(path)
        return DiscType.BLURAY

    monkeypatch.setattr(data_module, "probe_layout", _probe)
    out = asyncio.run(data_module.scan_data("/dev/sr0"))
    assert out.disc_type is DiscType.BLURAY
    assert layout == ["/dev/sr0"]


class _HangingProc:
    def __init__(self) -> None:
        self.killed = False
        self.waited = False

    async def communicate(self) -> tuple[bytes, bytes]:
        await asyncio.sleep(3600)
        return b"", b""  # pragma: no cover - never reached

    def kill(self) -> None:
        self.killed = True

    async def wait(self) -> None:
        self.waited = True


def test_scan_data_blkid_timeout_kills_reaps_and_returns_unknown(monkeypatch: pytest.MonkeyPatch) -> None:
    proc = _HangingProc()

    async def _exec(*_args: object, **_kwargs: object) -> _HangingProc:
        return proc

    real_wait_for = asyncio.wait_for

    async def _fast_wait_for(awaitable: object, timeout: float) -> object:
        return await real_wait_for(awaitable, timeout=0.01)  # type: ignore[arg-type]

    monkeypatch.setattr(data_module.asyncio, "create_subprocess_exec", _exec)
    monkeypatch.setattr(data_module.asyncio, "wait_for", _fast_wait_for)
    out = asyncio.run(data_module.scan_data("/dev/sr0"))
    assert out.disc_type is DiscType.UNKNOWN
    assert out.volume_label is None
    assert proc.killed
    assert proc.waited


def test_classify_folder_with_bdmv_dir_is_bluray(tmp_path: Path) -> None:
    folder = tmp_path / "MY_DISC"
    (folder / "BDMV").mkdir(parents=True)
    result = data_module._classify_folder(str(folder))
    assert result.disc_type == DiscType.BLURAY
    assert result.volume_label == "MY_DISC"


def test_classify_folder_without_bdmv_is_dvd(tmp_path: Path) -> None:
    folder = tmp_path / "MY_DVD"
    folder.mkdir()
    result = data_module._classify_folder(str(folder))
    assert result.disc_type == DiscType.DVD
    assert result.volume_label == "MY_DVD"


def test_classify_folder_with_bdmv_file_is_dvd(tmp_path: Path) -> None:
    folder = tmp_path / "ODD_DISC"
    folder.mkdir()
    (folder / "BDMV").write_bytes(b"not a dir")
    assert data_module._classify_folder(str(folder)).disc_type == DiscType.DVD


def test_blkid_stdout_returns_stdout_and_spawns_exact_argv(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[tuple[object, ...]] = []

    async def _exec(*args: object, **_kwargs: object) -> _Proc:
        seen.append(args)
        return _Proc(b"Half_Baked\n")

    monkeypatch.setattr(data_module.asyncio, "create_subprocess_exec", _exec)
    assert asyncio.run(data_module._blkid_stdout("/dev/sr0")) == b"Half_Baked\n"
    assert seen == [("blkid", "-o", "value", "-s", "LABEL", "/dev/sr0")]


def test_blkid_stdout_timeout_kills_reaps_and_returns_none(monkeypatch: pytest.MonkeyPatch) -> None:
    proc = _HangingProc()

    async def _exec(*_args: object, **_kwargs: object) -> _HangingProc:
        return proc

    real_wait_for = asyncio.wait_for

    async def _fast_wait_for(awaitable: object, timeout: float) -> object:
        return await real_wait_for(awaitable, timeout=0.01)  # type: ignore[arg-type]

    monkeypatch.setattr(data_module.asyncio, "create_subprocess_exec", _exec)
    monkeypatch.setattr(data_module.asyncio, "wait_for", _fast_wait_for)
    assert asyncio.run(data_module._blkid_stdout("/dev/sr0")) is None
    assert proc.killed
    assert proc.waited
