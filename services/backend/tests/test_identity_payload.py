"""A provider hit's typed ids land in the identity, with the TMDb id's kind,
so episode sources can find the show."""

from __future__ import annotations

from datetime import datetime, timezone

from arm_backend.metadata.base import MetadataResult
from arm_backend.metadata.identity_payload import metadata_with_identity
from arm_backend.metadata.poster import extract_poster_url
from arm_common.schemas import ExternalIds


def test_metadata_with_identity_stores_result_external_ids() -> None:
    ids = ExternalIds(tmdb="5084", tmdb_kind="tv", imdb="tt0071003", tvdb="77170")
    hit = MetadataResult(title="Kolchak", year=1974, kind="tv", payload={"id": 5084}, provider="tmdb", external_ids=ids)
    md = metadata_with_identity({}, hit, identified_at=datetime.now(timezone.utc))
    assert md["identity"]["external_ids"] == ids.model_dump(mode="json", exclude_none=True)


def test_metadata_with_identity_ignores_id_keys_in_the_payload() -> None:
    hit = MetadataResult(title="X", year=2000, kind="tv", payload={"id": 1, "imdb_id": "tt1"}, provider="tmdb")
    md = metadata_with_identity({}, hit, identified_at=datetime.now(timezone.utc))
    assert md["identity"]["external_ids"] == {}


def test_extract_poster_url_accepts_a_generic_poster_url() -> None:
    url = MetadataResult(title="X", year=None, kind="tv", payload={"poster_url": "https://img/x.jpg"})
    assert extract_poster_url(url) == "https://img/x.jpg"
    bad = MetadataResult(title="X", year=None, kind="tv", payload={"poster_url": "not a url"})
    assert extract_poster_url(bad) is None
    both = MetadataResult(
        title="X", year=None, kind="tv", payload={"poster_path": "/a.jpg", "poster_url": "https://img/x.jpg"}
    )
    poster = extract_poster_url(both)
    assert poster is not None and poster.endswith("/a.jpg")
