from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, Column, ForeignKey, Integer, String
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlmodel import Field, SQLModel

from arm_common.models._columns import created_at_column, enum_column, updated_at_column
from arm_common.enums import MediaType, MusicCoverMaxSize, MusicCoverSize, MusicGenreLimit
from arm_common.music_tags import DEFAULT_GENRE_MIN_USAGE, MUSIC_TAG_CHOICES
from arm_common.ulid import new_id


def _session_id() -> str:
    return new_id("ses")


class Session(SQLModel, table=True):
    __tablename__ = "sessions"

    id: str = Field(default_factory=_session_id, primary_key=True)
    name: str = Field(sa_column=Column(String, nullable=False))
    media_type: MediaType = Field(sa_column=enum_column(MediaType, "media_type"))
    is_builtin: bool = Field(sa_column=Column(Boolean, nullable=False, server_default="false"))
    rip_preset_id: str = Field(
        sa_column=Column(String, ForeignKey("rip_presets.id", ondelete="RESTRICT"), nullable=False)
    )
    transcode_preset_id: str | None = Field(
        sa_column=Column(String, ForeignKey("transcode_presets.id", ondelete="RESTRICT"), nullable=True)
    )
    output_path_template: str = Field(sa_column=Column(String, nullable=False))
    # One path template per extra role (keyed by TrackRole value): required for movie and TV sessions, NULL otherwise.
    extras_templates: dict[str, str] | None = Field(default=None, sa_column=Column(JSONB, nullable=True))
    # The default for a video disc ripped under this session: when a disc holds the same film more than once
    # (angles, 3D and 2D, a copy without chapters), tick one version of it. The job takes it at identify
    # (`Job.tick_one_version`) and the review card edits it.
    tick_one_version: bool = Field(default=True, sa_column=Column(Boolean, nullable=False, server_default="true"))
    overrides_json: dict[str, Any] | None = Field(default=None, sa_column=Column(JSONB, nullable=True))
    # Music sessions only: the tags, and whether the cover, written into each
    # encoded track. Values from MUSIC_TAG_CHOICES; every one by default.
    music_tag_fields: list[str] = Field(
        default_factory=lambda: list(MUSIC_TAG_CHOICES),
        sa_column=Column(ARRAY(String), nullable=False, server_default="{" + ",".join(MUSIC_TAG_CHOICES) + "}"),
    )
    # Music sessions only: the Cover Art Archive size embedded as the cover.
    # VARCHAR, validated app-side by MusicCoverSize.
    music_cover_size: MusicCoverSize = Field(
        default=MusicCoverSize.PX_500,
        sa_column=enum_column(MusicCoverSize, "music_cover_size", server_default=MusicCoverSize.PX_500.value),
    )
    # Music sessions only: the largest cover file embedded. VARCHAR, validated
    # app-side by MusicCoverMaxSize.
    music_cover_max_size: MusicCoverMaxSize = Field(
        default=MusicCoverMaxSize.MB_2,
        sa_column=enum_column(MusicCoverMaxSize, "music_cover_max_size", server_default=MusicCoverMaxSize.MB_2.value),
    )
    # Music sessions only: how many genres the genre tag holds. VARCHAR,
    # validated app-side by MusicGenreLimit.
    music_genre_limit: MusicGenreLimit = Field(
        default=MusicGenreLimit.G_5,
        sa_column=enum_column(MusicGenreLimit, "music_genre_limit", server_default=MusicGenreLimit.G_5.value),
    )
    # Music sessions only: the percent of a track's top genre's votes another
    # genre needs to be written (Picard's "Minimal genre usage"), 0 to 100.
    music_genre_min_usage: int = Field(
        default=DEFAULT_GENRE_MIN_USAGE,
        sa_column=Column(Integer, nullable=False, server_default=str(DEFAULT_GENRE_MIN_USAGE)),
    )
    # Remove the job's /raw/<job_id>/ once an application of this session
    # settles DONE (see arm_backend.session_raw_cleanup).
    remove_raw_on_complete: bool = Field(default=True, sa_column=Column(Boolean, nullable=False, server_default="true"))
    created_by_user_id: str | None = Field(
        sa_column=Column(String, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    )
    created_at: datetime | None = Field(sa_column=created_at_column())
    updated_at: datetime | None = Field(sa_column=updated_at_column())
