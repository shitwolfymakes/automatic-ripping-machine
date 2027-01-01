"""ISO 639-2 language codes: the /B aliases normalise to the /T codes HandBrake matches."""

from __future__ import annotations

from arm_common.languages import (
    ISO_639_2_B_TO_T,
    normalise_language_code,
    normalise_language_list,
    normalise_settings_languages,
)


def test_b_codes_map_to_t_codes() -> None:
    assert normalise_language_code("fre") == "fra"
    assert normalise_language_code("GER") == "deu"
    assert normalise_language_code("eng") == "eng"
    assert normalise_language_code("any") == "any"
    assert len(ISO_639_2_B_TO_T) == 22


def test_lists_normalise_and_dedupe_in_order() -> None:
    assert normalise_language_list(["fre", "eng", "fra", "dut"]) == ["fra", "eng", "nld"]
    assert normalise_language_list([]) == []


def test_settings_language_lists_normalise_and_nothing_else_moves() -> None:
    settings = {
        "common": {"SubtitleLanguageList": ["fre", "eng"], "AudioLanguageList": ["any"], "PictureWidth": 1920},
        "encoders": {"x265": {"VideoPreset": "slow"}},
    }
    assert normalise_settings_languages(settings) == {
        "common": {"SubtitleLanguageList": ["fra", "eng"], "AudioLanguageList": ["any"], "PictureWidth": 1920},
        "encoders": {"x265": {"VideoPreset": "slow"}},
    }


def test_settings_without_lists_or_without_common_are_returned_as_given() -> None:
    assert normalise_settings_languages(None) is None
    assert normalise_settings_languages({"encoders": {}}) == {"encoders": {}}
    assert normalise_settings_languages({"common": {"PictureWidth": 1}}) == {"common": {"PictureWidth": 1}}
