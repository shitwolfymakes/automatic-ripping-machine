from typing import Annotated, Literal, Union

from pydantic import BaseModel, Field

from arm_common.schemas.external_ids import ExternalIds
from arm_common.schemas.job_metadata import GenreVote
from arm_common.schemas.music_extension import MusicRecordExtension
from arm_common.schemas.video_extension import VideoRecordExtension


# How a provider setting is entered and shown.
ProviderSettingType = Literal["secret", "string", "bool", "int", "url", "datetime"]


class ProviderSettingField(BaseModel):
    """One field of a provider's settings (`ConfigView.provider_settings[<provider id>][<name>]`)."""

    name: str
    type: ProviderSettingType
    label: str
    # Shown but never changed by a config PATCH: state the provider writes itself.
    read_only: bool
    help: str | None
    # Where to get a key, for an API key field.
    signup_url: str | None
    # Its documentation: an https URL, or a page of the ARM docs site with an optional `#section`.
    doc_url: str | None
    # The disc kinds ("bluray", "uhd", "dvd") a switch that turns a disc database on applies to; None for any other
    # field.
    disc_kinds: list[str] | None


class ProviderView(BaseModel):
    """One metadata provider, as GET /api/metadata/providers lists it."""

    id: str
    label: str
    # The id key its own records use; None for a provider with no ids of its own.
    id_key: str | None = None
    # What the ids under `id_key` are called ("IMDb" for OMDb, which states IMDb ids); None without an id key.
    id_label: str | None = None
    # Further id keys its records state (such as the kind of work its id names).
    aux_id_keys: list[str]
    # The aux key telling which kind of work its id names, for a provider that numbers kinds separately.
    id_kind_key: str | None = None
    # The kinds of work it serves ("movie", "tv", "music").
    kinds: list[str]
    # What it does: search, episodes, fingerprints, disc_map, fills_ids, key_check.
    capabilities: list[str]
    # The field of its settings that holds the API key it needs; None for a keyless provider.
    requires_key: str | None = None
    # Its web page for a work: `{id}` is the work's id under `id_key`, `{kind}` the kind its `id_kind_key` names.
    detail_url_template: str | None = None
    # The pattern its ids match; None when they take any form.
    id_format: str | None = None
    # Its settings, in declaration order; empty for a provider with none.
    settings_fields: list[ProviderSettingField]


# The part of a record's extension a search result carries: one member per kind of media, told apart by `kind` (films
# and shows share "video"). To add a kind, write its view member (with its own `kind` literal) in that kind's module
# and add it to this union.
RecordViewExtension = Annotated[Union[VideoRecordExtension, MusicRecordExtension], Field(discriminator="kind")]


class ProviderRecordView(BaseModel):
    title: str
    year: int | None = None
    kind: str
    poster_url: str | None = None
    provider_id: str | None = None
    # Every id this result carries (tmdb with its kind, imdb, tvdb), so
    # applying it stores the identity that was picked.
    external_ids: ExternalIds | None = None
    # The source that produced this candidate (tmdb/omdb/tvmaze/tvdb).
    provider: str | None = None
    # The plot summary as plain text.
    overview: str | None = None
    # What the record adds for its kind of media (a film or show's facts, a music release's facts); None when the
    # record states none.
    extension: RecordViewExtension | None = None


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
    candidates: list[ProviderRecordView]
    detail: str | None = None
    # True when the provider can page and this page came back full.
    has_more: bool = False
