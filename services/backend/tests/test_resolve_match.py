"""POST /api/jobs/{id}/resolve with a `match` block."""
# ruff: noqa: F811

from __future__ import annotations

from fastapi.testclient import TestClient

from arm_backend.identify.resolve.operator import _match_record
from arm_common import JobStatus
from arm_common.schemas.job_metadata import IdentityFacts
from arm_common.schemas.jobs import ResolveMatch, ResolveRequest
from tests._fakes import FakeSession
from tests.test_jobs_router import (  # noqa: F401
    _PlacementRecorder,
    _auth,
    _claimed,
    _job,
    _make_app,
    _use_placement,
    signing_key,
)

_FACTS = {"genres": ["Horror"], "cast": ["Darren McGavin"], "episode_count": 20}


def _identified(ids: dict[str, str]) -> object:
    job = _job(status=JobStatus.IDENTIFIED, meta={"identity": {"provider": "tmdb", "external_ids": ids}})
    _claimed(job, poster_url="https://image.tmdb.org/old.jpg")
    job.poster_url_manual = "https://image.tmdb.org/manual-old.jpg"
    return job


def _post(signing_key: bytes, job: object, body: dict) -> tuple[dict, _PlacementRecorder, FakeSession]:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    db.rows["jobs"] = [job]
    runner = _PlacementRecorder()
    _use_placement(app, runner)
    with TestClient(app) as client:
        r = client.post(f"/api/jobs/{job.id}/resolve", json=body, headers=_auth(token))  # type: ignore[attr-defined]
    assert r.status_code == 200, r.text
    return r.json()["job"], runner, db


def _match_body(**match: object) -> dict:
    return {
        "title": "Kolchak: The Night Stalker",
        "year": 1974,
        "media_type": "tv",
        "external_ids": {"imdb": "tt0071003", "tmdb": None, "tmdb_kind": None, "tvdb": "77170", "tvmaze": "1"},
        "match": {
            "provider": "tvmaze",
            "poster_url": "https://static.tvmaze.com/k.jpg",
            "overview": "A reporter.",
            "facts": _FACTS,
            **match,
        },
    }


def test_match_replaces_ids_wholesale_and_clears_a_stale_tmdb(signing_key: bytes) -> None:
    job = _identified({"tmdb": "999", "tmdb_kind": "tv", "imdb": "tt9", "musicbrainz_release": "mb1"})
    out, runner, _ = _post(signing_key, job, _match_body())
    ids = out["metadata_json"]["identity"]["external_ids"]
    assert ids["imdb"] == "tt0071003" and ids["tvdb"] == "77170" and ids["tvmaze"] == "1"
    assert ids.get("tmdb") is None and ids.get("tmdb_kind") is None
    assert ids["musicbrainz_release"] == "mb1"  # not a show id; kept
    assert runner.scheduled == [job.id]


def test_match_records_provider_overview_facts_and_time(signing_key: bytes) -> None:
    out, _, _ = _post(signing_key, _identified({"tmdb": "999"}), _match_body())
    identity = out["metadata_json"]["identity"]
    assert identity["provider"] == "tvmaze"
    assert identity["overview"] == identity["facts"]["overview"] == "A reporter."
    assert identity["facts"]["cast"] == ["Darren McGavin"] and identity["facts"]["episode_count"] == 20
    assert identity["facts_fetched_at"] and identity["identified_at"]


def test_match_poster_goes_to_poster_url_and_clears_manual(signing_key: bytes) -> None:
    out, _, _ = _post(signing_key, _identified({"tmdb": "999"}), _match_body())
    assert out["poster_url"] == "https://static.tvmaze.com/k.jpg"
    assert out["poster_url_manual"] is None


def test_match_with_edited_poster_saves_it_as_manual(signing_key: bytes) -> None:
    out, _, _ = _post(
        signing_key,
        _identified({"tmdb": "999"}),
        _match_body(poster_is_manual=True, poster_url_manual="https://x.example/p.jpg"),
    )
    assert out["poster_url_manual"] == "https://x.example/p.jpg"
    # The candidate's own poster still replaces the old show's automatic one.
    assert out["poster_url"] == "https://static.tvmaze.com/k.jpg"


def test_match_with_cleared_poster_falls_back_to_the_new_shows(signing_key: bytes) -> None:
    out, _, _ = _post(signing_key, _identified({"tmdb": "999"}), _match_body(poster_is_manual=True))
    assert out["poster_url_manual"] is None
    assert out["poster_url"] == "https://static.tvmaze.com/k.jpg"


def test_same_show_match_without_a_poster_keeps_both_posters(signing_key: bytes) -> None:
    out, _, _ = _post(signing_key, _identified({"imdb": "tt0071003"}), _match_body(poster_url=None))
    assert out["poster_url"] == "https://image.tmdb.org/old.jpg"
    assert out["poster_url_manual"] == "https://image.tmdb.org/manual-old.jpg"


def test_new_show_match_without_a_poster_drops_only_the_old_automatic_one(signing_key: bytes) -> None:
    out, _, _ = _post(signing_key, _identified({"tmdb": "999"}), _match_body(poster_url=None))
    assert out["poster_url"] is None
    assert out["poster_url_manual"] == "https://image.tmdb.org/manual-old.jpg"


def test_match_without_facts_leaves_snapshot_empty(signing_key: bytes) -> None:
    out, _, _ = _post(signing_key, _identified({}), _match_body(facts=None))
    identity = out["metadata_json"]["identity"]
    assert identity.get("facts") is None and identity.get("facts_fetched_at") is None


def test_match_show_change_forgets_episode_show_ids(signing_key: bytes, monkeypatch) -> None:
    from arm_backend.identify.resolve import operator as operator_mod

    forgotten: list[str] = []
    monkeypatch.setattr(operator_mod, "forget_show_ids", lambda job: forgotten.append(job.id))
    job = _identified({"tmdb": "999", "tmdb_kind": "tv"})
    _post(signing_key, job, _match_body())
    assert forgotten == [job.id]


def test_same_show_match_does_not_forget_episode_ids(signing_key: bytes, monkeypatch) -> None:
    from arm_backend.identify.resolve import operator as operator_mod

    forgotten: list[str] = []
    monkeypatch.setattr(operator_mod, "forget_show_ids", lambda job: forgotten.append(job.id))
    job = _identified({"imdb": "tt0071003", "tvdb": "77170", "tvmaze": "1"})
    _post(signing_key, job, _match_body())
    assert forgotten == []


def test_match_on_a_job_with_no_identity(signing_key: bytes) -> None:
    job = _job(status=JobStatus.AWAITING_REVIEW, meta={})
    out, _, _ = _post(signing_key, job, _match_body())
    assert out["metadata_json"]["identity"]["external_ids"]["tvmaze"] == "1"


def test_resolve_without_match_still_merges(signing_key: bytes) -> None:
    job = _identified({"tmdb": "999", "tmdb_kind": "tv"})
    out, _, _ = _post(signing_key, job, {"title": "X", "external_ids": {"tvdb": "5"}})
    ids = out["metadata_json"]["identity"]["external_ids"]
    assert ids["tmdb"] == "999" and ids["tvdb"] == "5"
    assert out["metadata_json"]["identity"]["provider"] == "tmdb"
    assert out["poster_url_manual"] == "https://image.tmdb.org/manual-old.jpg"


def test_same_show_from_a_provider_lacking_ids_keeps_them(signing_key: bytes, monkeypatch) -> None:
    """Re-picking the show from TMDb (no TVmaze id) or OMDb (IMDb only) is
    not a show change: the ids that provider lacks are kept."""
    from arm_backend.identify.resolve import operator as operator_mod

    forgotten: list[str] = []
    monkeypatch.setattr(operator_mod, "forget_show_ids", lambda job: forgotten.append(job.id))
    job = _identified({"imdb": "tt0071003", "tvdb": "77170", "tvmaze": "1"})
    body = _match_body(provider="tmdb")
    body["external_ids"] = {"imdb": "tt0071003", "tmdb": "55", "tmdb_kind": "tv", "tvdb": None, "tvmaze": None}
    out, runner, _ = _post(signing_key, job, body)
    ids = out["metadata_json"]["identity"]["external_ids"]
    shown = {k: ids[k] for k in ("imdb", "tmdb", "tmdb_kind", "tvdb", "tvmaze")}
    assert shown == {"imdb": "tt0071003", "tmdb": "55", "tmdb_kind": "tv", "tvdb": "77170", "tvmaze": "1"}
    assert out["metadata_json"]["identity"]["provider"] == "tmdb"
    assert forgotten == []


def test_match_with_a_conflicting_id_is_a_show_change(signing_key: bytes, monkeypatch) -> None:
    """One agreeing id does not make it the same show when another disagrees."""
    from arm_backend.identify.resolve import operator as operator_mod

    forgotten: list[str] = []
    monkeypatch.setattr(operator_mod, "forget_show_ids", lambda job: forgotten.append(job.id))
    job = _identified({"imdb": "tt0071003", "tvmaze": "2", "tmdb": "999"})
    out, _, _ = _post(signing_key, job, _match_body())
    ids = out["metadata_json"]["identity"]["external_ids"]
    assert ids["tvmaze"] == "1" and ids.get("tmdb") is None
    assert forgotten == [job.id]


def test_a_music_resolve_keeps_no_film_facts() -> None:
    match = ResolveMatch(provider="musicbrainz", overview="An album.", facts=IdentityFacts(genres=["Rock"]))
    req = ResolveRequest(title="Album", year=2005, media_type="music", match=match)
    record = _match_record(req, match, {})
    assert record.kind == "music" and record.extension is None and record.overview == "An album."
    tv = _match_record(req.model_copy(update={"media_type": "tv"}), match, {})
    assert tv.extension is not None and tv.extension.kind == "video"
