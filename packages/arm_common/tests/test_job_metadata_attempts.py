import pytest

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


GOOD = {"source": "tmdb", "step": "title", "kind": "movie", "outcome": "miss", "detail": "HEAT"}


@pytest.mark.parametrize(
    "bad",
    [
        {**GOOD, "outcome": "bogus"},
        {**GOOD, "step": "elsewhere"},
        {k: v for k, v in GOOD.items() if k != "kind"},
        {k: v for k, v in GOOD.items() if k != "source"},
        {**GOOD, "detail": 7},
        "not a dict",
    ],
)
def test_an_attempt_that_does_not_validate_is_dropped_and_the_rest_load(bad):
    md = JobMetadata.model_validate({"identify_attempts": [GOOD, bad]})
    assert md.identify_attempts is not None
    assert [a["detail"] for a in md.identify_attempts] == ["HEAT"]


def test_a_null_reason_loads():
    md = JobMetadata.model_validate({"identify_attempts": [{**GOOD, "reason": None}]})
    assert md.identify_attempts is not None and len(md.identify_attempts) == 1


@pytest.mark.parametrize("value", ["junk", {"a": 1}, 5])
def test_attempts_that_are_not_a_list_load_as_none(value):
    assert JobMetadata.model_validate({"identify_attempts": value}).identify_attempts is None


def test_an_empty_or_absent_list_is_kept():
    assert JobMetadata.model_validate({"identify_attempts": []}).identify_attempts == []
    assert JobMetadata.model_validate({}).identify_attempts is None
