"""MakeMKV's own reason for a failed title or run reaches the error text and the WARNING log.

The traces are lines captured from makemkvcon 1.18.4 ripping a DVD: the output folder removed
mid-rip (MSG 2019 before each MSG 5003, exit 0) and a disc that could not be opened (MSG 5010, exit 11).
"""

from __future__ import annotations

import logging

import pytest

import arm_ripper.rip.makemkv_process as makemkv_process
import arm_ripper.rip.makemkv_stream as makemkv_stream
from arm_ripper.rip.makemkv_rip import rip_disc
from tests.test_makemkv_rip_disc import _stub_subprocess

LOGGER = "arm_ripper.rip.makemkv"
JOB = "/raw/job_z"
CREATE_ERROR = (
    f"MSG:2019,16777216,2,\"Error 'Posix error - No such file or directory' occurred while creating "
    f"'{JOB}/A1_t01.mkv'\",\"Error '%1' occurred while creating '%2'\","
    f'"Posix error - No such file or directory","{JOB}/A1_t01.mkv"'
)
SAVE_FAILED = (
    f'MSG:5003,0,2,"Failed to save title 1 to file {JOB}/A1_t01.mkv","Failed to save title %1 to file %2",'
    f'"1","{JOB}/A1_t01.mkv"'
)
FOLDER_GONE_TRACE = [
    'PRGT:5024,0,"Saving all titles to MKV files"',
    f'MSG:5014,131072,2,"Saving 2 titles into directory file://{JOB}","Saving %1 titles into directory %2",'
    f'"2","file://{JOB}"',
    'PRGC:5017,0,"Saving to MKV file"',
    "PRGV:65522,9058,65536",
    'PRGC:5017,1,"Saving to MKV file"',
    "PRGV:0,9058,65536",
    CREATE_ERROR,
    SAVE_FAILED,
    'MSG:5004,128,2,"1 titles saved, 1 failed","%1 titles saved, %2 failed","1","1"',
    'MSG:5037,516,2,"Copy complete. 1 titles saved, 1 failed.","Copy complete. %1 titles saved, %2 failed.","1","1"',
]
OPEN_FAILED = 'MSG:5010,0,0,"Failed to open disc","Failed to open disc"'


@pytest.mark.asyncio
async def test_a_title_lost_with_its_folder_reports_the_create_error(monkeypatch, tmp_path):
    _stub_subprocess(monkeypatch, FOLDER_GONE_TRACE, returncode=0)
    (tmp_path / "A1_t00.mkv").write_bytes(b"title 0 ok")

    result = await rip_disc(
        device_path="/dev/sr0", output_dir=tmp_path, eligible_source_indexes=[0, 1], hash_outputs=False
    )

    assert result.overall_error is None
    assert result.titles[0].ok is True
    assert result.titles[1].ok is False
    assert result.titles[1].error == (
        f"Failed to save title 1 to file {JOB}/A1_t01.mkv: "
        "Error 'Posix error - No such file or directory' occurred while creating the file"
    )


@pytest.mark.asyncio
async def test_a_disc_that_will_not_open_names_the_reason_beside_the_exit_code(monkeypatch, tmp_path):
    _stub_subprocess(monkeypatch, [OPEN_FAILED], returncode=11)

    result = await rip_disc(device_path="/dev/sr0", output_dir=tmp_path, eligible_source_indexes=[0])

    assert result.overall_error == "makemkvcon failed: exit=11: Failed to open disc"
    assert result.titles == {}


@pytest.mark.asyncio
async def test_messages_makemkv_raises_as_errors_are_logged_at_warning(monkeypatch, tmp_path, caplog):
    caplog.set_level(logging.DEBUG, logger=LOGGER)
    _stub_subprocess(monkeypatch, FOLDER_GONE_TRACE, returncode=0)

    await rip_disc(device_path="/dev/sr0", output_dir=tmp_path, eligible_source_indexes=[0, 1])

    warnings = [r.getMessage() for r in caplog.records if r.name == LOGGER and r.levelno == logging.WARNING]
    assert warnings == [
        f"makemkvcon error: Error 'Posix error - No such file or directory' occurred while creating '{JOB}/A1_t01.mkv'",
        f"makemkvcon error: Failed to save title 1 to file {JOB}/A1_t01.mkv",
        "makemkvcon error: Copy complete. 1 titles saved, 1 failed.",
    ]


@pytest.mark.asyncio
async def test_a_failed_run_keeps_its_error_text_bounded(monkeypatch):
    read_errors = [
        f"MSG:2003,0,3,\"Error 'Scsi error - MEDIUM ERROR' occurred while reading '/dev/sr0' at offset '{n}'\","
        f'"Error \'%1\' occurred while reading \'%2\' at offset \'%3\'","Scsi error - MEDIUM ERROR","/dev/sr0","{n}"'
        for n in range(500)
    ]
    proc = _stub_subprocess(monkeypatch, read_errors, returncode=1)
    state = makemkv_stream.ParserState()

    error = await makemkv_process.run_makemkvcon(["makemkvcon"], state)

    assert proc.returncode == 1
    assert error is not None
    assert error.startswith("makemkvcon failed: exit=1: Error 'Scsi error - MEDIUM ERROR' occurred while reading")
    assert len(error) <= makemkv_process.MAX_ERROR_CHARS
