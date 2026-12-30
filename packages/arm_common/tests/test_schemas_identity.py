"""The stored identity claims: a track claim from before the roles were widened still reads."""

import pytest
from pydantic import ValidationError

from arm_common.enums import TrackRole
from arm_common.schemas.identity import IdentityClaims, TrackClaim


def test_a_claim_stored_with_the_folded_other_role_reads_as_extra() -> None:
    assert TrackClaim.model_validate({"role": "other"}).role is TrackRole.EXTRA
    claims = IdentityClaims.model_validate(
        {"sources": {"thediscdb": {"status": "ok", "tracks": {"1": {"role": "other"}, "2": {"role": "main"}}}}}
    )
    assert [c.role for c in claims.sources["thediscdb"].tracks.values()] == [TrackRole.EXTRA, TrackRole.MAIN]


def test_every_other_role_value_is_checked_against_the_enum() -> None:
    assert TrackClaim.model_validate({"role": "featurette"}).role is TrackRole.FEATURETTE
    assert TrackClaim.model_validate({"role": None}).role is None
    with pytest.raises(ValidationError):
        TrackClaim.model_validate({"role": "bonus"})
