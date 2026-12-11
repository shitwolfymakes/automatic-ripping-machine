"""The music member of a provider record's extension (`MusicExtension`) and of its search-result view
(`MusicRecordExtension`), with the release facts both carry."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from arm_common.schemas.identify import ReportTocCandidate
from arm_common.schemas.job_metadata import MusicMeta


class MusicRelease(BaseModel):
    """The release facts a music candidate shows, each None when the provider did not send a value of the right
    type."""

    model_config = ConfigDict(frozen=True)

    release_type: str | None = None
    format: str | None = None
    country: str | None = None
    status: str | None = None
    track_count: int | None = None
    disc_count: int | None = None
    catalog_number: str | None = None
    barcode: str | None = None


class MusicExtension(BaseModel):
    """What a music release adds to a provider record: its release facts, artist and tracks, the disc of the
    release the looked-up disc is, and the other releases that fit the disc's track layout."""

    kind: Literal["music"]
    release: MusicRelease = Field(default_factory=MusicRelease)
    music: MusicMeta | None = None
    disc_number: int | None = None
    toc_candidates: list[ReportTocCandidate] = Field(default_factory=list)


class MusicRecordExtension(BaseModel):
    """What a music search result shows of its release: the release facts only."""

    kind: Literal["music"]
    release: MusicRelease
