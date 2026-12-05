"""A provider hit's typed ids land in the identity, with the TMDb id's kind,
so episode sources can find the show."""

from __future__ import annotations

from datetime import datetime, timezone

from arm_backend.metadata.base import MetadataResult
from arm_backend.metadata.identity_payload import metadata_with_identity
from arm_common.schemas import ExternalIds, MusicMeta, MusicTrackMeta


def test_metadata_with_identity_stores_result_external_ids() -> None:
    ids = ExternalIds(tmdb="5084", tmdb_kind="tv", imdb="tt0071003", tvdb="77170")
    hit = MetadataResult(title="Kolchak", year=1974, kind="tv", payload={"id": 5084}, provider="tmdb", external_ids=ids)
    md = metadata_with_identity({}, hit, identified_at=datetime.now(timezone.utc))
    assert md["identity"]["external_ids"] == ids.model_dump(mode="json", exclude_none=True)


def test_metadata_with_identity_ignores_id_keys_in_the_payload() -> None:
    hit = MetadataResult(title="X", year=2000, kind="tv", payload={"id": 1, "imdb_id": "tt1"}, provider="tmdb")
    md = metadata_with_identity({}, hit, identified_at=datetime.now(timezone.utc))
    assert md["identity"]["external_ids"] == {}


def test_metadata_with_identity_stores_result_overview() -> None:
    hit = MetadataResult(
        title="X", year=2000, kind="tv", payload={"overview": "raw"}, provider="tvmaze", overview="typed"
    )
    md = metadata_with_identity({}, hit, identified_at=datetime.now(timezone.utc))
    assert md["identity"]["overview"] == "typed"


def test_metadata_with_identity_ignores_overview_keys_in_the_payload() -> None:
    hit = MetadataResult(title="X", year=2000, kind="movie", payload={"overview": "o", "Plot": "p"}, provider="tmdb")
    md = metadata_with_identity({}, hit, identified_at=datetime.now(timezone.utc))
    assert "overview" not in md["identity"]


def test_metadata_with_identity_files_the_typed_music_section() -> None:
    music = MusicMeta(artist="A", album="B", tracks=[MusicTrackMeta(title="T", position=1)])
    hit = MetadataResult(title="B", year=1999, kind="music", payload={"id": "mb"}, provider="musicbrainz", music=music)
    md = metadata_with_identity({}, hit, identified_at=datetime.now(timezone.utc))
    assert md["music"] == music.model_dump(mode="json", exclude_none=True)
    movie = MetadataResult(title="X", year=2000, kind="movie", payload={"id": 1}, provider="tmdb")
    assert "music" not in metadata_with_identity({}, movie, identified_at=datetime.now(timezone.utc))
