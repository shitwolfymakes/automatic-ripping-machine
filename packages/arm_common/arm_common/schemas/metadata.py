from typing import Literal

from pydantic import BaseModel, Field

from arm_common.schemas.job_metadata import ExternalIds, GenreVote, IdentityFacts

MetadataProvider = Literal["omdb", "tmdb", "tvdb", "makemkv"]


class MetadataCandidate(BaseModel):
    title: str
    year: int | None = None
    kind: str
    poster_url: str | None = None
    provider_id: str | None = None
    release_type: str | None = None
    format: str | None = None
    country: str | None = None
    status: str | None = None
    track_count: int | None = None
    # Every id this result carries (tmdb with its kind, imdb, tvdb), so
    # applying it stores the identity that was picked.
    external_ids: ExternalIds | None = None
    # The source that produced this candidate (tmdb/omdb/tvmaze/tvdb), and
    # what it knows about the title.
    provider: str | None = None
    facts: IdentityFacts | None = None


class MetadataReleaseTrack(BaseModel):
    position: int | None = None
    title: str
    length_ms: int | None = None
    disc_number: int | None = None
    # The track's genres, most votes first: its recording's votes and the album's, counted together.
    genres: list[GenreVote] = Field(default_factory=list)


class MetadataReleaseDetail(BaseModel):
    release_id: str
    title: str
    artist: str | None = None
    year: int | None = None
    poster_url: str | None = None
    catalog_number: str | None = None
    barcode: str | None = None
    country: str | None = None
    format: str | None = None
    status: str | None = None
    disc_count: int | None = None
    track_count: int | None = None
    tracks: list[MetadataReleaseTrack] = Field(default_factory=list)
    # The release's genres, most votes first; applying the release stores them for the genre tag.
    genres: list[GenreVote] = Field(default_factory=list)


class MetadataSearchResponse(BaseModel):
    candidates: list[MetadataCandidate]
    detail: str | None = None
    # True when the provider can page and this page came back full.
    has_more: bool = False
