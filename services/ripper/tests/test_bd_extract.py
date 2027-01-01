"""bd_extract: the 7-Zip extraction and the metadata listing, through a fake 7-Zip on PATH, and how their
children are killed and reaped."""

from __future__ import annotations

import asyncio
import logging
import os
import signal
from pathlib import Path

import pytest
from bd_builders import fake_7zz

from arm_ripper.scan import bd_extract
from arm_ripper.scan.bd_extract import extract_files, list_file_sizes


async def test_extract_files_passes_every_pattern(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    argv = tmp_path / "argv"
    fake_7zz(tmp_path, monkeypatch, f'printf "%s\\n" "$@" > {argv}')
    assert await bd_extract.extract_files("/dev/sr0", tmp_path / "out", 5, ["a/*.x", "b/*.y"]) == bd_extract.OK
    lines = argv.read_text().splitlines()
    assert lines[0] == "x"
    assert "-ssc-" in lines  # case-insensitive match: a disc may store 00001.MPLS
    assert lines[-4:] == ["--", "/dev/sr0", "a/*.x", "b/*.y"]


async def test_list_file_sizes_parses_the_listing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    listing = tmp_path / "listing.txt"
    listing.write_text(
        "Path = BDMV/STREAM/00001.M2TS\nFolder = -\nSize = 11\n\n"
        "Path = BDMV/STREAM/SSIF\nFolder = +\nSize = 0\n\n"
        "Path = BDMV/STREAM/00002.m2ts\nFolder = -\nSize = 22\n\n"
    )
    fake_7zz(tmp_path, monkeypatch, f"/bin/cat {listing}")
    assert await bd_extract.list_file_sizes("/dev/sr0", 5, "BDMV/STREAM/*.m2ts") == (
        {"00001.m2ts": 11, "00002.m2ts": 22},
        bd_extract.OK,
    )


async def test_list_file_sizes_without_7z(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))
    assert await bd_extract.list_file_sizes("/dev/sr0", 5, "x") == ({}, bd_extract.UNAVAILABLE)


async def test_list_file_sizes_timeout_is_empty(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake_7zz(tmp_path, monkeypatch, "exec /bin/sleep 5")
    assert await bd_extract.list_file_sizes("/dev/sr0", 0.2, "x") == ({}, bd_extract.TIMEOUT)


async def test_list_file_sizes_matches_names_case_insensitively(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    argv = tmp_path / "argv"
    fake_7zz(tmp_path, monkeypatch, f'printf "%s\\n" "$@" > {argv}')
    await list_file_sizes("/dev/sr0", 5, "BDMV/STREAM/*.m2ts")
    assert argv.read_text().splitlines() == ["l", "-slt", "-ba", "-ssc-", "--", "/dev/sr0", "BDMV/STREAM/*.m2ts"]


async def test_extract_files_keeps_a_read_that_finished_with_warnings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_7zz(tmp_path, monkeypatch, "exit 1")
    assert await extract_files("/dev/sr0", tmp_path / "out", 5, ["a/*.x"]) == bd_extract.OK


@pytest.mark.parametrize("ending", ["exit 2", "kill -9 $$"], ids=["fatal-exit", "killed"])
async def test_extract_files_reports_a_read_that_stopped_partway(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, ending: str
) -> None:
    """7-Zip stopped on an error (a read error, a source it cannot open): what it left is not the whole set."""
    fake_7zz(tmp_path, monkeypatch, '/bin/mkdir -p "$OUT" && : > "$OUT"/00001.mpls\n' + ending)
    assert await extract_files("/dev/sr0", tmp_path / "out", 5, ["a/*.x"]) == bd_extract.READ_ERROR
    assert (tmp_path / "out" / "00001.mpls").exists()  # the partial output is the caller's to ignore


@pytest.mark.parametrize("ending", ["exit 2", "kill -9 $$"], ids=["fatal-exit", "killed"])
async def test_list_file_sizes_drops_a_listing_that_stopped_partway(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, ending: str
) -> None:
    listing = tmp_path / "listing.txt"
    listing.write_text("Path = BDMV/STREAM/00001.m2ts\nFolder = -\nSize = 11\n\n")
    fake_7zz(tmp_path, monkeypatch, f"/bin/cat {listing}\n{ending}")
    assert await list_file_sizes("/dev/sr0", 5, "BDMV/STREAM/*.m2ts") == ({}, bd_extract.READ_ERROR)


async def test_list_file_sizes_keeps_a_listing_that_finished_with_warnings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    listing = tmp_path / "listing.txt"
    listing.write_text("Path = BDMV/STREAM/00001.m2ts\nFolder = -\nSize = 11\n\n")
    fake_7zz(tmp_path, monkeypatch, f"/bin/cat {listing}\nexit 1")
    assert await list_file_sizes("/dev/sr0", 5, "BDMV/STREAM/*.m2ts") == ({"00001.m2ts": 11}, bd_extract.OK)


# --- the child ------------------------------------------------------------------


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def _assert_dead(pid: int) -> None:
    try:
        assert not _alive(pid), "the 7-Zip child is still running (or unreaped)"
    finally:
        if _alive(pid):
            os.kill(pid, signal.SIGKILL)


async def test_hung_extraction_is_killed_and_reaped_before_returning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pid_file = tmp_path / "pid"
    fake_7zz(tmp_path, monkeypatch, f"echo $$ > {pid_file}\nexec /bin/sleep 5")
    assert await extract_files("/dev/sr0", tmp_path / "out", 0.3, ["a"]) == bd_extract.TIMEOUT
    _assert_dead(int(pid_file.read_text()))


async def test_hung_listing_is_killed_and_reaped_before_returning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pid_file = tmp_path / "pid"
    fake_7zz(tmp_path, monkeypatch, f"echo $$ > {pid_file}\nexec /bin/sleep 5")
    assert await list_file_sizes("/dev/sr0", 0.3, "a") == ({}, bd_extract.TIMEOUT)
    _assert_dead(int(pid_file.read_text()))


async def _child_pid(pid_file: Path) -> int:
    while not pid_file.exists() or not pid_file.read_text().strip():
        await asyncio.sleep(0.01)
    return int(pid_file.read_text())


@pytest.mark.parametrize("read", ["extract", "list"])
async def test_cancelled_read_kills_and_reaps_the_child(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, read: str
) -> None:
    pid_file = tmp_path / "pid"
    fake_7zz(tmp_path, monkeypatch, f"echo $$ > {pid_file}\nexec /bin/sleep 5")
    if read == "extract":
        task = asyncio.create_task(extract_files("/dev/sr0", tmp_path / "out", 5, ["a"]))
    else:
        task = asyncio.create_task(list_file_sizes("/dev/sr0", 5, "a"))
    pid = await asyncio.wait_for(_child_pid(pid_file), 5)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    _assert_dead(pid)


async def test_spawn_failure_names_the_source(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    bin_dir = fake_7zz(tmp_path, monkeypatch, "")
    (bin_dir / "7zz").write_text("not a script, no shebang \x00")  # exec format error
    with caplog.at_level(logging.DEBUG, logger="arm_ripper.scan.bd_extract"):
        assert await extract_files("/dev/sr0", tmp_path / "out", 5, ["a"]) == bd_extract.FAILED
        assert await list_file_sizes("/dev/sr1", 5, "a") == ({}, bd_extract.FAILED)
    messages = [r.getMessage() for r in caplog.records]
    assert any(m.startswith("7z spawn failed for /dev/sr0") for m in messages)
    assert any(m.startswith("7z spawn failed for /dev/sr1") for m in messages)


async def test_event_loop_keeps_running_and_no_executor_thread_reads_the_drive(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_7zz(tmp_path, monkeypatch, "/bin/sleep 0.4")
    loop = asyncio.get_running_loop()
    offloaded: list[object] = []
    real = loop.run_in_executor
    monkeypatch.setattr(loop, "run_in_executor", lambda *a, **k: (offloaded.append(a), real(*a, **k))[1])
    ticks = 0

    async def _ticker() -> None:
        nonlocal ticks
        while True:
            await asyncio.sleep(0.02)
            ticks += 1

    task = asyncio.create_task(_ticker())
    try:
        assert await extract_files(str(tmp_path / "disc.iso"), tmp_path / "out", 5, ["a"]) == bd_extract.OK
    finally:
        task.cancel()
    assert ticks >= 10  # the loop ran during the ~0.4 s read
    assert offloaded == []  # the drive is read by a killable subprocess, not an uninterruptible thread


class _WedgedProc:
    """A child that ignores SIGKILL (drive I/O wedge): wait() never completes."""

    pid = 4242
    returncode: int | None = None

    def __init__(self) -> None:
        self.killed = False

    def kill(self) -> None:
        self.killed = True

    async def wait(self) -> int:
        await asyncio.sleep(60)
        return -9


async def test_reap_gives_up_on_a_wedged_child_instead_of_hanging(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(bd_extract, "REAP_TIMEOUT_SECONDS", 0.05)
    proc = _WedgedProc()
    with caplog.at_level(logging.ERROR, logger="arm_ripper.scan.bd_extract"):
        await bd_extract._reap(proc)  # type: ignore[arg-type]
    assert proc.killed
    assert any("did not exit" in r.getMessage() for r in caplog.records)


async def test_reap_leaves_a_finished_child_alone() -> None:
    proc = _WedgedProc()
    proc.returncode = 0
    await bd_extract._reap(proc)  # type: ignore[arg-type]
    assert not proc.killed
