"""The drive-node ioctl reads: each opens the node non-blocking, asks one question, and always closes it."""

from __future__ import annotations

import os

import pytest

from arm_ripper import drive_poll
from arm_ripper.drive_poll import AUDIO_CONTENT, DiscContent, DriveState, read_disc_content, read_drive_status


class _FakeNode:
    """Stands in for os.open / fcntl.ioctl / os.close on one drive node."""

    FD = 7

    def __init__(self, answer: int | OSError) -> None:
        self.answer = answer
        self.opened: list[tuple[str, int]] = []
        self.requests: list[tuple[int, int]] = []
        self.closed: list[int] = []

    def open(self, path: str, flags: int) -> int:
        self.opened.append((path, flags))
        return self.FD

    def ioctl(self, fd: int, request: int) -> int:
        self.requests.append((fd, request))
        if isinstance(self.answer, OSError):
            raise self.answer
        return self.answer

    def close(self, fd: int) -> None:
        self.closed.append(fd)


def _install(monkeypatch: pytest.MonkeyPatch, answer: int | OSError) -> _FakeNode:
    node = _FakeNode(answer)
    monkeypatch.setattr(drive_poll.os, "open", node.open)
    monkeypatch.setattr(drive_poll.os, "close", node.close)
    monkeypatch.setattr(drive_poll.fcntl, "ioctl", node.ioctl)
    return node


def test_drive_status_asks_the_node_non_blocking_and_closes_it(monkeypatch: pytest.MonkeyPatch) -> None:
    node = _install(monkeypatch, drive_poll.CDS_DISC_OK)

    assert read_drive_status("/dev/sr0") is DriveState.DISC_OK
    assert node.opened == [("/dev/sr0", os.O_RDONLY | os.O_NONBLOCK)]
    assert node.requests == [(_FakeNode.FD, drive_poll.CDROM_DRIVE_STATUS)]
    assert node.closed == [_FakeNode.FD]


def test_an_unknown_drive_status_reads_as_no_info(monkeypatch: pytest.MonkeyPatch) -> None:
    _install(monkeypatch, 42)

    assert read_drive_status("/dev/sr0") is DriveState.NO_INFO


def test_a_failed_drive_status_ioctl_still_closes_the_node(monkeypatch: pytest.MonkeyPatch) -> None:
    node = _install(monkeypatch, OSError(5, "I/O error"))

    with pytest.raises(OSError):
        read_drive_status("/dev/sr0")
    assert node.closed == [_FakeNode.FD]


def test_disc_content_asks_the_kernel_for_the_disc_status(monkeypatch: pytest.MonkeyPatch) -> None:
    node = _install(monkeypatch, 100)

    assert read_disc_content("/dev/sr0") is DiscContent.AUDIO
    assert node.requests == [(_FakeNode.FD, drive_poll.CDROM_DISC_STATUS)]
    assert node.closed == [_FakeNode.FD]


@pytest.mark.parametrize(
    ("raw", "content"),
    [
        (101, DiscContent.DATA_1),
        (102, DiscContent.DATA_2),
        (103, DiscContent.XA_2_1),
        (104, DiscContent.XA_2_2),
        (105, DiscContent.MIXED),
        (1, DiscContent.NO_DISC),
        (0, DiscContent.NO_INFO),
    ],
)
def test_disc_content_names_each_kernel_answer(monkeypatch: pytest.MonkeyPatch, raw: int, content: DiscContent) -> None:
    _install(monkeypatch, raw)

    assert read_disc_content("/dev/sr0") is content


def test_an_unknown_disc_status_reads_as_no_info(monkeypatch: pytest.MonkeyPatch) -> None:
    _install(monkeypatch, 4)

    assert read_disc_content("/dev/sr0") is DiscContent.NO_INFO


def test_only_audio_and_mixed_mode_discs_hold_audio_tracks() -> None:
    assert AUDIO_CONTENT == {DiscContent.AUDIO, DiscContent.MIXED}
