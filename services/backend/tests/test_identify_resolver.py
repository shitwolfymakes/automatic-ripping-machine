"""Resolve (precedence over stored claims) and apply (job/track fields with provenance)."""

from __future__ import annotations

import pytest

from arm_common import DiscType, Job, JobStatus, MediaType, Track, TrackKind, TrackStatus
from arm_common.enums import TrackRole
from arm_common.schemas import IdentityFacts
from arm_common.schemas.identity import IdentityClaims, JobClaim, SourceClaims, TrackClaim

from arm_backend.identify.profiles import PROFILES, IdentifyProfileId
from arm_backend.identify.resolve.apply import apply_identity
from arm_backend.identify.resolve.precedence import ID_FILL_SOURCE
from arm_backend.identify.resolve.resolver import ResolvedIdentity, PlacementConflict, WinningClaim, resolve
from arm_backend.metadata.base import ProviderRecord, ProviderRef
from arm_common.schemas.video_extension import VideoExtension

TV = PROFILES[IdentifyProfileId.TV]
WORK = "work:weighted_search"
HINT = "hint:label"
DISC_MAP = "placement:disc_map"
EP_A = "placement:ep_a"
EP_B = "placement:ep_b"
EP_C = "placement:ep_c"
SUBS = "placement:episode_subtitles"


def _claims(**sources: SourceClaims) -> IdentityClaims:
    return IdentityClaims(sources=sources)


def _resolve(claims: IdentityClaims, **kw) -> ResolvedIdentity:
    return resolve(claims, profile=TV, **kw)


def _src(sources: dict[str, SourceClaims], pin: dict[str, str] | None = None) -> IdentityClaims:
    return IdentityClaims(sources=sources, pin=pin or {})


def _job(**kw) -> Job:
    kw.setdefault("metadata_json", {})
    return Job(id="job_1", drive_id="d", disc_type=DiscType.BLURAY, status=JobStatus.IDENTIFIED, **kw)


def _track(ref: str = "1", **kw) -> Track:
    return Track(id=f"trk_{ref}", job_id="job_1", kind=TrackKind.VIDEO_TITLE, index=int(ref), source_ref=ref, **kw)


def _apply(job: Job, tracks: list[Track], identity: ResolvedIdentity, record: ProviderRecord | None = None) -> int:
    return apply_identity(job, tracks, identity, provider_record=record)


def _work_claim(**kw) -> SourceClaims:
    ids = {"tmdb": "5084", "tmdb_kind": "tv", "imdb": "tt0071003"}
    job = JobClaim(title="Kolchak", year=1974, media_type=MediaType.TV, external_ids=ids, poster_url="p.jpg")
    return SourceClaims(job=job, **kw)


def _record(**kw) -> ProviderRecord:
    return ProviderRecord(
        title="Kolchak",
        year=1974,
        kind="tv",
        ids={"tmdb": "5084", "tmdb_kind": "tv", "imdb": "tt0071003"},
        overview="A reporter.",
        ref=ProviderRef(provider="tmdb", raw={"id": 5084}),
        **kw,
        extension=VideoExtension(kind="video", facts=IdentityFacts(end_year=1975, genres=["Horror"])),
    )


# --- Job identity fields --------------------------------------------------


def test_work_claim_sets_title_year_kind_ids_poster() -> None:
    job = _job()
    identity = _resolve(_claims(**{WORK: _work_claim()}))
    changed = _apply(job, [], identity, _record())
    assert (job.title, job.year, job.media_type, job.poster_url) == ("Kolchak", 1974, MediaType.TV, "p.jpg")
    section = job.metadata_json["identity"]
    assert section["provider"] == "tmdb"
    assert section["external_ids"] == {"tmdb": "5084", "tmdb_kind": "tv", "imdb": "tt0071003"}
    assert section["overview"] == "A reporter."
    assert section["facts"]["end_year"] == 1975 and section["facts"]["genres"] == ["Horror"]
    assert "identified_at" in section
    assert job.metadata_json["provider_raw"] == {"tmdb": {"id": 5084}}
    assert job.identity_provenance == dict.fromkeys(("title", "year", "media_type", "external_ids", "poster_url"), WORK)
    # The record, title, year, kind and poster; the record already filed the claimed ids.
    assert changed == 5
    assert identity.held_work is False


def test_manual_title_beats_work() -> None:
    claims = _claims(**{WORK: _work_claim(), "manual": SourceClaims(job=JobClaim(title="Kolchak: The Night Stalker"))})
    identity = _resolve(claims)
    assert identity.job["title"] == WinningClaim("Kolchak: The Night Stalker", "manual")
    assert identity.job["year"] == WinningClaim(1974, WORK)
    job = _job()
    _apply(job, [], identity, _record())
    assert job.title == "Kolchak: The Night Stalker"
    assert job.identity_provenance["title"] == "manual"
    assert job.metadata_json["identity"]["provider"] == "tmdb"


def test_hint_title_when_no_work() -> None:
    identity = _resolve(_claims(**{HINT: SourceClaims(job=JobClaim(title="Kolchak", season=1))}))
    job = _job(title="KOLCHAK_S1")
    _apply(job, [], identity, _record())
    assert (job.title, job.season) == ("Kolchak", 1)
    assert job.identity_provenance == {"title": HINT, "season": HINT}
    # A record only travels with a work or manual title.
    assert "identity" not in job.metadata_json


def test_held_work_applied_and_flagged() -> None:
    identity = _resolve(_claims(**{WORK: _work_claim(suggestion=True)}))
    assert identity.held_work is True
    job = _job()
    _apply(job, [], identity)
    assert job.title == "Kolchak"


def test_clean_work_beats_held_work_and_is_not_held() -> None:
    held = SourceClaims(suggestion=True, job=JobClaim(title="Guess"))
    clean = SourceClaims(job=JobClaim(title="Sure"))
    identity = _resolve(_claims(**{"work:a": held, "work:b": clean}))
    assert identity.job["title"] == WinningClaim("Sure", "work:b") and identity.held_work is False


def test_manual_title_over_held_work_is_not_held() -> None:
    claims = _claims(**{WORK: _work_claim(suggestion=True), "manual": SourceClaims(job=JobClaim(title="Mine"))})
    assert _resolve(claims).held_work is False


def test_no_title_is_not_held() -> None:
    assert _resolve(IdentityClaims()).held_work is False


def test_external_ids_and_end_year_without_identity_section_create_one() -> None:
    claim = JobClaim(external_ids={"imdb": "tt1"}, end_year=1999)
    job = _job()
    _apply(job, [], _resolve(_claims(manual=SourceClaims(job=claim))))
    section = job.metadata_json["identity"]
    assert section == {"provider": "unknown", "external_ids": {"imdb": "tt1"}, "facts": {"end_year": 1999}}


def test_new_identity_section_names_the_record_provider() -> None:
    claims = _claims(**{HINT: SourceClaims(job=JobClaim(title="K"))}, manual=SourceClaims(job=JobClaim(end_year=1)))
    job = _job()
    _apply(job, [], _resolve(claims), _record())
    assert job.metadata_json["identity"] == {"provider": "tmdb", "facts": {"end_year": 1}}


def test_external_ids_claim_overlays_the_record() -> None:
    manual = SourceClaims(job=JobClaim(external_ids={"imdb": "tt9"}, end_year=1980))
    job = _job()
    _apply(job, [], _resolve(_claims(**{WORK: _work_claim(), "manual": manual})), _record())
    section = job.metadata_json["identity"]
    # The work's ids name another work (another imdb id): none of them show through the operator's.
    assert section["external_ids"] == {"imdb": "tt9"} and section["facts"]["end_year"] == 1980
    assert section["overview"] == "A reporter."


def test_metadata_field_reset_removes_the_key() -> None:
    job = _job(
        metadata_json={"identity": {"provider": "tmdb", "external_ids": {"imdb": "tt1"}, "facts": {"end_year": 1}}},
        identity_provenance={"external_ids": WORK, "end_year": WORK},
    )
    # Both owned fields reset, and with no title the record they came with is forgotten.
    assert _apply(job, [], _resolve(IdentityClaims())) == 3
    assert job.metadata_json["identity"] == {"provider": "unknown", "facts": {}}
    assert job.identity_provenance is None


def test_a_record_field_no_claim_owns_stays_with_the_record() -> None:
    job = _job()
    identity = _resolve(_claims(**{WORK: _work_claim()}))
    _apply(job, [], identity, _record())
    assert _apply(job, [], identity) == 0
    assert job.metadata_json["identity"]["facts"]["end_year"] == 1975


def test_a_record_is_forgotten_when_no_work_or_manual_title_names_the_job() -> None:
    job = _job()
    _apply(job, [], _resolve(_claims(**{WORK: _work_claim()})), _record())
    job.metadata_json = {**job.metadata_json, "music": {"artist": "x"}}
    hint = _resolve(_claims(**{HINT: SourceClaims(job=JobClaim(title="Kolchak", external_ids={"imdb": "tt1"}))}))
    assert _apply(job, [], hint) > 0
    assert job.metadata_json["identity"] == {"provider": "unknown", "external_ids": {"imdb": "tt1"}}
    assert "provider_raw" not in job.metadata_json and "music" not in job.metadata_json
    assert _apply(job, [], hint) == 0


def test_record_ignored_without_title_winner() -> None:
    job = _job()
    assert _apply(job, [], _resolve(IdentityClaims()), _record()) == 0
    assert job.metadata_json == {}


def test_same_record_twice_is_not_rewritten() -> None:
    job = _job()
    identity = _resolve(_claims(**{WORK: _work_claim()}))
    _apply(job, [], identity, _record())
    stored = job.metadata_json
    assert _apply(job, [], identity, _record()) == 0
    assert job.metadata_json is stored


def test_record_with_new_raw_payload_counts_a_change() -> None:
    job = _job()
    identity = _resolve(_claims(**{WORK: _work_claim()}))
    _apply(job, [], identity, _record())
    newer = _record()
    newer.ref = ProviderRef(provider="tmdb", raw={"id": 5084, "extra": 1})
    assert _apply(job, [], identity, newer) == 1
    assert job.metadata_json["provider_raw"] == {"tmdb": {"id": 5084, "extra": 1}}


def test_record_replaces_a_malformed_identity_section() -> None:
    job = _job(metadata_json={"identity": "oops"})
    assert _apply(job, [], _resolve(_claims(**{WORK: _work_claim()})), _record()) == 5
    assert job.metadata_json["identity"]["provider"] == "tmdb"


def test_job_owner_disappears_resets_to_default() -> None:
    job = _job(title="Kolchak", year=1974, identity_provenance={"title": WORK, "year": WORK})
    assert _apply(job, [], _resolve(IdentityClaims())) == 2
    assert (job.title, job.year, job.identity_provenance) == (None, None, None)


def test_value_without_provenance_is_overwritten() -> None:
    job = _job(season=7)
    _apply(job, [], _resolve(_claims(**{HINT: SourceClaims(job=JobClaim(season=2))})))
    assert job.season == 2 and job.identity_provenance == {"season": HINT}


def test_job_fields_resolve_by_tier() -> None:
    identity = _resolve(
        _claims(manual=SourceClaims(job=JobClaim(season=3)), **{DISC_MAP: SourceClaims(job=JobClaim(season=1))})
    )
    assert identity.job == {"season": WinningClaim(3, "manual")}


# --- Ported resolver cases --------------------------------------------------


def test_higher_tier_wins() -> None:
    res = _resolve(
        _claims(
            manual=SourceClaims(tracks={"1": TrackClaim(episode=5)}),
            **{EP_A: SourceClaims(tracks={"1": TrackClaim(episode=9)})},
        )
    )
    assert res.tracks["1"]["episode"] == WinningClaim(5, "manual")


def test_rank_breaks_ties_within_tier_and_pin_beats_rank() -> None:
    both = {
        EP_A: SourceClaims(tracks={"1": TrackClaim(episode=1)}),
        EP_B: SourceClaims(tracks={"1": TrackClaim(episode=2)}),
    }
    ranks = {EP_B: 0, EP_A: 1}
    assert _resolve(_src(both), ranks=ranks).tracks["1"]["episode"].source == EP_B
    assert _resolve(_src(both, {"episode": EP_A}), ranks=ranks).tracks["1"]["episode"].source == EP_A


def test_unranked_sorts_after_ranked_then_by_id() -> None:
    both = {
        EP_B: SourceClaims(tracks={"1": TrackClaim(episode=2)}),
        EP_A: SourceClaims(tracks={"1": TrackClaim(episode=1)}),
    }
    assert _resolve(_src(both)).tracks["1"]["episode"].source == EP_A
    assert _resolve(_src(both), ranks={EP_B: 10}).tracks["1"]["episode"].source == EP_B


def test_manual_null_wins_and_absent_is_no_opinion() -> None:
    res = _resolve(
        _claims(
            manual=SourceClaims(tracks={"1": TrackClaim(title=None)}),
            **{DISC_MAP: SourceClaims(tracks={"1": TrackClaim(title="Pilot", episode=1)})},
        )
    )
    assert res.tracks["1"]["title"] == WinningClaim(None, "manual")
    assert res.tracks["1"]["episode"] == WinningClaim(1, DISC_MAP)


def test_non_ok_and_unknown_sources_are_ignored() -> None:
    res = _resolve(
        _claims(
            **{DISC_MAP: SourceClaims(status="error", tracks={"1": TrackClaim(episode=2)})},
            mystery=SourceClaims(tracks={"1": TrackClaim(episode=7)}),
        )
    )
    assert res.tracks == {}


def test_apply_sets_values_and_provenance() -> None:
    job, track = _job(), _track()
    claim = TrackClaim(role=TrackRole.EPISODE, episode=1, selected=True)
    changed = _apply(job, [track], _resolve(_claims(**{DISC_MAP: SourceClaims(tracks={"1": claim})})))
    assert (track.role, track.episode_number, track.excluded) == (TrackRole.EPISODE, 1, False)
    assert track.identity_provenance == {"role": DISC_MAP, "episode_number": DISC_MAP, "excluded": DISC_MAP}
    assert changed == 2  # excluded was already False


def test_apply_selected_false_excludes() -> None:
    track = _track()
    _apply(_job(), [track], _resolve(_claims(preset=SourceClaims(tracks={"1": TrackClaim(selected=False)}))))
    assert track.excluded is True


def test_track_owner_disappears_resets_to_default() -> None:
    track = _track(episode_number=4, identity_provenance={"episode_number": "manual"})
    _apply(_job(), [track], _resolve(IdentityClaims()))
    assert track.episode_number is None and track.identity_provenance is None


def test_a_field_no_source_claims_goes_back_to_its_default() -> None:
    track = _track(episode_name="Typed with no claim", excluded=True)
    job = _job(title="No claim")
    _apply(job, [track], _resolve(IdentityClaims()))
    assert (track.episode_name, track.excluded, job.title) == (None, False, None)


def test_reset_to_current_default_drops_provenance_without_change() -> None:
    track = _track(identity_provenance={"excluded": "manual"})
    assert _apply(_job(), [track], _resolve(IdentityClaims())) == 0
    assert track.excluded is False and track.identity_provenance is None


def test_a_field_owned_by_an_unknown_source_goes_back_to_its_default() -> None:
    track = _track(episode_number=4, identity_provenance={"episode_number": "retired_source"})
    _apply(_job(), [track], _resolve(IdentityClaims()))
    assert track.episode_number is None and track.identity_provenance is None


def test_a_file_name_the_disc_map_no_longer_claims_is_cleared_and_a_typed_one_kept() -> None:
    """A rematch after the disc map stopped claiming file names clears the names it set before; a file name typed in
    the track editor stays."""
    stale = _track(
        "1", custom_filename="Show- Season 4.0 (Disc 1).mkv", identity_provenance={"custom_filename": DISC_MAP}
    )
    typed = _track("2", custom_filename="Pilot.mkv", identity_provenance={"custom_filename": "manual"})
    claims = _claims(
        **{
            DISC_MAP: SourceClaims(tracks={"1": TrackClaim(episode=1), "2": TrackClaim(episode=2)}),
            "manual": SourceClaims(tracks={"2": TrackClaim(filename="Pilot.mkv")}),
        }
    )
    _apply(_job(), [stale, typed], _resolve(claims))
    assert stale.custom_filename is None and "custom_filename" not in (stale.identity_provenance or {})
    assert typed.custom_filename == "Pilot.mkv" and typed.identity_provenance["custom_filename"] == "manual"


def test_only_a_manual_claim_names_a_file() -> None:
    """A file name stored by any other source (an older disc-map result, a future provider) never wins: only the
    operator names a file, and a typed name still beats every source."""
    claims = _claims(
        **{
            DISC_MAP: SourceClaims(
                tracks={
                    "1": TrackClaim(role=TrackRole.EPISODE, episode=1, selected=True, filename="Disc.mkv"),
                    "2": TrackClaim(episode=2, filename="Disc.mkv"),
                }
            ),
            "manual": SourceClaims(tracks={"2": TrackClaim(filename="Pilot.mkv")}),
        }
    )
    resolved = _resolve(claims)
    # The name is dropped alone: the source's role, tick and episode still win.
    assert resolved.tracks["1"].keys() == {"role", "episode", "selected"}
    assert resolved.tracks["1"]["role"] == WinningClaim(TrackRole.EPISODE, DISC_MAP)
    assert resolved.tracks["1"]["selected"] == WinningClaim(True, DISC_MAP)
    assert resolved.tracks["1"]["episode"].source == DISC_MAP
    assert resolved.tracks["2"]["filename"] == WinningClaim("Pilot.mkv", "manual")


def test_apply_role_and_excluded_follow_their_winner() -> None:
    track = _track(role=TrackRole.EXTRA, excluded=True)
    claim = TrackClaim(role=TrackRole.MAIN, selected=True)
    _apply(_job(), [track], _resolve(_claims(**{DISC_MAP: SourceClaims(tracks={"1": claim})})))
    assert (track.role, track.excluded) == (TrackRole.MAIN, False)


@pytest.mark.parametrize("status", [TrackStatus.SKIPPED, TrackStatus.CANCELLED])
def test_a_title_the_rip_did_not_read_is_never_reticked(status: TrackStatus) -> None:
    """A skipped or cancelled title was never ripped: a later disc map or a lost proposer must not tick it, or the
    job counts a title it has no file for."""
    selected = _resolve(_claims(**{DISC_MAP: SourceClaims(tracks={"1": TrackClaim(selected=True)})}))
    reticked = _track(excluded=True, status=status)
    assert _apply(_job(), [reticked], selected) == 0
    assert reticked.excluded is True
    lost = _track(excluded=True, status=status, identity_provenance={"excluded": "preset"})
    _apply(_job(), [lost], _resolve(IdentityClaims()))
    assert lost.excluded is True


def test_skipped_track_can_still_be_unticked() -> None:
    track = _track(excluded=False, status=TrackStatus.SKIPPED)
    _apply(_job(), [track], _resolve(_claims(preset=SourceClaims(tracks={"1": TrackClaim(selected=False)}))))
    assert track.excluded is True


def test_manual_selected_false_beats_disc_map_selected() -> None:
    track = _track(role=TrackRole.MAIN, excluded=True)
    res = _resolve(
        _claims(
            manual=SourceClaims(tracks={"1": TrackClaim(selected=False)}),
            **{DISC_MAP: SourceClaims(tracks={"1": TrackClaim(role=TrackRole.MAIN, selected=True)})},
        )
    )
    assert res.tracks["1"]["selected"] == WinningClaim(False, "manual")
    _apply(_job(), [track], res)
    assert track.excluded is True
    assert track.identity_provenance == {"role": DISC_MAP, "excluded": "manual"}


def test_apply_is_idempotent_and_reports_changed_track_ids() -> None:
    job, t1, t2 = _job(), _track("1"), _track("2")
    res = _resolve(
        _claims(
            manual=SourceClaims(job=JobClaim(season=2)), **{DISC_MAP: SourceClaims(tracks={"2": TrackClaim(episode=5)})}
        )
    )
    changed_ids: set[str] = set()
    assert apply_identity(job, [t1, t2], res, provider_record=None, changed_track_ids=changed_ids) == 2
    assert changed_ids == {t2.id}
    assert _apply(job, [t1, t2], res) == 0
    assert job.season == 2 and job.identity_provenance == {"season": "manual"}


def test_apply_skips_claims_for_missing_tracks() -> None:
    res = _resolve(_claims(**{DISC_MAP: SourceClaims(tracks={"9": TrackClaim(episode=1)})}))
    assert _apply(_job(), [_track("1")], res) == 0


# --- Unsure placements ----------------------------------------------------


def test_held_placement_is_applied_and_unsure() -> None:
    res = _resolve(_claims(**{EP_A: SourceClaims(suggestion=True, tracks={"1": TrackClaim(episode=4)})}))
    assert res.tracks["1"]["episode"] == WinningClaim(4, EP_A) and res.unsure is True


def test_clean_placement_beats_held_one_regardless_of_rank() -> None:
    res = _resolve(
        _claims(
            **{
                EP_A: SourceClaims(suggestion=True, tracks={"1": TrackClaim(episode=4)}),
                EP_B: SourceClaims(tracks={"1": TrackClaim(episode=9)}),
            }
        ),
        ranks={EP_A: 0, EP_B: 1},
    )
    assert res.tracks["1"]["episode"] == WinningClaim(9, EP_B) and res.unsure is False


def test_a_guess_overridden_by_hand_on_every_track_is_not_unsure() -> None:
    held = SourceClaims(suggestion=True, tracks={"1": TrackClaim(episode=4), "2": TrackClaim(episode=5)})
    by_hand = SourceClaims(tracks={"1": TrackClaim(episode=9), "2": TrackClaim(episode=10)})
    partial = SourceClaims(tracks={"1": TrackClaim(episode=9)})
    assert _resolve(_claims(manual=by_hand, **{EP_A: held})).unsure is False
    assert _resolve(_claims(manual=partial, **{EP_A: held})).unsure is True


def test_pinned_held_source_beats_a_clean_one() -> None:
    sources = {
        EP_A: SourceClaims(suggestion=True, tracks={"1": TrackClaim(episode=4)}),
        EP_B: SourceClaims(tracks={"1": TrackClaim(episode=9)}),
    }
    res = _resolve(_src(sources, {"episode": EP_A}))
    assert res.tracks["1"]["episode"] == WinningClaim(4, EP_A) and res.unsure is True


def test_pinned_not_ok_source_is_still_skipped() -> None:
    sources = {EP_A: SourceClaims(status="miss", tracks={"1": TrackClaim(episode=4)})}
    assert _resolve(_src(sources, {"episode": EP_A})).tracks == {}


def test_tier_beats_pin() -> None:
    sources = {
        "manual": SourceClaims(tracks={"1": TrackClaim(episode=2)}),
        EP_A: SourceClaims(tracks={"1": TrackClaim(episode=9)}),
    }
    assert _resolve(_src(sources, {"episode": EP_A})).tracks["1"]["episode"].source == "manual"


# --- The disc map ranks among the episode placements ------------------------------------------------------------


def _disc_map_and_runtime() -> dict[str, SourceClaims]:
    """The disc map names both tracks and their episode names; EP_A places them differently and names neither."""
    disc_map = {
        "1": TrackClaim(role=TrackRole.EPISODE, episode=1, episode_name="Pilot"),
        "2": TrackClaim(role=TrackRole.EPISODE, episode=2, episode_name="Second"),
    }
    runtime = {"1": TrackClaim(role=TrackRole.EPISODE, episode=4), "2": TrackClaim(role=TrackRole.EPISODE, episode=5)}
    return {DISC_MAP: SourceClaims(tracks=disc_map), EP_A: SourceClaims(tracks=runtime)}


def test_the_disc_map_ranked_first_wins() -> None:
    res = _resolve(_src(_disc_map_and_runtime()), ranks={DISC_MAP: 0, EP_A: 1})
    assert res.tracks["1"]["episode"] == WinningClaim(1, DISC_MAP)
    assert res.placements == (DISC_MAP, EP_A)


_RUNTIME_TRACK_1 = {"role": WinningClaim(TrackRole.EPISODE, EP_A), "episode": WinningClaim(4, EP_A)}


def test_a_matcher_ranked_above_the_disc_map_wins_its_tracks_whole() -> None:
    res = _resolve(_src(_disc_map_and_runtime()), ranks={EP_A: 0, DISC_MAP: 1})
    assert res.tracks["1"] == _RUNTIME_TRACK_1
    assert "episode_name" not in res.tracks["2"]
    assert res.placements == (EP_A, DISC_MAP)


def test_a_pinned_matcher_beats_the_disc_map_whole_on_a_track_they_place_differently() -> None:
    res = _resolve(_src(_disc_map_and_runtime(), {"episode": EP_A}), ranks={DISC_MAP: 0, EP_A: 1})
    assert res.tracks["1"] == _RUNTIME_TRACK_1


def _episode(number: int, **kw) -> TrackClaim:
    return TrackClaim(role=TrackRole.EPISODE, season=1, episode=number, **kw)


def _ranked(disc_map: dict[str, TrackClaim], runtime: dict[str, TrackClaim], *, first: str) -> ResolvedIdentity:
    """The disc map and EP_A resolved with `first` ranked above the other."""
    sources = {DISC_MAP: SourceClaims(tracks=disc_map), EP_A: SourceClaims(tracks=runtime)}
    return _resolve(_src(sources), ranks={first: 0, (EP_A if first == DISC_MAP else DISC_MAP): 1})


def test_the_disc_map_fills_what_a_matcher_above_it_leaves_empty_where_they_agree() -> None:
    res = _ranked({"1": _episode(4, episode_name="Fourth", selected=True)}, {"1": _episode(4)}, first=EP_A)
    assert res.tracks["1"]["episode"] == WinningClaim(4, EP_A)
    assert res.tracks["1"]["episode_name"] == WinningClaim("Fourth", DISC_MAP)
    assert res.tracks["1"]["selected"] == WinningClaim(True, DISC_MAP)


def test_the_disc_map_names_an_extra_the_matcher_above_it_left_unnamed() -> None:
    disc_map = {"1": TrackClaim(role=TrackRole.EXTRA, episode_name="Making Of")}
    res = _ranked(disc_map, {"1": TrackClaim(role=TrackRole.EXTRA)}, first=EP_A)
    assert res.tracks["1"]["episode_name"] == WinningClaim("Making Of", DISC_MAP)


def test_a_disc_map_episode_on_a_track_the_matcher_above_it_calls_an_extra_is_dropped() -> None:
    disc_map = {"3": _episode(3, episode_name="Third", selected=True)}
    res = _ranked(disc_map, {"3": TrackClaim(role=TrackRole.EXTRA)}, first=EP_A)
    assert res.tracks["3"] == {"role": WinningClaim(TrackRole.EXTRA, EP_A)}


@pytest.mark.parametrize(
    "disc_map_claim",
    [
        TrackClaim(role=TrackRole.EXTRA),
        TrackClaim(role=TrackRole.EPISODE, season=2, episode=4, episode_end=5),
        _episode(3, episode_end=5),
        _episode(4, episode_end=6),
    ],
    ids=["role", "season", "episode", "episode-end"],
)
def test_a_disc_map_claim_that_differs_from_the_matcher_above_it_in_one_field_is_dropped(
    disc_map_claim: TrackClaim,
) -> None:
    disc_map = {"1": disc_map_claim.model_copy(update={"episode_name": "Named"})}
    res = _ranked(disc_map, {"1": _episode(4, episode_end=5)}, first=EP_A)
    assert "episode_name" not in res.tracks["1"]
    assert {w.source for w in res.tracks["1"].values()} == {EP_A}


@pytest.mark.parametrize("disc_map_claim", [_episode(2, selected=True), _episode(1, episode_end=2)])
def test_a_disc_map_episode_the_matcher_above_it_put_on_another_track_is_dropped(disc_map_claim: TrackClaim) -> None:
    """Track 3 is one the matcher never placed. A second track with the same episode, ticked, would be filed over
    the first; a two-episode title counts for both its episodes."""
    res = _ranked({"3": disc_map_claim}, {"1": _episode(2), "2": _episode(3)}, first=EP_A)
    assert "3" not in res.tracks
    assert res.tracks["1"]["episode"] == WinningClaim(2, EP_A)


def test_the_same_episode_number_of_another_season_is_no_repeat() -> None:
    other_season = TrackClaim(role=TrackRole.EPISODE, season=2, episode=1)
    res = _ranked({"3": other_season}, {"1": _episode(1)}, first=EP_A)
    assert res.tracks["3"]["season"] == WinningClaim(2, DISC_MAP)


def test_the_disc_map_places_a_track_the_matcher_above_it_left_out_with_a_free_episode() -> None:
    res = _ranked({"3": _episode(3, episode_name="Third")}, {"1": _episode(1)}, first=EP_A)
    assert res.tracks["3"]["episode"] == WinningClaim(3, DISC_MAP)
    assert res.tracks["3"]["episode_name"] == WinningClaim("Third", DISC_MAP)


def test_a_disc_map_tick_stands_beside_a_matcher_placement() -> None:
    res = _ranked({"1": TrackClaim(selected=True)}, {"1": _episode(1)}, first=EP_A)
    assert res.tracks["1"]["selected"] == WinningClaim(True, DISC_MAP)
    assert res.tracks["1"]["episode"] == WinningClaim(1, EP_A)


def test_a_matcher_below_the_disc_map_loses_the_tracks_where_it_contradicts_it() -> None:
    """Track 1: placed differently. Track 2: an episode the disc map has on track 1. Track 3: free, so it stands."""
    disc_map = {"1": _episode(2, episode_name="Second")}
    runtime = {"1": _episode(5, episode_end=6), "2": _episode(2), "3": _episode(3)}
    res = _ranked(disc_map, runtime, first=DISC_MAP)
    assert res.tracks["1"] == {
        "role": WinningClaim(TrackRole.EPISODE, DISC_MAP),
        "season": WinningClaim(1, DISC_MAP),
        "episode": WinningClaim(2, DISC_MAP),
        "episode_name": WinningClaim("Second", DISC_MAP),
    }
    assert "2" not in res.tracks
    assert res.tracks["3"]["episode"] == WinningClaim(3, EP_A)


def test_a_matcher_below_the_disc_map_numbers_an_episode_the_disc_map_only_names() -> None:
    disc_map = {"1": TrackClaim(role=TrackRole.EPISODE, episode_name="Pilot")}
    res = _ranked(disc_map, {"1": _episode(1, episode_name="Episode 1")}, first=DISC_MAP)
    assert res.tracks["1"]["episode"] == WinningClaim(1, EP_A)
    assert res.tracks["1"]["episode_name"] == WinningClaim("Pilot", DISC_MAP)


def test_a_matcher_below_the_disc_map_is_held_only_to_what_the_disc_map_still_claims() -> None:
    """The scan placement above the disc map takes track 1 from it, so the disc map's episode 7 is gone and the
    post-rip placement below it may put episode 7 on track 3."""
    sources = {
        EP_A: SourceClaims(tracks={"1": _episode(1)}),
        DISC_MAP: SourceClaims(tracks={"1": _episode(7), "2": _episode(2)}),
        SUBS: SourceClaims(round="post_rip", tracks={"3": _episode(7)}),
    }
    res = _resolve(_src(sources), ranks={EP_A: 0, DISC_MAP: 1, SUBS: 2})
    assert {ref: slot["episode"] for ref, slot in res.tracks.items()} == {
        "1": WinningClaim(1, EP_A),
        "2": WinningClaim(2, DISC_MAP),
        "3": WinningClaim(7, SUBS),
    }


def test_the_disc_map_stands_beside_both_rounds_ranked_above_it() -> None:
    """The scan placement holds track 1 and the post-rip one track 2; the disc map contradicts each on its track
    and repeats the post-rip episode on track 3."""
    sources = {
        EP_A: SourceClaims(tracks={"1": _episode(1)}),
        SUBS: SourceClaims(round="post_rip", tracks={"2": _episode(2)}),
        DISC_MAP: SourceClaims(tracks={"1": _episode(7), "2": _episode(8), "3": _episode(2), "4": _episode(4)}),
    }
    res = _resolve(_src(sources), ranks={EP_A: 0, SUBS: 1, DISC_MAP: 2})
    assert {ref: slot["episode"] for ref, slot in res.tracks.items()} == {
        "1": WinningClaim(1, EP_A),
        "2": WinningClaim(2, SUBS),
        "4": WinningClaim(4, DISC_MAP),
    }


def test_an_unchecked_disc_map_does_not_resolve() -> None:
    res = _resolve(_src(_disc_map_and_runtime()), ranks={EP_A: 1}, disabled=frozenset({DISC_MAP}))
    assert res.tracks["1"] == {"role": WinningClaim(TrackRole.EPISODE, EP_A), "episode": WinningClaim(4, EP_A)}
    assert res.placements == (EP_A,)


def test_the_disc_map_stays_beside_the_first_runtime_placement() -> None:
    sources = {**_disc_map_and_runtime(), EP_B: SourceClaims(tracks={"3": TrackClaim(episode=7)})}
    res = _resolve(_src(sources), ranks={EP_A: 0, EP_B: 1, DISC_MAP: 2})
    assert "3" not in res.tracks
    assert res.placements == (EP_A, DISC_MAP)


def test_a_post_rip_placement_does_not_displace_the_disc_map_by_margin() -> None:
    post = SourceClaims(round="post_rip", margin=5.0, tracks={"1": TrackClaim(episode=8)})
    sources = {DISC_MAP: _disc_map_and_runtime()[DISC_MAP], SUBS: post}
    res = _resolve(_src(sources), ranks={DISC_MAP: 0})
    assert res.tracks["1"]["episode"] == WinningClaim(1, DISC_MAP) and res.conflicts == ()


# --- Only the first usable placement survives -----------------------------


def _multi_provider() -> dict[str, SourceClaims]:
    """EP_A places tracks 0-2 as E5-E7 and calls 3-4 extras; EP_B places 0-4 as E3-E7. Merged field by field,
    tracks 3-4 would take EP_B's E6-E7 and collide with EP_A's."""
    a = {str(i): TrackClaim(role=TrackRole.EPISODE, season=1, episode=5 + i) for i in range(3)}
    a.update({str(i): TrackClaim(role=TrackRole.EXTRA) for i in (3, 4)})
    b = {str(i): TrackClaim(role=TrackRole.EPISODE, season=1, episode=3 + i) for i in range(5)}
    return {EP_A: SourceClaims(tracks=a), EP_B: SourceClaims(tracks=b)}


def test_first_episode_source_survives() -> None:
    res = _resolve(_src(_multi_provider()), ranks={EP_A: 0, EP_B: 1})
    tracks = [_track(str(i)) for i in range(5)]
    _apply(_job(), tracks, res)
    assert [t.episode_number for t in tracks] == [5, 6, 7, None, None]
    assert [t.role for t in tracks[3:]] == [TrackRole.EXTRA, TrackRole.EXTRA]
    assert all(w.source == EP_A for slot in res.tracks.values() for w in slot.values())


def test_the_identity_names_the_placements_that_took_part() -> None:
    sources = {**_multi_provider(), DISC_MAP: SourceClaims(tracks={"9": TrackClaim(episode=8)})}
    sources["hint:volume_label"] = SourceClaims(job=JobClaim(title="x"))
    res = _resolve(_src(sources), ranks={DISC_MAP: 0, EP_A: 1, EP_B: 2})
    assert res.placements == (DISC_MAP, EP_A)


def test_pinned_placement_leaves_the_other_sources_claims_unused() -> None:
    sources = _multi_provider()
    sources[EP_A].tracks["5"] = TrackClaim(role=TrackRole.EXTRA)
    sources[EP_A].tracks["0"] = TrackClaim(role=TrackRole.EPISODE, season=1, episode=5, episode_name="X")
    res = _resolve(_src(sources, {"episode": EP_B}), ranks={EP_A: 0, EP_B: 1})
    assert "5" not in res.tracks
    assert "episode_name" not in res.tracks["0"]
    assert {ref: slot["episode"].value for ref, slot in res.tracks.items()} == {str(i): 3 + i for i in range(5)}


def test_disabled_source_claims_do_not_resolve() -> None:
    sources = _multi_provider()
    res = _resolve(_src(sources), ranks={EP_A: 0, EP_B: 1}, disabled=frozenset({EP_A}))
    assert res.tracks["0"]["episode"] == WinningClaim(3, EP_B)


def test_pinned_disabled_source_still_resolves() -> None:
    sources = {EP_C: SourceClaims(tracks={"1": TrackClaim(episode=7)})}
    res = _resolve(_src(sources, {"episode": EP_C}), disabled=frozenset({EP_C}))
    assert res.tracks["1"]["episode"].value == 7


def test_unusable_placement_does_not_take_the_tier() -> None:
    sources = {
        EP_A: SourceClaims(status="error", tracks={"1": TrackClaim(episode=2)}),
        EP_B: SourceClaims(tracks={"1": TrackClaim(episode=3)}),
        DISC_MAP: SourceClaims(tracks={"2": TrackClaim(episode=8)}),
    }
    res = _resolve(_src(sources))
    assert res.tracks["1"]["episode"] == WinningClaim(3, EP_B)
    assert res.tracks["2"]["episode"] == WinningClaim(8, DISC_MAP)


# --- Post-rip override ------------------------------------------------------


def _rounds(margin: float) -> dict[str, SourceClaims]:
    scan = SourceClaims(round="scan", margin=1.1, tracks={"1": TrackClaim(episode=1), "2": TrackClaim(episode=2)})
    post = SourceClaims(
        round="post_rip",
        margin=margin,
        tracks={"1": TrackClaim(episode=1), "2": TrackClaim(episode=3), "3": TrackClaim(episode=4)},
    )
    return {EP_A: scan, SUBS: post}


def test_post_rip_overrides_scan_with_margin() -> None:
    res = _resolve(_src(_rounds(1.3)))
    assert {ref: slot["episode"] for ref, slot in res.tracks.items()} == {
        "1": WinningClaim(1, SUBS),
        "2": WinningClaim(3, SUBS),
        "3": WinningClaim(4, SUBS),
    }
    assert res.conflicts == ()


def test_conflict_reported() -> None:
    res = _resolve(_src(_rounds(1.25)))
    # The scan placement keeps every track it claims; the post-rip result fills only the track the scan left alone.
    assert {ref: slot["episode"] for ref, slot in res.tracks.items()} == {
        "1": WinningClaim(1, EP_A),
        "2": WinningClaim(2, EP_A),
        "3": WinningClaim(4, SUBS),
    }
    # Track 1 agrees, so only track 2 is a conflict.
    assert res.conflicts == (PlacementConflict(track_ref="2", scan_source=EP_A, post_rip_source=SUBS),)


def test_single_round_has_no_conflict() -> None:
    res = _resolve(_src({SUBS: _rounds(1.0)[SUBS]}))
    assert res.tracks["2"]["episode"] == WinningClaim(3, SUBS) and res.conflicts == ()


def test_second_scan_placement_still_dropped_with_post_rip_present() -> None:
    sources = {**_rounds(1.3), EP_B: SourceClaims(round="scan", tracks={"9": TrackClaim(episode=9)})}
    res = _resolve(_src(sources), ranks={EP_A: 0, EP_B: 1})
    assert "9" not in res.tracks


def test_post_rip_overrides_a_placement_stored_without_round() -> None:
    sources = _rounds(1.5)
    sources[EP_A] = sources[EP_A].model_copy(update={"round": None})
    res = _resolve(_src(sources))
    assert res.tracks["2"]["episode"] == WinningClaim(3, SUBS) and res.conflicts == ()


def test_pinned_post_rip_wins_below_the_margin() -> None:
    res = _resolve(_src(_rounds(1.1), {"episode": SUBS}))
    assert res.tracks["2"]["episode"] == WinningClaim(3, SUBS) and res.conflicts == ()


def test_pinned_scan_stays_against_a_wide_post_rip_margin() -> None:
    res = _resolve(_src(_rounds(2.0), {"episode": EP_A}))
    assert res.tracks["2"]["episode"] == WinningClaim(2, EP_A) and res.conflicts == ()
    assert res.tracks["3"]["episode"] == WinningClaim(4, SUBS)


def test_explicit_none_and_missing_field_are_no_conflict() -> None:
    scan = SourceClaims(round="scan", tracks={"1": TrackClaim(episode=1, episode_name=None)})
    post = SourceClaims(round="post_rip", margin=1.0, tracks={"1": TrackClaim(episode=1, confidence=0.4)})
    assert _resolve(_src({EP_A: scan, SUBS: post})).conflicts == ()


# --- external ids settle per key ---------------------------------------------------------------------------------

ID_FILL = ID_FILL_SOURCE


def _ids(source_ids: dict[str, dict[str, str]]) -> WinningClaim:
    claims = _claims(**{sid: SourceClaims(job=JobClaim(external_ids=ids)) for sid, ids in source_ids.items()})
    return _resolve(claims).job["external_ids"]


def test_the_operators_ids_win_per_key_and_anchored_looked_up_keys_show_through() -> None:
    won = _ids({"manual": {"imdb": "tt1"}, ID_FILL: {"imdb": "tt1", "tvdb": "77170"}})
    assert won == WinningClaim({"imdb": "tt1", "tvdb": "77170"}, "manual")


def test_a_changed_work_id_shows_through_the_id_fill_anchored_on_it() -> None:
    fill = {"imdb": "tt2", "tvdb": "1"}
    assert _ids({WORK: {"imdb": "tt2", "tmdb": "5"}, ID_FILL: fill}).value == {"imdb": "tt2", "tmdb": "5", "tvdb": "1"}


def test_the_strategy_claim_outranks_a_contradicting_id_fill() -> None:
    won = _ids({ID_FILL: {"imdb": "tt1", "tmdb": "5084", "tvdb": "1"}, WORK: {"imdb": "tt1", "tmdb": "1749913"}})
    assert won == WinningClaim({"imdb": "tt1", "tmdb": "1749913"}, WORK)


# Show A (the automatic match a re-identify finds again) and show B (the operator's pick).
_SHOW_A = {"imdb": "tt0000001", "tvdb": "111", "tvmaze": "11"}
_SHOW_B = {"imdb": "tt0000002", "tmdb": "222", "tmdb_kind": "tv"}


def test_the_operators_show_and_a_work_claim_for_another_show_settle_to_the_operators_ids() -> None:
    assert _ids({"manual": _SHOW_B, WORK: _SHOW_A}) == WinningClaim(_SHOW_B, "manual")


def test_an_id_fill_anchored_on_the_operators_show_adds_its_keys() -> None:
    fill = {"imdb": "tt0000002", "tvdb": "333"}
    assert _ids({"manual": _SHOW_B, WORK: _SHOW_A, ID_FILL: fill}).value == {**_SHOW_B, "tvdb": "333"}


def test_a_leftover_id_fill_anchored_on_another_show_adds_nothing() -> None:
    fill = {"imdb": "tt0000001", "tvdb": "111"}
    assert _ids({"manual": _SHOW_B, ID_FILL: fill}).value == _SHOW_B


def test_a_work_claim_agreeing_with_the_operator_adds_its_extra_keys() -> None:
    work = {"imdb": "tt0000002", "tvdb": "444", "tmdb_kind": "tv"}
    assert _ids({"manual": _SHOW_B, WORK: work}).value == {**_SHOW_B, "tvdb": "444"}


def test_a_work_claim_sharing_no_id_adds_nothing() -> None:
    # A shared kind tag is no shared id.
    assert _ids({"manual": _SHOW_B, WORK: {"tvdb": "444", "tmdb_kind": "tv"}}).value == _SHOW_B


def test_only_the_ids_settle_per_key() -> None:
    claims = _claims(
        manual=SourceClaims(job=JobClaim(title="Mine")),
        **{WORK: SourceClaims(job=JobClaim(title="Theirs", year=1974, external_ids={"imdb": "tt1"}))},
    )
    job = _resolve(claims).job
    assert job["title"] == WinningClaim("Mine", "manual") and job["year"] == WinningClaim(1974, WORK)
    assert job["external_ids"] == WinningClaim({"imdb": "tt1"}, WORK)
    assert "external_ids" not in _resolve(_claims(manual=SourceClaims(job=JobClaim(title="Mine")))).job


def test_an_operator_claim_of_no_ids_takes_none_from_below() -> None:
    """The operator's claim of ids anchors them even when it holds none: no lower claim agrees with no ids, so
    none of theirs show through."""
    for none in (None, {}):
        claims = _claims(manual=SourceClaims(job=JobClaim(external_ids=none)), **{WORK: _work_claim()})
        assert _resolve(claims).job["external_ids"] == WinningClaim({}, "manual")


def test_a_lower_claim_adds_only_when_it_agrees_with_the_operators_ids() -> None:
    agree = {"imdb": "tt0071003", "tvdb": "77170"}
    assert _ids({"manual": {"imdb": "tt0071003"}, WORK: agree}).value == agree
    assert _ids({"manual": {"imdb": "tt1"}, WORK: agree}).value == {"imdb": "tt1"}


def test_an_automatic_claim_of_no_ids_anchors_nothing() -> None:
    """Only the operator's empty claim is an anchor: a work claim with no ids lets the id fill's show through."""
    assert _ids({WORK: {}, ID_FILL: {"tvdb": "1"}}) == WinningClaim({"tvdb": "1"}, WORK)


def test_two_work_claims_with_no_shared_key_never_mix() -> None:
    """The lower of two claims that share no id key names another work as far as the resolver can tell: its ids
    are dropped."""
    lower = "work:other"
    claims = _claims(
        **{WORK: SourceClaims(job=JobClaim(external_ids={"imdb": "tt1"}))},
        **{lower: SourceClaims(job=JobClaim(external_ids={"tvdb": "2"}))},
    )
    assert _resolve(claims, ranks={WORK: 0, lower: 1}).job["external_ids"] == WinningClaim({"imdb": "tt1"}, WORK)


def test_a_shared_id_of_another_kind_names_another_work() -> None:
    """One provider number for a film and for a show is two works: their ids do not mix."""
    movie = {"tmdb": "123", "tmdb_kind": "movie", "imdb": "tt1"}
    show = {"tmdb": "123", "tmdb_kind": "tv", "tvdb": "9"}
    assert _ids({"manual": movie, WORK: show}).value == movie
    assert _ids({"manual": {"tmdb": "123"}, WORK: show}).value == {"tmdb": "123", "tmdb_kind": "tv", "tvdb": "9"}


def test_a_key_a_higher_claim_cleared_is_settled_absent() -> None:
    claims = _claims(
        manual=SourceClaims(job=JobClaim(external_ids={"imdb": "tt1"}, cleared_ids=["tvdb"])),
        **{WORK: SourceClaims(job=JobClaim(external_ids={"imdb": "tt1", "tvdb": "77170", "tmdb": "5"}))},
        **{ID_FILL: SourceClaims(job=JobClaim(external_ids={"imdb": "tt1", "tvdb": "1"}))},
    )
    assert _resolve(claims).job["external_ids"] == WinningClaim({"imdb": "tt1", "tmdb": "5"}, "manual")
