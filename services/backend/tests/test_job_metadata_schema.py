"""JobMetadata typed core: flag helpers + round-trip safety."""

from __future__ import annotations


from arm_common.enums import DiscType, JobStatus
from arm_common.models.job import Job
from arm_common.schemas import JobMetadata, JobView, flag_is_set, with_flags

from arm_backend.job_views import job_view


def make_job(**overrides: object) -> Job:
    defaults: dict[str, object] = {
        "id": "job_01JZXR7K3M5Q8N4VWA00000099",
        "drive_id": "drv_x",
        "disc_type": DiscType.DVD,
        "status": JobStatus.RIPPED,
        "title": "X",
        "year": 2000,
        "metadata_json": {},
        "resumed_from_crash": False,
    }
    defaults.update(overrides)
    return Job(**defaults)


def test_jobview_types_metadata_and_keeps_unknown_keys() -> None:
    job = make_job(
        metadata_json={
            "identity": {"provider": "tmdb"},
            "someday_key": {"kept": True},  # extra="allow" grace must survive the wire
        }
    )
    view = JobView.model_validate(job)
    assert view.metadata_json.identity.provider == "tmdb"
    dumped = view.model_dump(mode="json")["metadata_json"]
    assert dumped["someday_key"] == {"kept": True}


def test_with_flags_sets_section_and_removes_legacy_key() -> None:
    md = {"unidentified": True, "k": "v"}
    out = with_flags(md, unidentified=True, dispatch_timeout=True)
    assert out["flags"] == {"unidentified": True, "dispatch_timeout": True}
    assert "unidentified" not in out
    assert out["k"] == "v"
    assert md == {"unidentified": True, "k": "v"}  # input untouched


def test_flag_is_set_prefers_section_over_legacy() -> None:
    assert flag_is_set({"flags": {"unidentified": True}}, "unidentified") is True
    assert flag_is_set({"flags": {"unidentified": False}, "unidentified": True}, "unidentified") is False
    assert flag_is_set({"unidentified": True}, "unidentified") is True  # pre-0032 rows (no flags section yet)
    assert flag_is_set(None, "unidentified") is False


def test_job_metadata_round_trips_unknown_keys() -> None:
    """extra="allow" everywhere: pre-0032 rows (no typed sections yet) and
    pre-0033 rows that still carry the (now-retired) pending_session_id
    mirror must survive a validate -> dump round-trip unchanged."""
    raw = {
        "scan_result": None,
        "pending_session_id": "ses_x",
        "some_legacy_key": {"nested": 1},
        "flags": {"unidentified": True, "future_flag": True},
    }
    parsed = JobMetadata.model_validate(raw)
    assert parsed.flags.unidentified is True
    dumped = parsed.model_dump(mode="json")
    assert dumped["pending_session_id"] == "ses_x"
    assert dumped["some_legacy_key"] == {"nested": 1}
    assert dumped["flags"]["future_flag"] is True


def _load_reshape():
    import importlib.util
    from pathlib import Path

    path = Path(__file__).resolve().parents[1] / "migrations" / "versions" / "0032_job_metadata_sections.py"
    spec = importlib.util.spec_from_file_location("mig_0032", path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod._reshape


def test_migration_0032_reshape_lifts_legacy_rows() -> None:
    reshape = _load_reshape()
    md = {
        "scan_result": {"disc_type": "dvd"},
        "pending_session_id": "ses_x",
        "imdb_id": "tt123",
        "artist": "The Beatles",
        "album": "Abbey Road",
        "tracks": [{"title": "Come Together"}],
        "unidentified": True,
        "poster_path": "/a.jpg",
        "Title": "Stale OMDb Key",
    }
    out = reshape(md)
    assert out is not None
    assert out["scan_result"] == {"disc_type": "dvd"}
    assert out["pending_session_id"] == "ses_x"
    assert out["identity"] == {"provider": "legacy", "external_ids": {"imdb": "tt123"}}
    assert out["music"]["artist"] == "The Beatles"
    assert out["music"]["tracks"][0]["title"] == "Come Together"
    assert out["flags"] == {"unidentified": True}
    assert out["provider_raw"]["legacy"] == {"poster_path": "/a.jpg", "Title": "Stale OMDb Key"}
    for stray in ("imdb_id", "artist", "album", "tracks", "unidentified", "poster_path", "Title"):
        assert stray not in out


def test_migration_0032_reshape_is_idempotent() -> None:
    reshape = _load_reshape()
    clean = {
        "scan_result": {"disc_type": "dvd"},
        "identity": {"provider": "tmdb", "external_ids": {"tmdb": "1726"}},
        "flags": {"unidentified": False},
        "provider_raw": {"tmdb": {"id": 1726}},
    }
    assert reshape(clean) is None


def _load_strip_mirror_keys():
    import importlib.util
    from pathlib import Path

    path = Path(__file__).resolve().parents[1] / "migrations" / "versions" / "0033_drop_metadata_mirrors.py"
    spec = importlib.util.spec_from_file_location("mig_0033", path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.strip_mirror_keys


def test_migration_0033_strip_mirror_keys_removes_lifted_columns() -> None:
    strip_mirror_keys = _load_strip_mirror_keys()
    md = {
        "scan_result": {"disc_type": "dvd"},
        "pending_session_id": "ses_x",
        "season": 3,
        "disc": 2,
        "identity": {"provider": "tmdb", "external_ids": {"tmdb": "1726"}},
    }
    out, changed = strip_mirror_keys(md)
    assert changed is True
    assert "pending_session_id" not in out
    assert "season" not in out
    assert "disc" not in out
    # other keys untouched
    assert out["scan_result"] == {"disc_type": "dvd"}
    assert out["identity"] == {"provider": "tmdb", "external_ids": {"tmdb": "1726"}}
    # input untouched (pure function)
    assert md["pending_session_id"] == "ses_x"


def test_migration_0033_strip_mirror_keys_is_idempotent() -> None:
    strip_mirror_keys = _load_strip_mirror_keys()
    clean = {
        "scan_result": {"disc_type": "dvd"},
        "identity": {"provider": "tmdb", "external_ids": {"tmdb": "1726"}},
        "flags": {"unidentified": False},
    }
    out, changed = strip_mirror_keys(clean)
    assert changed is False
    assert out == clean

    # second pass on the already-stripped output is a no-op too
    md = {"scan_result": {}, "pending_session_id": "ses_x", "season": 1, "disc": 1}
    first_out, first_changed = strip_mirror_keys(md)
    assert first_changed is True
    second_out, second_changed = strip_mirror_keys(first_out)
    assert second_changed is False
    assert second_out == first_out


_KOLCHAK_TITLES = [{"index": i, "duration_seconds": d} for i, d in enumerate((3093, 3033, 3092, 3070, 3078, 542))]


def _scan(titles: list[dict]) -> dict:
    return {"disc_type": "bluray", "titles": titles}


def test_jobview_looks_episodic_from_the_stored_scan() -> None:
    assert (
        JobView.model_validate(make_job(metadata_json={"scan_result": _scan(_KOLCHAK_TITLES)})).looks_episodic is True
    )
    feature = [{"index": 0, "duration_seconds": 6960}, {"index": 1, "duration_seconds": 900}]
    assert JobView.model_validate(make_job(metadata_json={"scan_result": _scan(feature)})).looks_episodic is False
    assert JobView.model_validate(make_job(metadata_json={})).looks_episodic is False


def _ids(**ids: str) -> dict:
    return {"identity": {"provider": "tmdb", "external_ids": ids}}


def test_job_view_has_series_by_ids() -> None:
    assert job_view(make_job(metadata_json=_ids(tmdb="5084", tmdb_kind="tv"))).has_series is True
    assert job_view(make_job(metadata_json=_ids(tvdb="77170"))).has_series is True
    assert job_view(make_job(metadata_json=_ids(tvmaze="1234"))).has_series is True
    assert job_view(make_job(metadata_json=_ids(tmdb="1749913", tmdb_kind="movie"))).has_series is False
    assert job_view(make_job(metadata_json=_ids(imdb="tt0071003"))).has_series is False
    assert job_view(make_job(metadata_json={})).has_series is False


def test_job_view_has_series_when_a_source_resolved_a_show() -> None:
    md = {"identity_claims": {"sources": {"placement:episode_runtime:tvmaze": {"inputs": {"show_id": "1234"}}}}}
    assert job_view(make_job(metadata_json=md)).has_series is True


def test_jobview_computes_no_series_itself() -> None:
    # arm_common names no provider: the field is the backend's to fill.
    assert JobView.model_validate(make_job(metadata_json=_ids(tvdb="77170"))).has_series is False


def test_jobview_episodes_unsure_reads_the_claims_flag_for_tv_only() -> None:
    held = {"identity_claims": {"sources": {"episodes_tmdb": {"status": "ok", "suggestion": True}}, "unsure": True}}
    tv = make_job(metadata_json=held)
    tv.media_type = "tv"
    assert JobView.model_validate(tv).episodes_unsure is True
    movie = make_job(metadata_json=held)
    movie.media_type = "movie"
    assert JobView.model_validate(movie).episodes_unsure is False  # switched to Movie: nothing to hold
    sure = {"identity_claims": {"sources": {"episodes_tmdb": {"status": "ok"}}}}
    sure_tv = make_job(metadata_json=sure)
    sure_tv.media_type = "tv"
    assert JobView.model_validate(sure_tv).episodes_unsure is False
    assert JobView.model_validate(make_job(metadata_json={})).episodes_unsure is False


def test_jobview_carries_the_shortest_title_the_rip_writes() -> None:
    assert (
        JobView.model_validate(
            make_job(metadata_json={"rip_min_length_seconds": 300})
        ).metadata_json.rip_min_length_seconds
        == 300
    )
    assert JobView.model_validate(make_job(metadata_json={})).metadata_json.rip_min_length_seconds is None
