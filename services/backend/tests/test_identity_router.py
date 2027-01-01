"""Identity, match, pin and episode-browse endpoints happy paths for all four routes,
the preview/apply(+pin) split, 404/409/502, and the reader-write gate."""

from __future__ import annotations

import asyncio
import copy
import secrets
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import pytest
from arm_backend.db import get_session
from arm_backend.external_http import LookupError, LookupMiss
from arm_backend.identify.orchestrator import IdentifySettler
from arm_backend.identify.place.context import build_context, job_facts
from arm_backend.identify.resolve.precedence import ID_FILL_SOURCE
from arm_backend.identify.resolve.claims import claims_of, record_manual_job
from arm_backend.identify.resolve.fields import IDENTITY_JOB_FIELDS
from arm_backend.identity.episodes.model import Episode
from arm_backend.jwt_utils import issue_access_token
from arm_backend.metadata.base import ProviderRecord
from arm_backend.output_preview import session_outputs
from arm_backend.routers import identity as identity_router
from arm_backend.seeders import RIP_PRESETS
from arm_common import (
    Config,
    DiscType,
    Job,
    JobStatus,
    RipPreset,
    Session,
    SessionApplication,
    SessionApplicationStatus,
    Track,
    TrackKind,
    TrackRole,
    User,
)
from arm_common.enums import MediaType
from arm_common.models.user import GUEST_ROLE
from arm_common.schemas import ExternalIds
from fastapi import FastAPI
from fastapi.encoders import jsonable_encoder
from fastapi.testclient import TestClient
from tests._fakes import FakeSession
from tests._identify_app import FakeWork, install
from tests._identify_world import make_config, scan
from tests.test_ripper_router import _drive

# The keyed episode providers' keys, so every provider is usable unless a test takes its key away.
_KEYS = {"tmdb": {"api_key": "tk"}, "tvdb": {"api_key": "vk"}}
CFG = Config(id=1, provider_settings=_KEYS)

# A season whose runtimes are distinct enough that a 4-title disc fits one place only.
DISTINCT = [1320, 2580, 1500, 2880, 1800, 2220, 3060, 1980, 2400, 1680]
# The disc: E3-E6 of DISTINCT.
DISC = [1500, 2880, 1800, 2220]

JOB_ID = "job_01JZXR7K3M5Q8N4VWA00000001"

_REPORT: dict[str, Any] = {
    "decision": "accept",
    "identified_at": "2026-12-10T10:00:00Z",
    "placements": [{"method": "disc_map", "round": "scan", "status": "ok", "tracks_placed": 2}],
}


def _season(number: int, runtimes: list[int]) -> list[Episode]:
    return [Episode(season=number, number=i, name=f"Name {i}", runtime_s=rt) for i, rt in enumerate(runtimes, start=1)]


class FakeHttp:
    def __init__(self, backing_off: bool = False) -> None:
        self._backing_off = backing_off

    def backing_off(self) -> bool:
        return self._backing_off

    def backing_off_detail(self) -> str:
        return "svc backing off, next try in 5 s"


class FakeProvider:
    """In-memory `EpisodeSource` (the episode providers placement uses)."""

    def __init__(
        self,
        provider_id: str = "tmdb",
        *,
        seasons: dict[int, list[Episode]] | None = None,
        show_id: str | None = "100",
        error: Exception | None = None,
        backing_off: bool = False,
        resolve_error: Exception | None = None,
    ) -> None:
        self.provider_id = provider_id
        self.http = FakeHttp(backing_off)
        self._seasons = seasons or {}
        self._show_id = show_id
        self.error = error
        self._resolve_error = resolve_error
        self.calls: list[str] = []

    async def resolve_show_id(self, ids: ExternalIds) -> str | None:
        self.calls.append("resolve_show_id")
        if self._resolve_error is not None:
            raise self._resolve_error
        return self._show_id

    async def seasons(self, show_id: str) -> list[int]:
        self.calls.append("seasons")
        return sorted(self._seasons)

    async def season(self, show_id: str, number: int) -> list[Episode]:
        if self.error is not None:
            raise self.error
        if number not in self._seasons:
            raise LookupMiss(f"no season {number}")
        return self._seasons[number]


class _Hub:
    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []

    async def emit(
        self,
        topic: str,
        event_type: str,
        payload: dict[str, Any],
        *,
        persist: bool = True,
        job_id: str | None = None,
        track_id: str | None = None,
        session: Any = None,
    ) -> None:
        self.events.append({"topic": topic, "event_type": event_type, "payload": payload})


class _FakePlacement:
    """Duck-typed `PlacementRunner` double: its shared episode providers and the invalidate/release hold."""

    def __init__(self, providers: list[Any]) -> None:
        self._providers = providers
        self.provider_calls: list[Config] = []
        self.invalidate_calls: list[str] = []
        self.release_calls: list[str] = []
        self.release_reruns: list[bool] = []
        self.scheduled: list[str] = []

    def providers(self, cfg: Config) -> dict[str, Any]:
        self.provider_calls.append(cfg)
        return {p.provider_id: p for p in self._providers}

    def invalidate(self, job_id: str) -> None:
        self.invalidate_calls.append(job_id)

    def schedule(self, job_id: str, *, reason: str) -> None:
        self.scheduled.append(job_id)

    def release(self, job_id: str, rerun: bool = True) -> None:
        # Every invalidate is released, after the router's commit.
        assert job_id in self.invalidate_calls
        self.release_calls.append(job_id)
        self.release_reruns.append(rerun)


@pytest.fixture
def signing_key() -> bytes:
    return secrets.token_bytes(32)


def _make_app(
    signing_key: bytes,
    db: FakeSession,
    *,
    hub: _Hub | None = None,
    placement: _FakePlacement | None | Any = "__default__",
    work: FakeWork | None = None,
) -> tuple[FastAPI, str, str]:
    app = FastAPI()
    app.state.signing_key = signing_key
    app.state.ws_hub = hub or _Hub()
    runner = None if placement == "__default__" else placement
    install(app, placement=runner, work=work)
    app.state.placement = runner
    app.include_router(identity_router.router)

    async def _override_session() -> FakeSession:
        return db

    app.dependency_overrides[get_session] = _override_session
    db.rows.setdefault("users", []).extend(
        [
            User(id="usr_admin", username="admin", password_hash="x", password_must_change=False),
            User(id="usr_guest", username="guest", password_hash="x", password_must_change=False, role=GUEST_ROLE),
        ]
    )
    admin_token, _ = issue_access_token("usr_admin", "admin", signing_key)
    guest_token, _ = issue_access_token("usr_guest", "guest", signing_key)
    return app, admin_token, guest_token


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _job(
    job_id: str = JOB_ID,
    *,
    season: int | None = 1,
    media_type: MediaType | None = MediaType.TV,
    meta: dict[str, Any] | None = None,
) -> Job:
    """A job whose title, kind and season come from its disc text, as identify stores them (claim and
    provenance)."""
    hint = {"title": "Show", "media_type": media_type, "season": season}
    claimed = {k: v for k, v in hint.items() if v is not None}
    metadata = copy.deepcopy(meta) if meta is not None else {"identity": {"external_ids": {"imdb": "tt1"}}}
    claims = metadata.setdefault("identity_claims", {})
    claims["sources"] = {"hint:volume_label": {"status": "ok", "job": claimed}, **claims.get("sources", {})}
    return Job(
        id=job_id,
        drive_id="d",
        disc_type=DiscType.DVD,
        status=JobStatus.IDENTIFIED,
        title="Show",
        media_type=media_type,
        season=season,
        metadata_json=metadata,
        identity_provenance=dict.fromkeys(claimed, "hint:volume_label"),
    )


def _track(job_id: str, index: int, seconds: int | None, **kw: Any) -> Track:
    return Track(
        id=f"{job_id}_trk_{index}",
        job_id=job_id,
        kind=kw.pop("kind", TrackKind.VIDEO_TITLE),
        index=index,
        source_ref=str(index),
        duration_seconds=seconds,
        **kw,
    )


def _db(*jobs: Job, tracks: list[Track] | None = None, cfg: Config = CFG) -> FakeSession:
    db = FakeSession()
    db.rows["jobs"] = list(jobs)
    db.rows["tracks"] = tracks if tracks is not None else []
    db.rows["config"] = [cfg]
    return db


# --- GET /identity -----------------------------------------------------------


def test_get_identity_happy_path(signing_key: bytes) -> None:
    job = _job(
        meta={
            "identity": {"external_ids": {"imdb": "tt1"}},
            "identity_claims": {
                "sources": {
                    "episodes_tmdb": {
                        "status": "ok",
                        "suggestion": True,
                        "tracks": {"1": {"season": 1, "episode": 3}},
                    }
                },
                "pin": {"episode": "episodes_tmdb"},
            },
        }
    )
    tracks = [_track(job.id, i, s) for i, s in enumerate(DISC)]
    db = _db(job, tracks=tracks)
    app, admin_token, _ = _make_app(signing_key, db, placement=None)
    with TestClient(app) as client:
        r = client.get(f"/api/jobs/{JOB_ID}/identity", headers=_auth(admin_token))
    assert r.status_code == 200
    body = r.json()
    assert body["pin"] == {"episode": "episodes_tmdb"}
    assert body["sources"]["episodes_tmdb"]["suggestion"] is True
    track_1 = next(t for t in body["tracks"] if t["source_ref"] == "1")
    assert track_1["proposals"]["episodes_tmdb"]["episode"] == 3


def test_get_identity_lists_the_resolvers_placement_conflicts(signing_key: bytes) -> None:
    """A track the disc-scan and after-rip placements place differently is listed with both sources, as the
    resolver names them; tracks they agree on are not."""
    scan = "placement:episode_runtime:tmdb"
    post = "placement:episode_runtime:tvmaze"
    job = _job(
        meta={
            "identity_claims": {
                "sources": {
                    scan: {"round": "scan", "margin": 1.1, "tracks": {"1": {"episode": 1}, "2": {"episode": 2}}},
                    post: {"round": "post_rip", "margin": 1.0, "tracks": {"1": {"episode": 1}, "2": {"episode": 3}}},
                },
            },
        }
    )
    app, admin_token, _ = _make_app(signing_key, _db(job), placement=None)
    with TestClient(app) as client:
        r = client.get(f"/api/jobs/{JOB_ID}/identity", headers=_auth(admin_token))
    assert r.status_code == 200
    assert r.json()["conflicts"] == [{"track_ref": "2", "scan_source": scan, "post_rip_source": post}]


def test_get_identity_states_why_an_episode_source_cannot_run(signing_key: bytes) -> None:
    """Each episode source carries its provider's live usable check (switched off, no key) as `unusable_reason`;
    a usable provider and any other source carry none."""
    tvdb, tmdb, tvmaze = (f"placement:episode_runtime:{p}" for p in ("tvdb", "tmdb", "tvmaze"))
    skipped = {"status": "skipped", "detail": "no tvdb key configured"}
    sources = {tvdb: skipped, tmdb: {"status": "ok"}, tvmaze: {"status": "ok"}, "manual": {"status": "ok"}}
    job = _job(meta={"identity_claims": {"sources": sources}})
    cfg = Config(id=1, provider_settings={"tmdb": {"api_key": "tk"}, "tvmaze": {}})
    app, admin_token, _ = _make_app(signing_key, _db(job, cfg=cfg), placement=None)
    with TestClient(app) as client:
        body = client.get(f"/api/jobs/{JOB_ID}/identity", headers=_auth(admin_token)).json()
    reasons = {sid: s["unusable_reason"] for sid, s in body["sources"].items()}
    assert {sid: reasons[sid] for sid in sources} == {
        tvdb: "no tvdb key configured",
        tmdb: None,
        tvmaze: None,
        "manual": None,
    }


def test_get_identity_has_no_conflicts_without_two_rounds(signing_key: bytes) -> None:
    app, admin_token, _ = _make_app(signing_key, _db(_job()), placement=None)
    with TestClient(app) as client:
        r = client.get(f"/api/jobs/{JOB_ID}/identity", headers=_auth(admin_token))
    assert r.json()["conflicts"] == []


def test_get_identity_unknown_job_404(signing_key: bytes) -> None:
    db = _db()
    app, admin_token, _ = _make_app(signing_key, db, placement=None)
    with TestClient(app) as client:
        r = client.get(f"/api/jobs/{JOB_ID}/identity", headers=_auth(admin_token))
    assert r.status_code == 404


def test_identity_view_fields_provenance(signing_key: bytes) -> None:
    job = _job(meta={"identity": {"external_ids": {"imdb": "tt1"}}, "identify_report": _REPORT})
    job.identity_provenance = {"title": "manual", "season": "hint:volume_label"}
    db = _db(job)
    app, admin_token, _ = _make_app(signing_key, db, placement=None)
    with TestClient(app) as client:
        body = client.get(f"/api/jobs/{JOB_ID}/identity", headers=_auth(admin_token)).json()
    assert set(body["fields"]) == set(IDENTITY_JOB_FIELDS)
    assert body["fields"]["title"] == {"value": "Show", "source": "manual"}
    assert body["fields"]["season"] == {"value": 1, "source": "hint:volume_label"}
    assert body["fields"]["external_ids"] == {"value": {"imdb": "tt1"}, "source": None}
    assert body["fields"]["year"] == {"value": None, "source": None}
    assert body["report"]["decision"] == "accept"
    assert [p["method"] for p in body["placements"]] == ["disc_map"]


def test_identity_view_without_a_report(signing_key: bytes) -> None:
    db = _db(_job())
    app, admin_token, _ = _make_app(signing_key, db, placement=None)
    with TestClient(app) as client:
        body = client.get(f"/api/jobs/{JOB_ID}/identity", headers=_auth(admin_token)).json()
    assert body["report"] is None and body["placements"] == []


# --- POST /identity/reidentify -------------------------------------------------


def _reidentify_job(**kw: Any) -> Job:
    job = _job(
        media_type=MediaType.MOVIE, season=None, meta={"scan_result": scan("movie_1917").model_dump(mode="json")}
    )
    job.status = kw.get("status", JobStatus.IDENTIFIED)
    return job


def _reidentify_app(signing_key: bytes, job: Job) -> tuple[FastAPI, FakeSession, str, str]:
    db = _db(job, cfg=make_config())
    db.rows["drives"] = [_drive()]
    db.rows["rip_presets"] = [RipPreset(**row, is_builtin=True) for row in RIP_PRESETS]
    app, admin_token, guest_token = _make_app(
        signing_key, db, placement=None, work=FakeWork(ProviderRecord(title="1917", year=2019, kind="movie"))
    )
    return app, db, admin_token, guest_token


def test_reidentify_route_keeps_manual(signing_key: bytes) -> None:
    job = _reidentify_job()
    record_manual_job(job, {"title": "Nineteen Seventeen"})
    app, _db_, admin_token, _ = _reidentify_app(signing_key, job)
    with TestClient(app) as client:
        r = client.post(f"/api/jobs/{JOB_ID}/identity/reidentify", json={}, headers=_auth(admin_token))
    assert r.status_code == 200
    body = r.json()
    assert body["fields"]["title"] == {"value": "Nineteen Seventeen", "source": "manual"}
    assert body["fields"]["year"]["value"] == 2019
    assert body["report"]["decision"] == "accept"


def test_reidentify_route_discard_manual(signing_key: bytes) -> None:
    job = _reidentify_job()
    record_manual_job(job, {"title": "Nineteen Seventeen"})
    app, _db_, admin_token, _ = _reidentify_app(signing_key, job)
    with TestClient(app) as client:
        r = client.post(
            f"/api/jobs/{JOB_ID}/identity/reidentify", json={"discard_manual": True}, headers=_auth(admin_token)
        )
    assert r.status_code == 200
    assert r.json()["fields"]["title"]["value"] == "1917"
    assert "manual" not in claims_of(job).sources


def test_reidentify_announces_the_identity_once(signing_key: bytes) -> None:
    job = _reidentify_job()
    hub = _Hub()
    db = _db(job, cfg=make_config())
    db.rows["drives"] = [_drive()]
    db.rows["rip_presets"] = [RipPreset(**row, is_builtin=True) for row in RIP_PRESETS]
    app, admin_token, _ = _make_app(
        signing_key,
        db,
        hub=hub,
        placement=None,
        work=FakeWork(ProviderRecord(title="1917", year=2019, kind="movie")),
    )
    with TestClient(app) as client:
        r = client.post(f"/api/jobs/{JOB_ID}/identity/reidentify", json={}, headers=_auth(admin_token))
    assert r.status_code == 200
    assert [e["event_type"] for e in hub.events].count("job.identity_updated") == 1


def test_reidentify_409_while_ripping(signing_key: bytes) -> None:
    job = _reidentify_job(status=JobStatus.RIPPING)
    app, _db_, admin_token, _ = _reidentify_app(signing_key, job)
    with TestClient(app) as client:
        r = client.post(f"/api/jobs/{JOB_ID}/identity/reidentify", json={}, headers=_auth(admin_token))
    assert r.status_code == 409
    assert job.title == "Show"


def test_reidentify_without_a_stored_scan_422(signing_key: bytes) -> None:
    app, _db_, admin_token, _ = _reidentify_app(signing_key, _job())
    with TestClient(app) as client:
        r = client.post(f"/api/jobs/{JOB_ID}/identity/reidentify", json={}, headers=_auth(admin_token))
    assert r.status_code == 422
    assert r.json()["detail"] == "no stored scan to re-identify"


def test_reidentify_unknown_job_404_and_reader_403(signing_key: bytes) -> None:
    app, db, admin_token, guest_token = _reidentify_app(signing_key, _reidentify_job())
    with TestClient(app) as client:
        missing = client.post(
            "/api/jobs/job_01JZXR7K3M5Q8N4VWA00000099/identity/reidentify", json={}, headers=_auth(admin_token)
        )
        forbidden = client.post(f"/api/jobs/{JOB_ID}/identity/reidentify", json={}, headers=_auth(guest_token))
        extra = client.post(f"/api/jobs/{JOB_ID}/identity/reidentify", json={"x": 1}, headers=_auth(admin_token))
    assert (missing.status_code, forbidden.status_code, extra.status_code) == (404, 403, 422)


# --- POST /identity/match ------------------------------------------------------

TMDB_SOURCE = "placement:episode_runtime:tmdb"
# A TV job the episode matcher can ask TMDb about: its show id, and the stored scan its facts are read from.
MATCH_META: dict[str, Any] = {
    "identity": {"external_ids": {"imdb": "tt1", "tmdb": "100", "tmdb_kind": "tv"}},
    "scan_result": {"disc_type": "dvd"},
}


def _mjob(*, season: int | None = 1, media_type: MediaType | None = MediaType.TV, **extra: Any) -> Job:
    return _job(season=season, media_type=media_type, meta={**copy.deepcopy(MATCH_META), **extra})


def _disc_tracks(job: Job) -> list[Track]:
    return [_track(job.id, i, s) for i, s in enumerate(DISC)]


def test_match_preview_writes_nothing(signing_key: bytes) -> None:
    job = _mjob()
    before = copy.deepcopy(job.metadata_json)
    db = _db(job, tracks=_disc_tracks(job))
    provider = FakeProvider(seasons={1: _season(1, DISTINCT)})
    hub = _Hub()
    runner = _FakePlacement([provider])
    app, admin_token, _ = _make_app(signing_key, db, hub=hub, placement=runner)

    with TestClient(app) as client:
        r = client.post(f"/api/jobs/{JOB_ID}/identity/match", json={"apply": False}, headers=_auth(admin_token))

    assert r.status_code == 200
    outcome = next(o for o in r.json()["outcomes"] if o["source_id"] == TMDB_SOURCE)
    assert outcome["status"] == "ok"
    assert len(outcome["matches"]) == len(DISC)
    assert outcome["score"] is not None
    # Nothing WRITTEN: no emit, metadata_json byte-identical, no stored claims. Two harmless commits (nothing dirty)
    # end read transactions: require_jwt's after the user lookup, and this route's before the provider round-trip.
    assert db.committed == 2
    assert db.expire_all_calls == 0  # only matters on the apply path
    assert hub.events == []
    assert job.metadata_json == before
    assert set(claims_of(job).sources) == {"hint:volume_label"}
    assert runner.invalidate_calls == []  # only apply=True invalidates
    assert runner.release_calls == []


def test_match_preview_without_a_show_id_says_so_and_has_no_score(signing_key: bytes) -> None:
    job = _mjob(identity={"external_ids": {"imdb": "tt1"}})
    db = _db(job, tracks=_disc_tracks(job))
    provider = FakeProvider(show_id=None)  # the provider cannot find the show either
    app, admin_token, _ = _make_app(signing_key, db, placement=_FakePlacement([provider]))

    with TestClient(app) as client:
        r = client.post(f"/api/jobs/{JOB_ID}/identity/match", json={"apply": False}, headers=_auth(admin_token))

    assert r.status_code == 200
    outcome = next(o for o in r.json()["outcomes"] if o["source_id"] == TMDB_SOURCE)
    assert (outcome["status"], outcome["detail"]) == ("skipped", "no show id")
    assert outcome["score"] is None
    assert outcome["matches"] == []


def test_match_preview_looks_up_a_missing_show_id_and_writes_nothing(signing_key: bytes) -> None:
    job = _mjob(identity={"external_ids": {"imdb": "tt1"}})
    before = copy.deepcopy(job.metadata_json)
    db = _db(job, tracks=_disc_tracks(job))
    provider = FakeProvider(seasons={1: _season(1, DISTINCT)}, show_id="100")
    app, admin_token, _ = _make_app(signing_key, db, placement=_FakePlacement([provider]))
    with TestClient(app) as client:
        r = client.post(f"/api/jobs/{JOB_ID}/identity/match", json={"apply": False}, headers=_auth(admin_token))
    assert r.status_code == 200
    assert provider.calls[0] == "resolve_show_id"
    outcome = next(o for o in r.json()["outcomes"] if o["source_id"] == TMDB_SOURCE)
    assert outcome["status"] == "ok"
    assert job.metadata_json == before


def test_match_apply_keeps_the_show_id_it_looked_up(signing_key: bytes) -> None:
    job = _mjob(identity={"external_ids": {"imdb": "tt1"}})
    db = _db(job, tracks=_disc_tracks(job))
    provider = FakeProvider(seasons={1: _season(1, DISTINCT)}, show_id="100")
    app, admin_token, _ = _make_app(signing_key, db, placement=_FakePlacement([provider]))
    with TestClient(app) as client:
        r = client.post(f"/api/jobs/{JOB_ID}/identity/match", json={"apply": True}, headers=_auth(admin_token))
    assert r.status_code == 200
    ids = job.metadata_json["identity"]["external_ids"]
    assert (ids["tmdb"], ids["tmdb_kind"], ids["imdb"]) == ("100", "tv", "tt1")
    assert claims_of(job).sources[TMDB_SOURCE].status == "ok"
    # Kept as the id fill's claim, which the settle wrote with its provenance.
    assert claims_of(job).sources[ID_FILL_SOURCE].job.external_ids == ids
    assert (job.identity_provenance or {})["external_ids"] == ID_FILL_SOURCE
    assert claims_of(job).sources[TMDB_SOURCE].job.external_ids is None


def test_match_apply_never_folds_looked_up_ids_into_the_operators_ids(signing_key: bytes) -> None:
    job = _mjob(identity={"external_ids": {"imdb": "tt1"}})
    job.metadata_json["identity_claims"] = {
        "sources": {"manual": {"status": "ok", "job": {"external_ids": {"imdb": "tt1"}}}}
    }
    job.identity_provenance = {"external_ids": "manual"}
    db = _db(job, tracks=_disc_tracks(job))
    provider = FakeProvider(seasons={1: _season(1, DISTINCT)}, show_id="100")
    app, admin_token, _ = _make_app(signing_key, db, placement=_FakePlacement([provider]))
    with TestClient(app) as client:
        r = client.post(f"/api/jobs/{JOB_ID}/identity/match", json={"apply": True}, headers=_auth(admin_token))
    assert r.status_code == 200, r.text
    claims = claims_of(job)
    assert claims.sources["manual"].job.external_ids == {"imdb": "tt1"}
    assert claims.sources[ID_FILL_SOURCE].job.external_ids == {"imdb": "tt1", "tmdb": "100", "tmdb_kind": "tv"}
    # Settled per id key: the operator's imdb, and the looked-up keys the operator does not state.
    assert job.metadata_json["identity"]["external_ids"] == {"imdb": "tt1", "tmdb": "100", "tmdb_kind": "tv"}
    assert (job.identity_provenance or {})["external_ids"] == "manual"


def test_clear_match_keeps_the_show_ids_a_match_looked_up(signing_key: bytes) -> None:
    job = _mjob(identity={"external_ids": {"imdb": "tt1"}})
    db = _db(job, tracks=_disc_tracks(job))
    provider = FakeProvider(seasons={1: _season(1, DISTINCT)}, show_id="100")
    app, admin_token, _ = _make_app(signing_key, db, placement=_FakePlacement([provider]))
    with TestClient(app) as client:
        assert (
            client.post(
                f"/api/jobs/{JOB_ID}/identity/match", json={"apply": True}, headers=_auth(admin_token)
            ).status_code
            == 200
        )
        r = client.delete(f"/api/jobs/{JOB_ID}/identity/match", headers=_auth(admin_token))
    assert r.status_code == 200, r.text
    assert TMDB_SOURCE not in claims_of(job).sources
    assert job.metadata_json["identity"]["external_ids"] == {"imdb": "tt1", "tmdb": "100", "tmdb_kind": "tv"}


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("post", "match", {"source": "musicbrainz"}),
        ("get", "episodes?source=nope&season=1", None),
        ("get", "seasons?source=thediscdb", None),
    ],
)
def test_a_source_that_lists_no_episodes_422(signing_key: bytes, method: str, path: str, body: dict | None) -> None:
    job = _mjob()
    db = _db(job, tracks=_disc_tracks(job))
    app, admin_token, _ = _make_app(signing_key, db, placement=_FakePlacement([FakeProvider()]))
    with TestClient(app) as client:
        kwargs = {"json": body} if body is not None else {}
        r = getattr(client, method)(f"/api/jobs/{JOB_ID}/identity/{path}", headers=_auth(admin_token), **kwargs)
    assert r.status_code == 422, r.text
    assert "no episode source" in r.json()["detail"]


def test_match_apply_replaces_a_movie_kind_tmdb_with_the_show_id(signing_key: bytes) -> None:
    """A movie-kind TMDb id is not a show id: the show id this match looked up replaces it, as a TV id."""
    job = _mjob(identity={"external_ids": {"imdb": "tt1", "tmdb": "1749913", "tmdb_kind": "movie"}})
    db = _db(job, tracks=_disc_tracks(job))
    provider = FakeProvider(seasons={1: _season(1, DISTINCT)}, show_id="100")
    app, admin_token, _ = _make_app(signing_key, db, placement=_FakePlacement([provider]))
    with TestClient(app) as client:
        r = client.post(f"/api/jobs/{JOB_ID}/identity/match", json={"apply": True}, headers=_auth(admin_token))
    assert r.status_code == 200
    ids = job.metadata_json["identity"]["external_ids"]
    assert (ids["tmdb"], ids["tmdb_kind"], ids["imdb"]) == ("100", "tv", "tt1")


def test_match_with_a_source_looks_up_only_that_providers_show_id(signing_key: bytes) -> None:
    job = _mjob(identity={"external_ids": {"imdb": "tt1"}})
    db = _db(job, tracks=_disc_tracks(job))
    tmdb = FakeProvider(seasons={1: _season(1, DISTINCT)}, show_id="100")
    tvmaze = FakeProvider("tvmaze", seasons={1: _season(1, DISTINCT)}, show_id="7")
    app, admin_token, _ = _make_app(signing_key, db, placement=_FakePlacement([tmdb, tvmaze]))
    with TestClient(app) as client:
        r = client.post(
            f"/api/jobs/{JOB_ID}/identity/match", json={"apply": False, "source": "tvmaze"}, headers=_auth(admin_token)
        )
    assert r.status_code == 200
    assert "resolve_show_id" not in tmdb.calls and tvmaze.calls[0] == "resolve_show_id"


def test_match_of_a_job_with_no_stored_scan_409(signing_key: bytes) -> None:
    job = _job()
    db = _db(job, tracks=_disc_tracks(job))
    app, admin_token, _ = _make_app(signing_key, db, placement=_FakePlacement([FakeProvider()]))
    with TestClient(app) as client:
        r = client.post(f"/api/jobs/{JOB_ID}/identity/match", json={"apply": False}, headers=_auth(admin_token))
    assert r.status_code == 409
    assert "no disc scan" in r.json()["detail"]


@pytest.mark.parametrize("tolerance", [0, 1801])
def test_match_tolerance_out_of_range_422(signing_key: bytes, tolerance: int) -> None:
    job = _mjob()
    db = _db(job, tracks=_disc_tracks(job))
    runner = _FakePlacement([FakeProvider(seasons={1: _season(1, DISTINCT)})])
    app, admin_token, _ = _make_app(signing_key, db, placement=runner)
    with TestClient(app) as client:
        r = client.post(
            f"/api/jobs/{JOB_ID}/identity/match",
            json={"apply": False, "tolerance": tolerance},
            headers=_auth(admin_token),
        )
    assert r.status_code == 422


def test_match_apply_without_source_stores_the_placement_and_no_pin(signing_key: bytes) -> None:
    job = _mjob()
    db = _db(job, tracks=_disc_tracks(job))
    hub = _Hub()
    runner = _FakePlacement([FakeProvider(seasons={1: _season(1, DISTINCT)})])
    app, admin_token, _ = _make_app(signing_key, db, hub=hub, placement=runner)

    with TestClient(app) as client:
        r = client.post(f"/api/jobs/{JOB_ID}/identity/match", json={"apply": True}, headers=_auth(admin_token))

    assert r.status_code == 200
    assert claims_of(job).sources[TMDB_SOURCE].status == "ok"
    assert claims_of(job).pin == {}
    assert {t.episode_number for t in db.rows["tracks"]} == {3, 4, 5, 6}
    assert any(e["event_type"] == "job.identity_updated" for e in hub.events)
    assert any(e["event_type"] == "track.updated" for e in hub.events)
    assert runner.invalidate_calls == [JOB_ID]
    assert runner.release_calls == [JOB_ID]  # released after the commit
    assert runner.scheduled == []  # the operator's match is not placed over again
    outcome = next(o for o in r.json()["outcomes"] if o["source_id"] == TMDB_SOURCE)
    assert outcome["status"] == "ok"


def test_match_apply_expires_before_the_fresh_reselect(signing_key: bytes) -> None:
    """`db.expire_all()` runs before the `with_for_update` re-select, so that re-select (and the settle's own track
    re-select right after it) re-read current rows instead of diffing stale copies loaded before the provider
    round-trip."""
    job = _mjob()
    db = _db(job, tracks=_disc_tracks(job))
    runner = _FakePlacement([FakeProvider(seasons={1: _season(1, DISTINCT)})])
    app, admin_token, _ = _make_app(signing_key, db, placement=runner)

    with TestClient(app) as client:
        r = client.post(f"/api/jobs/{JOB_ID}/identity/match", json={"apply": True}, headers=_auth(admin_token))

    assert r.status_code == 200
    assert db.expire_all_calls == 1
    expire_idx = db.call_log.index("expire_all")
    assert db.call_log[expire_idx + 1] == "execute"  # ordered right before the fresh re-select


def test_match_apply_with_source_pins_it_and_applies_a_held_result(signing_key: bytes) -> None:
    """With `episode_auto_apply` off every result is held (a suggestion); the operator's named provider is pinned
    (pin value = its claim source id) and its held result still lands on the tracks as a guess."""
    job = _mjob()
    db = _db(job, tracks=_disc_tracks(job), cfg=Config(id=1, provider_settings=_KEYS, episode_auto_apply=False))
    runner = _FakePlacement([FakeProvider(seasons={1: _season(1, DISTINCT)})])
    app, admin_token, _ = _make_app(signing_key, db, placement=runner)

    with TestClient(app) as client:
        r = client.post(
            f"/api/jobs/{JOB_ID}/identity/match",
            json={"apply": True, "source": "tmdb"},
            headers=_auth(admin_token),
        )

    assert r.status_code == 200
    claims = claims_of(job)
    assert claims.pin == {"episode": TMDB_SOURCE}
    assert claims.sources[TMDB_SOURCE].status == "ok"
    assert claims.sources[TMDB_SOURCE].suggestion is True
    track_0 = next(t for t in db.rows["tracks"] if t.source_ref == "0")
    assert track_0.episode_number is not None  # actually applied, not just proposed
    outcome = next(o for o in r.json()["outcomes"] if o["source_id"] == TMDB_SOURCE)
    assert outcome["suggestion"] is True


def test_match_with_source_asks_only_that_provider(signing_key: bytes) -> None:
    job = _mjob(identity={"external_ids": {"tmdb": "100", "tmdb_kind": "tv", "tvmaze": "7"}})
    db = _db(job, tracks=_disc_tracks(job))
    tmdb = FakeProvider(seasons={1: _season(1, DISTINCT)})
    tvmaze = FakeProvider("tvmaze", seasons={1: _season(1, DISTINCT)})
    app, admin_token, _ = _make_app(signing_key, db, placement=_FakePlacement([tmdb, tvmaze]))
    with TestClient(app) as client:
        r = client.post(
            f"/api/jobs/{JOB_ID}/identity/match", json={"apply": False, "source": "tvmaze"}, headers=_auth(admin_token)
        )
    assert r.status_code == 200
    assert [o["source_id"] for o in r.json()["outcomes"]] == ["placement:episode_runtime:tvmaze"]


DISC_MAP_SOURCE = "placement:disc_map"
# The disc map's stored placement: tracks 0 and 1 as S01E01 and S01E02, track 2 an extra; track 3 left out.
DISC_MAP_CLAIMS: dict[str, Any] = {
    "status": "ok",
    "tracks": {
        "0": {"role": "episode", "season": 1, "episode": 1, "episode_name": "Pilot"},
        "1": {"role": "episode", "season": 1, "episode": 2, "episode_name": "Second"},
        "2": {"role": "extra", "title": "Gag reel"},
    },
}
SESSION_ID = "ses_01JZXR7K3M5Q8N4VWA00000001"


def _tv_session() -> Session:
    return Session(
        id=SESSION_ID,
        name="TV",
        media_type=MediaType.TV,
        is_builtin=False,
        rip_preset_id="rpr_x",
        transcode_preset_id=None,
        output_path_template="{show}/{show} - S{season?}E{episode?} {track}.mkv",
    )


def _routed(db: FakeSession, job: Job) -> None:
    """Routes the TV session to `job` as its picked session."""
    db.rows["sessions"] = [_tv_session()]
    job.pending_session_id = SESSION_ID


def _disc_map_job(**sources: Any) -> Job:
    return _mjob(identity_claims={"sources": {DISC_MAP_SOURCE: copy.deepcopy(DISC_MAP_CLAIMS), **sources}})


def test_disc_map_preview_returns_its_stored_placement_without_a_lookup(signing_key: bytes) -> None:
    job = _disc_map_job()
    before = copy.deepcopy(job.metadata_json)
    db = _db(job, tracks=_disc_tracks(job))
    provider = FakeProvider(seasons={1: _season(1, DISTINCT)})
    hub = _Hub()
    runner = _FakePlacement([provider])
    app, admin_token, _ = _make_app(signing_key, db, hub=hub, placement=runner)

    with TestClient(app) as client:
        r = client.post(
            f"/api/jobs/{JOB_ID}/identity/match",
            json={"apply": False, "source": "thediscdb"},
            headers=_auth(admin_token),
        )

    assert r.status_code == 200, r.text
    [outcome] = r.json()["outcomes"]
    assert (outcome["source_id"], outcome["status"]) == (DISC_MAP_SOURCE, "ok")
    assert {(m["source_ref"], m["episode"]) for m in outcome["matches"]} == {("0", 1), ("1", 2)}
    # No session is routed, so there are no names.
    assert r.json()["names"] == {}
    # Nothing looked up and nothing written.
    assert provider.calls == [] and runner.provider_calls == [] and runner.invalidate_calls == []
    assert hub.events == []
    assert job.metadata_json == before
    assert all(t.episode_number is None for t in db.rows["tracks"])


def test_disc_map_preview_of_a_disc_map_that_never_ran_says_so(signing_key: bytes) -> None:
    job = _mjob()
    db = _db(job, tracks=_disc_tracks(job))
    app, admin_token, _ = _make_app(signing_key, db, placement=None)
    with TestClient(app) as client:
        r = client.post(
            f"/api/jobs/{JOB_ID}/identity/match",
            json={"apply": False, "source": "thediscdb"},
            headers=_auth(admin_token),
        )
    assert r.status_code == 200, r.text
    [outcome] = r.json()["outcomes"]
    assert (outcome["source_id"], outcome["status"], outcome["matches"]) == (DISC_MAP_SOURCE, "skipped", [])


def test_disc_map_apply_pins_it_over_a_pinned_matcher_and_settles(signing_key: bytes) -> None:
    """Applying the disc map pins it in place of the episode matcher the operator pinned before, and the settle
    puts the disc map's placements on the tracks."""
    job = _disc_map_job(
        **{
            TMDB_SOURCE: {
                "status": "ok",
                "tracks": {
                    "0": {"role": "episode", "season": 1, "episode": 5},
                    "1": {"role": "episode", "season": 1, "episode": 6},
                },
            }
        }
    )
    claims = job.metadata_json["identity_claims"]
    claims["pin"] = {"episode": TMDB_SOURCE}
    db = _db(job, tracks=_disc_tracks(job))
    runner = _FakePlacement([FakeProvider(seasons={1: _season(1, DISTINCT)})])
    app, admin_token, _ = _make_app(signing_key, db, placement=runner)

    with TestClient(app) as client:
        r = client.post(
            f"/api/jobs/{JOB_ID}/identity/match",
            json={"apply": True, "source": "thediscdb"},
            headers=_auth(admin_token),
        )

    assert r.status_code == 200, r.text
    assert db.locked == ["jobs"]
    # The pin and the settle are committed: one commit ends the auth lookup, the other is the route's.
    assert db.committed == 2
    assert claims_of(job).pin == {"episode": DISC_MAP_SOURCE}
    assert [o["source_id"] for o in r.json()["outcomes"]] == [DISC_MAP_SOURCE]
    assert (r.json()["names"], r.json()["placements"]) == ({}, {})
    by_ref = {t.source_ref: t for t in db.rows["tracks"]}
    assert (by_ref["0"].episode_number, by_ref["1"].episode_number) == (1, 2)
    assert by_ref["0"].identity_provenance["episode_number"] == DISC_MAP_SOURCE
    # The disc map's result is pinned as stored: nothing is looked up, and no matcher run is held.
    assert runner.provider_calls == [] and runner.invalidate_calls == []


def test_disc_map_apply_without_a_stored_placement_409(signing_key: bytes) -> None:
    job = _mjob()
    db = _db(job, tracks=_disc_tracks(job))
    app, admin_token, _ = _make_app(signing_key, db, placement=None)
    with TestClient(app) as client:
        r = client.post(
            f"/api/jobs/{JOB_ID}/identity/match",
            json={"apply": True, "source": "thediscdb"},
            headers=_auth(admin_token),
        )
    assert r.status_code == 409
    assert claims_of(job).pin == {}


def test_disc_map_apply_of_a_disc_map_miss_409(signing_key: bytes) -> None:
    """A disc map with no entry for the disc has no placement to pin."""
    job = _mjob(identity_claims={"sources": {DISC_MAP_SOURCE: {"status": "miss", "detail": "no entry"}}})
    db = _db(job, tracks=_disc_tracks(job))
    app, admin_token, _ = _make_app(signing_key, db, placement=None)
    with TestClient(app) as client:
        r = client.post(
            f"/api/jobs/{JOB_ID}/identity/match",
            json={"apply": True, "source": "thediscdb"},
            headers=_auth(admin_token),
        )
    assert r.status_code == 409
    assert claims_of(job).pin == {}


def test_disc_map_apply_of_a_disc_map_that_placed_no_episode_409(signing_key: bytes) -> None:
    """A disc map that answered with extras only placed no episode: nothing to pin, as the runner judges it."""
    extras_only = {"status": "ok", "tracks": {"2": {"role": "extra", "title": "Gag reel"}}}
    job = _mjob(identity_claims={"sources": {DISC_MAP_SOURCE: extras_only}})
    db = _db(job, tracks=_disc_tracks(job))
    app, admin_token, _ = _make_app(signing_key, db, placement=None)
    with TestClient(app) as client:
        r = client.post(
            f"/api/jobs/{JOB_ID}/identity/match",
            json={"apply": True, "source": "thediscdb"},
            headers=_auth(admin_token),
        )
    assert r.status_code == 409
    assert "no disc map episode placement" in r.json()["detail"]
    assert claims_of(job).pin == {}


def test_disc_map_match_reader_403_and_unknown_job_404(signing_key: bytes) -> None:
    job = _disc_map_job()
    db = _db(job, tracks=_disc_tracks(job))
    app, admin_token, guest_token = _make_app(signing_key, db, placement=None)
    body = {"apply": True, "source": "thediscdb"}
    with TestClient(app) as client:
        forbidden = client.post(f"/api/jobs/{JOB_ID}/identity/match", json=body, headers=_auth(guest_token))
        missing = client.post(
            "/api/jobs/job_01JZXR7K3M5Q8N4VWA00000099/identity/match", json=body, headers=_auth(admin_token)
        )
    assert (forbidden.status_code, missing.status_code) == (403, 404)
    assert claims_of(job).pin == {}


def test_match_preview_names_each_track_with_the_proposal_applied(signing_key: bytes) -> None:
    """With a session routed, the preview names each track as the proposal would; the tracks themselves keep their
    (empty) placement."""
    job = _mjob()
    db = _db(job, tracks=_disc_tracks(job))
    _routed(db, job)
    app, admin_token, _ = _make_app(
        signing_key, db, placement=_FakePlacement([FakeProvider(seasons={1: _season(1, DISTINCT)})])
    )

    with TestClient(app) as client:
        r = client.post(
            f"/api/jobs/{JOB_ID}/identity/match", json={"apply": False, "source": "tmdb"}, headers=_auth(admin_token)
        )

    assert r.status_code == 200, r.text
    names = r.json()["names"]
    episodes = {m["source_ref"]: m["episode"] for m in r.json()["outcomes"][0]["matches"]}
    assert episodes == {"0": 3, "1": 4, "2": 5, "3": 6}
    for t in db.rows["tracks"]:
        assert f"E{episodes[t.source_ref]:02d} " in names[t.id], names[t.id]
        assert t.episode_number is None and t.role is None
    assert claims_of(job).sources.keys() == {"hint:volume_label"}


def test_match_preview_names_keep_a_field_set_by_hand(signing_key: bytes) -> None:
    job = _disc_map_job(
        manual={"status": "ok", "tracks": {"0": {"role": "episode", "season": 1, "episode": 9}}},
    )
    tracks = _disc_tracks(job)
    tracks[0].role, tracks[0].season, tracks[0].episode_number = TrackRole.EPISODE, 1, 9
    tracks[0].identity_provenance = dict.fromkeys(("role", "season", "episode_number"), "manual")
    db = _db(job, tracks=tracks)
    _routed(db, job)
    app, admin_token, _ = _make_app(signing_key, db, placement=None)

    with TestClient(app) as client:
        r = client.post(
            f"/api/jobs/{JOB_ID}/identity/match",
            json={"apply": False, "source": "thediscdb"},
            headers=_auth(admin_token),
        )

    assert r.status_code == 200, r.text
    names = r.json()["names"]
    assert "E09 " in names[tracks[0].id]  # the disc map proposes E01; the hand-set E09 is kept
    assert "E02 " in names[tracks[1].id]
    assert tracks[0].episode_number == 9 and tracks[1].episode_number is None


def test_match_preview_names_keep_the_placement_of_a_track_the_proposal_leaves(signing_key: bytes) -> None:
    """Track 3 is not in the disc map and TMDb's stored match places it: its name keeps the episode it holds."""
    tmdb = {"status": "ok", "tracks": {"3": {"role": "episode", "season": 1, "episode": 7}}}
    job = _disc_map_job(**{TMDB_SOURCE: tmdb})
    tracks = _disc_tracks(job)
    tracks[3].role, tracks[3].season, tracks[3].episode_number = TrackRole.EPISODE, 1, 7
    tracks[3].identity_provenance = dict.fromkeys(("role", "season", "episode_number"), TMDB_SOURCE)
    db = _db(job, tracks=tracks)
    _routed(db, job)
    app, admin_token, _ = _make_app(signing_key, db, placement=None)

    with TestClient(app) as client:
        r = client.post(
            f"/api/jobs/{JOB_ID}/identity/match",
            json={"apply": False, "source": "thediscdb"},
            headers=_auth(admin_token),
        )

    assert r.status_code == 200, r.text
    assert "E07 " in r.json()["names"][tracks[3].id]


# --- A preview shows what the apply leaves ---------------------------------------------------------------------

TVMAZE_SOURCE = "placement:episode_runtime:tvmaze"
_PLACED_FIELDS = ("role", "season", "episode_number", "episode_number_end", "episode_name")
# TVmaze's season when its sixth episode runs far longer than the disc's last title (E03-E05 still fit).
SHORT_OF_E06 = [1320, 2580, 1500, 2880, 1800, 5000]


def _episode(number: int, **fields: Any) -> dict[str, Any]:
    return {"role": "episode", "season": 1, "episode": number, "episode_name": f"Stored {number}", **fields}


def _ok(tracks: dict[str, dict[str, Any]]) -> dict[str, Any]:
    return {"status": "ok", "tracks": tracks}


# TMDb's stored match of the disc: E03-E06 on titles 0-3.
TMDB_FOUR = _ok({str(i): _episode(i + 3) for i in range(4)})


def _settled(db: FakeSession, job: Job) -> None:
    """Lay the job's stored claims on its tracks, as the settle that stored them did."""
    asyncio.run(IdentifySettler(None).settle(db, job, "setup"))


def _by_hand(job: Job) -> None:
    """The operator placed title 0, named title 1's file and unticked title 2."""
    manual = {
        "0": {"role": "episode", "season": 1, "episode": 9, "episode_name": "Mine"},
        "1": {"filename": "My file"},
        "2": {"selected": False},
    }
    job.metadata_json["identity_claims"]["sources"]["manual"] = _ok(manual)


def _no_season(job: Job) -> None:
    job.season = None


@dataclass(frozen=True)
class _Previewed:
    """A job whose stored `sources` are settled, and the match request previewed and then applied on it."""

    sources: dict[str, Any]
    body: dict[str, Any]
    runtimes: tuple[int, ...] = tuple(DISTINCT)
    template: str = "{show}/{show} - S{season?}D{disc?}E{episode?} {episode_title?} {track}.mkv"
    tweak: Callable[[Job], None] = lambda job: None


PREVIEWED: dict[str, _Previewed] = {
    "a-matcher-that-places-fewer-titles": _Previewed(
        {TMDB_SOURCE: TMDB_FOUR}, {"source": "tvmaze"}, runtimes=tuple(SHORT_OF_E06)
    ),
    "a-matcher-with-the-disc-typed": _Previewed({}, {"source": "tvmaze", "disc_number": 3}),
    "a-matcher-with-the-season-typed": _Previewed({}, {"source": "tvmaze", "season": 1}, tweak=_no_season),
    "a-matcher-beside-hand-set-values": _Previewed({TMDB_SOURCE: TMDB_FOUR}, {"source": "tvmaze"}, tweak=_by_hand),
    "a-matcher-over-the-disc-map": _Previewed(
        {DISC_MAP_SOURCE: _ok({"0": _episode(1), "1": _episode(2), "2": _episode(8), "3": {"role": "featurette"}})},
        {"source": "tvmaze"},
    ),
    "the-disc-map-beside-a-matcher": _Previewed(
        {TMDB_SOURCE: TMDB_FOUR, DISC_MAP_SOURCE: _ok({"0": _episode(1), "2": {"role": "featurette"}})},
        {"source": "thediscdb"},
    ),
    "the-disc-map-on-an-episode-a-matcher-holds-elsewhere": _Previewed(
        {TMDB_SOURCE: TMDB_FOUR, DISC_MAP_SOURCE: _ok({"0": _episode(6)})}, {"source": "thediscdb"}
    ),
    "a-disc-map-with-a-two-episode-title": _Previewed(
        {DISC_MAP_SOURCE: _ok({"0": _episode(1, episode_end=2), "1": _episode(3)})}, {"source": "thediscdb"}
    ),
}


def _preview_then_apply(signing_key: bytes, case: _Previewed) -> tuple[dict[str, Any], FakeSession]:
    """The preview's body, and the session after the same request was applied."""
    job = _mjob(identity_claims={"sources": copy.deepcopy(case.sources)})
    case.tweak(job)
    db = _db(job, tracks=_disc_tracks(job))
    _routed(db, job)
    db.rows["sessions"][0].output_path_template = case.template
    _settled(db, job)
    provider = FakeProvider("tvmaze", seasons={1: _season(1, list(case.runtimes))})
    app, admin_token, _ = _make_app(signing_key, db, placement=_FakePlacement([provider]))
    url = f"/api/jobs/{JOB_ID}/identity/match"
    with TestClient(app) as client:
        before = copy.deepcopy(job.metadata_json), [t.model_dump() for t in db.rows["tracks"]]
        preview = client.post(url, json={"apply": False, **case.body}, headers=_auth(admin_token))
        assert (job.metadata_json, [t.model_dump() for t in db.rows["tracks"]]) == before
        applied = client.post(url, json={"apply": True, **case.body}, headers=_auth(admin_token))
    assert (preview.status_code, applied.status_code) == (200, 200), (preview.text, applied.text)
    return preview.json(), db


@pytest.mark.parametrize("case", PREVIEWED.values(), ids=PREVIEWED.keys())
def test_match_preview_shows_the_placements_and_names_the_apply_leaves(signing_key: bytes, case: _Previewed) -> None:
    preview, db = _preview_then_apply(signing_key, case)
    tracks = db.rows["tracks"]
    left = {t.id: {name: getattr(t, name) for name in _PLACED_FIELDS} for t in tracks}
    assert preview["placements"] == jsonable_encoder(left)
    outputs = asyncio.run(session_outputs(db, db.rows["jobs"][0], db.rows["sessions"][0], tracks))
    assert preview["names"] == {o.track_id: o.output_path for o in outputs}
    assert preview["names"]


def test_match_preview_shows_a_title_the_new_matcher_leaves_out_losing_its_episode(signing_key: bytes) -> None:
    """TMDb holds E06 on title 3; TVmaze places three titles and calls it an extra, and only one matcher's result
    stands, so the apply takes the episode off it."""
    preview, db = _preview_then_apply(signing_key, PREVIEWED["a-matcher-that-places-fewer-titles"])
    last = db.rows["tracks"][3]
    assert preview["placements"][last.id] == {
        "role": "extra",
        "season": None,
        "episode_number": None,
        "episode_number_end": None,
        "episode_name": None,
    }
    assert {m["source_ref"] for m in preview["outcomes"][0]["matches"]} == {"0", "1", "2"}


def test_match_preview_names_carry_the_disc_the_operator_typed(signing_key: bytes) -> None:
    preview, _ = _preview_then_apply(signing_key, PREVIEWED["a-matcher-with-the-disc-typed"])
    assert all("D03E" in name for name in preview["names"].values())


def test_match_preview_takes_an_episode_off_the_title_a_pinned_disc_map_outranks(signing_key: bytes) -> None:
    """The disc map puts E06 on title 0, where TMDb had E03, and TMDb's E06 on title 3 goes: it repeats an episode
    the pinned source placed."""
    preview, db = _preview_then_apply(signing_key, PREVIEWED["the-disc-map-on-an-episode-a-matcher-holds-elsewhere"])
    first, last = db.rows["tracks"][0], db.rows["tracks"][3]
    assert preview["placements"][first.id]["episode_number"] == 6
    assert preview["placements"][last.id]["episode_number"] is None


def test_disc_map_preview_of_a_disc_map_that_placed_no_episode_changes_nothing(signing_key: bytes) -> None:
    """The apply would be refused, so the preview pins nothing: TMDb's placements stand."""
    extras = _ok({"0": {"role": "featurette"}})
    job = _mjob(identity_claims={"sources": {TMDB_SOURCE: TMDB_FOUR, DISC_MAP_SOURCE: extras}})
    db = _db(job, tracks=_disc_tracks(job))
    _settled(db, job)
    app, admin_token, _ = _make_app(signing_key, db, placement=None)

    with TestClient(app) as client:
        r = client.post(
            f"/api/jobs/{JOB_ID}/identity/match",
            json={"apply": False, "source": "thediscdb"},
            headers=_auth(admin_token),
        )

    assert r.status_code == 200, r.text
    standing = {t.id: (t.role, t.episode_number) for t in db.rows["tracks"]}
    assert {i: (p["role"], p["episode_number"]) for i, p in r.json()["placements"].items()} == standing
    assert [number for _, number in standing.values()] == [None, 4, 5, 6]


def test_match_preview_names_take_no_filename_from_the_proposal(signing_key: bytes) -> None:
    """A source's filename claim is not a placement: the preview names the track from the episode it proposes, as
    the template does, never from a name the source carries."""
    claims = {"status": "ok", "tracks": {"0": {"role": "episode", "season": 1, "episode": 1, "filename": "Leaked"}}}
    job = _mjob(identity_claims={"sources": {DISC_MAP_SOURCE: claims}})
    tracks = _disc_tracks(job)
    db = _db(job, tracks=tracks)
    _routed(db, job)
    app, admin_token, _ = _make_app(signing_key, db, placement=None)

    with TestClient(app) as client:
        r = client.post(
            f"/api/jobs/{JOB_ID}/identity/match",
            json={"apply": False, "source": "thediscdb"},
            headers=_auth(admin_token),
        )

    assert r.status_code == 200, r.text
    name = r.json()["names"][tracks[0].id]
    assert "E01 " in name and "Leaked" not in name, name


def test_match_preview_names_follow_the_routed_session_not_a_parked_one(signing_key: bytes) -> None:
    """A session applied before the rip (parked, waiting on identify) does not name the preview: the names follow
    the routed session, as the job page's naming preview does."""
    job = _disc_map_job()
    db = _db(job, tracks=_disc_tracks(job))
    _routed(db, job)
    parked = Session(
        id="ses_01JZXR7K3M5Q8N4VWA00000002",
        name="Parked",
        media_type=MediaType.TV,
        is_builtin=False,
        rip_preset_id="rpr_x",
        transcode_preset_id=None,
        output_path_template="Parked/{show} {track}.mkv",
    )
    db.rows["sessions"].append(parked)
    db.rows["session_applications"] = [
        SessionApplication(
            id="sap_x", session_id=parked.id, job_id=job.id, status=SessionApplicationStatus.WAITING_IDENTIFY
        )
    ]
    app, admin_token, _ = _make_app(signing_key, db, placement=None)

    with TestClient(app) as client:
        r = client.post(
            f"/api/jobs/{JOB_ID}/identity/match",
            json={"apply": False, "source": "thediscdb"},
            headers=_auth(admin_token),
        )

    assert r.status_code == 200, r.text
    names = r.json()["names"]
    assert names and all(not n.startswith("Parked/") for n in names.values()), names


def test_match_preview_has_no_names_when_the_template_cannot_be_filled(signing_key: bytes) -> None:
    """The session's template needs a year the job doesn't have: the preview still answers, without names."""
    job = _disc_map_job()
    job.year = None
    db = _db(job, tracks=_disc_tracks(job))
    _routed(db, job)
    db.rows["sessions"][0].output_path_template = "{show} ({year})/{show} - S{season?}E{episode?} {track}.mkv"
    app, admin_token, _ = _make_app(signing_key, db, placement=None)

    with TestClient(app) as client:
        r = client.post(
            f"/api/jobs/{JOB_ID}/identity/match",
            json={"apply": False, "source": "thediscdb"},
            headers=_auth(admin_token),
        )

    assert r.status_code == 200, r.text
    assert len(r.json()["outcomes"][0]["matches"]) == 2
    assert r.json()["names"] == {}


def test_match_apply_returns_no_names(signing_key: bytes) -> None:
    job = _mjob()
    db = _db(job, tracks=_disc_tracks(job))
    _routed(db, job)
    app, admin_token, _ = _make_app(
        signing_key, db, placement=_FakePlacement([FakeProvider(seasons={1: _season(1, DISTINCT)})])
    )
    with TestClient(app) as client:
        r = client.post(
            f"/api/jobs/{JOB_ID}/identity/match", json={"apply": True, "source": "tmdb"}, headers=_auth(admin_token)
        )
    assert r.status_code == 200, r.text
    assert r.json()["names"] == {}


def test_pin_then_unpin_keeps_the_guess_on_the_tracks(signing_key: bytes) -> None:
    """End to end: apply a held result via `/identity/match` with a source (which records the choice as the pin),
    then `DELETE /identity/pin`. A held result is applied as a guess whether or not it is pinned, so the tracks keep
    their episodes, the job stays unsure, and no track changes."""
    job = _mjob()
    tracks = _disc_tracks(job)
    db = _db(job, tracks=tracks, cfg=Config(id=1, provider_settings=_KEYS, episode_auto_apply=False))
    hub = _Hub()
    runner = _FakePlacement([FakeProvider(seasons={1: _season(1, DISTINCT)})])
    app, admin_token, _ = _make_app(signing_key, db, hub=hub, placement=runner)

    with TestClient(app) as client:
        r = client.post(
            f"/api/jobs/{JOB_ID}/identity/match",
            json={"apply": True, "source": "tmdb"},
            headers=_auth(admin_token),
        )
    assert r.status_code == 200
    applied_track_ids = {t.id for t in db.rows["tracks"] if t.episode_number is not None}
    assert applied_track_ids == {t.id for t in tracks}

    hub.events.clear()  # only the unpin's own events matter below

    with TestClient(app) as client:
        r = client.delete(f"/api/jobs/{JOB_ID}/identity/pin", headers=_auth(admin_token))

    assert r.status_code == 200
    assert claims_of(job).pin == {}
    assert {t.id for t in db.rows["tracks"] if t.episode_number is not None} == applied_track_ids
    assert claims_of(job).unsure is True
    assert [e for e in hub.events if e["event_type"] == "track.updated"] == []


def test_match_apply_persists_season_disc_and_tolerance(signing_key: bytes) -> None:
    """The operator's `/match` season and disc number become manual job claims, and the tolerance is kept in the
    pinned source's stored inputs, so a later placement run reuses all three: its context names season 3, disc 2,
    the pinned provider and the stored tolerance."""
    job = _mjob(season=None)
    tracks = _disc_tracks(job)
    db = _db(job, tracks=tracks)
    provider = FakeProvider(seasons={1: _season(1, [6010] * 10), 3: _season(3, DISTINCT)})
    app, admin_token, _ = _make_app(signing_key, db, placement=_FakePlacement([provider]))

    with TestClient(app) as client:
        r = client.post(
            f"/api/jobs/{JOB_ID}/identity/match",
            json={"apply": True, "source": "tmdb", "season": 3, "disc_number": 2, "tolerance": 400},
            headers=_auth(admin_token),
        )

    assert r.status_code == 200
    assert "seasons" not in provider.calls  # the season was given: nothing scanned
    manual = claims_of(job).sources["manual"].job
    assert (manual.season, manual.disc_number) == (3, 2)
    assert (job.season, job.disc_number) == (3, 2)
    assert job.identity_provenance is not None
    assert job.identity_provenance["season"] == "manual"
    stored_inputs = claims_of(job).sources[TMDB_SOURCE].inputs
    assert (stored_inputs["season"], stored_inputs["disc_number"], stored_inputs["tolerance"]) == (3, 2, 400)

    facts = job_facts(job, CFG, now=datetime.now(UTC))
    assert facts is not None
    ctx = asyncio.run(build_context(db, job, tracks, CFG, facts=facts, providers={}))  # type: ignore[arg-type]
    assert (ctx.season, ctx.disc_number, ctx.pinned, ctx.tolerance_override) == (3, 2, "tmdb", 400)


def test_match_apply_season_equal_to_a_scan_picked_season_is_still_manual(signing_key: bytes) -> None:
    """A season the operator restates over one the episode matcher picked by scanning is still recorded: otherwise
    the next placement run would scan again (a season set by a scan counts as unknown)."""
    job = _mjob(season=1)
    job.identity_provenance = {"season": TMDB_SOURCE}
    db = _db(job, tracks=_disc_tracks(job))
    runner = _FakePlacement([FakeProvider(seasons={1: _season(1, DISTINCT)})])
    app, admin_token, _ = _make_app(signing_key, db, placement=runner)
    with TestClient(app) as client:
        r = client.post(
            f"/api/jobs/{JOB_ID}/identity/match",
            json={"apply": True, "source": "tmdb", "season": 1},
            headers=_auth(admin_token),
        )
    assert r.status_code == 200
    assert claims_of(job).sources["manual"].job.season == 1
    assert job.identity_provenance is not None
    assert job.identity_provenance["season"] == "manual"


def test_match_apply_without_choices_records_no_manual_claims(signing_key: bytes) -> None:
    job = _mjob()
    db = _db(job, tracks=_disc_tracks(job))
    runner = _FakePlacement([FakeProvider(seasons={1: _season(1, DISTINCT)})])
    app, admin_token, _ = _make_app(signing_key, db, placement=runner)
    with TestClient(app) as client:
        r = client.post(
            f"/api/jobs/{JOB_ID}/identity/match", json={"apply": True, "source": "tmdb"}, headers=_auth(admin_token)
        )
    assert r.status_code == 200
    assert "manual" not in claims_of(job).sources
    assert claims_of(job).sources[TMDB_SOURCE].inputs["tolerance"] == 300


def test_match_unknown_job_404(signing_key: bytes) -> None:
    db = _db()
    runner = _FakePlacement([FakeProvider()])
    app, admin_token, _ = _make_app(signing_key, db, placement=runner)
    with TestClient(app) as client:
        r = client.post(f"/api/jobs/{JOB_ID}/identity/match", json={"apply": False}, headers=_auth(admin_token))
    assert r.status_code == 404


def test_match_works_on_a_non_tv_job(signing_key: bytes) -> None:
    """The manual match works on any job, TV or not; only background placement is gated on a TV disc."""
    job = _mjob(media_type=MediaType.MOVIE)
    db = _db(job, tracks=_disc_tracks(job))
    runner = _FakePlacement([FakeProvider(seasons={1: _season(1, DISTINCT)})])
    app, admin_token, _ = _make_app(signing_key, db, placement=runner)
    with TestClient(app) as client:
        r = client.post(f"/api/jobs/{JOB_ID}/identity/match", json={"apply": False}, headers=_auth(admin_token))
    assert r.status_code == 200
    outcome = next(o for o in r.json()["outcomes"] if o["source_id"] == TMDB_SOURCE)
    assert outcome["status"] == "ok"


@pytest.mark.parametrize("body", [{"season": -1}, {"disc_number": 0}, {"disc_number": -2}])
def test_match_out_of_range_season_or_disc_422(signing_key: bytes, body: dict[str, int]) -> None:
    job = _mjob()
    db = _db(job, tracks=_disc_tracks(job))
    runner = _FakePlacement([FakeProvider(seasons={1: _season(1, DISTINCT)})])
    app, admin_token, _ = _make_app(signing_key, db, placement=runner)
    with TestClient(app) as client:
        r = client.post(f"/api/jobs/{JOB_ID}/identity/match", json={"apply": False, **body}, headers=_auth(admin_token))
    assert r.status_code == 422


def test_match_season_zero_and_disc_one_are_valid(signing_key: bytes) -> None:
    job = _mjob()
    db = _db(job, tracks=_disc_tracks(job))
    runner = _FakePlacement([FakeProvider(seasons={0: _season(0, DISTINCT)})])
    app, admin_token, _ = _make_app(signing_key, db, placement=runner)
    with TestClient(app) as client:
        r = client.post(
            f"/api/jobs/{JOB_ID}/identity/match",
            json={"apply": False, "season": 0, "disc_number": 1},
            headers=_auth(admin_token),
        )
    assert r.status_code == 200
    outcome = next(o for o in r.json()["outcomes"] if o["source_id"] == TMDB_SOURCE)
    assert {m["season"] for m in outcome["matches"]} == {0}


def test_match_no_placement_runner_503(signing_key: bytes) -> None:
    job = _mjob()
    db = _db(job, tracks=_disc_tracks(job))
    app, admin_token, _ = _make_app(signing_key, db, placement=None)
    with TestClient(app) as client:
        r = client.post(f"/api/jobs/{JOB_ID}/identity/match", json={"apply": False}, headers=_auth(admin_token))
    assert r.status_code == 503


def test_match_reader_cannot_post_403(signing_key: bytes) -> None:
    job = _mjob()
    db = _db(job, tracks=_disc_tracks(job))
    runner = _FakePlacement([FakeProvider(seasons={1: _season(1, DISTINCT)})])
    app, _, guest_token = _make_app(signing_key, db, placement=runner)
    with TestClient(app) as client:
        r = client.post(f"/api/jobs/{JOB_ID}/identity/match", json={"apply": False}, headers=_auth(guest_token))
    assert r.status_code == 403


def test_match_scan_seasons_scans_despite_a_job_season(signing_key: bytes) -> None:
    """`scan_seasons: true` reaches the matcher: the provider's season list is asked for even though the job
    already has a season."""
    job = _mjob(season=1)
    db = _db(job, tracks=_disc_tracks(job))
    provider = FakeProvider(seasons={1: _season(1, DISTINCT), 2: _season(2, DISTINCT)})
    app, admin_token, _ = _make_app(signing_key, db, placement=_FakePlacement([provider]))
    with TestClient(app) as client:
        r = client.post(
            f"/api/jobs/{JOB_ID}/identity/match",
            json={"source": "tmdb", "scan_seasons": True},
            headers=_auth(admin_token),
        )
    assert r.status_code == 200
    assert "seasons" in provider.calls


def test_match_season_and_scan_seasons_together_422(signing_key: bytes) -> None:
    job = _mjob()
    db = _db(job)
    app, admin_token, _ = _make_app(signing_key, db, placement=_FakePlacement([FakeProvider()]))
    with TestClient(app) as client:
        r = client.post(
            f"/api/jobs/{JOB_ID}/identity/match",
            json={"season": 2, "scan_seasons": True},
            headers=_auth(admin_token),
        )
    assert r.status_code == 422


# --- DELETE /identity/pin -------------------------------------------------------


def test_clear_pin_removes_existing_pin(signing_key: bytes) -> None:
    job = _job(
        meta={
            "identity": {"external_ids": {"imdb": "tt1"}},
            "identity_claims": {
                "sources": {TMDB_SOURCE: {"status": "ok", "suggestion": False}},
                "pin": {"episode": TMDB_SOURCE},
            },
        }
    )
    db = _db(job, tracks=_disc_tracks(job))
    app, admin_token, _ = _make_app(signing_key, db, placement=None)

    with TestClient(app) as client:
        r = client.delete(f"/api/jobs/{JOB_ID}/identity/pin", headers=_auth(admin_token))

    assert r.status_code == 200
    assert claims_of(job).pin == {}
    assert r.json()["pin"] == {}
    assert db.locked == ["jobs"]  # the job row is locked before settling


def test_clear_pin_settles_and_announces_what_changed(signing_key: bytes) -> None:
    """Clearing the pin settles the job: stored claims never yet applied to the tracks land now, and both events
    fire."""
    job = _job(
        meta={
            "identity": {"external_ids": {"imdb": "tt1"}},
            "identity_claims": {
                "sources": {
                    TMDB_SOURCE: {
                        "status": "ok",
                        "suggestion": False,
                        "tracks": {"0": {"role": "episode", "season": 1, "episode": 3, "episode_name": "Ep3"}},
                    }
                },
                "pin": {"episode": TMDB_SOURCE},
            },
        }
    )
    tracks = _disc_tracks(job)
    db = _db(job, tracks=tracks)
    hub = _Hub()
    app, admin_token, _ = _make_app(signing_key, db, hub=hub, placement=None)

    with TestClient(app) as client:
        r = client.delete(f"/api/jobs/{JOB_ID}/identity/pin", headers=_auth(admin_token))

    assert r.status_code == 200
    identity_events = [e for e in hub.events if e["event_type"] == "job.identity_updated"]
    assert len(identity_events) == 1
    track_events = [e for e in hub.events if e["event_type"] == "track.updated"]
    assert any(e["payload"]["track_id"] == tracks[0].id for e in track_events)
    track_0 = next(t for t in db.rows["tracks"] if t.source_ref == "0")
    assert track_0.episode_number == 3


def test_clear_pin_when_nothing_pinned_is_a_noop(signing_key: bytes) -> None:
    job = _job()
    db = _db(job, tracks=_disc_tracks(job))
    hub = _Hub()
    app, admin_token, _ = _make_app(signing_key, db, hub=hub, placement=None)

    with TestClient(app) as client:
        r = client.delete(f"/api/jobs/{JOB_ID}/identity/pin", headers=_auth(admin_token))

    assert r.status_code == 200
    assert claims_of(job).pin == {}
    assert hub.events == []


# --- DELETE /identity/match -----------------------------------------------------


def test_clear_match_takes_the_placements_off_and_keeps_a_hand_set_track(signing_key: bytes) -> None:
    """Clear episodes: the stored episode results and the pin go, the settle unplaces every track they placed, a
    hand-set track keeps its manual claim, the job is no longer unsure, and the events fire."""
    job = _job(
        meta={
            "identity": {"external_ids": {"imdb": "tt1"}},
            "identity_claims": {
                "sources": {
                    TMDB_SOURCE: {
                        "status": "ok",
                        "suggestion": True,
                        "inputs": {"show_id": "5084"},
                        "tracks": {
                            "0": {"role": "episode", "season": 1, "episode": 3, "episode_name": "Ep3"},
                            "1": {"role": "episode", "season": 1, "episode": 4, "episode_name": "Ep4"},
                        },
                    },
                    "manual": {"status": "ok", "tracks": {"1": {"role": "episode", "season": 1, "episode": 9}}},
                },
                "pin": {"episode": TMDB_SOURCE},
                "unsure": True,
            },
        }
    )
    tracks = _disc_tracks(job)
    # Track 0 carries the guess an earlier settle put on it.
    tracks[0].role, tracks[0].season, tracks[0].episode_number, tracks[0].episode_name = "episode", 1, 3, "Ep3"
    tracks[0].identity_provenance = {k: TMDB_SOURCE for k in ("role", "season", "episode_number", "episode_name")}
    db = _db(job, tracks=tracks)
    hub = _Hub()
    app, admin_token, _ = _make_app(signing_key, db, hub=hub, placement=None)
    with TestClient(app) as client:
        r = client.delete(f"/api/jobs/{JOB_ID}/identity/match", headers=_auth(admin_token))
    assert r.status_code == 200
    assert db.locked == ["jobs"]
    claims = claims_of(job)
    assert set(claims.sources) == {"hint:volume_label", "manual"} and claims.pin == {} and claims.unsure is False
    assert r.json()["pin"] == {}
    track_0 = next(t for t in db.rows["tracks"] if t.source_ref == "0")
    track_1 = next(t for t in db.rows["tracks"] if t.source_ref == "1")
    assert track_0.episode_number is None
    assert track_1.episode_number == 9  # the operator's placement survives
    identity_events = [e for e in hub.events if e["event_type"] == "job.identity_updated"]
    assert len(identity_events) == 1
    assert any(e["payload"]["track_id"] == track_0.id for e in hub.events if e["event_type"] == "track.updated")


def test_clear_match_keeps_the_disc_map_placements(signing_key: bytes) -> None:
    """Clearing episodes forgets only the episode matcher's results: the disc map's (TheDiscDB) claims stay and
    keep their tracks placed."""
    job = _job(
        meta={
            "identity_claims": {
                "sources": {
                    "placement:disc_map": {
                        "status": "ok",
                        "tracks": {"0": {"role": "episode", "season": 1, "episode": 1, "episode_name": "Pilot"}},
                    },
                    TMDB_SOURCE: {
                        "status": "ok",
                        "tracks": {"1": {"role": "episode", "season": 1, "episode": 2}},
                    },
                },
                "pin": {"episode": TMDB_SOURCE},
            },
        }
    )
    tracks = _disc_tracks(job)
    db = _db(job, tracks=tracks)
    app, admin_token, _ = _make_app(signing_key, db, placement=None)
    with TestClient(app) as client:
        r = client.delete(f"/api/jobs/{JOB_ID}/identity/match", headers=_auth(admin_token))
    assert r.status_code == 200
    claims = claims_of(job)
    assert set(claims.sources) == {"hint:volume_label", "placement:disc_map"} and claims.pin == {}
    track_0 = next(t for t in db.rows["tracks"] if t.source_ref == "0")
    track_1 = next(t for t in db.rows["tracks"] if t.source_ref == "1")
    assert (track_0.episode_number, track_0.episode_name) == (1, "Pilot")
    assert track_0.identity_provenance["episode_number"] == "placement:disc_map"
    assert track_1.episode_number is None


def test_clear_match_when_nothing_matched_is_a_noop(signing_key: bytes) -> None:
    job = _job()
    db = _db(job, tracks=_disc_tracks(job))
    app, admin_token, _ = _make_app(signing_key, db, placement=None)
    with TestClient(app) as client:
        r = client.delete(f"/api/jobs/{JOB_ID}/identity/match", headers=_auth(admin_token))
    assert r.status_code == 200
    assert set(claims_of(job).sources) == {"hint:volume_label"}
    assert claims_of(job).episodes_cleared is True  # the startup sweep leaves it alone


def test_clear_match_invalidates_an_in_flight_run_and_releases_it(signing_key: bytes) -> None:
    job = _job()
    db = _db(job, tracks=_disc_tracks(job))
    runner = _FakePlacement([FakeProvider(seasons={1: _season(1, DISTINCT)})])
    app, admin_token, _ = _make_app(signing_key, db, placement=runner)
    with TestClient(app) as client:
        r = client.delete(f"/api/jobs/{JOB_ID}/identity/match", headers=_auth(admin_token))
    assert r.status_code == 200
    assert runner.invalidate_calls == [JOB_ID] and runner.release_calls == [JOB_ID]
    assert runner.release_reruns == [False]  # the clear is not undone by a rerun


def test_clear_match_unknown_job_404_and_reader_403(signing_key: bytes) -> None:
    db = _db()
    app, admin_token, _ = _make_app(signing_key, db, placement=None)
    with TestClient(app) as client:
        assert client.delete(f"/api/jobs/{JOB_ID}/identity/match", headers=_auth(admin_token)).status_code == 404
    job = _job()
    db = _db(job, tracks=_disc_tracks(job))
    app, _, guest_token = _make_app(signing_key, db, placement=None)
    with TestClient(app) as client:
        assert client.delete(f"/api/jobs/{JOB_ID}/identity/match", headers=_auth(guest_token)).status_code == 403


def test_clear_pin_unknown_job_404(signing_key: bytes) -> None:
    db = _db()
    app, admin_token, _ = _make_app(signing_key, db, placement=None)
    with TestClient(app) as client:
        r = client.delete(f"/api/jobs/{JOB_ID}/identity/pin", headers=_auth(admin_token))
    assert r.status_code == 404


def test_clear_pin_reader_forbidden_403(signing_key: bytes) -> None:
    job = _job()
    db = _db(job, tracks=_disc_tracks(job))
    app, _, guest_token = _make_app(signing_key, db, placement=None)
    with TestClient(app) as client:
        r = client.delete(f"/api/jobs/{JOB_ID}/identity/pin", headers=_auth(guest_token))
    assert r.status_code == 403


# --- GET /identity/episodes ------------------------------------------------------


def test_episodes_browse_happy_path(signing_key: bytes) -> None:
    job = _job()
    db = _db(job)
    provider = FakeProvider(seasons={1: _season(1, DISTINCT)})
    runner = _FakePlacement([provider])
    app, admin_token, _ = _make_app(signing_key, db, placement=runner)

    with TestClient(app) as client:
        r = client.get(
            f"/api/jobs/{JOB_ID}/identity/episodes",
            params={"source": "tmdb", "season": 1},
            headers=_auth(admin_token),
        )

    assert r.status_code == 200
    body = r.json()
    assert body["source_id"] == "placement:episode_runtime:tmdb"
    assert body["show_id"] == "100"
    assert body["season"] == 1
    assert len(body["episodes"]) == len(DISTINCT)
    assert body["episodes"][0]["number"] == 1


def test_episodes_browse_unknown_job_404(signing_key: bytes) -> None:
    db = _db()
    runner = _FakePlacement([FakeProvider()])
    app, admin_token, _ = _make_app(signing_key, db, placement=runner)
    with TestClient(app) as client:
        r = client.get(
            f"/api/jobs/{JOB_ID}/identity/episodes",
            params={"source": "tmdb", "season": 1},
            headers=_auth(admin_token),
        )
    assert r.status_code == 404


def test_episodes_browse_no_placement_runner_503(signing_key: bytes) -> None:
    job = _job()
    db = _db(job)
    app, admin_token, _ = _make_app(signing_key, db, placement=None)
    with TestClient(app) as client:
        r = client.get(
            f"/api/jobs/{JOB_ID}/identity/episodes",
            params={"source": "tmdb", "season": 1},
            headers=_auth(admin_token),
        )
    assert r.status_code == 503


def test_episodes_browse_no_show_id_404(signing_key: bytes) -> None:
    """No id cached (the job's metadata only has `imdb`), so
    `resolve_show_id` is called directly; it returns `None` -> 404."""
    job = _job()
    db = _db(job)
    provider = FakeProvider(show_id=None)
    runner = _FakePlacement([provider])
    app, admin_token, _ = _make_app(signing_key, db, placement=runner)
    with TestClient(app) as client:
        r = client.get(
            f"/api/jobs/{JOB_ID}/identity/episodes",
            params={"source": "tmdb", "season": 1},
            headers=_auth(admin_token),
        )
    assert r.status_code == 404
    assert "resolve_show_id" in provider.calls


def test_episodes_browse_uses_cached_id_skips_resolve_show_id(signing_key: bytes) -> None:
    """When the id is already cached, `resolve_show_id` is never called."""
    job = _job(meta={"identity": {"external_ids": {"imdb": "tt1", "tmdb": "cached-100"}}})
    db = _db(job)
    provider = FakeProvider(seasons={1: _season(1, DISTINCT)})
    runner = _FakePlacement([provider])
    app, admin_token, _ = _make_app(signing_key, db, placement=runner)
    with TestClient(app) as client:
        r = client.get(
            f"/api/jobs/{JOB_ID}/identity/episodes",
            params={"source": "tmdb", "season": 1},
            headers=_auth(admin_token),
        )
    assert r.status_code == 200
    assert r.json()["show_id"] == "cached-100"
    assert "resolve_show_id" not in provider.calls


def test_episodes_browse_resolve_show_id_miss_404(signing_key: bytes) -> None:
    """`resolve_show_id` raising `LookupMiss` (not just returning `None`)
    is also a 404, not a 502 -- it's a definitive "no such show", not a
    transient failure."""
    job = _job()
    db = _db(job)
    provider = FakeProvider(resolve_error=LookupMiss("no such show"))
    runner = _FakePlacement([provider])
    app, admin_token, _ = _make_app(signing_key, db, placement=runner)
    with TestClient(app) as client:
        r = client.get(
            f"/api/jobs/{JOB_ID}/identity/episodes",
            params={"source": "tmdb", "season": 1},
            headers=_auth(admin_token),
        )
    assert r.status_code == 404


def test_episodes_browse_resolve_show_id_source_error_502(signing_key: bytes) -> None:
    """A transient failure resolving the show id (not yet cached) is a
    502 naming the provider, not a misleading 404."""
    job = _job()
    db = _db(job)
    provider = FakeProvider(resolve_error=LookupError("timeout"))
    runner = _FakePlacement([provider])
    app, admin_token, _ = _make_app(signing_key, db, placement=runner)
    with TestClient(app) as client:
        r = client.get(
            f"/api/jobs/{JOB_ID}/identity/episodes",
            params={"source": "tmdb", "season": 1},
            headers=_auth(admin_token),
        )
    assert r.status_code == 502
    assert "tmdb" in r.json()["detail"]


def test_episodes_browse_configured_reason_409(signing_key: bytes) -> None:
    job = _job()
    db = _db(job)
    db.rows["config"] = [Config(id=1)]
    provider = FakeProvider()
    runner = _FakePlacement([provider])
    app, admin_token, _ = _make_app(signing_key, db, placement=runner)
    with TestClient(app) as client:
        r = client.get(
            f"/api/jobs/{JOB_ID}/identity/episodes",
            params={"source": "tmdb", "season": 1},
            headers=_auth(admin_token),
        )
    assert r.status_code == 409
    assert r.json()["detail"] == "tmdb: no tmdb key configured"
    assert provider.calls == []


def test_episodes_browse_backing_off_503(signing_key: bytes) -> None:
    job = _job()
    db = _db(job)
    provider = FakeProvider(backing_off=True)
    runner = _FakePlacement([provider])
    app, admin_token, _ = _make_app(signing_key, db, placement=runner)
    with TestClient(app) as client:
        r = client.get(
            f"/api/jobs/{JOB_ID}/identity/episodes",
            params={"source": "tmdb", "season": 1},
            headers=_auth(admin_token),
        )
    assert r.status_code == 503
    assert r.json()["detail"] == "svc backing off, next try in 5 s"


def test_episodes_browse_season_miss_404(signing_key: bytes) -> None:
    job = _job()
    db = _db(job)
    provider = FakeProvider(seasons={})  # season 1 not present -> LookupMiss
    runner = _FakePlacement([provider])
    app, admin_token, _ = _make_app(signing_key, db, placement=runner)
    with TestClient(app) as client:
        r = client.get(
            f"/api/jobs/{JOB_ID}/identity/episodes",
            params={"source": "tmdb", "season": 1},
            headers=_auth(admin_token),
        )
    assert r.status_code == 404


def test_episodes_browse_source_error_502(signing_key: bytes) -> None:
    job = _job()
    db = _db(job)
    provider = FakeProvider(seasons={1: _season(1, DISTINCT)}, error=LookupError("timeout"))
    runner = _FakePlacement([provider])
    app, admin_token, _ = _make_app(signing_key, db, placement=runner)
    with TestClient(app) as client:
        r = client.get(
            f"/api/jobs/{JOB_ID}/identity/episodes",
            params={"source": "tmdb", "season": 1},
            headers=_auth(admin_token),
        )
    assert r.status_code == 502
    assert "tmdb" in r.json()["detail"]


@pytest.mark.parametrize("where", ["season", "resolve_show_id"])
def test_episodes_browse_unexpected_exception_502(
    signing_key: bytes, where: str, caplog: pytest.LogCaptureFixture
) -> None:
    """Any unexpected provider exception maps to 502, logged with its
    traceback, instead of a 500."""
    job = _job(meta={})  # no cached show id: resolve_show_id runs
    db = _db(job)
    if where == "season":
        provider = FakeProvider(seasons={1: _season(1, DISTINCT)}, error=RuntimeError("boom"))
    else:
        provider = FakeProvider(resolve_error=RuntimeError("boom"))
    runner = _FakePlacement([provider])
    app, admin_token, _ = _make_app(signing_key, db, placement=runner)
    with TestClient(app) as client:
        r = client.get(
            f"/api/jobs/{JOB_ID}/identity/episodes",
            params={"source": "tmdb", "season": 1},
            headers=_auth(admin_token),
        )
    assert r.status_code == 502
    assert r.json()["detail"] == "tmdb: unexpected error"
    assert "Traceback" in caplog.text


def test_episodes_browse_never_offers_a_movie_tmdb_id_as_a_show_id(signing_key: bytes) -> None:
    job = _job(meta={"identity": {"external_ids": {"imdb": "tt1", "tmdb": "1749913", "tmdb_kind": "movie"}}})
    db = _db(job)
    provider = FakeProvider(seasons={1: _season(1, DISTINCT)}, show_id="5084")
    app, admin_token, _ = _make_app(signing_key, db, placement=_FakePlacement([provider]))

    with TestClient(app) as client:
        r = client.get(
            f"/api/jobs/{JOB_ID}/identity/episodes",
            params={"source": "tmdb", "season": 1},
            headers=_auth(admin_token),
        )

    assert r.status_code == 200
    assert r.json()["show_id"] == "5084"  # resolved afresh, not the movie id


# --- GET /identity/seasons -------------------------------------------------------


def test_seasons_browse_happy_path(signing_key: bytes) -> None:
    job = _job()
    db = _db(job)
    provider = FakeProvider(seasons={1: _season(1, DISTINCT), 2: _season(2, DISTINCT)})
    runner = _FakePlacement([provider])
    app, admin_token, _ = _make_app(signing_key, db, placement=runner)
    with TestClient(app) as client:
        r = client.get(f"/api/jobs/{JOB_ID}/identity/seasons", params={"source": "tmdb"}, headers=_auth(admin_token))
    assert r.status_code == 200
    assert r.json() == {"source_id": "placement:episode_runtime:tmdb", "show_id": "100", "seasons": [1, 2]}


def test_seasons_browse_without_show_id_404(signing_key: bytes) -> None:
    job = _job()
    db = _db(job)
    runner = _FakePlacement([FakeProvider(show_id=None)])
    app, admin_token, _ = _make_app(signing_key, db, placement=runner)
    with TestClient(app) as client:
        r = client.get(f"/api/jobs/{JOB_ID}/identity/seasons", params={"source": "tmdb"}, headers=_auth(admin_token))
    assert r.status_code == 404


def test_seasons_browse_without_placement_runner_503(signing_key: bytes) -> None:
    app, admin_token, _ = _make_app(signing_key, _db(_job()), placement=None)
    with TestClient(app) as client:
        r = client.get(f"/api/jobs/{JOB_ID}/identity/seasons", params={"source": "tmdb"}, headers=_auth(admin_token))
    assert r.status_code == 503


def test_seasons_browse_source_error_502(signing_key: bytes) -> None:
    class _Failing(FakeProvider):
        async def seasons(self, show_id: str) -> list[int]:
            raise LookupError("timeout")

    runner = _FakePlacement([_Failing()])
    app, admin_token, _ = _make_app(signing_key, _db(_job()), placement=runner)
    with TestClient(app) as client:
        r = client.get(f"/api/jobs/{JOB_ID}/identity/seasons", params={"source": "tmdb"}, headers=_auth(admin_token))
    assert r.status_code == 502
    assert "tmdb" in r.json()["detail"]


def test_seasons_browse_show_miss_404(signing_key: bytes) -> None:
    class _Gone(FakeProvider):
        async def seasons(self, show_id: str) -> list[int]:
            raise LookupMiss("no such show")

    runner = _FakePlacement([_Gone()])
    app, admin_token, _ = _make_app(signing_key, _db(_job()), placement=runner)
    with TestClient(app) as client:
        r = client.get(f"/api/jobs/{JOB_ID}/identity/seasons", params={"source": "tmdb"}, headers=_auth(admin_token))
    assert r.status_code == 404
    assert r.json()["detail"] == "tmdb: show not found"


def test_seasons_browse_unexpected_exception_502(signing_key: bytes, caplog: pytest.LogCaptureFixture) -> None:
    class _Boom(FakeProvider):
        async def seasons(self, show_id: str) -> list[int]:
            raise RuntimeError("boom")

    runner = _FakePlacement([_Boom()])
    app, admin_token, _ = _make_app(signing_key, _db(_job()), placement=runner)
    with TestClient(app) as client:
        r = client.get(f"/api/jobs/{JOB_ID}/identity/seasons", params={"source": "tmdb"}, headers=_auth(admin_token))
    assert r.status_code == 502
    assert r.json()["detail"] == "tmdb: unexpected error"
    assert "Traceback" in caplog.text
