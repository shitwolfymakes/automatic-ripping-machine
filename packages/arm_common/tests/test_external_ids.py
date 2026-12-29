"""External ids are a mapping of id key to string id: blanks dropped, numbers as strings, keys of one form."""

import pytest
from pydantic import TypeAdapter, ValidationError

from arm_common.schemas import ExternalIds, ExternalIdsInput, present_ids
from arm_common.schemas import external_ids as module

_IDS: TypeAdapter[ExternalIds] = TypeAdapter(ExternalIds)
_INPUT: TypeAdapter[ExternalIdsInput] = TypeAdapter(ExternalIdsInput)


def test_reading_ids_drops_blanks_and_stringifies() -> None:
    raw = {"imdb": " tt0071003 ", "tmdb": 5084, "tvdb": None, "tvmaze": "", "rating": 1.5}
    assert _IDS.validate_python(raw) == {"imdb": "tt0071003", "tmdb": "5084", "rating": "1.5"}


def test_any_key_of_the_id_key_form_is_accepted_others_fail() -> None:
    assert _IDS.validate_python({"some_new_provider2": "x"}) == {"some_new_provider2": "x"}
    for bad in ("Imdb", "2tmdb", "tmdb-kind", ""):
        with pytest.raises(ValidationError, match="id keys must match"):
            _IDS.validate_python({bad: "1"})


def test_a_value_that_is_no_id_fails() -> None:
    with pytest.raises(ValidationError):
        _IDS.validate_python({"tmdb": {"nested": 1}})
    with pytest.raises(ValidationError):
        _IDS.validate_python({"tmdb": True})
    with pytest.raises(ValidationError):
        _IDS.validate_python(["imdb"])


def test_input_ids_keep_a_clear() -> None:
    assert _INPUT.validate_python({"imdb": None, "tmdb": "", "tvdb": 77170}) == {
        "imdb": None,
        "tmdb": None,
        "tvdb": "77170",
    }
    with pytest.raises(ValidationError, match="id keys must match"):
        _INPUT.validate_python({"Bad": None})
    with pytest.raises(ValidationError):
        _INPUT.validate_python("imdb")


def test_ids_serialise_as_a_plain_object() -> None:
    schema = _IDS.json_schema()
    assert schema["type"] == "object"
    assert schema["additionalProperties"] == {"type": "string"}
    assert schema["propertyNames"] == {"pattern": module.ID_KEY_PATTERN}


def test_present_ids_keeps_only_ids() -> None:
    assert present_ids({"imdb": "tt1", "tmdb": 42, "tvdb": None, "x": " ", "flag": True, "list": [1]}) == {
        "imdb": "tt1",
        "tmdb": "42",
    }
