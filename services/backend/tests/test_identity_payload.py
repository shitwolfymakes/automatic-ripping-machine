"""A provider hit's typed ids land in the identity, with the TMDb id's kind,
so episode sources can find the show."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from arm_backend.metadata.base import ProviderRecord, ProviderRef
from arm_backend.metadata.identity_payload import metadata_with_identity
from arm_common.schemas import IdentityFacts, MusicMeta, MusicTrackMeta
from arm_common.schemas.music_extension import MusicExtension
from arm_common.schemas.video_extension import VideoExtension


def test_metadata_with_identity_stores_result_external_ids() -> None:
    ids = {"tmdb": "5084", "tmdb_kind": "tv", "imdb": "tt0071003", "tvdb": "77170"}
    hit = ProviderRecord(
        title="Kolchak", year=1974, kind="tv", ids=ids, ref=ProviderRef(raw={"id": 5084}, provider="tmdb")
    )
    md = metadata_with_identity({}, hit, identified_at=datetime.now(timezone.utc))
    assert md["identity"]["external_ids"] == ids


def test_metadata_with_identity_ignores_id_keys_in_the_payload() -> None:
    hit = ProviderRecord(
        title="X", year=2000, kind="tv", ref=ProviderRef(raw={"id": 1, "imdb_id": "tt1"}, provider="tmdb")
    )
    md = metadata_with_identity({}, hit, identified_at=datetime.now(timezone.utc))
    assert md["identity"]["external_ids"] == {}


def test_metadata_with_identity_stores_result_overview() -> None:
    hit = ProviderRecord(
        title="X", year=2000, kind="tv", overview="typed", ref=ProviderRef(raw={"overview": "raw"}, provider="tvmaze")
    )
    md = metadata_with_identity({}, hit, identified_at=datetime.now(timezone.utc))
    assert md["identity"]["overview"] == "typed"


def test_metadata_with_identity_ignores_overview_keys_in_the_payload() -> None:
    hit = ProviderRecord(
        title="X", year=2000, kind="movie", ref=ProviderRef(raw={"overview": "o", "Plot": "p"}, provider="tmdb")
    )
    md = metadata_with_identity({}, hit, identified_at=datetime.now(timezone.utc))
    assert "overview" not in md["identity"]


def test_metadata_with_identity_files_the_typed_music_section() -> None:
    music = MusicMeta(artist="A", album="B", tracks=[MusicTrackMeta(title="T", position=1)])
    hit = ProviderRecord(
        title="B",
        year=1999,
        kind="music",
        ref=ProviderRef(raw={"id": "mb"}, provider="musicbrainz"),
        extension=MusicExtension(kind="music", music=music),
    )
    md = metadata_with_identity({}, hit, identified_at=datetime.now(timezone.utc))
    assert md["music"] == music.model_dump(mode="json", exclude_none=True)
    movie = ProviderRecord(title="X", year=2000, kind="movie", ref=ProviderRef(raw={"id": 1}, provider="tmdb"))
    assert "music" not in metadata_with_identity({}, movie, identified_at=datetime.now(timezone.utc))


def test_metadata_with_identity_snapshots_the_facts() -> None:
    now = datetime.now(timezone.utc)
    facts = IdentityFacts(end_year=1975, genres=["Horror"])
    hit = ProviderRecord(
        title="K",
        year=1974,
        kind="tv",
        ref=ProviderRef(raw={}, provider="tmdb"),
        extension=VideoExtension(kind="video", facts=facts),
    )
    identity = metadata_with_identity({}, hit, identified_at=now)["identity"]
    assert identity["facts"] == {"end_year": 1975, "genres": ["Horror"], "creators": [], "cast": []}
    assert identity["facts_fetched_at"] == now.isoformat().replace("+00:00", "Z")
    bare = ProviderRecord(title="X", year=2000, kind="movie", ref=ProviderRef(raw={}, provider="tmdb"))
    assert "facts" not in metadata_with_identity({}, bare, identified_at=now)["identity"]


@pytest.mark.parametrize(
    ("kind", "extension"),
    [
        ("music", VideoExtension(kind="video")),
        ("movie", MusicExtension(kind="music")),
        ("tv", MusicExtension(kind="music")),
    ],
)
def test_a_record_rejects_an_extension_of_another_kind_of_media(kind: str, extension: object) -> None:
    with pytest.raises(ValueError, match="cannot carry"):
        ProviderRecord(title="X", year=None, kind=kind, extension=extension)  # type: ignore[arg-type]


def test_a_record_takes_the_extension_of_its_kind_of_media() -> None:
    assert ProviderRecord(title="X", year=None, kind="tv", extension=VideoExtension(kind="video")).extension
    assert ProviderRecord(title="X", year=None, kind="music", extension=MusicExtension(kind="music")).extension
