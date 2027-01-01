"""Claim storage on Job.metadata_json, the manual / preset recorders and re-identify clearing."""

from datetime import datetime, timezone
from typing import Any

import pytest

from arm_common import Config, DiscType, Job, JobStatus, MediaType, Track, TrackKind, TrackRole
from arm_common.schemas.identity import IdentityClaims, JobClaim, SourceClaims, TrackClaim

from arm_backend.identify.resolve.claims import (
    claims_of,
    clear_for_reidentify,
    forget_work_ids,
    clear_pin,
    drop_source,
    forget_placements,
    forget_placements_outside,
    forget_show_ids,
    preferred_titles,
    put_source,
    record_manual_job,
    record_manual_track,
    record_preset,
    record_preset_drop,
    reset_for_reidentify,
    revert_manual_track,
    set_pin,
    set_unsure,
    state_manual_job,
)
from arm_backend.identify.resolve.precedence import (
    DISC_MAP_PREFIX,
    HINT_PREFIX,
    ID_FILL_SOURCE,
    MANUAL,
    PLACEMENT_PREFIX,
    PRESET,
    WORK_PREFIX,
    ClaimTier,
    known_tier,
)
from arm_backend.identify.profiles import IdentifyProfileId
from arm_backend.identify.stored import claim_ranks, disabled_sources, forget_placements_of_other_kinds

NOW = datetime(2026, 12, 10, tzinfo=timezone.utc)
RUNTIME = f"{PLACEMENT_PREFIX}episode_runtime"


def _job(meta: dict | None = None, **kw) -> Job:
    return Job(
        id="job_1",
        drive_id="drv_1",
        disc_type=DiscType.BLURAY,
        status=JobStatus.IDENTIFIED,
        metadata_json=meta or {},
        **kw,
    )


def _track(ref: str, excluded: bool = False) -> Track:
    return Track(
        id=f"trk_{ref}", job_id="job_1", kind=TrackKind.VIDEO_TITLE, index=int(ref), source_ref=ref, excluded=excluded
    )


def test_claims_of_empty_and_corrupt(caplog) -> None:
    assert claims_of(_job()).sources == {}
    assert claims_of(_job({"identity_claims": {"sources": "garbage"}})).sources == {}
    assert "identity_claims invalid" in caplog.text


def test_put_source_stores_and_reassigns_dict() -> None:
    job = _job({"scan_result": {"x": 1}})
    before = job.metadata_json
    put_source(job, f"{WORK_PREFIX}thediscdb", SourceClaims(tracks={"1": TrackClaim(episode=3)}))
    assert job.metadata_json is not before
    assert job.metadata_json["scan_result"] == {"x": 1}
    assert job.metadata_json["identity_claims"]["sources"][f"{WORK_PREFIX}thediscdb"]["tracks"]["1"] == {"episode": 3}


def test_drop_source_forgets_one_source_and_leaves_the_rest() -> None:
    job = _job()
    put_source(job, f"{WORK_PREFIX}weighted_search", SourceClaims(job=JobClaim(title="Heat")))
    put_source(job, "hint:volume_label", SourceClaims(job=JobClaim(title="Heat")))
    before = job.metadata_json
    drop_source(job, "work:missing")
    assert job.metadata_json is before
    drop_source(job, f"{WORK_PREFIX}weighted_search")
    assert set(claims_of(job).sources) == {"hint:volume_label"}


REQUEST = {"show_id": "77", "season": 1, "disc_number": 2}


def _good(job: Job) -> None:
    put_source(job, RUNTIME, SourceClaims(inputs={**REQUEST, "tolerance": 60}, tracks={"1": TrackClaim(episode=3)}))


def test_put_source_error_on_the_same_request_keeps_last_good() -> None:
    job = _job()
    _good(job)
    put_source(
        job, RUNTIME, SourceClaims(status="error", inputs={**REQUEST, "tolerance": 90}, detail="boom", run_at=NOW)
    )
    kept = claims_of(job).sources[RUNTIME]
    assert kept.status == "ok" and kept.tracks["1"].episode == 3
    assert kept.extra["last_error"] == {"at": NOW.isoformat(), "detail": "boom"}
    put_source(job, RUNTIME, SourceClaims(status="error", inputs=REQUEST))
    assert claims_of(job).sources[RUNTIME].extra["last_error"] == {"at": None, "detail": None}


@pytest.mark.parametrize("change", [{"season": 2}, {"show_id": "78"}, {"disc_number": 3}])
def test_put_source_error_on_another_request_replaces_last_good(change: dict[str, Any]) -> None:
    job = _job()
    _good(job)
    put_source(job, RUNTIME, SourceClaims(status="error", inputs={**REQUEST, **change}, detail="boom"))
    stored = claims_of(job).sources[RUNTIME]
    assert stored.status == "error" and stored.tracks == {}


def test_put_source_error_replaces_anything_but_ok() -> None:
    job = _job()
    put_source(job, RUNTIME, SourceClaims(status="miss", inputs=REQUEST))
    put_source(job, RUNTIME, SourceClaims(status="error", inputs=REQUEST, detail="boom"))
    assert claims_of(job).sources[RUNTIME].status == "error"
    put_source(job, RUNTIME, SourceClaims(status="ok", inputs={"show_id": 1}))
    put_source(job, RUNTIME, SourceClaims(status="ok", inputs={"show_id": 2}))
    assert claims_of(job).sources[RUNTIME].inputs == {"show_id": 2}


def test_put_source_error_drops_claims_made_for_a_forgotten_show() -> None:
    job = _job()
    _good(job)
    forget_show_ids(job)
    put_source(job, RUNTIME, SourceClaims(status="error", inputs=REQUEST, detail="boom"))
    assert claims_of(job).sources[RUNTIME].status == "error"


def test_put_source_placement_lifts_episodes_cleared() -> None:
    job = _job()
    forget_placements(job, RUNTIME)
    assert claims_of(job).episodes_cleared
    put_source(job, f"{WORK_PREFIX}x", SourceClaims())
    assert claims_of(job).episodes_cleared
    put_source(job, RUNTIME, SourceClaims())
    assert not claims_of(job).episodes_cleared


def test_record_manual_track_skips_restated_and_merges() -> None:
    job, track = _job(), _track("1")
    assert record_manual_track(job, track, {"excluded": False}) is False
    assert record_manual_track(job, track, {"excluded": True, "title": "T"}) is True
    assert record_manual_track(job, track, {"episode_number": 4}) is True
    manual = claims_of(job).sources[MANUAL].tracks["1"]
    assert (manual.selected, manual.title, manual.episode) == (False, "T", 4)
    track.identity_provenance = {"title": MANUAL}
    track.title = "T"
    assert record_manual_track(job, track, {"title": "T"}) is True
    assert record_manual_track(job, track, {"excluded": None}) is True
    assert claims_of(job).sources[MANUAL].tracks["1"].selected is None


def test_revert_manual_track() -> None:
    job, track = _job(), _track("1")
    revert_manual_track(job, "1", ["title"])  # no manual source
    record_manual_track(job, track, {"title": "T", "episode_number": 2})
    revert_manual_track(job, "9", ["title"])  # unknown ref
    revert_manual_track(job, "1", ["title"])
    assert claims_of(job).sources[MANUAL].tracks["1"].episode == 2
    revert_manual_track(job, "1", ["episode_number"])
    assert claims_of(job).sources[MANUAL].tracks == {}


def test_record_manual_job_identity_fields() -> None:
    job = _job()
    ids = {"tmdb": "603", "tmdb_kind": "movie"}
    edits = {"title": "Matrix", "year": 1999, "media_type": MediaType.MOVIE, "external_ids": ids, "poster_url": "u"}
    assert record_manual_job(job, edits) is True
    manual = claims_of(job).sources[MANUAL].job
    assert (manual.title, manual.year, manual.media_type, manual.poster_url) == ("Matrix", 1999, MediaType.MOVIE, "u")
    assert manual.external_ids is not None and manual.external_ids.get("tmdb") == "603"
    assert record_manual_job(job, {"external_ids": ids}) is False  # same claim again


def test_record_manual_job_restated_unless_kept() -> None:
    job = _job({"identity": {"external_ids": {"tmdb": "603", "imdb": None}}}, title="Matrix")
    assert record_manual_job(job, {"title": "Matrix"}) is False
    assert record_manual_job(job, {"external_ids": {"tmdb": "603"}}) is False
    assert record_manual_job(job, {"title": "Matrix"}, keep_restated=True) is True
    job.identity_provenance = {"title": MANUAL}
    assert record_manual_job(job, {"title": "Matrix", "season": 2}) is True


def test_record_manual_job_clear() -> None:
    job = _job(title="Old")
    record_manual_job(job, {"year": 2000, "season": 1})
    assert record_manual_job(job, {"year": None}) is True
    assert claims_of(job).sources[MANUAL].job.model_fields_set == {"season"}
    assert record_manual_job(job, {"year": None}) is False
    # Clearing a field the operator never claimed changes no claim and leaves the job to the next settle.
    assert record_manual_job(job, {"title": None, "end_year": None}) is False
    assert job.title == "Old"


def test_state_manual_job_stores_a_null_as_the_operator_stating_it_empty() -> None:
    job = _job()
    record_manual_job(job, {"season": 2})
    assert state_manual_job(job, {"title": "T", "year": None}) is True
    assert claims_of(job).sources[MANUAL].job.model_dump(exclude_unset=True) == {
        "season": 2,
        "title": "T",
        "year": None,
    }
    assert state_manual_job(job, {"title": "T", "year": None}) is False


def test_forget_placements_forgets_only_the_method_given() -> None:
    job = _job()
    put_source(job, f"{RUNTIME}:tmdb", SourceClaims())
    put_source(job, DISC_MAP_PREFIX, SourceClaims())
    put_source(job, f"{WORK_PREFIX}a", SourceClaims())
    record_manual_job(job, {"season": 2})
    set_pin(job, "episode", f"{RUNTIME}:tmdb")
    assert forget_placements(job, f"{RUNTIME}:") is True
    claims = claims_of(job)
    assert set(claims.sources) == {DISC_MAP_PREFIX, f"{WORK_PREFIX}a", MANUAL}
    assert claims.pin == {} and claims.episodes_cleared
    assert forget_placements(job, f"{RUNTIME}:") is False


def test_forget_placements_outside_keeps_the_named_methods_and_every_other_source() -> None:
    job = _job()
    for source in (f"{RUNTIME}:tmdb", f"{RUNTIME}:tvdb", DISC_MAP_PREFIX, f"{PLACEMENT_PREFIX}feature_classes"):
        put_source(job, source, SourceClaims())
    put_source(job, f"{WORK_PREFIX}a", SourceClaims())
    record_manual_job(job, {"season": 2})
    set_pin(job, "episode", f"{RUNTIME}:tmdb")
    set_unsure(job, True)
    assert forget_placements_outside(job, ("disc_map", "feature_classes")) is True
    claims = claims_of(job)
    assert set(claims.sources) == {DISC_MAP_PREFIX, f"{PLACEMENT_PREFIX}feature_classes", f"{WORK_PREFIX}a", MANUAL}
    # The operator's pin and the flags are not a placement result: they stay.
    assert claims.pin == {"episode": f"{RUNTIME}:tmdb"} and claims.unsure and not claims.episodes_cleared
    assert forget_placements_outside(job, ("disc_map", "feature_classes")) is False


@pytest.mark.parametrize(
    ("media_type", "kept"),
    [
        (MediaType.MOVIE, {DISC_MAP_PREFIX, f"{PLACEMENT_PREFIX}feature_classes"}),
        (MediaType.TV, {DISC_MAP_PREFIX, f"{RUNTIME}:tmdb"}),
        (MediaType.MUSIC, {f"{PLACEMENT_PREFIX}track_listing"}),
    ],
)
def test_a_new_kind_forgets_what_the_other_kinds_methods_placed(media_type: MediaType, kept: set[str]) -> None:
    job = _job()
    every = (
        f"{RUNTIME}:tmdb",
        DISC_MAP_PREFIX,
        f"{PLACEMENT_PREFIX}feature_classes",
        f"{PLACEMENT_PREFIX}track_listing",
    )
    for source in every:
        put_source(job, source, SourceClaims())
    assert forget_placements_of_other_kinds(job, media_type) is True
    assert set(claims_of(job).sources) == kept
    assert forget_placements_of_other_kinds(job, media_type) is False


@pytest.mark.parametrize("media_type", [None, MediaType.DATA])
def test_a_kind_no_profile_places_forgets_nothing(media_type: MediaType | None) -> None:
    job = _job()
    put_source(job, f"{RUNTIME}:tmdb", SourceClaims())
    assert forget_placements_of_other_kinds(job, media_type) is False
    assert set(claims_of(job).sources) == {f"{RUNTIME}:tmdb"}


def test_forget_placements_clears_unsure_and_pin() -> None:
    job = _job({"identity_claims": {"unsure": True, "episodes_cleared": True, "pin": {"episode": "x"}}})
    assert forget_placements(job, RUNTIME) is True
    assert forget_placements(_job({"identity_claims": {"unsure": True, "episodes_cleared": True}}), RUNTIME) is True


def test_pin_set_and_clear() -> None:
    job = _job()
    clear_pin(job, "episode")
    assert "identity_claims" not in job.metadata_json
    set_pin(job, "episode", RUNTIME)
    assert claims_of(job).pin == {"episode": RUNTIME}
    clear_pin(job, "episode")
    assert claims_of(job).pin == {}


def test_record_preset_and_drop() -> None:
    job = _job()
    record_preset(job, [_track("1"), _track("2", excluded=True)], now=NOW)
    preset = claims_of(job).sources[PRESET]
    assert (preset.tracks["1"].selected, preset.tracks["2"].selected, preset.run_at) == (True, False, NOW)
    put_source(job, f"{WORK_PREFIX}a", SourceClaims(tracks={"1": TrackClaim(selected=True, episode=1)}))
    record_manual_track(job, _track("1"), {"excluded": False, "title": "Mine"})
    record_preset_drop(job, ["1"], now=NOW)
    claims = claims_of(job)
    assert claims.sources[PRESET].tracks["1"].selected is False
    assert "selected" not in claims.sources[f"{WORK_PREFIX}a"].tracks["1"].model_fields_set
    assert claims.sources[f"{WORK_PREFIX}a"].tracks["1"].episode == 1
    assert claims.sources[MANUAL].tracks["1"].title == "Mine"


def _full() -> IdentityClaims:
    names = [MANUAL, PRESET, f"{WORK_PREFIX}x", f"{HINT_PREFIX}y", RUNTIME, DISC_MAP_PREFIX]
    return IdentityClaims(sources={n: SourceClaims(job=JobClaim(year=1)) for n in names}, pin={"episode": RUNTIME})


def test_clear_for_reidentify_keeps_manual() -> None:
    result = clear_for_reidentify(_full(), discard_manual=False)
    assert set(result.sources) == {MANUAL, PRESET}
    assert result.pin == {"episode": RUNTIME}


def test_clear_for_reidentify_discard_manual() -> None:
    result = clear_for_reidentify(_full(), discard_manual=True)
    assert set(result.sources) == {PRESET}


def test_reset_for_reidentify_stores_the_cleared_claims() -> None:
    job = _job()
    job.metadata_json = {"identity_claims": _full().model_dump(mode="json")}
    reset_for_reidentify(job, discard_manual=False)
    assert set(claims_of(job).sources) == {MANUAL, PRESET}


def test_preferred_titles_reads_the_disc_map_main_tracks() -> None:
    job = _job()
    assert preferred_titles(job) == frozenset()
    tracks = {"1": TrackClaim(role=TrackRole.MAIN), "2": TrackClaim(role=TrackRole.EXTRA), "3": TrackClaim(episode=1)}
    put_source(job, DISC_MAP_PREFIX, SourceClaims(tracks=tracks))
    put_source(job, RUNTIME, SourceClaims(tracks={"4": TrackClaim(role=TrackRole.MAIN)}))
    assert preferred_titles(job) == frozenset({"1"})


def test_set_unsure_reports_a_change_only() -> None:
    job = _job()
    assert set_unsure(job, False) is False
    assert set_unsure(job, True) is True
    assert claims_of(job).unsure is True
    assert set_unsure(job, True) is False


def test_forget_show_ids_clears_placement_inputs_only() -> None:
    job = _job()
    put_source(job, RUNTIME, SourceClaims(inputs={"show_id": "77", "season": 1}))
    put_source(job, f"{PLACEMENT_PREFIX}other", SourceClaims(inputs={"show_id": None}))
    put_source(job, f"{WORK_PREFIX}weighted_search", SourceClaims(inputs={"show_id": "5"}))
    before = job.metadata_json
    forget_show_ids(job)
    sources = claims_of(job).sources
    assert sources[RUNTIME].inputs == {"show_id": None, "season": 1}
    assert sources[f"{WORK_PREFIX}weighted_search"].inputs == {"show_id": "5"}
    assert job.metadata_json is not before
    stored = job.metadata_json
    forget_show_ids(job)
    assert job.metadata_json is stored


def test_a_reidentify_replaces_the_id_fill() -> None:
    claims = IdentityClaims.model_validate({"sources": {ID_FILL_SOURCE: {"job": {"external_ids": {"tvdb": "1"}}}}})
    assert clear_for_reidentify(claims, discard_manual=False).sources == {}
    assert known_tier(ID_FILL_SOURCE) is ClaimTier.FILL and ClaimTier.WORK < ClaimTier.FILL < ClaimTier.HINT
    assert ID_FILL_SOURCE not in claim_ranks(Config(id=1), IdentifyProfileId.TV)


def test_forget_work_ids_changes_nothing_without_work_or_fill_ids() -> None:
    job = Job(id="j", drive_id="d", disc_type=DiscType.DVD, status=JobStatus.IDENTIFIED, metadata_json={})
    put_source(job, MANUAL, SourceClaims(job=JobClaim(external_ids={"imdb": "tt1"})))
    put_source(job, f"{WORK_PREFIX}weighted_search", SourceClaims(job=JobClaim(title="T")))
    before = job.metadata_json
    forget_work_ids(job)
    assert job.metadata_json is before


# --- Ranks and unchecked sources from the TV shows list ---------------------------------------------------------

RUNTIME_TMDB = "placement:episode_runtime:tmdb"
RUNTIME_TVDB = "placement:episode_runtime:tvdb"


def test_the_disc_map_ranks_first_by_default() -> None:
    ranks = claim_ranks(Config(id=1), IdentifyProfileId.TV)
    assert ranks[DISC_MAP_PREFIX] < ranks[RUNTIME_TMDB]
    assert DISC_MAP_PREFIX not in disabled_sources(Config(id=1), IdentifyProfileId.TV)


def test_the_disc_map_ranks_where_thediscdb_sits_in_the_tv_list() -> None:
    cfg = Config(id=1, episode_sources=["tvdb", "thediscdb", "tmdb"])
    ranks = claim_ranks(cfg, IdentifyProfileId.TV)
    assert ranks[RUNTIME_TVDB] < ranks[DISC_MAP_PREFIX] < ranks[RUNTIME_TMDB]
    assert "placement:episode_runtime:thediscdb" not in ranks
    assert disabled_sources(cfg, IdentifyProfileId.TV) == {"placement:episode_runtime:tvmaze"}


def test_the_disc_map_is_unchecked_when_thediscdb_is_not_in_the_tv_list() -> None:
    cfg = Config(id=1, episode_sources=["tmdb", "tvdb"])
    assert DISC_MAP_PREFIX not in claim_ranks(cfg, IdentifyProfileId.TV)
    assert DISC_MAP_PREFIX in disabled_sources(cfg, IdentifyProfileId.TV)


@pytest.mark.parametrize("profile", [IdentifyProfileId.MOVIE, IdentifyProfileId.MUSIC])
def test_the_tv_list_does_not_rank_or_uncheck_a_film_disc_map(profile: IdentifyProfileId) -> None:
    cfg = Config(id=1, episode_sources=["tmdb", "tvdb"])
    ranks = claim_ranks(cfg, profile)
    # Above the first episode provider outright, not tied with it on the source id's spelling.
    assert ranks[DISC_MAP_PREFIX] == -1 < min(r for sid, r in ranks.items() if sid != DISC_MAP_PREFIX)
    assert DISC_MAP_PREFIX not in disabled_sources(cfg, profile)
