"""The built-in transcode profiles keep every subtitle and audio track.

HandBrake's stock presets select no subtitle track at all and one audio track per language as stereo AAC, and the
built-in profiles said nothing about either, so every encode came out with no subtitles and no surround (the user
report of 2026-12-31). `BUILTIN_VIDEO_POLICY`, the common overlay the built-ins carry, now sets both: every subtitle
track kept, nothing burned in, the foreign-audio scan on; every audio track kept, AC-3, E-AC-3, DTS, DTS-HD and
TrueHD passed through beside a stereo AAC track, AAC as the fallback. This migration writes the same keys into the
rows that already exist.

Which rows: the four built-ins (read-only through the API), and any user row that is a copy of a built-in whose
`common` still equals the policy 0092 wrote, byte for byte, outputs MKV, and was not imported from a HandBrake export.
A copy the user edited (an MP4 one included), and every imported profile, keeps its own settings (the owner's rule:
every setting the user chose stays). A row whose `common` is not a JSON object is left alone.

Downgrade removes the ten keys from the same rows, which returns them to the base preset's values: nothing is lost.

Revision ID: 0096_builtin_track_policy
Revises: 0095_rip_auto_full_disc_percent
Create Date: 2027-01-01
"""

import json
from collections.abc import Sequence
from typing import Any

from alembic import op

revision: str = "0096_builtin_track_policy"
down_revision: str | None = "0095_rip_auto_full_disc_percent"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_BUILTIN_IDS = (
    "tpr_builtin_plex_1080p_h265",
    "tpr_builtin_plex_1080p_h265_gpu",
    "tpr_builtin_plex_2160p_hevc",
    "tpr_builtin_tv_plex_1080p_h265",
)

# The common settings 0092 gave the built-ins; an unmodified copy of a built-in still holds exactly these.
_POLICY_0092: dict[str, Any] = {
    "PictureCropMode": 0,
    "VideoFramerate": "auto",
    "VideoFramerateMode": "vfr",
    "PictureDeinterlaceFilter": "off",
    "PictureCombDetectPreset": "off",
}

_AUDIO_ITEM_DEFAULTS: dict[str, Any] = {
    "AudioSamplerate": "auto",
    "AudioTrackQualityEnable": False,
    "AudioTrackQuality": -1.0,
    "AudioTrackGainSlider": 0.0,
    "AudioTrackDRCSlider": 0.0,
    "AudioCompressionLevel": -1.0,
    "AudioDitherMethod": "auto",
    "AudioNormalizeMixLevel": False,
}

# The subtitle and audio keys this migration adds (the same values as arm_common's BUILTIN_VIDEO_POLICY today).
_TRACK_POLICY: dict[str, Any] = {
    "SubtitleTrackSelectionBehavior": "all",
    "SubtitleBurnBehavior": "none",
    "SubtitleBurnDVDSub": False,
    "SubtitleBurnBDSub": False,
    "SubtitleAddForeignAudioSearch": True,
    "AudioTrackSelectionBehavior": "all",
    "AudioCopyMask": ["copy:aac", "copy:ac3", "copy:eac3", "copy:dts", "copy:dtshd", "copy:truehd"],
    "AudioEncoderFallback": "av_aac",
    "AudioSecondaryEncoderMode": False,
    "AudioList": [
        {"AudioEncoder": "av_aac", "AudioMixdown": "stereo", "AudioBitrate": 160, **_AUDIO_ITEM_DEFAULTS},
        {"AudioEncoder": "copy", "AudioMixdown": "none", "AudioBitrate": 640, **_AUDIO_ITEM_DEFAULTS},
    ],
}


def _jsonb_literal(value: object) -> str:
    # text() reads ':name' as a bind parameter; '\:' keeps the JSON colons literal.
    return "CAST('" + json.dumps(value).replace("'", "''").replace(":", "\\:") + "' AS JSONB)"


def _rows_where(copy_common: dict[str, Any]) -> str:
    """The rows to change: the built-ins, and unmodified, non-imported MKV copies whose `common` equals `copy_common`.

    An MP4 copy is left alone: MP4 carries no PGS or VobSub track, so under this policy HandBrake burns the first
    subtitle track into the video, which the user never asked for."""
    ids = ", ".join(f"'{preset_id}'" for preset_id in _BUILTIN_IDS)
    return (
        "WHERE jsonb_typeof(handbrake_settings->'common') = 'object' AND ("
        f"(is_builtin AND id IN ({ids})) OR "
        "(NOT is_builtin AND NOT imported AND container = 'mkv' AND "
        f"handbrake_settings->'common' = {_jsonb_literal(copy_common)}))"
    )


def upgrade() -> None:
    op.execute(
        "UPDATE transcode_presets SET handbrake_settings = jsonb_set(handbrake_settings, '{common}', "
        f"(handbrake_settings->'common') || {_jsonb_literal(_TRACK_POLICY)}) {_rows_where(_POLICY_0092)}"
    )


def downgrade() -> None:
    stripped = " ".join(f"- '{key}'" for key in _TRACK_POLICY)
    op.execute(
        "UPDATE transcode_presets SET handbrake_settings = jsonb_set(handbrake_settings, '{common}', "
        f"(handbrake_settings->'common') {stripped}) {_rows_where({**_POLICY_0092, **_TRACK_POLICY})}"
    )
