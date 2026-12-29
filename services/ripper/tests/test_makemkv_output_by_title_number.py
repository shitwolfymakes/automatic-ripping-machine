"""Each MakeMKV output file and MSG:5003 failure is credited to its own title by its output number.

In `mkv ... all` mode MakeMKV numbers the eligible titles 0, 1, 2, ... in rip order: the number is the
`_tNN` suffix of the title's file and the "title N" of its MSG:5003. A title that wrote no file must
not shift the others onto the wrong title.
"""

from __future__ import annotations

import pytest

from arm_ripper.rip.makemkv_rip import rip_disc
from arm_ripper.rip.optical_rip import _delete_skipped_outputs, _finished_file
from tests.test_makemkv_rip_disc import _stub_subprocess

JOB = "/raw/job_x"


def _save_failed(number: int, name: str) -> str:
    return (
        f'MSG:5003,0,2,"Failed to save title {number} to file {JOB}/{name}","Failed to save title %1 to file %2",'
        f'"{number}","{JOB}/{name}"'
    )


@pytest.mark.asyncio
async def test_a_title_after_one_without_a_file_gets_its_own_file(monkeypatch, tmp_path):
    _stub_subprocess(monkeypatch, ['PRGT:5024,0,"Saving all titles to MKV files"', _save_failed(0, "A1_t00.mkv")])
    (tmp_path / "B3_t01.mkv").write_bytes(b"title 1 ok")

    result = await rip_disc(device_path="/dev/sr0", output_dir=tmp_path, eligible_source_indexes=[0, 1])

    assert result.titles[1].ok is True
    assert result.titles[1].output_path == tmp_path / "B3_t01.mkv"
    assert result.titles[0].ok is False
    assert result.titles[0].error == f"Failed to save title 0 to file {JOB}/A1_t00.mkv"


@pytest.mark.asyncio
async def test_every_title_gets_its_own_file_when_all_are_present(monkeypatch, tmp_path):
    _stub_subprocess(monkeypatch, ['PRGT:5024,0,"Saving all titles to MKV files"'])
    for name in ("Disc_t02.mkv", "Disc_t00.mkv", "Disc_t01.mkv"):
        (tmp_path / name).write_bytes(name.encode())

    result = await rip_disc(device_path="/dev/sr0", output_dir=tmp_path, eligible_source_indexes=[0, 2, 5])

    assert {idx: r.output_path for idx, r in result.titles.items()} == {
        0: tmp_path / "Disc_t00.mkv",
        2: tmp_path / "Disc_t01.mkv",
        5: tmp_path / "Disc_t02.mkv",
    }
    assert all(r.ok for r in result.titles.values())


@pytest.mark.asyncio
async def test_a_save_failure_is_credited_to_the_title_at_its_output_number(monkeypatch, tmp_path):
    # Source titles 2 and 5 are below minlength, so MakeMKV's "title 2" is source title 3.
    _stub_subprocess(monkeypatch, [_save_failed(2, "B4_t02.mkv")])
    for name in ("A1_t00.mkv", "A2_t01.mkv", "B1_t03.mkv"):
        (tmp_path / name).write_bytes(b"ok")

    result = await rip_disc(device_path="/dev/sr0", output_dir=tmp_path, eligible_source_indexes=[0, 1, 3, 4])

    assert set(result.titles) == {0, 1, 3, 4}
    assert result.titles[3].ok is False
    assert result.titles[3].error == f"Failed to save title 2 to file {JOB}/B4_t02.mkv"
    assert result.titles[4].output_path == tmp_path / "B1_t03.mkv"


def test_a_finished_title_is_matched_to_the_file_with_its_number(tmp_path):
    (tmp_path / "Disc_t01.mkv").write_bytes(b"one")
    (tmp_path / "Disc_t02.mkv").write_bytes(b"two!")

    assert _finished_file(tmp_path, 3, 1) == (tmp_path / "Disc_t01.mkv", 3)
    assert _finished_file(tmp_path, 5, 2) == (tmp_path / "Disc_t02.mkv", 4)
    assert _finished_file(tmp_path, 0, 0) is None


def test_a_resume_pass_deletes_the_files_numbered_for_settled_titles_across_a_gap(tmp_path):
    # Title 0 (output 0) wrote no file this pass; title 7 (output 2) was settled by an earlier pass.
    for name in ("Disc_t01.mkv", "Disc_t02.mkv"):
        (tmp_path / name).write_bytes(b"x")

    _delete_skipped_outputs(tmp_path, [0, 4, 7], {7})

    assert sorted(p.name for p in tmp_path.iterdir()) == ["Disc_t01.mkv"]
