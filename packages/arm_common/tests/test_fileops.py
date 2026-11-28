"""Atomic-rename context manager and TranscodeTool.NONE passthrough move."""

from __future__ import annotations

import logging
import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

import threading

from arm_common import fileops
from arm_common.fileops import (
    INPROGRESS_SUFFIX,
    CopyCancelled,
    atomic_output,
    move_tree,
    remove_path,
    transcode_none,
    tree_size,
)


def test_atomic_output_renames_on_clean_exit(tmp_path: Path) -> None:
    final = tmp_path / "movies" / "Iron Man.mkv"
    with atomic_output(final) as tmp:
        assert tmp.name.endswith(INPROGRESS_SUFFIX)
        tmp.write_bytes(b"video content")
    assert final.exists()
    assert final.read_bytes() == b"video content"
    assert not (tmp_path / "movies" / ("Iron Man.mkv" + INPROGRESS_SUFFIX)).exists()


def test_atomic_output_leaves_partial_on_exception(tmp_path: Path) -> None:
    final = tmp_path / "movies" / "X.mkv"
    with pytest.raises(RuntimeError):
        with atomic_output(final) as tmp:
            tmp.write_bytes(b"half")
            raise RuntimeError("encoder died")
    assert not final.exists()
    # The partial is left for the Backend startup sweep — this is by design.
    assert (tmp_path / "movies" / ("X.mkv" + INPROGRESS_SUFFIX)).exists()


def test_atomic_output_raises_when_encoder_wrote_nothing(tmp_path: Path) -> None:
    final = tmp_path / "Y.mkv"
    with pytest.raises(FileNotFoundError):
        with atomic_output(final):
            pass


def test_atomic_output_overwrites_existing_final(tmp_path: Path) -> None:
    final = tmp_path / "Z.mkv"
    final.write_bytes(b"old version")
    with atomic_output(final) as tmp:
        tmp.write_bytes(b"new version")
    assert final.read_bytes() == b"new version"


def test_passthrough_renames_when_same_fs(tmp_path: Path) -> None:
    src = tmp_path / "raw" / "dump.iso"
    src.parent.mkdir()
    src.write_bytes(b"iso bytes")
    dst = tmp_path / "media" / "Movie (2024)" / "Movie (2024).iso"

    size = transcode_none(src, dst)
    assert size == len(b"iso bytes")
    assert dst.exists()
    assert not src.exists()


def test_passthrough_falls_back_to_copy_on_cross_fs_rename(tmp_path: Path) -> None:
    src = tmp_path / "raw" / "dump.iso"
    src.parent.mkdir()
    src.write_bytes(b"iso bytes")
    dst = tmp_path / "media" / "X.iso"

    real_rename = __import__("os").rename

    def _fake_rename(s: str, d: str) -> None:
        if "/raw/" in str(s) and "/media/" in str(d):
            raise OSError(18, "Invalid cross-device link")
        real_rename(s, d)

    with patch("os.rename", _fake_rename):
        size = transcode_none(src, dst)

    assert size == len(b"iso bytes")
    assert dst.exists()
    assert not src.exists()


def test_transcode_none_copy_fallback(tmp_path, monkeypatch):
    src = tmp_path / "in.mkv"
    src.write_bytes(b"x" * 32)
    dst = tmp_path / "out" / "final.mkv"

    def _rename_fails(a: object, b: object) -> None:
        raise OSError(18, "Invalid cross-device link")

    monkeypatch.setattr(os, "rename", _rename_fails)
    size = transcode_none(src, dst)
    assert size == 32
    assert dst.read_bytes() == b"x" * 32
    assert not src.exists()


def _backup_tree(root: Path) -> Path:
    (root / "BDMV" / "STREAM").mkdir(parents=True)
    (root / "BDMV" / "index.bdmv").write_bytes(b"i" * 10)
    (root / "BDMV" / "STREAM" / "00000.m2ts").write_bytes(b"v" * 100)
    (root / "CERTIFICATE").mkdir()
    (root / "CERTIFICATE" / "id.bdmv").write_bytes(b"c" * 5)
    return root


def test_remove_path_removes_a_regular_file(tmp_path: Path) -> None:
    target = tmp_path / "movie.mkv.arm-inprogress"
    target.write_bytes(b"partial")
    remove_path(target)
    assert not target.exists()


def test_remove_path_removes_a_real_folder_with_its_contents(tmp_path: Path) -> None:
    root = _backup_tree(tmp_path / "backup.arm-inprogress")
    remove_path(root)
    assert not root.exists()


def test_remove_path_removes_a_symlink_to_a_folder_but_not_the_target(tmp_path: Path) -> None:
    target = _backup_tree(tmp_path / "elsewhere")
    link = tmp_path / "backup.arm-inprogress"
    link.symlink_to(target, target_is_directory=True)
    remove_path(link)
    assert not link.is_symlink() and not link.exists()
    assert tree_size(target) == 115


def test_remove_path_ignores_a_missing_path(tmp_path: Path) -> None:
    remove_path(tmp_path / "gone")
    assert list(tmp_path.iterdir()) == []


def test_tree_size_sums_every_file(tmp_path: Path) -> None:
    assert tree_size(_backup_tree(tmp_path / "backup")) == 115


def test_tree_size_does_not_follow_symlinks(tmp_path: Path) -> None:
    root = _backup_tree(tmp_path / "backup")
    (tmp_path / "big").write_bytes(b"x" * 1000)
    (root / "link").symlink_to(tmp_path / "big")
    assert tree_size(root) == 115


def test_move_tree_moves_the_folder_and_returns_its_size(tmp_path: Path) -> None:
    src = _backup_tree(tmp_path / "raw" / "job" / "backup")
    dst = tmp_path / "media" / "Iron Man (2008)"
    assert move_tree(src, dst) == 115
    assert (dst / "BDMV" / "STREAM" / "00000.m2ts").read_bytes() == b"v" * 100
    assert not src.exists()


def test_move_tree_refuses_an_existing_destination_and_leaves_it(tmp_path: Path) -> None:
    src = _backup_tree(tmp_path / "raw" / "backup")
    dst = tmp_path / "media" / "Iron Man (2008)"
    dst.mkdir(parents=True)
    (dst / "keep.txt").write_text("mine")
    with pytest.raises(FileExistsError):
        move_tree(src, dst)
    assert (dst / "keep.txt").read_text() == "mine"
    assert sorted(p.name for p in dst.iterdir()) == ["keep.txt"]
    assert src.exists()


def test_tree_copy_never_exposes_a_partial_destination(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """D-182: the cross-filesystem copy goes to `<dst>.arm-inprogress` and is
    renamed into place whole, so a library scanner never indexes half a disc."""
    src = _backup_tree(tmp_path / "raw" / "backup")
    dst = tmp_path / "media" / "T"
    _no_rename(monkeypatch)
    real_copy = fileops._copy_file
    seen: list[bool] = []

    def spy(s: Path, d: Path, *a: object, **kw: object) -> None:
        seen.append(dst.exists())
        real_copy(s, d, *a, **kw)  # type: ignore[arg-type]

    monkeypatch.setattr(fileops, "_copy_file", spy)
    assert move_tree(src, dst) == 115
    assert seen == [False, False, False]
    assert tree_size(dst) == 115 and not src.exists()
    assert not dst.with_name("T" + INPROGRESS_SUFFIX).exists()


def test_failed_tree_copy_leaves_no_destination_so_a_retry_succeeds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """D-182: one file failing (ENOSPC, EIO) used to leave a partial
    `/media/<Title>` that the destination-exists guard then refused on every
    retry. The partial copy is dropped and the source kept."""
    src = _backup_tree(tmp_path / "raw" / "backup")
    dst = tmp_path / "media" / "T"
    _no_rename(monkeypatch)
    real_copy = fileops._copy_file

    def failing(s: Path, d: Path, *a: object, **kw: object) -> None:
        if s.name == "00000.m2ts":
            raise OSError(28, "No space left on device")
        real_copy(s, d, *a, **kw)  # type: ignore[arg-type]

    monkeypatch.setattr(fileops, "_copy_file", failing)
    with pytest.raises(OSError):
        move_tree(src, dst)
    assert not dst.exists()
    assert not dst.with_name("T" + INPROGRESS_SUFFIX).exists()
    assert tree_size(src) == 115

    monkeypatch.setattr(fileops, "_copy_file", real_copy)
    assert move_tree(src, dst) == 115


def test_staging_left_by_a_crashed_copy_is_replaced(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A backend that died mid-copy leaves `<dst>.arm-inprogress`, never a
    finished backup; the retry starts the copy afresh."""
    src = _backup_tree(tmp_path / "raw" / "backup")
    dst = tmp_path / "media" / "T"
    stale = dst.with_name("T" + INPROGRESS_SUFFIX)
    (stale / "BDMV").mkdir(parents=True)
    (stale / "BDMV" / "half.m2ts").write_bytes(b"x")
    _no_rename(monkeypatch)
    assert move_tree(src, dst) == 115
    assert not (dst / "BDMV" / "half.m2ts").exists()
    assert not stale.exists()


def test_a_stale_staging_file_is_replaced_too(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Whatever sits at `<dst>.arm-inprogress` (here a stray file) is never a finished backup."""
    src = _backup_tree(tmp_path / "raw" / "backup")
    dst = tmp_path / "media" / "T"
    stale = dst.with_name("T" + INPROGRESS_SUFFIX)
    stale.parent.mkdir(parents=True)
    stale.write_bytes(b"x")
    _no_rename(monkeypatch)
    assert move_tree(src, dst) == 115
    assert not stale.exists()


def test_tree_copy_keeps_the_backup_when_the_source_cannot_be_removed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """The backup is complete before the source goes: a source that cannot be
    removed is left in /raw with a warning, never taking the copy with it."""
    src = _backup_tree(tmp_path / "raw" / "backup")
    dst = tmp_path / "media" / "T"
    _no_rename(monkeypatch)
    real_rmtree = fileops.shutil.rmtree

    def rmtree(path: object, *a: object, **kw: object) -> None:
        if Path(str(path)) == src:
            raise PermissionError(13, "Permission denied")
        real_rmtree(path, *a, **kw)  # type: ignore[arg-type]

    monkeypatch.setattr(fileops.shutil, "rmtree", rmtree)
    with caplog.at_level("WARNING", logger="arm_common.fileops"):
        assert move_tree(src, dst) == 115
    assert tree_size(dst) == 115 and tree_size(src) == 115
    assert "leaving it in /raw" in caplog.text


def _no_rename(monkeypatch: pytest.MonkeyPatch) -> None:
    def _exdev(a: object, b: object) -> None:
        raise OSError(18, "Invalid cross-device link")

    monkeypatch.setattr(fileops.os, "rename", _exdev)


def test_copy_fallback_goes_through_inprogress_then_renames(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The cross-mount copy never exposes a partial file at the final path."""
    src = tmp_path / "raw" / "t0.mkv"
    src.parent.mkdir()
    src.write_bytes(b"v" * 10)
    dst = tmp_path / "media" / "t0.mkv"
    _no_rename(monkeypatch)
    monkeypatch.setattr(fileops, "COPY_CHUNK_BYTES", 3)
    seen: list[str] = []
    real_replace = os.replace

    def _replace(a: object, b: object) -> None:
        seen.append(Path(str(a)).name)
        real_replace(a, b)  # type: ignore[arg-type]

    monkeypatch.setattr(fileops.os, "replace", _replace)
    assert transcode_none(src, dst) == 10
    assert seen == ["t0.mkv" + INPROGRESS_SUFFIX] and dst.read_bytes() == b"v" * 10 and not src.exists()


def test_copy_fallback_keeps_the_source_when_the_post_copy_unlink_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """A source that cannot be removed after a good copy is left in place, with a warning."""
    src = tmp_path / "raw" / "t0.mkv"
    src.parent.mkdir()
    src.write_bytes(b"v" * 10)
    dst = tmp_path / "media" / "t0.mkv"
    _no_rename(monkeypatch)
    real_unlink = Path.unlink

    def _unlink(self: Path, *args: object, **kwargs: object) -> None:
        if self == src:
            raise PermissionError(13, "Permission denied")
        real_unlink(self, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(Path, "unlink", _unlink)
    with caplog.at_level("WARNING", logger="arm_common.fileops"):
        size = transcode_none(src, dst)
    assert size == 10
    assert dst.read_bytes() == b"v" * 10
    assert src.read_bytes() == b"v" * 10
    assert "post-copy unlink failed" in caplog.text
    assert "will leave source in /raw" in caplog.text
    assert _only_record(caplog, "post-copy unlink failed").levelno == logging.WARNING


def test_cancelled_copy_removes_the_partial_and_keeps_the_source(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A cancel stops the copy at the next chunk; nothing lands in
    /media and the raw source is not consumed."""
    src = tmp_path / "raw" / "t0.mkv"
    src.parent.mkdir()
    src.write_bytes(b"v" * 10)
    dst = tmp_path / "media" / "t0.mkv"
    _no_rename(monkeypatch)
    monkeypatch.setattr(fileops, "COPY_CHUNK_BYTES", 3)
    cancel = threading.Event()
    real_open = Path.open

    def _open(self: Path, mode: str = "r", *a: object, **kw: object):  # type: ignore[no-untyped-def]
        fh = real_open(self, mode, *a, **kw)  # type: ignore[arg-type]
        if mode == "rb":
            real_read = fh.read

            def _read(n: int = -1) -> bytes:
                chunk = real_read(n)
                cancel.set()  # cancelled after the first chunk is read
                return chunk

            fh.read = _read  # type: ignore[method-assign]
        return fh

    monkeypatch.setattr(Path, "open", _open)
    with pytest.raises(CopyCancelled):
        transcode_none(src, dst, cancel=cancel)
    assert src.read_bytes() == b"v" * 10
    assert list((tmp_path / "media").iterdir()) == []


def test_cancelled_tree_copy_removes_the_partial_tree(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    src = _backup_tree(tmp_path / "raw" / "backup")
    dst = tmp_path / "media" / "T"
    _no_rename(monkeypatch)
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(CopyCancelled):
        move_tree(src, dst, cancel=cancel)
    assert not dst.exists() and tree_size(src) == 115


@pytest.fixture(autouse=True)
def _reset_shared_filesystem_advice(monkeypatch: pytest.MonkeyPatch) -> None:
    """The shared-filesystem advice is once per process; each test starts with none given."""
    monkeypatch.setattr(fileops, "_shared_filesystem_advised", False)


def _only_record(caplog: pytest.LogCaptureFixture, fragment: str) -> logging.LogRecord:
    matches = [r for r in caplog.records if fragment in r.getMessage()]
    assert len(matches) == 1, f"expected one record containing {fragment!r}, got {len(matches)}"
    return matches[0]


def test_per_file_detail_lines_log_at_debug(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    """The atomic rename, the passthrough write and the folder move are per-file detail: DEBUG."""
    with caplog.at_level(logging.DEBUG, logger="arm_common.fileops"):
        with atomic_output(tmp_path / "out.mkv") as tmp:
            tmp.write_bytes(b"x")
        src = tmp_path / "raw" / "t0.mkv"
        src.parent.mkdir()
        src.write_bytes(b"y")
        transcode_none(src, tmp_path / "media" / "t0.mkv")
        move_tree(_backup_tree(tmp_path / "raw" / "backup"), tmp_path / "media" / "backup")
    assert _only_record(caplog, "atomic rename").levelno == logging.DEBUG
    assert _only_record(caplog, "passthrough wrote").levelno == logging.DEBUG
    assert _only_record(caplog, "passthrough moved folder").levelno == logging.DEBUG


def test_passthrough_fallback_keeps_the_rename_failure_at_info(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    src = tmp_path / "raw" / "t0.mkv"
    src.parent.mkdir()
    src.write_bytes(b"v" * 10)
    _no_rename(monkeypatch)
    with caplog.at_level(logging.DEBUG, logger="arm_common.fileops"):
        transcode_none(src, tmp_path / "media" / "t0.mkv")
    assert _only_record(caplog, "passthrough rename failed").levelno == logging.INFO


def test_copy_reports_progress_and_hints_at_a_shared_filesystem(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """The copy reports every chunk, and a copy between two mounts of
    one filesystem logs the single-parent-mount hint, at INFO on the first file."""
    src = tmp_path / "raw" / "t0.mkv"
    src.parent.mkdir()
    src.write_bytes(b"v" * 10)
    _no_rename(monkeypatch)
    monkeypatch.setattr(fileops, "COPY_CHUNK_BYTES", 4)
    chunks: list[int] = []
    with caplog.at_level(logging.DEBUG, logger="arm_common.fileops"):
        transcode_none(src, tmp_path / "media" / "t0.mkv", on_bytes=chunks.append)
    assert chunks == [4, 4, 2]
    assert _only_record(caplog, "share a filesystem").levelno == logging.INFO


def test_shared_filesystem_hint_is_info_once_then_debug(caplog: pytest.LogCaptureFixture) -> None:
    src = SimpleNamespace(name="t0.mkv", stat=lambda: SimpleNamespace(st_dev=1))
    dst_dir = SimpleNamespace(stat=lambda: SimpleNamespace(st_dev=1))
    with caplog.at_level(logging.DEBUG, logger="arm_common.fileops"):
        fileops._same_device_hint(src, dst_dir)  # type: ignore[arg-type]
        fileops._same_device_hint(src, dst_dir)  # type: ignore[arg-type]
    first, second = [r for r in caplog.records if "share a filesystem" in r.getMessage()]
    assert first.levelno == logging.INFO
    assert second.levelno == logging.DEBUG


def test_same_device_hint_is_silent_when_the_source_cannot_be_stat(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    def _missing() -> None:
        raise OSError(2, "No such file")

    src = SimpleNamespace(name="t0.mkv", stat=_missing)
    with caplog.at_level(logging.DEBUG, logger="arm_common.fileops"):
        fileops._same_device_hint(src, tmp_path)  # type: ignore[arg-type]
    assert caplog.records == []


def test_same_device_hint_is_silent_across_filesystems(caplog: pytest.LogCaptureFixture) -> None:
    src = SimpleNamespace(name="t0.mkv", stat=lambda: SimpleNamespace(st_dev=1))
    dst_dir = SimpleNamespace(stat=lambda: SimpleNamespace(st_dev=2))
    with caplog.at_level(logging.DEBUG, logger="arm_common.fileops"):
        fileops._same_device_hint(src, dst_dir)  # type: ignore[arg-type]
    assert caplog.records == []


def test_tree_copy_reports_progress(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    src = _backup_tree(tmp_path / "raw" / "backup")
    _no_rename(monkeypatch)
    done: list[int] = []
    move_tree(src, tmp_path / "media" / "T", on_bytes=done.append)
    assert sum(done) == 115


def _record_durability_ops(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str]]:
    """Log fsync and replace calls by the path they touched, in order."""
    ops: list[tuple[str, str]] = []
    real_open, real_replace = os.open, os.replace
    fd_paths: dict[int, str] = {}

    def spy_open(path: str, flags: int, *a: object, **kw: object) -> int:
        fd = real_open(path, flags, *a, **kw)
        fd_paths[fd] = Path(path).name
        return fd

    def spy_fsync(fd: int) -> None:
        ops.append(("fsync", fd_paths[fd]))

    def spy_replace(src: object, dst: object) -> None:
        ops.append(("replace", Path(str(src)).name))
        real_replace(src, dst)

    monkeypatch.setattr(fileops.os, "open", spy_open)
    monkeypatch.setattr(fileops.os, "fsync", spy_fsync)
    monkeypatch.setattr(fileops.os, "replace", spy_replace)
    return ops


def test_atomic_output_fsyncs_file_then_renames_then_fsyncs_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The data file is fsynced, and the directory is fsynced after the rename
    (a directory fsync before it makes nothing durable)."""
    ops = _record_durability_ops(monkeypatch)
    final = tmp_path / "movies" / "Iron Man.mkv"
    with atomic_output(final) as tmp:
        tmp.write_bytes(b"video")
    inprogress = "Iron Man.mkv" + INPROGRESS_SUFFIX
    assert ops == [("fsync", inprogress), ("replace", inprogress), ("fsync", "movies")]


def test_copy_fallback_fsyncs_before_the_rename(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    src = tmp_path / "raw" / "title.iso"
    src.parent.mkdir()
    src.write_bytes(b"iso")
    dst = tmp_path / "media" / "title.iso"
    monkeypatch.setattr(fileops.os, "rename", lambda *_a: (_ for _ in ()).throw(OSError(18, "EXDEV")))
    ops = _record_durability_ops(monkeypatch)
    transcode_none(src, dst)
    inprogress = "title.iso" + INPROGRESS_SUFFIX
    assert ops == [("fsync", inprogress), ("replace", inprogress), ("fsync", "media")]


def test_move_tree_fsyncs_each_file_before_the_source_goes_then_the_directories(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The cross-filesystem copy of a backup tree is fsynced."""
    src = _backup_tree(tmp_path / "raw" / "backup")
    dst = tmp_path / "media" / "T"
    _no_rename(monkeypatch)
    ops = _record_durability_ops(monkeypatch)
    real_rmtree = fileops.shutil.rmtree

    def spy_rmtree(path: object, *a: object, **kw: object) -> None:
        ops.append(("rmtree", Path(str(path)).name))
        real_rmtree(path, *a, **kw)

    monkeypatch.setattr(fileops.shutil, "rmtree", spy_rmtree)
    move_tree(src, dst)
    staging = "T" + INPROGRESS_SUFFIX
    # Every file, then every folder of the staged tree, then the rename into
    # place and the parent: the backup is durable before the source goes.
    assert sorted(n for _op, n in ops[:3]) == ["00000.m2ts", "id.bdmv", "index.bdmv"]
    assert ops[3:] == [
        ("fsync", "CERTIFICATE"),
        ("fsync", "STREAM"),
        ("fsync", "BDMV"),
        ("fsync", staging),
        ("replace", staging),
        ("fsync", "media"),
        ("rmtree", "backup"),
    ]


def test_move_tree_rename_does_not_fsync(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    src = _backup_tree(tmp_path / "raw" / "backup")
    ops = _record_durability_ops(monkeypatch)
    move_tree(src, tmp_path / "media" / "T")
    assert ops == []


def test_directory_fsync_failure_does_not_fail_a_finished_rename(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real_fsync = os.fsync
    final = tmp_path / "out" / "a.mkv"

    def picky_fsync(fd: int) -> None:
        if os.path.isdir(f"/proc/self/fd/{fd}"):
            raise OSError(22, "EINVAL")
        real_fsync(fd)

    monkeypatch.setattr(fileops.os, "fsync", picky_fsync)
    with atomic_output(final) as tmp:
        tmp.write_bytes(b"x")
    assert final.read_bytes() == b"x"


# --- a symlinked media folder whose target is not inside the container (D-252) ---


def _dangling_movies_link(tmp_path: Path) -> tuple[Path, str]:
    target = str(tmp_path / "not-mounted-here" / "movies")
    link = tmp_path / "media" / "Movies"
    link.parent.mkdir(parents=True)
    link.symlink_to(target)
    return link, target


@pytest.mark.parametrize("entry", ["transcode_none", "move_tree", "atomic_output"])
def test_a_dangling_symlinked_media_folder_names_the_link_and_keeps_the_source(tmp_path: Path, entry: str) -> None:
    """A link valid on the host but dangling in the container used to fail
    with a bare "[Errno 17] File exists"."""
    link, target = _dangling_movies_link(tmp_path)
    src = tmp_path / "raw" / "t0.mkv"
    src.parent.mkdir()
    src.write_bytes(b"v")
    with pytest.raises(OSError) as raised:
        if entry == "transcode_none":
            transcode_none(src, link / "Iron Man (2008)" / "Iron Man.mkv")
        elif entry == "move_tree":
            move_tree(src.parent, link / "Iron Man (2008)")
        else:
            with atomic_output(link / "Iron Man (2008)" / "Iron Man.mkv"):
                pass
    message = str(raised.value)
    assert str(link) in message and target in message and "symlink" in message
    assert src.read_bytes() == b"v"


def test_a_symlinked_media_folder_that_resolves_is_followed(tmp_path: Path) -> None:
    (tmp_path / "library" / "movies").mkdir(parents=True)
    link = tmp_path / "media" / "Movies"
    link.parent.mkdir()
    link.symlink_to(tmp_path / "library" / "movies")
    src = _backup_tree(tmp_path / "raw" / "backup")

    assert move_tree(src, link / "Iron Man (2008)") == 115
    assert tree_size(tmp_path / "library" / "movies" / "Iron Man (2008)") == 115
