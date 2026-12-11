import pytest
from pydantic import TypeAdapter, ValidationError

from arm_common.schemas import ImdbId, MusicBrainzId, NumericId

_MBID = "f5093c06-23e3-404f-aeaa-40f72885ee3a"
_IMDB: TypeAdapter[str] = TypeAdapter(ImdbId)
_NUMERIC: TypeAdapter[str] = TypeAdapter(NumericId)
_MB: TypeAdapter[str] = TypeAdapter(MusicBrainzId)


def test_ids_are_trimmed_and_lowercased_where_case_does_not_matter() -> None:
    assert _IMDB.validate_python(" TT0111161\n") == "tt0111161"
    assert _NUMERIC.validate_python(" 278 ") == "278"
    assert _MB.validate_python(_MBID.upper()) == _MBID


def test_longer_imdb_ids_pass() -> None:
    assert _IMDB.validate_python("tt10872600") == "tt10872600"
    assert _IMDB.validate_python("tt123456789") == "tt123456789"


@pytest.mark.parametrize(
    ("adapter", "bad"),
    [
        (_IMDB, "tt012345"),
        (_IMDB, "tt0123456a"),
        (_IMDB, "nm0000123"),
        (_NUMERIC, "01"),
        (_NUMERIC, "12345678901"),
        (_NUMERIC, "1.5"),
        (_MB, _MBID[:-1]),
    ],
)
def test_malformed_ids_fail(adapter: TypeAdapter[str], bad: str) -> None:
    with pytest.raises(ValidationError) as caught:
        adapter.validate_python(bad)
    [err] = caught.value.errors()
    assert "must be" in err["msg"]


@pytest.mark.parametrize("adapter", [_IMDB, _NUMERIC])
def test_a_non_string_id_is_a_type_error(adapter: TypeAdapter[str]) -> None:
    with pytest.raises(ValidationError) as caught:
        adapter.validate_python(278)
    assert caught.value.errors()[0]["type"] == "string_type"
