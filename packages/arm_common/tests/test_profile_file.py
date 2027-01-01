"""The ARM transcode profile file: writing one from a stored profile and reading one back."""

from typing import Any

import pytest

from arm_common import ContainerFormat, MediaType, TranscodePreset, TranscodeTool
from arm_common.profile_file import ProfileFileNotReadable, export_profile, is_profile_file, read_profile_file


def _row(**over: Any) -> TranscodePreset:
    fields: dict[str, Any] = {
        "id": "tpr_1",
        "name": "Plex",
        "media_type": MediaType.TV,
        "is_builtin": True,
        "tool": TranscodeTool.HANDBRAKE,
        "preset_ref": None,
        "handbrake_settings": {
            "common": {"PictureDeinterlaceFilter": "decomb"},
            "encoders": {"nvenc_h264": {"VideoPreset": "slow"}},
        },
        "family_bases": None,
        "behaviours": {"deinterlace": "off", "hw_decode": None, "ten_bit": None, "language_lists": "leave"},
        "imported": True,
        "container": ContainerFormat.MP4,
        "encoder": "nvenc_h264",
        "extra_args": "--optimize",
        "created_by_user_id": "usr_1",
    }
    return TranscodePreset(**{**fields, **over})


def _file(**profile: Any) -> dict[str, Any]:
    body = export_profile(_row(), "1.11.1").model_dump(mode="json")
    body["profile"].update(profile)
    return body


def test_a_profile_survives_the_round_trip() -> None:
    body = export_profile(_row(), "1.11.1").model_dump(mode="json")
    file, warnings = read_profile_file(body)
    assert warnings == []
    assert file.handbrake_version == "1.11.1"
    assert file.profile.model_dump(mode="json") == {
        "name": "Plex",
        "media_type": "tv",
        "tool": "handbrake",
        "preset_ref": None,
        "handbrake_settings": _row().handbrake_settings,
        "family_bases": None,
        "behaviours": _row().behaviours,
        "imported": True,
        "container": "mp4",
        "encoder": "nvenc_h264",
        "extra_args": "--optimize",
    }


def test_the_file_carries_nothing_of_this_install() -> None:
    body = export_profile(_row(), None).model_dump(mode="json")
    assert set(body) == {"format", "version", "handbrake_version", "profile"}
    assert not {"id", "is_builtin", "created_by_user_id", "created_at"} & set(body["profile"])


def test_a_stock_base_without_gpu_bases_stays_without_them() -> None:
    """A null would let ARM fill the stock GPU bases when the copy is saved."""
    file = export_profile(_row(preset_ref="H.265 MKV 1080p30", family_bases=None), None)
    assert file.profile.family_bases == {}


def test_only_the_format_marker_makes_it_a_profile_file() -> None:
    assert is_profile_file({"format": "arm-transcode-profile"})
    assert not is_profile_file({"PresetList": []})
    assert not is_profile_file([])


def test_unknown_keys_are_named_and_left_out() -> None:
    body = _file(new_thing=1)
    body["profile"]["behaviours"]["new_behaviour"] = "on"
    body["profile"]["handbrake_settings"]["extra"] = {}
    file, warnings = read_profile_file(body)
    assert file.profile.name == "Plex"
    assert warnings == [
        "Not known to this ARM, left out: new_thing, handbrake_settings.extra, behaviours.new_behaviour"
    ]


def test_a_newer_format_asks_for_an_update() -> None:
    with pytest.raises(ProfileFileNotReadable, match="Update ARM"):
        read_profile_file({**_file(), "version": 2})


@pytest.mark.parametrize("version", [None, "1", True, 0])
def test_a_bad_version_is_refused(version: object) -> None:
    with pytest.raises(ProfileFileNotReadable, match="version"):
        read_profile_file({**_file(), "version": version})


def test_a_missing_profile_is_refused() -> None:
    with pytest.raises(ProfileFileNotReadable, match="no profile"):
        read_profile_file({"format": "arm-transcode-profile", "version": 1})


def test_a_bad_value_names_the_field() -> None:
    with pytest.raises(ProfileFileNotReadable, match="container"):
        read_profile_file(_file(container="avi"))


def test_an_unreadable_handbrake_version_is_ignored() -> None:
    file, _ = read_profile_file({**_file(), "handbrake_version": 5})
    assert file.handbrake_version is None


def test_extra_arguments_that_reach_files_are_left_out() -> None:
    file, warnings = read_profile_file(_file(extra_args="--output /media/a.mkv"))
    assert file.profile.extra_args is None
    assert warnings == ["Extra arguments left out because they can read or write other files: --output /media/a.mkv"]


def test_encoder_options_that_reach_files_are_left_out() -> None:
    body = _file()
    body["profile"]["handbrake_settings"]["encoders"]["x265"] = {"VideoOptionExtra": "csv=/media/a.csv"}
    body["profile"]["handbrake_settings"]["encoders"]["x264"] = {"VideoOptionExtra": "ref=4"}
    file, warnings = read_profile_file(body)
    assert file.profile.handbrake_settings is not None
    assert file.profile.handbrake_settings.encoders["x265"] == {}
    assert file.profile.handbrake_settings.encoders["x264"] == {"VideoOptionExtra": "ref=4"}
    assert warnings == ["Encoder options left out because they can read or write other files: csv=/media/a.csv"]


def test_x264_advanced_options_that_reach_files_are_left_out() -> None:
    """They are a second option string HandBrake hands to x264, which creates or truncates the file named."""
    body = _file()
    body["profile"]["handbrake_settings"]["encoders"]["x264"] = {
        "x264UseAdvancedOptions": True,
        "x264Option": "dump-yuv=/media/movies/Movie.mkv",
        "VideoOptionExtra": "stats=pass.log",
    }
    file, warnings = read_profile_file(body)
    assert file.profile.handbrake_settings is not None
    assert file.profile.handbrake_settings.encoders["x264"] == {"x264UseAdvancedOptions": True}
    assert warnings == [
        "Encoder options left out because they can read or write other files: stats=pass.log",
        "Encoder options left out because they can read or write other files: dump-yuv=/media/movies/Movie.mkv",
    ]


def test_an_any_gpu_profile_is_checked_for_both_engines() -> None:
    """On an AMD GPU it runs on ffmpeg, which reads the stray word as another output."""
    text = "-copyts tcp:example.org:9000"
    file, warnings = read_profile_file(_file(encoder="any_h264", extra_args=text))
    assert file.profile.extra_args is None
    assert warnings == [f"Extra arguments left out because they can read or write other files: {text}"]
    kept, none = read_profile_file(_file(encoder="cpu_h264", extra_args=text))
    assert (kept.profile.extra_args, none) == (text, [])


def test_an_unknown_encoder_is_refused() -> None:
    with pytest.raises(ProfileFileNotReadable, match="encoder"):
        read_profile_file(_file(encoder="nope"))
