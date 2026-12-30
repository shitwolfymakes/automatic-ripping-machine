"""The placement snapshot: disc facts read back from the stored scan and the `PlacementContext` built from the job."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from arm_common import Config, DiscType, Job, JobStatus, Track, TrackKind, TrackRole
from arm_common.enums import MediaType
from arm_common.schemas import ScanResult, ScanTitle

from arm_backend.identify.facts.model import DiscFacts, DiscIds, DiscStructure, StructureTitle
from arm_backend.identify.place.context import (
    build_context,
    enabled_texts,
    job_facts,
    known_season,
    operator_placed,
    track_views,
)
from arm_backend.identify.place.siblings import episode_range, sibling_rows
from arm_backend.identity.episodes.continuity import SiblingDisc
from tests._fakes import FakeSession

NOW = datetime(2026, 12, 10, tzinfo=UTC)
IDS = {"identity": {"external_ids": {"imdb": "tt1"}}}


class _Provider:
    def __init__(self, source_id: str, id_field: str) -> None:
        self.source_id = source_id
        self.id_field = id_field


TMDB = _Provider("episodes_tmdb", "tmdb")
PROVIDERS: dict[str, Any] = {"tmdb": TMDB}


def _title(ref: str, index: int, *, segment_map: tuple[int, ...] = ()) -> StructureTitle:
    return StructureTitle(
        ref, index, 1500, None, None, None, None, segment_map, segment_map[0] if segment_map else None, None
    )


def _facts(*titles: StructureTitle) -> DiscFacts:
    return DiscFacts(
        disc_type=DiscType.BLURAY,
        source_name=None,
        scan_at=NOW,
        texts=(),
        set_position=None,
        structure=DiscStructure(tuple(titles), False, None, (), (), True),
        ids=DiscIds(None, None, {}),
        p_tv=0.5,
    )


def _job(job_id: str = "job_1", **kw: Any) -> Job:
    base: dict[str, Any] = dict(
        id=job_id,
        drive_id="d",
        disc_type=DiscType.BLURAY,
        status=JobStatus.IDENTIFIED,
        title="Show",
        media_type=MediaType.TV,
        metadata_json=IDS,
    )
    return Job(**{**base, **kw})


def _track(job_id: str, index: int, seconds: int | None = 1500, **kw: Any) -> Track:
    return Track(
        id=f"{job_id}_trk_{index}",
        job_id=job_id,
        kind=kw.pop("kind", TrackKind.VIDEO_TITLE),
        index=index,
        source_ref=kw.pop("source_ref", str(index)),
        duration_seconds=seconds,
        **kw,
    )


def _manual_episode(job_id: str, index: int, season: int, episode: int, end: int | None = None) -> Track:
    return _track(
        job_id,
        index,
        role=TrackRole.EPISODE,
        season=season,
        episode_number=episode,
        episode_number_end=end,
        identity_provenance={"episode_number": "manual"},
    )


def _db(*jobs: Job, tracks: list[Track] | None = None) -> FakeSession:
    db = FakeSession()
    db.rows["jobs"] = list(jobs)
    db.rows["tracks"] = tracks or []
    return db


# ---------------------------------------------------------------------------
# track_views
# ---------------------------------------------------------------------------


def test_track_views_keep_placeable_titles_in_index_order() -> None:
    tracks = [
        _track("j", 2),
        _track("j", 0, kind=TrackKind.DATA_DUMP),
        _track("j", 1, kind=TrackKind.AUDIO_TRACK),
        _track("j", 3, kind=TrackKind.DISC_BACKUP),
    ]

    views = track_views(tracks, _facts())

    assert [v.index for v in views] == [1, 2]


def test_track_views_fill_length_clip_and_flags() -> None:
    tracks = [
        _track("j", 0, None, expected_duration_seconds=1400, source_ref="00001.mpls:1", excluded=True),
        _track("j", 1, None, source_ref="00002.mpls:1"),
        _manual_episode("j", 2, 1, 3),
    ]
    facts = _facts(_title("00001.mpls:1", 0, segment_map=(55, 56)))

    first, second, third = track_views(tracks, facts)

    assert (first.seconds, first.main_clip, first.excluded, first.placed_by_operator) == (1400, 55, True, False)
    assert (second.seconds, second.main_clip) == (None, None)
    assert third.placed_by_operator and third.role == TrackRole.EPISODE


def test_track_views_role_source_from_provenance() -> None:
    by_source = _track("j", 0, role=TrackRole.EXTRA, identity_provenance={"role": "placement:episode_runtime:tmdb"})
    by_operator = _track("j", 1, role=TrackRole.EXTRA, identity_provenance={"role": "manual"})
    unset = _track("j", 2)

    views = track_views([by_source, by_operator, unset], _facts())

    assert [v.role_source for v in views] == ["placement:episode_runtime:tmdb", None, None]


def test_operator_placed_expands_ranges_by_season() -> None:
    tracks = [
        _manual_episode("j", 0, 1, 3, 4),
        _manual_episode("j", 1, 2, 1),
        # An episode number some source set is not the operator's.
        _track("j", 2, role=TrackRole.EPISODE, season=1, episode_number=7),
    ]

    assert operator_placed(tracks) == {1: frozenset({3, 4}), 2: frozenset({1})}


# ---------------------------------------------------------------------------
# known_season
# ---------------------------------------------------------------------------


def test_known_season_is_none_after_an_episode_runtime_scan() -> None:
    job = _job(season=2, identity_provenance={"season": "placement:episode_runtime:tvmaze"})

    assert known_season(job) is None


def test_known_season_keeps_a_season_any_other_source_set() -> None:
    assert known_season(_job(season=2, identity_provenance={"season": "placement:disc_map"})) == 2
    assert known_season(_job(season=3)) == 3


# ---------------------------------------------------------------------------
# job_facts
# ---------------------------------------------------------------------------


def test_job_facts_none_without_a_stored_scan() -> None:
    assert job_facts(_job(), Config(id=1), now=NOW) is None


def test_job_facts_reads_the_stored_scan_with_enabled_texts_and_iso_name() -> None:
    scan = ScanResult(
        disc_type=DiscType.DVD,
        volume_label="SHOW_S2_D1",
        titles=[ScanTitle(index=0, duration_seconds=1500)],
    )
    meta = {"scan_result": scan.model_dump(mode="json"), "identify_source_name": "Show Season 3"}
    job = _job(metadata_json=meta)

    facts = job_facts(job, Config(id=1, disc_hint_sources=["iso_name"]), now=NOW)

    assert facts is not None
    assert facts.source_name == "Show Season 3"
    assert [t.source for t in facts.texts] == ["iso_name"]
    assert [t.ref for t in facts.structure.titles] == ["0"]


def test_job_facts_reads_the_stored_iso_name_never_the_hint_claim() -> None:
    scan = ScanResult(disc_type=DiscType.DVD, titles=[ScanTitle(index=0, duration_seconds=1500)])
    claims = {"sources": {"hint:iso_name": {"inputs": {"text": "Show Season 3"}}}}
    job = _job(metadata_json={"scan_result": scan.model_dump(mode="json"), "identity_claims": claims})

    facts = job_facts(job, Config(id=1), now=NOW)

    assert facts is not None and facts.source_name is None


def test_enabled_texts_maps_settings_and_ignores_unknown_values() -> None:
    cfg = Config(id=1, disc_hint_sources=["label", "bd_title", "nope"])

    assert enabled_texts(cfg) == frozenset({"volume_label", "bd_title"})


def test_enabled_texts_with_no_stored_setting_reads_every_text() -> None:
    """The same rule as the settings route: a row with no `disc_hint_sources` enables every disc text."""
    assert enabled_texts(Config(id=1, disc_hint_sources=None)) == frozenset({"bd_title", "iso_name", "volume_label"})


# ---------------------------------------------------------------------------
# build_context
# ---------------------------------------------------------------------------


async def test_build_context_fills_job_fields_and_pin() -> None:
    claims = {"pin": {"episode": "placement:episode_runtime:tmdb"}}
    job = _job(season=1, disc_number=2, disc_total=4, metadata_json={**IDS, "identity_claims": claims})
    tracks = [_track(job.id, 0), _manual_episode(job.id, 1, 1, 5)]
    cfg = Config(id=1)

    ctx = await build_context(_db(job, tracks=tracks), job, tracks, cfg, facts=_facts(), providers=PROVIDERS)

    assert (ctx.cfg, ctx.job_id, ctx.season, ctx.disc_number, ctx.disc_total) == (cfg, job.id, 1, 2, 4)
    assert ctx.show_ids == {"imdb": "tt1"}
    assert ctx.pinned == "tmdb"
    assert ctx.only_source is None
    assert ctx.episode_providers is PROVIDERS
    assert ctx.media_type == MediaType.TV
    assert ctx.operator_placed == {1: frozenset({5})}
    assert [v.index for v in ctx.tracks] == [0, 1]
    assert ctx.tolerance_override is None
    assert ctx.siblings == {}


def _pinned_job(tolerance: Any, *, pin: str = "placement:episode_runtime:tmdb") -> Job:
    claims = {
        "pin": {"episode": pin},
        "sources": {"placement:episode_runtime:tmdb": {"inputs": {"tolerance": tolerance}}},
    }
    return _job(metadata_json={**IDS, "identity_claims": claims})


async def _tolerance(job: Job) -> int | None:
    ctx = await build_context(_db(job), job, [], Config(id=1), facts=_facts(), providers=PROVIDERS)
    return ctx.tolerance_override


async def test_stored_tolerance_of_the_pinned_source_overrides() -> None:
    assert await _tolerance(_pinned_job(90)) == 90


async def test_stored_tolerance_must_be_an_int_not_a_bool() -> None:
    assert await _tolerance(_pinned_job(True)) is None
    assert await _tolerance(_pinned_job("90")) is None


async def test_stored_tolerance_needs_the_pinned_source_to_have_claims() -> None:
    assert await _tolerance(_pinned_job(90, pin="placement:episode_runtime:tvdb")) is None
    no_claims = _job(metadata_json={**IDS, "identity_claims": {"pin": {"episode": "placement:episode_runtime:tmdb"}}})
    assert await _tolerance(no_claims) is None


async def test_a_pin_that_names_no_episode_provider_is_ignored() -> None:
    job = _pinned_job(90, pin="placement:disc_map")

    ctx = await build_context(_db(job), job, [], Config(id=1), facts=_facts(), providers=PROVIDERS)

    assert (ctx.pinned, ctx.tolerance_override) == (None, None)


async def test_build_context_groups_live_siblings_by_season() -> None:
    job = _job(season=None)
    disc_1 = _job("sib_1", season=1, disc_number=1)
    disc_2 = _job("sib_2", season=None, disc_number=2)
    failed = _job("sib_failed", season=1, disc_number=3, status=JobStatus.FAILED)
    abandoned = _job("sib_abandoned", season=1, disc_number=4, status=JobStatus.ABANDONED)
    other_show = _job("other", season=1, disc_number=5, metadata_json={"identity": {"external_ids": {"imdb": "tt9"}}})
    tracks = [
        _track("sib_1", 0, role=TrackRole.EPISODE, episode_number=1),
        _track("sib_1", 1, role=TrackRole.EPISODE, episode_number=2, episode_number_end=3),
        _track("sib_2", 0, role=TrackRole.EPISODE, season=2, episode_number=4),
        _track("sib_failed", 0, role=TrackRole.EPISODE, episode_number=9),
        _track("other", 0, role=TrackRole.EPISODE, episode_number=8),
    ]
    db = _db(job, disc_1, disc_2, failed, abandoned, other_show, tracks=tracks)

    ctx = await build_context(db, job, [], Config(id=1), facts=_facts(), providers={})

    assert ctx.siblings == {
        1: (SiblingDisc(1, frozenset({1, 2, 3})),),
        2: (SiblingDisc(2, frozenset({4})),),
    }


async def test_a_sibling_season_with_no_episodes_yet_still_counts() -> None:
    job = _job(season=None)
    sibling = _job("sib", season=3, disc_number=1)
    db = _db(job, sibling, tracks=[_track("sib", 0)])

    ctx = await build_context(db, job, [], Config(id=1), facts=_facts(), providers={})

    assert ctx.siblings == {3: (SiblingDisc(1, frozenset()),)}


# ---------------------------------------------------------------------------
# sibling rows
# ---------------------------------------------------------------------------


async def test_sibling_rows_match_by_show_id_not_title_string() -> None:
    job = _job(title="The Office")
    sibling = _job("sib", title="The Office (US)", disc_number=1)
    same_title = _job("same_title", title="The Office", disc_number=2, metadata_json={})
    db = _db(job, sibling, same_title)

    rows = await sibling_rows(db, job)

    assert [j.id for j, _ in rows] == ["sib"]


async def test_sibling_rows_load_tracks_only_for_the_siblings() -> None:
    job = _job()
    sibling = _job("sib", disc_number=1)
    other = _job("other", disc_number=1, metadata_json={"identity": {"external_ids": {"imdb": "tt9"}}})
    tracks = [_track("sib", 0, episode_number=1), _track("other", 0, episode_number=1)]
    db = _db(job, sibling, other, tracks=tracks)
    statements: list[Any] = []
    real_execute = db.execute

    async def spy(stmt: Any, *args: Any, **kwargs: Any) -> Any:
        statements.append(stmt)
        return await real_execute(stmt, *args, **kwargs)

    db.execute = spy  # type: ignore[method-assign]
    rows = await sibling_rows(db, job)

    assert [(j.id, [t.job_id for t in ts]) for j, ts in rows] == [("sib", ["sib"])]
    # The track query names only the real sibling, so the other show's tracks never load.
    track_query = str(statements[-1].compile(compile_kwargs={"literal_binds": True}))
    assert "sib" in track_query
    assert "other" not in track_query


async def test_a_job_without_ids_or_matching_siblings_has_none() -> None:
    assert await sibling_rows(_db(_job(metadata_json={}), _job("sib")), _job(metadata_json={})) == []
    lone = _job()
    assert await sibling_rows(_db(lone), lone) == []


def test_episode_range_covers_a_double_episode() -> None:
    assert list(episode_range(3, None)) == [3]
    assert list(episode_range(3, 4)) == [3, 4]
    assert list(episode_range(3, 2)) == [3]


async def test_sibling_rows_need_a_shared_id_not_a_shared_kind_tag() -> None:
    """Every TMDb-identified TV job carries `tmdb_kind: tv`; the tag alone makes no sibling, so another show's
    discs never claim episode numbers in this one's seasons."""
    show = {"identity": {"external_ids": {"tmdb": "1", "tmdb_kind": "tv"}}}
    other = {"identity": {"external_ids": {"tmdb": "2", "tmdb_kind": "tv"}}}
    job = _job(metadata_json=show)
    sibling = _job("sib", disc_number=1, metadata_json=show)
    other_show = _job("other", disc_number=2, metadata_json=other)

    rows = await sibling_rows(_db(job, sibling, other_show), job)

    assert [j.id for j, _ in rows] == ["sib"]
