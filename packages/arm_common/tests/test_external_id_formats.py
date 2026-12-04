import pytest
from pydantic import ValidationError

from arm_common.schemas import ExternalIds, ExternalIdsInput

_MBID = "f5093c06-23e3-404f-aeaa-40f72885ee3a"


def test_input_ids_are_trimmed_and_lowercased_where_case_does_not_matter() -> None:
    ids = ExternalIdsInput(
        imdb=" TT0111161\n", tmdb=" 278 ", tvdb="81189", tvmaze="1", anidb="69", musicbrainz_release=_MBID.upper()
    )
    assert (ids.imdb, ids.tmdb, ids.tvdb, ids.tvmaze, ids.anidb) == ("tt0111161", "278", "81189", "1", "69")
    assert ids.musicbrainz_release == _MBID


def test_longer_imdb_ids_and_missing_ids_pass() -> None:
    assert ExternalIdsInput(imdb="tt10872600").imdb == "tt10872600"
    assert ExternalIdsInput(imdb="tt123456789").imdb == "tt123456789"
    assert ExternalIdsInput() == ExternalIdsInput(imdb=None, tmdb=None)


@pytest.mark.parametrize(
    ("field", "bad"),
    [
        ("imdb", "tt012345"),
        ("imdb", "tt0123456a"),
        ("imdb", "nm0000123"),
        ("tmdb", "01"),
        ("tmdb", "12345678901"),
        ("tvdb", "1.5"),
        ("musicbrainz_release", _MBID[:-1]),
    ],
)
def test_malformed_input_ids_fail_naming_the_field(field: str, bad: str) -> None:
    with pytest.raises(ValidationError) as caught:
        ExternalIdsInput.model_validate({field: bad})
    [err] = caught.value.errors()
    assert err["loc"] == (field,)
    assert "must be" in err["msg"]


@pytest.mark.parametrize("field", ["imdb", "tmdb"])
def test_a_non_string_id_is_a_type_error(field: str) -> None:
    with pytest.raises(ValidationError) as caught:
        ExternalIdsInput.model_validate({field: 278})
    assert caught.value.errors()[0]["type"] == "string_type"


def test_stored_and_provider_ids_are_not_format_checked() -> None:
    assert ExternalIds(imdb="legacy", tmdb="x").imdb == "legacy"


def test_well_formed_leaves_out_only_the_malformed_ids() -> None:
    stored = ExternalIds(imdb="legacy", tmdb="1726", tvdb=None, tmdb_kind="movie")
    ids, dropped = ExternalIdsInput.well_formed(stored)
    assert dropped == ["imdb"]
    assert (ids.imdb, ids.tmdb, ids.tvdb, ids.tmdb_kind) == (None, "1726", None, "movie")
    # An explicit null stays explicit (it clears); a dropped id is simply unsent.
    assert ids.model_fields_set == {"tmdb", "tvdb", "tmdb_kind"}
