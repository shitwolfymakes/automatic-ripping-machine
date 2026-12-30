"""resolve_job loads claims + tracks through the session and applies them."""

from datetime import datetime, timezone


import pytest

from arm_common import Config, DiscType, Job, JobStatus, Track, TrackKind
from arm_common.enums import TrackRole
from arm_common.schemas import BdDiscMeta, ScanResult
from arm_common.schemas.identity import SourceClaims, TrackClaim

from arm_backend.identity.hints import hint_is_tv, hint_season, hint_title, hint_year
from arm_backend.identity.pipeline import resolve_job, run_disc_hints
from arm_backend.identity.proposals import put_source, claims_of
from tests._fakes import FakeSession

NOW = datetime(2026, 9, 28, tzinfo=timezone.utc)


@pytest.mark.asyncio
async def test_resolve_job_applies_thediscdb_claims() -> None:
    db = FakeSession()
    job = Job(id="job_1", drive_id="d", disc_type=DiscType.BLURAY, status=JobStatus.IDENTIFIED, metadata_json={})
    track = Track(id="trk_1", job_id="job_1", kind=TrackKind.VIDEO_TITLE, index=1, source_ref="1")
    db.rows["jobs"] = [job]
    db.rows["tracks"] = [track]
    put_source(job, "thediscdb", SourceClaims(tracks={"1": TrackClaim(role=TrackRole.EPISODE, episode=3)}))
    outcome = await resolve_job(db, job)  # type: ignore[arg-type]
    assert outcome.changed == 2
    assert outcome.track_ids == frozenset({"trk_1"})
    assert track.episode_number == 3
    assert track.identity_provenance == {"role": "thediscdb", "episode_number": "thediscdb"}


@pytest.mark.asyncio
async def test_resolve_job_marks_a_held_match_unsure_and_clears_it_when_a_clean_one_wins() -> None:
    db = FakeSession()
    job = Job(id="job_u", drive_id="d", disc_type=DiscType.BLURAY, status=JobStatus.IDENTIFIED, metadata_json={})
    track = Track(id="trk_u", job_id="job_u", kind=TrackKind.VIDEO_TITLE, index=1, source_ref="1")
    db.rows["jobs"] = [job]
    db.rows["tracks"] = [track]
    held = SourceClaims(suggestion=True, tracks={"1": TrackClaim(role=TrackRole.EPISODE, episode=3)})
    put_source(job, "episodes_tmdb", held)
    outcome = await resolve_job(db, job)  # type: ignore[arg-type]
    assert track.episode_number == 3  # the guess is on the track
    assert claims_of(job).unsure is True
    assert outcome.changed == 3  # role, episode_number, and the flag
    assert (await resolve_job(db, job)).changed == 0  # type: ignore[arg-type]
    put_source(job, "episodes_tmdb", SourceClaims(tracks={"1": TrackClaim(role=TrackRole.EPISODE, episode=3)}))
    outcome = await resolve_job(db, job)  # type: ignore[arg-type]
    assert claims_of(job).unsure is False
    assert outcome.changed == 1  # only the flag flipped


@pytest.mark.asyncio
async def test_resolve_job_restarts_a_held_countdown_when_the_guess_turns_confident() -> None:
    """The guess held the review countdown; a confident placement restarts it
    instead of letting the long-elapsed one auto-rip the disc at once."""
    db = FakeSession()
    job = Job(id="job_w", drive_id="d", disc_type=DiscType.BLURAY, status=JobStatus.AWAITING_REVIEW, metadata_json={})
    track = Track(id="trk_w", job_id="job_w", kind=TrackKind.VIDEO_TITLE, index=1, source_ref="1")
    db.rows["jobs"] = [job]
    db.rows["tracks"] = [track]
    put_source(job, "episodes_tmdb", SourceClaims(suggestion=True, tracks={"1": TrackClaim(role=TrackRole.EPISODE)}))
    job.wait_start_time = NOW
    await resolve_job(db, job)  # type: ignore[arg-type]
    assert job.wait_start_time == NOW  # turning unsure leaves the countdown alone
    put_source(job, "episodes_tmdb", SourceClaims(tracks={"1": TrackClaim(role=TrackRole.EPISODE, episode=3)}))
    await resolve_job(db, job)  # type: ignore[arg-type]
    assert job.wait_start_time is not None and job.wait_start_time > NOW


@pytest.mark.asyncio
async def test_resolve_job_leaves_a_paused_countdown_paused() -> None:
    db = FakeSession()
    job = Job(id="job_p", drive_id="d", disc_type=DiscType.BLURAY, status=JobStatus.AWAITING_REVIEW, metadata_json={})
    track = Track(id="trk_p", job_id="job_p", kind=TrackKind.VIDEO_TITLE, index=1, source_ref="1")
    db.rows["jobs"] = [job]
    db.rows["tracks"] = [track]
    put_source(job, "episodes_tmdb", SourceClaims(suggestion=True, tracks={"1": TrackClaim(role=TrackRole.EPISODE)}))
    await resolve_job(db, job)  # type: ignore[arg-type]
    put_source(job, "episodes_tmdb", SourceClaims(tracks={"1": TrackClaim(role=TrackRole.EPISODE, episode=3)}))
    await resolve_job(db, job)  # type: ignore[arg-type]
    assert job.wait_start_time is None


@pytest.mark.asyncio
async def test_resolve_job_idempotent_second_call_changes_nothing() -> None:
    # Re-resolving an already-resolved job (e.g. ripper retry) must be a
    # no-op: same winners, nothing left to change.
    db = FakeSession()
    job = Job(id="job_2", drive_id="d", disc_type=DiscType.BLURAY, status=JobStatus.IDENTIFIED, metadata_json={})
    track = Track(id="trk_2", job_id="job_2", kind=TrackKind.VIDEO_TITLE, index=1, source_ref="1")
    db.rows["jobs"] = [job]
    db.rows["tracks"] = [track]
    put_source(job, "thediscdb", SourceClaims(tracks={"1": TrackClaim(role=TrackRole.EPISODE, episode=3)}))
    assert (await resolve_job(db, job)).changed == 2  # type: ignore[arg-type]
    assert (await resolve_job(db, job)).changed == 0  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_resolve_job_resets_when_config_disables_the_winning_source() -> None:
    """End-to-end: episodes_tmdb's claim applied the track's episode;
    the operator's config then enables only tvmaze, and the next resolve_job
    clears the field episodes_tmdb no longer gets to hold."""
    db = FakeSession()
    job = Job(id="job_3", drive_id="d", disc_type=DiscType.BLURAY, status=JobStatus.IDENTIFIED, metadata_json={})
    track = Track(id="trk_3", job_id="job_3", kind=TrackKind.VIDEO_TITLE, index=1, source_ref="1")
    db.rows["jobs"] = [job]
    db.rows["tracks"] = [track]
    put_source(job, "episodes_tmdb", SourceClaims(tracks={"1": TrackClaim(role=TrackRole.EPISODE, episode=3)}))
    await resolve_job(db, job)  # type: ignore[arg-type]
    assert track.episode_number == 3

    db.rows["config"] = [Config(id=1, episode_sources=["tvmaze"])]
    await resolve_job(db, job)  # type: ignore[arg-type]

    assert track.episode_number is None


def test_run_disc_hints_records_both_sources_and_skips() -> None:
    job = Job(id="job_1", drive_id="d", disc_type=DiscType.DVD, status=JobStatus.CREATED, metadata_json={})
    scan = ScanResult(disc_type=DiscType.DVD, volume_label="LOST_S2D3")
    run_disc_hints(job, scan, now=NOW)
    sources = claims_of(job).sources
    assert sources["bd_title"].status == "skipped"
    assert sources["label"].job.model_dump(exclude_unset=True) == {"season": 2, "disc_number": 3, "title": "lost"}
    assert hint_title(job) == "lost"


def test_hint_title_prefers_bd_title() -> None:
    job = Job(id="job_1", drive_id="d", disc_type=DiscType.BLURAY, status=JobStatus.CREATED, metadata_json={})
    scan = ScanResult(disc_type=DiscType.BLURAY, volume_label="WW_S3D2", bd_meta=BdDiscMeta(name="The West Wing"))
    run_disc_hints(job, scan, now=NOW)
    assert hint_title(job) == "the west wing"


def test_run_disc_hints_sources_param_limits_which_sources_run() -> None:
    """`sources` narrows run_disc_hints to the operator's enabled
    disc-hint sources -- an unlisted source is neither run nor recorded."""
    from arm_backend.identity.sources.registry import LABEL

    job = Job(id="job_1", drive_id="d", disc_type=DiscType.BLURAY, status=JobStatus.CREATED, metadata_json={})
    scan = ScanResult(disc_type=DiscType.BLURAY, volume_label="LOST_S2D3", bd_meta=BdDiscMeta(name="The West Wing"))
    run_disc_hints(job, scan, now=NOW, sources=(LABEL,))
    sources = claims_of(job).sources
    assert set(sources) == {"label"}
    assert sources["label"].status == "ok"


def test_hint_title_sources_param_ignores_other_stored_entries() -> None:
    """`hint_title` only reads the passed `sources`, so a stored bd_title
    entry (from a prior, differently-configured run) is not consulted."""
    from arm_backend.identity.sources.registry import LABEL

    job = Job(id="job_1", drive_id="d", disc_type=DiscType.BLURAY, status=JobStatus.CREATED, metadata_json={})
    scan = ScanResult(disc_type=DiscType.BLURAY, volume_label="LOST_S2D3", bd_meta=BdDiscMeta(name="The West Wing"))
    run_disc_hints(job, scan, now=NOW)
    assert hint_title(job) == "the west wing"  # bd_title outranks label by default
    assert hint_title(job, (LABEL,)) == "lost"


def test_hint_year_is_the_best_ranked_bracketed_year() -> None:
    """The BDMT name's bracketed year outranks the label's; a label with no bracketed year gives none."""
    job = Job(id="job_1", drive_id="d", disc_type=DiscType.BLURAY, status=JobStatus.CREATED, metadata_json={})
    scan = ScanResult(disc_type=DiscType.BLURAY, volume_label="ARRIVAL_2016", bd_meta=BdDiscMeta(name="Arrival (2016)"))
    run_disc_hints(job, scan, now=NOW)
    assert hint_year(job) == 2016
    plain = Job(id="job_2", drive_id="d", disc_type=DiscType.DVD, status=JobStatus.CREATED, metadata_json={})
    run_disc_hints(plain, ScanResult(disc_type=DiscType.DVD, volume_label="ARRIVAL_2016"), now=NOW)
    assert hint_year(plain) is None


def test_hint_title_none_without_hints() -> None:
    job = Job(id="job_1", drive_id="d", disc_type=DiscType.CD, status=JobStatus.CREATED, metadata_json={})
    run_disc_hints(job, ScanResult(disc_type=DiscType.CD), now=NOW)
    assert hint_title(job) is None


def test_hint_is_tv_true_for_season_shaped_label() -> None:
    job = Job(id="job_1", drive_id="d", disc_type=DiscType.DVD, status=JobStatus.CREATED, metadata_json={})
    run_disc_hints(job, ScanResult(disc_type=DiscType.DVD, volume_label="LOST_S2D3"), now=NOW)
    assert hint_is_tv(job) is True


def test_hint_season_is_the_hinted_season_or_none() -> None:
    job = Job(id="job_1", drive_id="d", disc_type=DiscType.DVD, status=JobStatus.CREATED, metadata_json={})
    assert hint_season(job) is None
    run_disc_hints(job, ScanResult(disc_type=DiscType.DVD, volume_label="LOST_S2D3"), now=NOW)
    assert hint_season(job) == 2


def test_hint_is_tv_false_for_movie_shaped_label() -> None:
    job = Job(id="job_1", drive_id="d", disc_type=DiscType.DVD, status=JobStatus.CREATED, metadata_json={})
    run_disc_hints(job, ScanResult(disc_type=DiscType.DVD, volume_label="LOTR_FELLOWSHIP_D2"), now=NOW)
    assert hint_is_tv(job) is False


def test_hint_is_tv_false_for_cd() -> None:
    job = Job(id="job_1", drive_id="d", disc_type=DiscType.CD, status=JobStatus.CREATED, metadata_json={})
    run_disc_hints(job, ScanResult(disc_type=DiscType.CD), now=NOW)
    assert hint_is_tv(job) is False


def test_hint_is_tv_ignores_a_season_claim_from_an_unlisted_source() -> None:
    """`hint_is_tv` only consults the passed `sources` -- a label claim with
    a season (stored from a prior, differently-configured run) does not make
    the job TV-shaped when `sources` narrows to bd_title alone."""
    from arm_backend.identity.sources.registry import BD_TITLE, LABEL

    job = Job(id="job_1", drive_id="d", disc_type=DiscType.DVD, status=JobStatus.CREATED, metadata_json={})
    run_disc_hints(job, ScanResult(disc_type=DiscType.DVD, volume_label="LOST_S2D3"), now=NOW, sources=(LABEL,))
    assert claims_of(job).sources["label"].job.season == 2
    assert hint_is_tv(job, (BD_TITLE,)) is False


def test_run_disc_hints_handles_pathological_bd_name() -> None:
    # Pathological BD name (a disc-number digit run past int()'s digit-count
    # limit) does not raise: parse_label's bounds check catches the ValueError and
    # drops the disc number, so bd_title still runs to completion (status "ok", no disc claim).
    job = Job(id="job_1", drive_id="d", disc_type=DiscType.BLURAY, status=JobStatus.CREATED, metadata_json={})
    pathological_name = "X D" + "9" * 4301
    scan = ScanResult(disc_type=DiscType.BLURAY, volume_label="LOST_S2D3", bd_meta=BdDiscMeta(name=pathological_name))
    run_disc_hints(job, scan, now=NOW)
    sources = claims_of(job).sources
    assert sources["bd_title"].status == "ok"
    assert sources["bd_title"].job.model_dump(exclude_unset=True) == {"title": "x"}
    assert sources["label"].status == "ok"
    assert sources["label"].job.model_dump(exclude_unset=True) == {"season": 2, "disc_number": 3, "title": "lost"}
    # bd_title is ranked ahead of label and its (low-quality but non-empty)
    # title wins.
    assert hint_title(job) == "x"


def test_run_disc_hints_handles_source_applies_to_exception(monkeypatch) -> None:
    # When a source's applies_to method raises an exception, run_disc_hints
    # records status=error with the exception detail, and continues with other sources.
    from arm_backend.identity.sources import registry

    job = Job(id="job_1", drive_id="d", disc_type=DiscType.DVD, status=JobStatus.CREATED, metadata_json={})
    scan = ScanResult(disc_type=DiscType.DVD, volume_label="LOST_S2D3")

    # Monkeypatch BD_TITLE's applies_to to raise
    original_applies_to = registry.BD_TITLE.applies_to

    def boom(ctx):
        raise RuntimeError("intentional test error")

    monkeypatch.setattr(registry.BD_TITLE, "applies_to", boom)
    run_disc_hints(job, scan, now=NOW)
    monkeypatch.setattr(registry.BD_TITLE, "applies_to", original_applies_to)

    sources = claims_of(job).sources
    assert sources["bd_title"].status == "error"
    assert "RuntimeError" in sources["bd_title"].detail
    assert "intentional test error" in sources["bd_title"].detail
    # Label source should have run successfully
    assert sources["label"].status == "ok"
    assert sources["label"].job.model_dump(exclude_unset=True) == {"season": 2, "disc_number": 3, "title": "lost"}


def test_run_disc_hints_error_keeps_last_good_after_prior_ok(monkeypatch) -> None:
    """A source that previously matched on this job and now errors (e.g. a
    transient provider outage on re-run) must not wipe its earlier-good
    claims -- run_disc_hints stores through put_source's keep-last-good rule."""
    from arm_backend.identity.sources import registry

    job = Job(id="job_1", drive_id="d", disc_type=DiscType.BLURAY, status=JobStatus.CREATED, metadata_json={})
    scan = ScanResult(disc_type=DiscType.BLURAY, volume_label="LOST_S2D3", bd_meta=BdDiscMeta(name="The West Wing"))
    run_disc_hints(job, scan, now=NOW)
    assert claims_of(job).sources["bd_title"].status == "ok"

    def boom(ctx):
        raise RuntimeError("provider outage")

    monkeypatch.setattr(registry.BD_TITLE, "run", boom)
    run_disc_hints(job, scan, now=NOW)

    entry = claims_of(job).sources["bd_title"]
    assert entry.status == "ok"
    assert entry.job.model_dump(exclude_unset=True) == {"title": "the west wing"}
    assert entry.extra["last_error"]["detail"] == "RuntimeError: provider outage"
    assert hint_title(job) == "the west wing"


def test_run_disc_hints_error_with_changed_inputs_replaces_last_good(monkeypatch) -> None:
    """The kept claims must describe the same inputs: an error on a different
    BDMT name stores the error (with the inputs it would have used)."""
    from arm_backend.identity.sources import registry

    job = Job(id="job_1", drive_id="d", disc_type=DiscType.BLURAY, status=JobStatus.CREATED, metadata_json={})
    run_disc_hints(job, ScanResult(disc_type=DiscType.BLURAY, bd_meta=BdDiscMeta(name="The West Wing")), now=NOW)
    assert claims_of(job).sources["bd_title"].status == "ok"

    def boom(ctx):
        raise RuntimeError("provider outage")

    monkeypatch.setattr(registry.BD_TITLE, "run", boom)
    run_disc_hints(job, ScanResult(disc_type=DiscType.BLURAY, bd_meta=BdDiscMeta(name="Lost")), now=NOW)

    entry = claims_of(job).sources["bd_title"]
    assert entry.status == "error"
    assert entry.inputs == {"name": "Lost"}
    assert hint_title(job) is None


def test_run_disc_hints_records_label_inputs_on_error(monkeypatch) -> None:
    from arm_backend.identity.sources import registry

    job = Job(id="job_1", drive_id="d", disc_type=DiscType.DVD, status=JobStatus.CREATED, metadata_json={})

    def boom(ctx):
        raise RuntimeError("boom")

    monkeypatch.setattr(registry.LABEL, "applies_to", boom)
    run_disc_hints(job, ScanResult(disc_type=DiscType.DVD, volume_label="LOST_S2D3"), now=NOW)
    entry = claims_of(job).sources["label"]
    assert entry.status == "error" and entry.inputs == {"volume_label": "LOST_S2D3"}


def test_run_disc_hints_error_inputs_fall_back_to_empty(monkeypatch) -> None:
    # If even reading the inputs fails, the error is still recorded (no inputs).
    from arm_backend.identity.sources import registry

    job = Job(id="job_1", drive_id="d", disc_type=DiscType.DVD, status=JobStatus.CREATED, metadata_json={})

    def boom(ctx):
        raise RuntimeError("boom")

    monkeypatch.setattr(registry.LABEL, "run", boom)
    monkeypatch.setattr(registry.LABEL, "inputs", boom)
    run_disc_hints(job, ScanResult(disc_type=DiscType.DVD, volume_label="LOST_S2D3"), now=NOW)
    entry = claims_of(job).sources["label"]
    assert entry.status == "error" and entry.inputs == {}


def test_bd_title_inputs_empty_without_bd_meta() -> None:
    from arm_backend.identity.sources.base import JobContext
    from arm_backend.identity.sources.registry import BD_TITLE

    job = Job(id="job_1", drive_id="d", disc_type=DiscType.BLURAY, status=JobStatus.CREATED, metadata_json={})
    ctx = JobContext(job=job, scan=ScanResult(disc_type=DiscType.BLURAY), now=NOW)
    assert BD_TITLE.inputs(ctx) == {}


def test_run_disc_hints_handles_source_run_exception(monkeypatch) -> None:
    # When a source's run() method raises (applies_to said it applies), run_disc_hints
    # records status=error with the exception detail, and continues with other sources.
    from arm_backend.identity.sources import registry

    job = Job(id="job_1", drive_id="d", disc_type=DiscType.BLURAY, status=JobStatus.CREATED, metadata_json={})
    scan = ScanResult(
        disc_type=DiscType.BLURAY, volume_label="LOST_S2D3", bd_meta=BdDiscMeta(name="The West Wing Disc 2")
    )

    def boom(ctx):
        raise RuntimeError("intentional run() error")

    monkeypatch.setattr(registry.BD_TITLE, "run", boom)
    run_disc_hints(job, scan, now=NOW)

    sources = claims_of(job).sources
    assert sources["bd_title"].status == "error"
    assert "RuntimeError" in sources["bd_title"].detail
    assert "intentional run() error" in sources["bd_title"].detail
    # Label source should have run successfully
    assert sources["label"].status == "ok"
    assert sources["label"].job.model_dump(exclude_unset=True) == {"season": 2, "disc_number": 3, "title": "lost"}


def test_run_disc_hints_passes_source_name_to_iso_name() -> None:
    job = Job(id="job_1", drive_id="d", disc_type=DiscType.BLURAY, status=JobStatus.CREATED, metadata_json={})
    scan = ScanResult(disc_type=DiscType.BLURAY, volume_label="BR2049_D1")
    run_disc_hints(job, scan, now=NOW, source_name="Blade_Runner_2049_(2017)_[3D]")
    sources = claims_of(job).sources
    assert sources["iso_name"].status == "ok"
    assert sources["iso_name"].job.model_dump(exclude_unset=True) == {"title": "blade runner 2049", "year": 2017}
    assert sources["label"].status == "ok"


def test_run_disc_hints_skips_iso_name_without_a_source_name() -> None:
    job = Job(id="job_1", drive_id="d", disc_type=DiscType.DVD, status=JobStatus.CREATED, metadata_json={})
    run_disc_hints(job, ScanResult(disc_type=DiscType.DVD, volume_label="LOST_S2D3"), now=NOW)
    entry = claims_of(job).sources["iso_name"]
    assert (entry.status, entry.detail) == ("skipped", "not an ISO rip")
