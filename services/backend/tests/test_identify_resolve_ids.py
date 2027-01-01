"""Show-id resolution across episode-list providers."""

from datetime import UTC, datetime

import pytest

from arm_common import DiscType, Job, JobStatus
from arm_common.schemas import ExternalIds

from arm_backend.identity.episodes.model import Episode
from arm_backend.external_http import LookupError, LookupMiss
from arm_backend.identify.resolve.ids import current_ids, merge_new_ids, resolve_show_ids, same_work
from arm_backend.identify.resolve.precedence import ID_FILL_SOURCE
from arm_backend.metadata.providers import registry
from arm_backend.metadata.providers.registry import ProviderSpec


def _job(meta: dict | None = None) -> Job:
    return Job(
        id="job_1",
        drive_id="drv_1",
        disc_type=DiscType.BLURAY,
        status=JobStatus.IDENTIFIED,
        metadata_json=meta or {},
    )


class FakeProvider:
    """Minimal EpisodeSource double: records the ids it was called
    with and returns a canned result (or raises a canned error)."""

    def __init__(self, provider_id: str, *, result: str | None = None, error: Exception | None = None):
        self.provider_id = provider_id
        self.http = None
        self._result = result
        self._error = error
        self.calls: list[ExternalIds] = []

    async def resolve_show_id(self, ids: ExternalIds) -> str | None:
        self.calls.append(ids)
        if self._error is not None:
            raise self._error
        return self._result

    async def seasons(self, show_id: str) -> list[int]:
        return []

    async def season(self, show_id: str, number: int) -> list[Episode]:
        return []


def _by_id(*providers: FakeProvider) -> dict[str, FakeProvider]:
    """The providers as `resolve_show_ids` takes them: by provider id, in order."""
    return {p.provider_id: p for p in providers}


# ---------------------------------------------------------------------------
# current_ids
# ---------------------------------------------------------------------------


def test_current_ids_empty_job() -> None:
    assert current_ids(_job()) == {}


def test_current_ids_no_identity_section() -> None:
    assert current_ids(_job({"scan_result": {"x": 1}})) == {}


def test_current_ids_non_dict_identity_section() -> None:
    assert current_ids(_job({"identity": "garbage"})) == {}


def test_current_ids_non_dict_external_ids() -> None:
    job = _job({"identity": {"provider": "tmdb", "external_ids": "garbage"}})
    assert current_ids(job) == {}


def test_current_ids_invalid_external_ids_logs_and_is_empty(caplog) -> None:
    # A dict value where ExternalIds expects str|None fails pydantic
    # validation (unlike an int, which pydantic happily coerces to str).
    job = _job({"identity": {"external_ids": {"tmdb": {"nested": 1}}}})
    assert current_ids(job) == {}
    assert "external_ids invalid" in caplog.text


def test_current_ids_valid() -> None:
    job = _job({"identity": {"external_ids": {"tmdb": "1399", "imdb": "tt0944947"}}})
    ids = current_ids(job)
    assert ids.get("tmdb") == "1399"
    assert ids.get("imdb") == "tt0944947"


# ---------------------------------------------------------------------------
# resolve_show_ids
# ---------------------------------------------------------------------------


async def test_existing_id_is_not_re_resolved() -> None:
    job = _job({"identity": {"external_ids": {"tmdb": "1399"}}})
    provider = FakeProvider("tmdb", result="9999")

    result = await resolve_show_ids(job, _by_id(provider))

    assert result.get("tmdb") == "1399"
    assert provider.calls == []


async def test_a_resolved_id_is_returned_and_nothing_is_written() -> None:
    job = _job({"scan_result": {"x": 1}, "identity": {"provider": "manual", "external_ids": {"imdb": "tt1"}}})
    before = job.metadata_json
    provider = FakeProvider("tvmaze", result="123")

    result = await resolve_show_ids(job, _by_id(provider))

    assert result == {"imdb": "tt1", "tvmaze": "123"}
    assert provider.calls == [{"imdb": "tt1"}]
    assert job.metadata_json is before
    assert job.metadata_json["identity"]["external_ids"] == {"imdb": "tt1"}


async def test_provider_error_leaves_field_empty_others_still_resolve(caplog) -> None:
    job = _job({"identity": {"external_ids": {}}})
    failing = FakeProvider("tvdb", error=LookupError("boom"))
    ok = FakeProvider("tmdb", result="42")

    result = await resolve_show_ids(job, _by_id(failing, ok))

    assert result.get("tvdb") is None
    assert result.get("tmdb") == "42"
    assert "resolve_show_id failed source=tvdb" in caplog.text


async def test_raise_errors_propagates_source_error() -> None:
    """The episode stage passes `raise_errors=True` so a transient
    failure is an error for that provider, not a silent miss."""
    job = _job({"identity": {"external_ids": {}}})
    failing = FakeProvider("tvdb", error=LookupError("boom"))

    with pytest.raises(LookupError, match="boom"):
        await resolve_show_ids(job, _by_id(failing), raise_errors=True)


async def test_raise_errors_still_treats_a_miss_as_no_id() -> None:
    job = _job({"identity": {"external_ids": {}}})
    provider = FakeProvider("tvdb", error=LookupMiss("not found"))

    result = await resolve_show_ids(job, _by_id(provider), raise_errors=True)

    assert result.get("tvdb") is None


async def test_provider_miss_leaves_field_empty() -> None:
    job = _job({"identity": {"external_ids": {}}})
    provider = FakeProvider("tvdb", error=LookupMiss("not found"))

    result = await resolve_show_ids(job, _by_id(provider))

    assert result.get("tvdb") is None


async def test_provider_returning_none_leaves_field_empty_and_no_write() -> None:
    job = _job({"identity": {"external_ids": {}}})
    before = job.metadata_json
    provider = FakeProvider("tvdb", result=None)

    result = await resolve_show_ids(job, _by_id(provider))

    assert result.get("tvdb") is None
    assert job.metadata_json is before  # nothing new found, nothing written


async def test_earlier_resolved_id_is_visible_to_later_provider() -> None:
    job = _job({"identity": {"external_ids": {}}})
    seen: list[ExternalIds] = []

    class Recorder(FakeProvider):
        async def resolve_show_id(self, ids: ExternalIds) -> str | None:
            seen.append(ids)
            return "200"

    first = FakeProvider("tmdb", result="100")
    second = Recorder("tvmaze")

    result = await resolve_show_ids(job, _by_id(first, second))

    assert result.get("tmdb") == "100"
    assert result.get("tvmaze") == "200"
    assert seen[0].get("tmdb") == "100"


async def test_a_provider_is_asked_by_its_id_and_fills_its_specs_id_key() -> None:
    """A provider whose id differs from its id key is found by its provider id; the show id it resolves is kept
    under its spec's id key, and an id already held under that key means it is not asked."""
    registry.register(ProviderSpec(id="anilist", label="AniList", id_key="anilist_show", kinds=frozenset({"tv"})))
    try:
        anilist = FakeProvider("anilist", result="9")
        found = await resolve_show_ids(_job({"identity": {"external_ids": {"imdb": "tt1"}}}), _by_id(anilist))
        held = FakeProvider("anilist", result="should-not-be-asked")
        kept = await resolve_show_ids(_job({"identity": {"external_ids": {"anilist_show": "5"}}}), _by_id(held))
        unknown = FakeProvider("nope", result="1")
        ignored = await resolve_show_ids(_job(), _by_id(unknown))
    finally:
        registry.unregister("anilist")
    assert found == {"imdb": "tt1", "anilist_show": "9"} and anilist.calls == [{"imdb": "tt1"}]
    assert kept == {"anilist_show": "5"} and held.calls == []
    assert ignored == {} and unknown.calls == []


async def test_provider_asked_at_most_once() -> None:
    job = _job({"identity": {"external_ids": {}}})
    provider = FakeProvider("tmdb", result="1")

    await resolve_show_ids(job, _by_id(provider))

    assert len(provider.calls) == 1


async def test_job_without_identity_section_returns_ids_without_writing() -> None:
    job = _job({"scan_result": {"x": 1}})
    before = job.metadata_json
    provider = FakeProvider("tmdb", result="55")

    result = await resolve_show_ids(job, _by_id(provider))

    assert result.get("tmdb") == "55"
    assert job.metadata_json is before
    assert "identity" not in job.metadata_json


async def test_job_with_non_dict_identity_section_returns_ids_without_writing() -> None:
    job = _job({"identity": "garbage"})
    before = job.metadata_json
    provider = FakeProvider("tmdb", result="55")

    result = await resolve_show_ids(job, _by_id(provider))

    assert result.get("tmdb") == "55"
    assert job.metadata_json is before


# ---------------------------------------------------------------------------
# merge_new_ids
# ---------------------------------------------------------------------------

_NOW = datetime(2026, 12, 11, tzinfo=UTC)


def _claimed_job(ids: dict, *, owner: str | None = "work:weighted_search") -> Job:
    """A job whose ids came from `owner`'s claim (none: no source claims them)."""
    sources = {owner: {"status": "ok", "job": {"title": "T", "external_ids": ids}}} if owner else {}
    job = _job({"identity": {"provider": "tmdb", "external_ids": ids}, "identity_claims": {"sources": sources}})
    job.identity_provenance = {"external_ids": owner} if owner else None
    return job


def _claimed_ids(job: Job, source: str) -> dict | None:
    return job.metadata_json["identity_claims"]["sources"][source]["job"].get("external_ids")


def test_merge_new_ids_claims_the_ids_as_the_id_fill() -> None:
    target = _claimed_job({"imdb": "tt1"})

    assert merge_new_ids(target, {"imdb": "tt1", "tmdb": "1399"}, now=_NOW) is True

    # The key the lookup added and the settled id it went by (its anchor); the work's own ids stay the work's.
    assert _claimed_ids(target, ID_FILL_SOURCE) == {"imdb": "tt1", "tmdb": "1399"}
    assert _claimed_ids(target, "work:weighted_search") == {"imdb": "tt1"}
    # The claim changed, not the identity section: the settle writes the ids, with provenance.
    assert target.metadata_json["identity"]["external_ids"] == {"imdb": "tt1"}


def test_merge_new_ids_never_touches_the_operators_claim() -> None:
    target = _claimed_job({"imdb": "tt1"}, owner="manual")
    assert merge_new_ids(target, {"tvmaze": "200"}, now=_NOW) is True
    assert _claimed_ids(target, "manual") == {"imdb": "tt1"}
    assert _claimed_ids(target, ID_FILL_SOURCE) == {"tvmaze": "200"}


def test_merge_new_ids_with_no_claim_of_the_ids_carries_the_records_ids() -> None:
    target = _claimed_job({"imdb": "tt1"}, owner=None)
    assert merge_new_ids(target, {"tvmaze": "200"}, now=_NOW) is True
    assert list(target.metadata_json["identity_claims"]["sources"]) == [ID_FILL_SOURCE]
    assert _claimed_ids(target, ID_FILL_SOURCE) == {"imdb": "tt1", "tvmaze": "200"}


def test_merge_new_ids_never_overwrites_an_existing_id() -> None:
    target = _claimed_job({"tmdb": "local"})
    # `found` disagrees on tmdb (as if a concurrent edit changed it after compute captured its own snapshot) but
    # also brings a genuinely new id.
    assert merge_new_ids(target, {"tmdb": "different", "tvmaze": "200"}, now=_NOW) is True
    assert _claimed_ids(target, ID_FILL_SOURCE) == {"tvmaze": "200"}


def test_merge_new_ids_keeps_the_keys_an_earlier_match_added() -> None:
    target = _claimed_job({"imdb": "tt1"})
    assert merge_new_ids(target, {"tvmaze": "200"}, now=_NOW) is True
    # The settle would have written the earlier key; here the job still shows only the work's ids.
    assert merge_new_ids(target, {"tvdb": "300"}, now=_NOW) is True
    assert _claimed_ids(target, ID_FILL_SOURCE) == {"tvmaze": "200", "tvdb": "300"}


def test_merge_new_ids_nothing_new_returns_false() -> None:
    target = _claimed_job({"imdb": "tt1"})
    before = target.metadata_json
    assert merge_new_ids(target, {"imdb": "tt1"}, now=_NOW) is False
    assert target.metadata_json is before


# ---------------------------------------------------------------------------
# A movie's TMDb id is never a show id
# ---------------------------------------------------------------------------


def _ids_job(ids: dict) -> Job:
    return _job({"identity": {"provider": "tmdb", "external_ids": ids}})


async def test_movie_kind_tmdb_is_not_a_show_id() -> None:
    tmdb = FakeProvider("tmdb", result=None)
    ids = await resolve_show_ids(_ids_job({"tmdb": "1749913", "tmdb_kind": "movie"}), _by_id(tmdb))
    assert ids.get("tmdb") is None
    assert ids.get("tmdb_kind") is None  # never a tmdb=None + tmdb_kind="movie" pair
    assert tmdb.calls and tmdb.calls[0].get("tmdb") is None
    assert tmdb.calls[0].get("tmdb_kind") is None


async def test_movie_kind_tmdb_replaced_by_the_resolved_show() -> None:
    job = _ids_job({"tmdb": "1749913", "tmdb_kind": "movie", "imdb": "tt0071003"})
    ids = await resolve_show_ids(job, _by_id(FakeProvider("tmdb", result="5084")))
    assert ids == {"imdb": "tt0071003", "tmdb": "5084", "tmdb_kind": "tv"}


async def test_movie_kind_tmdb_kept_in_storage_when_nothing_resolves_it() -> None:
    job = _ids_job({"tmdb": "1749913", "tmdb_kind": "movie"})
    other = FakeProvider("tvmaze", result="77")
    assert await resolve_show_ids(job, _by_id(other)) == {"tvmaze": "77"}
    assert job.metadata_json["identity"]["external_ids"] == {"tmdb": "1749913", "tmdb_kind": "movie"}


async def test_unknown_kind_tmdb_is_still_used() -> None:
    tmdb = FakeProvider("tmdb", result="should-not-be-asked")
    ids = await resolve_show_ids(_ids_job({"tmdb": "1399"}), _by_id(tmdb))
    assert ids.get("tmdb") == "1399" and tmdb.calls == []


def test_merge_new_ids_replaces_a_movie_tmdb_with_a_show() -> None:
    job = _claimed_job({"tmdb": "1749913", "tmdb_kind": "movie"})
    assert merge_new_ids(job, {"tmdb": "5084", "tmdb_kind": "tv"}, now=_NOW) is True
    assert _claimed_ids(job, ID_FILL_SOURCE) == {"tmdb": "5084", "tmdb_kind": "tv"}


@pytest.mark.parametrize(
    ("settled", "ids", "expected"),
    [
        ({"tmdb": "1", "tmdb_kind": "tv"}, {"tmdb": "1", "tmdb_kind": "tv"}, True),
        ({"imdb": "tt1", "tmdb": "1"}, {"imdb": "tt1", "tvdb": "7"}, True),
        # A shared kind tag is no id.
        ({"tmdb": "1", "tmdb_kind": "tv"}, {"tmdb": "2", "tmdb_kind": "tv"}, False),
        # One TMDb number, a film and a show.
        ({"tmdb": "1", "tmdb_kind": "movie"}, {"tmdb": "1", "tmdb_kind": "tv"}, False),
        # A shared id contradicted by another is another work's.
        ({"imdb": "tt1", "tmdb": "1"}, {"imdb": "tt1", "tmdb": "2"}, False),
        ({"imdb": "tt1"}, {"tmdb": "1"}, False),
    ],
)
def test_same_work_needs_a_shared_id_and_no_contradiction(
    settled: dict[str, str], ids: dict[str, str], expected: bool
) -> None:
    assert same_work(settled, ids) is expected
