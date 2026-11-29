"""Parse robot-mode `makemkvcon mkv --robot --progress=-stdout` output."""

import pytest

from arm_ripper.rip.makemkv_process import MAX_ERROR_CHARS, compose_error
from arm_ripper.rip.makemkv_robot import (
    CopyComplete,
    MAX_CAUSE_CHARS,
    extract_output_number_from_msg5003,
    parse_copy_complete,
    parse_diagnostic_msg,
    parse_error_msg,
    parse_failure_cause,
    parse_msg_args,
    parse_prgc_save_position,
    parse_prgt_title,
    parse_progress_fractions,
    title_failure_reason,
)


def test_progress_fractions_are_the_title_and_disc_overall_fractions():
    # current=2500, total=5000, max=10000: the per-title 0.25 and the disc-overall 0.5.
    assert parse_progress_fractions("PRGV:2500,5000,10000") == (0.25, 0.5)


def test_progress_fractions_clamp_to_one():
    # Past max can happen when MakeMKV emits the final frame with total==max+epsilon.
    assert parse_progress_fractions("PRGV:10001,10001,10000") == (1.0, 1.0)


def test_progress_fractions_handle_zero_max():
    assert parse_progress_fractions("PRGV:0,0,0") is None


def test_progress_fractions_return_none_for_non_prgv():
    assert parse_progress_fractions("MSG:5021,260,1,...") is None
    assert parse_progress_fractions('PRGT:5018,1,"Saving title #2"') is None
    assert parse_progress_fractions("") is None
    assert parse_progress_fractions("garbage") is None


def test_progress_fractions_tolerate_whitespace():
    assert parse_progress_fractions("  PRGV:1,1,4  ") == (0.25, 0.25)


def test_diagnostic_msg_extracts_known_codes():
    # MSG:1002 — the libmkv "Error while reading input" we saw in prod.
    line = (
        'MSG:1002,32,1,"LIBMKV_TRACE: Exception: Error while reading input",'
        '"LIBMKV_TRACE: %1","Exception: Error while reading input"'
    )
    assert parse_diagnostic_msg(line) == (1002, "LIBMKV_TRACE: Exception: Error while reading input")


def test_diagnostic_msg_extracts_save_failure():
    line = (
        'MSG:5003,0,2,"Failed to save title 2 to file /raw/x.mkv","Failed to save title %1 to file %2","2","/raw/x.mkv"'
    )
    assert parse_diagnostic_msg(line) == (5003, "Failed to save title 2 to file /raw/x.mkv")


def test_diagnostic_msg_skips_unrelated_codes():
    # MSG:3034 (audio stream skipped) is informational; not in the surface set.
    line = 'MSG:3034,0,2,"Audio stream #4 in title #7 looks empty and was skipped",...'
    assert parse_diagnostic_msg(line) is None


def test_diagnostic_msg_skips_non_msg_lines():
    assert parse_diagnostic_msg("PRGV:1,2,4") is None
    assert parse_diagnostic_msg("") is None
    assert parse_diagnostic_msg("nonsense") is None


def testcompose_error_no_diagnostics_passthrough():
    assert compose_error("makemkvcon failed: exit=1", []) == "makemkvcon failed: exit=1"


def testcompose_error_joins_diagnostics():
    diagnostics = [
        "Region setting of drive does not match disc",
        "LIBMKV_TRACE: Exception: Error while reading input",
        "Failed to save title 2 to file /raw/x.mkv",
    ]
    composed = compose_error("makemkvcon exited 0 but produced no .mkv", diagnostics)
    assert composed.startswith("makemkvcon exited 0 but produced no .mkv: ")
    assert "Error while reading input" in composed
    assert "Failed to save title 2" in composed


def testcompose_error_dedups_adjacent_repeats():
    # MSG:3032 (region mismatch) is emitted twice during makemkvcon's
    # workaround attempts; the error string shouldn't repeat it.
    diagnostics = ["region mismatch", "region mismatch", "save failed"]
    composed = compose_error("makemkvcon failed", diagnostics)
    assert composed.count("region mismatch") == 1
    assert "save failed" in composed


def test_compose_error_dedups_repeats_anywhere():
    composed = compose_error("makemkvcon failed", ["read error", "save failed", "read error"])
    assert composed == "makemkvcon failed: read error; save failed"


def test_compose_error_cuts_long_text_to_the_limit():
    composed = compose_error("makemkvcon failed", [f"read error at {n}" for n in range(200)])
    assert len(composed) == MAX_ERROR_CHARS
    assert composed.startswith("makemkvcon failed: read error at 0; read error at 1")
    assert composed.endswith("...")


# --- MakeMKV failure causes ---------------------------------------------------

_CAUSE_LINES = {
    2003: (
        "MSG:2003,0,3,\"Error 'Scsi error - MEDIUM ERROR' occurred while reading '/dev/sr0' at offset '2048'\","
        '"Error \'%1\' occurred while reading \'%2\' at offset \'%3\'","Scsi error - MEDIUM ERROR","/dev/sr0","2048"'
    ),
    2018: (
        "MSG:2018,0,3,\"Error 'Internal error - Operation result is incorrect (178)' occurred while writing data to "
        "'/raw/job_f/C1_t00.mkv' at offset '301989888'\",\"Error '%1' occurred while writing data to '%2' at offset "
        '\'%3\'","Internal error - Operation result is incorrect (178)","/raw/job_f/C1_t00.mkv","301989888"'
    ),
    2019: (
        "MSG:2019,16777216,2,\"Error 'Posix error - No such file or directory' occurred while creating "
        "'/raw/job_z/A1_t01.mkv'\",\"Error '%1' occurred while creating '%2'\","
        '"Posix error - No such file or directory","/raw/job_z/A1_t01.mkv"'
    ),
    5010: 'MSG:5010,0,0,"Failed to open disc","Failed to open disc"',
}


@pytest.mark.parametrize("code", sorted(_CAUSE_LINES))
def test_failure_cause_codes_are_parsed_as_causes_and_diagnostics(code):
    line = _CAUSE_LINES[code]
    text = parse_failure_cause(line)
    assert text is not None
    assert text == line.split('"')[1]
    assert parse_diagnostic_msg(line) == (code, text)
    assert parse_error_msg(line) == (code, text)


def test_failure_cause_skips_other_codes_and_non_msg_lines():
    assert parse_failure_cause('MSG:5003,0,2,"Failed to save title 0","fmt","0","x"') is None
    assert parse_failure_cause("PRGV:1,2,4") is None
    assert parse_failure_cause("MSG:2019,0,0,bare") is None


def test_error_msg_includes_title_failures_and_region_mismatch():
    assert parse_error_msg('MSG:5003,0,2,"Failed to save title 0","fmt","0","x"') == (5003, "Failed to save title 0")
    assert parse_error_msg('MSG:3032,260,0,"Region mismatch","fmt"') == (3032, "Region mismatch")


def test_error_msg_includes_messages_flagged_as_an_error_box():
    line = 'MSG:5037,516,2,"Copy complete. 1 titles saved, 4 failed.","fmt","1","4"'
    assert parse_error_msg(line) == (5037, "Copy complete. 1 titles saved, 4 failed.")


def test_error_msg_skips_informational_messages():
    assert parse_error_msg('MSG:5036,260,1,"Copy complete. 5 titles saved.","fmt","5"') is None
    assert parse_error_msg('MSG:3028,16777216,3,"Title #2 was added (8 cell(s), 0:14:57)","fmt","2"') is None
    assert parse_error_msg("PRGV:1,2,4") is None
    assert parse_error_msg("MSG:5003,0,0,bare") is None


def test_title_failure_reason_without_a_cause_is_the_failure_text():
    assert title_failure_reason("Failed to save title 0", ["0", "/raw/a_t00.mkv"], None) == "Failed to save title 0"


def test_title_failure_reason_names_the_failed_file_once():
    reason = title_failure_reason(
        "Failed to save title 0 to file /raw/a_t00.mkv",
        ["0", "/raw/a_t00.mkv"],
        "Error 'Disk full' occurred while writing data to '/raw/a_t00.mkv' at offset '0'",
    )
    assert reason == (
        "Failed to save title 0 to file /raw/a_t00.mkv: "
        "Error 'Disk full' occurred while writing data to the file at offset '0'"
    )


def test_title_failure_reason_leaves_quoted_non_path_args_alone():
    reason = title_failure_reason("Failed to save title 0", ["0"], "Error 'x' at offset '0'")
    assert reason == "Failed to save title 0: Error 'x' at offset '0'"


def test_title_failure_reason_cuts_a_long_cause():
    reason = title_failure_reason("Failed", [], "e" * 500)
    assert reason == "Failed: " + "e" * (MAX_CAUSE_CHARS - 3) + "..."


# --- per-title attribution from the single-invocation stream -----------------


def test_prgt_title_extracts_index_from_saving_title():
    line = 'PRGT:5018,0,"Saving title #2 to MKV file"'
    assert parse_prgt_title(line) == 2


def test_prgt_title_handles_no_hash_variant():
    # Older MakeMKV builds emit "Saving title 2" without the # prefix.
    line = 'PRGT:5018,0,"Saving title 0 to MKV file"'
    assert parse_prgt_title(line) == 0


def test_prgt_title_returns_none_for_other_milestones():
    # "Reading information" should not be misread as a title-start.
    assert parse_prgt_title('PRGT:5017,0,"Reading information from disc"') is None
    # Generic milestones that mention "title" without "saving" must not match.
    assert parse_prgt_title('PRGT:0,0,"Analyzing title #3"') is None


def test_prgt_title_returns_none_for_non_prgt_lines():
    assert parse_prgt_title("PRGV:1,2,4") is None
    assert parse_prgt_title('MSG:5003,0,2,"Failed to save title 2"') is None
    assert parse_prgt_title("") is None


def test_msg_args_extracts_substitution_values():
    # MSG:5014 — "Saving N titles into directory X". Args after rendered+format:
    # "6", "titles", "file:///raw/job_x"
    line = (
        'MSG:5014,0,3,"Saving 6 titles into directory file:///raw/job_x",'
        '"Saving %1 %2 into directory %3","6","titles","file:///raw/job_x"'
    )
    parsed = parse_msg_args(line)
    assert parsed is not None
    code, args = parsed
    assert code == 5014
    assert args == ["6", "titles", "file:///raw/job_x"]


def test_msg_args_extracts_5003_title_index():
    line = (
        'MSG:5003,0,2,"Failed to save title 2 to file title_t02.mkv",'
        '"Failed to save title %1 to file %2","2","title_t02.mkv"'
    )
    parsed = parse_msg_args(line)
    assert parsed is not None
    code, args = parsed
    assert code == 5003
    assert extract_output_number_from_msg5003(args) == 2


def test_msg_args_returns_none_for_non_msg_lines():
    assert parse_msg_args("PRGV:1,2,4") is None
    assert parse_msg_args('PRGT:5018,0,"Saving title 0"') is None
    assert parse_msg_args("") is None


def test_msg_args_handles_escaped_quotes_in_args():
    # Filenames with embedded double-quotes are escaped as \"; the
    # parser unescapes them so downstream consumers see clean strings.
    line = (
        r'MSG:5003,0,2,"Failed to save title 1 to file \"weird name\".mkv",'
        r'"Failed to save title %1 to file %2","1","\"weird name\".mkv"'
    )
    parsed = parse_msg_args(line)
    assert parsed is not None
    code, args = parsed
    assert code == 5003
    assert args[0] == "1"
    assert '"weird name".mkv' in args[1]


def test_extract_output_number_from_msg5003_returns_none_for_no_int_args():
    # Defensive — if MakeMKV ever changes 5003's arg order so no int
    # appears, the parser must not crash; the streamer then logs the
    # MSG:5003 as one without an eligible title number (a warning, unless
    # its line was already warned as the first MSG:5003 error).
    assert extract_output_number_from_msg5003(["foo", "bar.mkv"]) is None


# --- PRGC:5017 — primary per-title signal in `mkv all` mode ------------------


def test_prgc_save_position_extracts_zero_based_index():
    # Empirical: MakeMKV 1.18.3 in `mkv all` mode emits PRGC:5017,N,...
    # at the start of every title save, with N stepping 0,1,2,…
    # through the eligible titles in rip order.
    assert parse_prgc_save_position('PRGC:5017,0,"Saving to MKV file"') == 0
    assert parse_prgc_save_position('PRGC:5017,1,"Saving to MKV file"') == 1
    assert parse_prgc_save_position('PRGC:5017,10,"Saving to MKV file"') == 10


def test_prgc_save_position_tolerates_whitespace():
    assert parse_prgc_save_position('  PRGC:5017,3,"Saving to MKV file"  ') == 3


def test_prgc_save_position_returns_none_for_other_prgc_codes():
    # PRGC:5057 ("Analyzing seamless segments") is the per-title pre-save
    # phase — also indexed but NOT a save-start signal. Only 5017 must match.
    assert parse_prgc_save_position('PRGC:5057,2,"Analyzing seamless segments"') is None
    # PRGC:3402 ("Decrypting") is a pre-rip phase, second field is 0
    # but unrelated to title position.
    assert parse_prgc_save_position('PRGC:3402,0,"Decrypting"') is None


def test_prgc_save_position_returns_none_for_non_prgc_lines():
    assert parse_prgc_save_position("PRGV:1,2,4") is None
    assert parse_prgc_save_position('PRGT:5024,0,"Saving all titles to MKV files"') is None
    assert parse_prgc_save_position('MSG:5003,0,2,"Failed to save title 2"') is None
    assert parse_prgc_save_position("") is None
    assert parse_prgc_save_position("garbage") is None


def test_copy_complete_5036_has_no_failures():
    line = 'MSG:5036,0,2,"Copy complete. 2 titles saved.","Copy complete. %1 titles saved.","2"'
    assert parse_copy_complete(line) == CopyComplete(saved=2, failed=0)


def test_copy_complete_5037_carries_saved_and_failed():
    line = (
        'MSG:5037,260,2,"Copy complete. 1 titles saved, 1 failed.","Copy complete. %1 titles saved, %2 failed.","1","1"'
    )
    assert parse_copy_complete(line) == CopyComplete(saved=1, failed=1)


def test_copy_complete_ignores_other_messages():
    assert parse_copy_complete('MSG:5005,0,1,"1 titles saved.","%1 titles saved.","1"') is None
    assert parse_copy_complete("PRGV:1,1,1") is None


def test_copy_complete_with_unreadable_counts_is_none():
    assert parse_copy_complete('MSG:5036,0,1,"Copy complete.","Copy complete."') is None
    assert parse_copy_complete('MSG:5036,0,2,"x","y","many"') is None
    assert parse_copy_complete('MSG:5037,0,2,"x","y","1","few"') is None
