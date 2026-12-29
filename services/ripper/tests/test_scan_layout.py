"""The video-disc layout check: a Blu-ray or DVD folder tree at the root of an image or disc."""

from __future__ import annotations

import asyncio
import io
import logging
from pathlib import Path

import pytest
from arm_common import DiscType
from pycdlib import PyCdlib

from arm_ripper.scan import layout as layout_module
from arm_ripper.scan import udf_image


def _image(tmp_path: Path, files: dict[tuple[str, str], bytes], *, udf: bool = True) -> str:
    """Build an ISO 9660 (+ UDF 2.60) image holding `files`, keyed by (ISO 9660 path, UDF path)."""
    path = tmp_path / "disc.iso"
    iso = PyCdlib()
    iso.new(udf="2.60" if udf else None, interchange_level=3)
    made: set[str] = set()
    for iso_path, udf_path in files:
        iso_parts, udf_parts = iso_path.strip("/").split("/")[:-1], udf_path.strip("/").split("/")[:-1]
        for depth in range(1, len(iso_parts) + 1):
            iso_dir = "/" + "/".join(iso_parts[:depth])
            if iso_dir not in made:
                made.add(iso_dir)
                udf_dir = "/" + "/".join(udf_parts[:depth]) if udf else None
                iso.add_directory(iso_path=iso_dir, udf_path=udf_dir)
    for (iso_path, udf_path), data in files.items():
        iso.add_fp(io.BytesIO(data), len(data), iso_path=iso_path, udf_path=udf_path if udf else None)
    iso.write(str(path))
    iso.close()
    return str(path)


def test_a_blu_ray_tree_at_the_root_is_a_blu_ray(tmp_path: Path) -> None:
    path = _image(tmp_path, {("/BDMV/INDEX.BDM;1", "/BDMV/index.bdmv"): b"INDX0200"})
    assert layout_module.read_layout(path) is DiscType.BLURAY


def test_a_dvd_tree_at_the_root_is_a_dvd(tmp_path: Path) -> None:
    path = _image(tmp_path, {("/VIDEO_TS/VIDEO_TS.IFO;1", "/VIDEO_TS/VIDEO_TS.IFO"): b"DVDVIDEO-VMG"})
    assert layout_module.read_layout(path) is DiscType.DVD


def test_a_dvd_tree_with_only_an_iso_9660_view_is_a_dvd(tmp_path: Path) -> None:
    path = _image(tmp_path, {("/VIDEO_TS/VIDEO_TS.IFO;1", ""): b"DVDVIDEO-VMG"}, udf=False)
    assert layout_module.read_layout(path) is DiscType.DVD


def test_names_match_whatever_their_case(tmp_path: Path) -> None:
    path = _image(tmp_path, {("/BDMV/INDEX.BDM;1", "/bdmv/INDEX.BDMV"): b"INDX0200"})
    assert layout_module.read_layout(path) is DiscType.BLURAY


def test_a_blu_ray_tree_copied_into_a_folder_is_not_a_video_layout(tmp_path: Path) -> None:
    """A data disc holding a backup of a Blu-ray folder is still a data disc."""
    path = _image(tmp_path, {("/BACKUP/BDMV/INDEX.BDM;1", "/Backup/BDMV/index.bdmv"): b"INDX0200"})
    assert layout_module.read_layout(path) is None


def test_a_bdmv_folder_without_its_index_is_not_a_video_layout(tmp_path: Path) -> None:
    path = _image(tmp_path, {("/BDMV/NOTES.TXT;1", "/BDMV/notes.txt"): b"BDMV VIDEO_TS"})
    assert layout_module.read_layout(path) is None


def test_file_contents_naming_a_layout_do_not_count(tmp_path: Path) -> None:
    path = _image(tmp_path, {("/README.TXT;1", "/README.TXT"): "BDMV VIDEO_TS".encode("utf-16-be") + b"BDMV"})
    assert layout_module.read_layout(path) is None


def test_an_image_pycdlib_refuses_is_read_from_the_7z_listing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A UDF-only image (no ISO 9660 descriptor) is listed through 7-Zip."""
    path = tmp_path / "udf_only.iso"
    path.write_bytes(b"\0" * 4096)
    monkeypatch.setattr(udf_image, "list_files", lambda _p: [("BDMV/index.bdmv", 8), ("BDMV/STREAM/00000.m2ts", 9)])
    assert layout_module.read_layout(str(path)) is DiscType.BLURAY


def test_a_7z_listing_with_the_tree_in_a_folder_is_not_a_video_layout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "udf_only.iso"
    path.write_bytes(b"\0" * 4096)
    monkeypatch.setattr(udf_image, "list_files", lambda _p: [("Backup/VIDEO_TS/VIDEO_TS.IFO", 8)])
    assert layout_module.read_layout(str(path)) is None


def test_an_unreadable_source_has_no_layout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(udf_image, "list_files", lambda _p: None)
    assert layout_module.read_layout(str(tmp_path / "missing.iso")) is None


async def test_probe_layout_reads_the_layout_in_a_child_process(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    path = _image(tmp_path, {("/BDMV/INDEX.BDM;1", "/BDMV/index.bdmv"): b"INDX0200"})
    with caplog.at_level(logging.INFO, logger="arm_ripper.scan.layout"):
        assert await layout_module.probe_layout(path) is DiscType.BLURAY
    assert [r.getMessage() for r in caplog.records] == [
        f"{path} carries a bluray layout; classifying as bluray with no titles"
    ]


async def test_probe_layout_is_none_without_a_layout(tmp_path: Path) -> None:
    path = _image(tmp_path, {("/README.TXT;1", "/README.TXT"): b"files"})
    assert await layout_module.probe_layout(path) is None


class _PrintingProc:
    """A child that prints `out` and exits."""

    returncode: int | None = 0
    pid = 2**22 + 12346

    def __init__(self, out: bytes) -> None:
        self.out = out

    async def communicate(self) -> tuple[bytes, bytes]:
        return self.out, b""


async def test_probe_layout_is_none_when_the_child_names_a_disc_type_that_is_not_video(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _exec(*_args: object, **_kwargs: object) -> _PrintingProc:
        return _PrintingProc(f"{DiscType.DATA.value}\n".encode())

    monkeypatch.setattr(layout_module.asyncio, "create_subprocess_exec", _exec)

    assert await layout_module.probe_layout("/dev/sr0") is None


@pytest.mark.parametrize(
    ("files", "printed"),
    [
        ({("/VIDEO_TS/VIDEO_TS.IFO;1", "/VIDEO_TS/VIDEO_TS.IFO"): b"DVDVIDEO"}, "dvd\n"),
        ({("/README.TXT;1", "/README.TXT"): b"files"}, "\n"),
    ],
)
def test_main_prints_the_layout_or_nothing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], files: dict[tuple[str, str], bytes], printed: str
) -> None:
    assert layout_module.main([_image(tmp_path, files)]) == 0
    assert capsys.readouterr().out == printed


class _HangingProc:
    returncode: int | None = None
    pid = 2**22 + 12345  # no such process: the group kill finds nothing and the direct kill is recorded

    def __init__(self) -> None:
        self.killed = False
        self.waited = False

    async def communicate(self) -> tuple[bytes, bytes]:
        await asyncio.sleep(3600)
        return b"", b""  # pragma: no cover - never reached

    def kill(self) -> None:
        self.killed = True

    async def wait(self) -> int:
        self.waited = True
        return -9


@pytest.fixture
def hanging_child(monkeypatch: pytest.MonkeyPatch) -> _HangingProc:
    proc = _HangingProc()

    async def _exec(*_args: object, **_kwargs: object) -> _HangingProc:
        return proc

    monkeypatch.setattr(layout_module.asyncio, "create_subprocess_exec", _exec)
    return proc


async def test_probe_layout_kills_a_child_that_outlives_its_limit(
    hanging_child: _HangingProc, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """A scratched disc can stall each read for a SCSI timeout: the check gives up, kills the child, and the disc
    has no layout."""
    monkeypatch.setattr(layout_module, "LAYOUT_TIMEOUT_SECONDS", 0.01)
    with caplog.at_level(logging.WARNING, logger="arm_ripper.scan.layout"):
        assert await layout_module.probe_layout("/dev/sr0") is None
    assert hanging_child.killed and hanging_child.waited
    assert [r.getMessage() for r in caplog.records] == [
        "layout check of /dev/sr0 took longer than 0.01s; treating it as having no video layout"
    ]


async def test_cancelling_probe_layout_kills_the_child(hanging_child: _HangingProc) -> None:
    task = asyncio.create_task(layout_module.probe_layout("/dev/sr0"))
    await asyncio.sleep(0.01)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert hanging_child.killed and hanging_child.waited
