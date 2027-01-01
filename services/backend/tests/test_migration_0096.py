"""0096_builtin_track_policy: the built-in transcode profiles, and unmodified copies of them, keep every
subtitle and audio track. Rendered offline like test_migration_chain, so the UPDATE statements are checked as
SQL text."""

from __future__ import annotations

from arm_common.handbrake_schema.family_bases import BUILTIN_VIDEO_POLICY
from tests.test_migration_chain import _render_sql, _script_directory

_PARENT = "0095_rip_auto_full_disc_percent"
_REV = "0096_builtin_track_policy"

_BUILTIN_IDS = (
    "tpr_builtin_plex_1080p_h265",
    "tpr_builtin_plex_1080p_h265_gpu",
    "tpr_builtin_plex_2160p_hevc",
    "tpr_builtin_tv_plex_1080p_h265",
)

_TRACK_KEYS = (
    "SubtitleTrackSelectionBehavior",
    "SubtitleBurnBehavior",
    "SubtitleBurnDVDSub",
    "SubtitleBurnBDSub",
    "SubtitleAddForeignAudioSearch",
    "AudioTrackSelectionBehavior",
    "AudioCopyMask",
    "AudioEncoderFallback",
    "AudioSecondaryEncoderMode",
    "AudioList",
)


def test_0096_adds_the_track_keys_to_the_four_builtins() -> None:
    sql = _render_sql(_PARENT, _REV)
    assert "jsonb_set(handbrake_settings, '{common}'" in sql
    for key in _TRACK_KEYS:
        assert key in sql
    for preset_id in _BUILTIN_IDS:
        assert preset_id in sql


def test_0096_patches_unmodified_copies_and_skips_imports_and_edited_rows() -> None:
    sql = _render_sql(_PARENT, _REV)
    assert "NOT imported" in sql
    assert "handbrake_settings->'common' = " in sql  # exact jsonb equality with the 0092 policy
    assert "is_builtin" in sql


def test_0096_leaves_mp4_copies_alone() -> None:
    """An MP4 copy keeps its subtitles off: under the policy an MP4 output burns the first track into the video."""
    assert "NOT imported AND container = 'mkv' AND" in _render_sql(_PARENT, _REV)
    assert "NOT imported AND container = 'mkv' AND" in _render_sql(_REV, _PARENT, downgrade=True)


def test_0096_policy_equals_the_seeded_constant() -> None:
    """An upgraded install and a fresh install carry the same built-in policy."""
    module = _script_directory().get_revision(_REV).module
    assert {**module._POLICY_0092, **module._TRACK_POLICY} == BUILTIN_VIDEO_POLICY


def test_0096_guards_non_object_settings() -> None:
    sql = _render_sql(_PARENT, _REV)
    assert "jsonb_typeof(handbrake_settings->'common') = 'object'" in sql


def test_0096_downgrade_removes_only_the_track_keys() -> None:
    sql = _render_sql(_REV, _PARENT, downgrade=True)
    assert "- 'SubtitleTrackSelectionBehavior'" in sql and "- 'AudioList'" in sql
    assert "PictureCropMode" not in sql.split("WHERE")[0]
