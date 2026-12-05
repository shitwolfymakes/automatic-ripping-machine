from datetime import datetime, timezone

from arm_backend.identity.apply import apply_identity_result, suggest_identity, suggestion_to_result
from arm_backend.metadata.base import MetadataResult
from arm_common import Job
from arm_common.enums import DiscType, JobStatus, MediaType
from arm_common.schemas import ExternalIds, MusicMeta, MusicTrackMeta, TocCandidate
from arm_common.schemas.job_metadata import flag_is_set, identity_suggestion_of

_NOW = datetime(2026, 10, 15, 10, tzinfo=timezone.utc)


def _job() -> Job:
    return Job(
        id="job_1", drive_id="drv_x", disc_type=DiscType.DVD, status=JobStatus.CREATED, metadata_json={"flags": {}}
    )


def _iron_man() -> MetadataResult:
    return MetadataResult(
        title="Iron Man",
        year=2008,
        kind="movie",
        payload={"id": 1726, "poster_path": "/abc.jpg", "overview": "Tony."},
        provider="tmdb",
        poster_url="https://image.tmdb.org/t/p/w500/abc.jpg",
        external_ids=ExternalIds(tmdb="1726", tmdb_kind="movie"),
        overview="Tony.",
    )


def test_apply_identity_result_sets_the_job_fields_and_identity_section() -> None:
    job = _job()
    apply_identity_result(job, _iron_man(), now=_NOW)
    assert (job.title, job.year, job.media_type) == ("Iron Man", 2008, MediaType.MOVIE)
    assert job.poster_url == "https://image.tmdb.org/t/p/w500/abc.jpg"
    assert job.metadata_json["identity"]["provider"] == "tmdb"
    assert job.metadata_json["identity"]["external_ids"]["tmdb"] == "1726"
    assert job.metadata_json["provider_raw"]["tmdb"]["id"] == 1726


def test_apply_identity_result_music_disc_number() -> None:
    job = _job()
    result = MetadataResult(title="Album", year=1999, kind="music", provider="musicbrainz", disc_number=2)
    apply_identity_result(job, result, now=_NOW)
    assert job.disc_number == 2
    job2 = _job()
    job2.disc_number = 1
    apply_identity_result(job2, result, now=_NOW)
    assert job2.disc_number == 1  # an existing disc number is kept
    job3 = _job()
    apply_identity_result(job3, MetadataResult(title="A", year=None, kind="music"), now=_NOW)
    assert job3.disc_number is None  # a result without a disc number leaves it unset


def test_suggest_identity_stores_the_hit_and_flags_unidentified() -> None:
    md = suggest_identity({"scan_result": {"x": 1}}, _iron_man(), now=_NOW)
    s = identity_suggestion_of(md)
    assert s is not None
    assert (s.provider, s.title, s.year, s.kind) == ("tmdb", "Iron Man", 2008, "movie")
    assert s.poster_url == "https://image.tmdb.org/t/p/w500/abc.jpg"
    assert s.external_ids.tmdb == "1726" and s.external_ids.tmdb_kind == "movie"
    assert s.overview == "Tony." and s.payload["id"] == 1726 and s.suggested_at == _NOW
    assert flag_is_set(md, "unidentified")
    assert md["scan_result"] == {"x": 1}
    assert "identity" not in md  # nothing applied


def test_suggestion_round_trips_to_a_result() -> None:
    ids = ExternalIds(tvmaze="123", imdb="tt0411008", tvdb="73739")
    result = MetadataResult(
        title="Lost", year=2004, kind="tv", payload={"id": 123, "name": "Lost"}, provider="tvmaze", external_ids=ids
    )
    s = identity_suggestion_of(suggest_identity(None, result, now=_NOW))
    assert s is not None
    back = suggestion_to_result(s)
    assert (back.title, back.year, back.kind, back.provider) == ("Lost", 2004, "tv", "tvmaze")
    assert back.payload == {"id": 123, "name": "Lost"}
    assert back.external_ids == ids


def test_suggestion_round_trip_keeps_poster_url() -> None:
    s = identity_suggestion_of(suggest_identity(None, _iron_man(), now=_NOW))
    assert s is not None
    assert suggestion_to_result(s).poster_url == "https://image.tmdb.org/t/p/w500/abc.jpg"


def test_a_result_without_a_poster_url_applies_none_whatever_its_payload_holds() -> None:
    job = _job()
    job.poster_url = "https://old/x.jpg"
    result = MetadataResult(title="X", year=None, kind="movie", payload={"poster_path": "/abc.jpg"}, provider="tmdb")
    apply_identity_result(job, result, now=_NOW)
    assert job.poster_url is None


def test_suggestion_round_trip_keeps_overview() -> None:
    result = MetadataResult(title="X", year=None, kind="tv", payload={}, provider="tvmaze", overview="About.")
    s = identity_suggestion_of(suggest_identity(None, result, now=_NOW))
    assert s is not None and s.overview == "About."
    assert suggestion_to_result(s).overview == "About."


def test_suggestion_carries_music_and_disc_number_both_ways() -> None:
    music = MusicMeta(artist="A", album="B", tracks=[MusicTrackMeta(title="T", position=1, disc_number=2)])
    result = MetadataResult(title="B", year=1999, kind="music", provider="musicbrainz", music=music, disc_number=2)
    md = suggest_identity({}, result, now=_NOW)
    s = identity_suggestion_of(md)
    assert s is not None and s.music == music and s.disc_number == 2
    back = suggestion_to_result(s)
    assert back.music == music and back.disc_number == 2


def test_suggestion_saved_before_typed_music_restores_without_music_or_disc_number() -> None:
    held = {
        "provider": "musicbrainz",
        "title": "B",
        "kind": "music",
        "payload": {"artist": "A", "disc": 2},
        "suggested_at": _NOW.isoformat(),
    }
    s = identity_suggestion_of({"identity_suggestion": held})
    assert s is not None
    back = suggestion_to_result(s)
    assert back.music is None and back.disc_number is None
    job = _job()
    apply_identity_result(job, back, now=_NOW)
    assert job.disc_number is None and "music" not in job.metadata_json


def test_suggestion_carries_toc_candidates_both_ways() -> None:
    cands = [TocCandidate(id="a", title="Album", date="1999", artist="X"), TocCandidate(id="b")]
    result = MetadataResult(title="Album", year=1999, kind="music", provider="musicbrainz", toc_candidates=cands)
    s = identity_suggestion_of(suggest_identity({}, result, now=_NOW))
    assert s is not None
    assert s.toc_candidates == cands
    assert suggestion_to_result(s).toc_candidates == cands
