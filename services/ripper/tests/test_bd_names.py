"""bd_names: clip numbers and the shared directory reader."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from arm_ripper.scan.bd_names import CLPI_RE, M2TS_RE, MPLS_RE, clip_number, files_matching


def test_clip_number_reads_five_digits() -> None:
    assert clip_number("00202") == 202
    assert clip_number("00000") == 0


@pytest.mark.parametrize("text", ["0020", "002020", "0020a", "²²²²²", ""])
def test_clip_number_refuses_anything_else(text: str) -> None:
    with pytest.raises(ValueError, match="not numeric"):
        clip_number(text)


def test_files_matching_keys_on_the_bare_lower_cased_name(tmp_path: Path) -> None:
    (tmp_path / "00007.MPLS;1").write_bytes(b"a")
    (tmp_path / "00001.mpls").write_bytes(b"b")
    (tmp_path / "00002.mpls").mkdir()  # a directory with a matching name is not a file
    (tmp_path / "notes.txt").write_bytes(b"c")
    assert files_matching(tmp_path, MPLS_RE, Path.read_bytes) == {"00007.mpls": b"a", "00001.mpls": b"b"}


def test_files_matching_reads_through_the_given_reader(tmp_path: Path) -> None:
    (tmp_path / "00001.m2ts").write_bytes(b"1234567")
    assert files_matching(tmp_path, M2TS_RE, lambda p: p.stat().st_size) == {"00001.m2ts": 7}


def test_files_matching_missing_directory(tmp_path: Path) -> None:
    assert files_matching(tmp_path / "nope", CLPI_RE, Path.read_bytes) == {}


def test_patterns_capture_the_name_without_the_version_suffix() -> None:
    for pattern, name in ((MPLS_RE, "00001.MPLS;2"), (CLPI_RE, "00364.clpi"), (M2TS_RE, "00294.m2ts;1")):
        match = pattern.match(name)
        assert match is not None and match.group(1).lower() == re.sub(r";\d+$", "", name).lower()
