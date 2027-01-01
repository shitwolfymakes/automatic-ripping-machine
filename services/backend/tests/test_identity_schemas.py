"""identity_claims schemas: presence semantics survive a JSON round trip."""

from typing import get_args

from arm_common.enums import TrackRole
from arm_common.schemas import JobMetadata
from arm_common.schemas.jobs import TrackRevertField
from arm_common.schemas.identity import (
    TRACK_CLAIM_FIELDS,
    IdentityClaims,
    JobClaim,
    SourceClaims,
    TrackClaim,
)

from arm_backend.identify.resolve.fields import IDENTITY_JOB_FIELDS


def test_track_claim_presence_survives_round_trip() -> None:
    claim = TrackClaim(title=None, episode=5)
    dumped = claim.model_dump(mode="json", exclude_unset=True)
    assert dumped == {"title": None, "episode": 5}
    again = TrackClaim.model_validate(dumped)
    assert again.model_fields_set == {"title", "episode"}


def test_identity_claims_round_trip_through_job_metadata() -> None:
    claims = IdentityClaims(
        sources={"placement:disc_map": SourceClaims(tracks={"1": TrackClaim(role=TrackRole.MAIN, selected=True)})},
    )
    md = JobMetadata(identity_claims=claims)
    raw = md.model_dump(mode="json", exclude_unset=True)
    assert raw["identity_claims"]["sources"]["placement:disc_map"]["tracks"]["1"] == {"role": "main", "selected": True}
    back = JobMetadata.model_validate(raw)
    assert back.identity_claims is not None
    assert back.identity_claims.sources["placement:disc_map"].tracks["1"].role is TrackRole.MAIN


def test_field_maps_cover_resolver_managed_fields() -> None:
    assert set(TRACK_CLAIM_FIELDS.values()) == {
        "role",
        "title",
        "edition",
        "season",
        "episode_number",
        "episode_number_end",
        "episode_name",
        "custom_filename",
        "excluded",
    }


def test_every_identity_job_field_is_a_job_claim_field() -> None:
    """The one job-field map names only fields a JobClaim can carry, and every JobClaim field has a target."""
    # `cleared_ids` qualifies `external_ids` (the id keys a claim states empty); it is no job field of its own.
    assert set(IDENTITY_JOB_FIELDS) == set(JobClaim.model_fields) - {"cleared_ids"}


def test_job_metadata_has_no_thediscdb_section() -> None:
    assert "placement:disc_map" not in JobMetadata.model_fields


def test_job_metadata_identity_claims_valid_parses_invalid_passes_through() -> None:
    valid = JobMetadata.model_validate({"identity_claims": {"sources": {"manual": {"tracks": {"1": {"title": None}}}}}})
    assert isinstance(valid.identity_claims, IdentityClaims)
    corrupt = {"sources": "garbage", "future_key": 1}
    raw = JobMetadata.model_validate({"identity_claims": corrupt})
    assert raw.identity_claims == corrupt
    assert raw.model_dump(mode="json", exclude_unset=True)["identity_claims"] == corrupt


def test_track_revert_field_literal_matches_track_claim_attrs() -> None:
    assert set(get_args(TrackRevertField)) == set(TRACK_CLAIM_FIELDS.values())


def test_router_identity_attr_sets_derive_from_claim_fields() -> None:
    from arm_backend.identify.resolve import manual_edits

    assert manual_edits._IDENTITY_TRACK_ATTRS == frozenset(TRACK_CLAIM_FIELDS.values())
    # JobUpdateRequest has no season (season is set through /resolve); its kind is an identity field.
    assert manual_edits._IDENTITY_JOB_ATTRS == frozenset({"disc_number", "disc_total", "media_type"})


def test_source_claims_suggestion_and_new_external_ids_round_trip() -> None:
    sc = SourceClaims(suggestion=True)
    assert SourceClaims.model_validate(sc.model_dump(mode="json", exclude_unset=True)).suggestion is True
    claim = JobClaim(external_ids={"tvmaze": "82", "anidb": 1, "tvdb": None})
    assert claim.external_ids == {"tvmaze": "82", "anidb": "1"}


def test_a_stored_manual_claim_without_cleared_ids_still_parses() -> None:
    # The shape 0085 wrote: no `cleared_ids`.
    stored = {"status": "ok", "detail": "migration_0085", "job": {"title": "Heat", "external_ids": {"tmdb": "949"}}}
    assert SourceClaims.model_validate(stored).job.cleared_ids is None
