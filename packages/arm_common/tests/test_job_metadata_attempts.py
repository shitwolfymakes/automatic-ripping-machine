import pytest
from pydantic import ValidationError

from arm_common import IdentifyAttemptOutcome, IdentifyAttemptStep, MediaType
from arm_common.schemas import JobMetadata


def test_an_old_stored_attempt_without_reason_still_loads():
    old = {"source": "tmdb", "step": "title", "kind": "movie", "outcome": "miss", "detail": "HEAT"}
    md = JobMetadata.model_validate({"identify_attempts": [old]})
    assert md.identify_attempts == [
        {
            "source": "tmdb",
            "step": IdentifyAttemptStep.TITLE,
            "kind": MediaType.MOVIE,
            "outcome": IdentifyAttemptOutcome.MISS,
            "detail": "HEAT",
        }
    ]


def test_an_attempt_with_a_reason_a_null_source_and_an_extra_key_loads_and_keeps_it():
    row = {
        "source": None,
        "step": "title",
        "kind": None,
        "outcome": "timeout",
        "detail": None,
        "reason": "no answer within 8 s",
        "legacy": 1,
    }
    attempt = JobMetadata.model_validate({"identify_attempts": [row]}).identify_attempts[0]
    assert attempt["reason"] == "no answer within 8 s"
    assert attempt["legacy"] == 1


def test_an_attempt_dumps_as_plain_json_strings():
    row = {"source": "tmdb", "step": "imdb", "kind": "tv", "outcome": "error", "detail": "tt1", "reason": "boom"}
    dumped = JobMetadata.model_validate({"identify_attempts": [row]}).model_dump(mode="json")
    assert dumped["identify_attempts"] == [row]


def test_an_unknown_outcome_is_rejected():
    row = {"source": "tmdb", "step": "title", "kind": "movie", "outcome": "bogus"}
    with pytest.raises(ValidationError):
        JobMetadata.model_validate({"identify_attempts": [row]})
