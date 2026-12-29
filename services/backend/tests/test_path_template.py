import pytest


from arm_backend.path_template import (
    tokens_for_media,
    TemplateValidationError,
    expand_template,
    expand_without_optional,
    optional_tokens,
    referenced_tokens,
    required_tokens,
    validate_template,
)
from arm_common import MediaType


def test_expand_template_substitutes_known_tokens() -> None:
    out = expand_template("{title} ({year}).{ext}", {"title": "X", "year": "2010", "ext": "mkv"})
    assert out == "X (2010).mkv"


def test_expand_template_unknown_token_raises() -> None:
    with pytest.raises(TemplateValidationError, match="unknown token"):
        expand_template("{nope}", {})


def test_referenced_tokens() -> None:
    assert referenced_tokens("{a}/{b}-{a}.{c}") == {"a", "b", "c"}


def test_validate_movie_template_happy_path() -> None:
    out = validate_template(
        "{title} ({year})/{title} ({year}) - {transcode_slug}.{ext}",
        MediaType.MOVIE,
        has_transcode_preset=True,
    )
    assert "Iron Man" in out and "plex-1080p-h265" in out and out.endswith(".mkv")


def test_validate_rejects_token_not_allowed_for_media_type() -> None:
    with pytest.raises(TemplateValidationError, match="not allowed for media_type=movie"):
        validate_template("{show}/{ep}.mkv", MediaType.MOVIE, has_transcode_preset=True)


def test_validate_rejects_transcode_slug_without_preset() -> None:
    with pytest.raises(TemplateValidationError, match="transcode preset"):
        validate_template(
            "{title} ({year})/{title} - {transcode_slug}.{ext}",
            MediaType.MOVIE,
            has_transcode_preset=False,
        )


def test_validate_rejects_ext_without_preset_for_non_iso() -> None:
    with pytest.raises(TemplateValidationError, match="ext"):
        validate_template(
            "{title} ({year}).{ext}",
            MediaType.MOVIE,
            has_transcode_preset=False,
        )


def test_validate_iso_template_allows_ext_without_preset() -> None:
    out = validate_template(
        "{title} ({year})/{title} ({year}).{ext}",
        MediaType.ISO,
        has_transcode_preset=False,
    )
    assert out.endswith(".iso")


def test_validate_data_template_minimal() -> None:
    out = validate_template("{title}/", MediaType.DATA, has_transcode_preset=False)
    assert out == "Data Disc/"


def test_validate_tv_template_zero_padded_tokens() -> None:
    out = validate_template(
        "{show} ({year})/Season {season}/{show} - S{season}D{disc}T{track} - {transcode_slug}.{ext}",
        MediaType.TV,
        has_transcode_preset=True,
    )
    assert "S01D01T01" in out


def test_validate_music_template() -> None:
    out = validate_template(
        "{artist}/{album}/{track} - {track_title} - {transcode_slug}.{ext}",
        MediaType.MUSIC,
        has_transcode_preset=True,
    )
    assert "Pink Floyd" in out and "Speak to Me" in out and out.endswith(".flac")


def test_validate_template_or_http_passes_through_expansion() -> None:
    from arm_backend.routers._template_validation import validate_template_or_http
    from arm_common.enums import MediaType

    out = validate_template_or_http("{title} ({year})/{title}.mkv", MediaType.MOVIE, True)
    assert "Iron Man" in out


def test_validate_template_or_http_raises_http_422_on_bad_token() -> None:
    import pytest
    from fastapi import HTTPException

    from arm_backend.routers._template_validation import validate_template_or_http
    from arm_common.enums import MediaType

    with pytest.raises(HTTPException) as exc:
        validate_template_or_http("{nope}", MediaType.MOVIE, True)
    assert exc.value.status_code == 422


def test_music_allows_disc_token() -> None:

    keys = {t["token"] for t in tokens_for_media(MediaType.MUSIC)}
    assert "disc" in keys

    # a music template referencing {disc} validates (transcode_slug present -> has preset)
    validate_template(
        "{artist}/{album}/Disc {disc}/{track} - {track_title}.{ext}",
        MediaType.MUSIC,
        has_transcode_preset=True,
    )


@pytest.mark.parametrize(
    ("template", "ctx", "expected"),
    [
        # value present: "?" is just stripped
        (
            "{title} ({year?})/{title}.{ext}",
            {"title": "Iron Man", "year": "2008", "ext": "mkv"},
            "Iron Man (2008)/Iron Man.mkv",
        ),
        # empty: token, its () and one leading space go
        (
            "{title} ({year?})/{title} ({year?}).{ext}",
            {"title": "Iron Man", "year": "", "ext": "mkv"},
            "Iron Man/Iron Man.mkv",
        ),
        # [] brackets
        ("{title} [{year?}].{ext}", {"title": "X", "year": "", "ext": "mkv"}, "X.mkv"),
        # bare optional token with no brackets
        ("{title} {year?}.{ext}", {"title": "X", "year": "", "ext": "mkv"}, "X.mkv"),
        # empty segment collapses
        ("{year?}/{title}.{ext}", {"title": "X", "year": "", "ext": "mkv"}, "X.mkv"),
        # brackets that wrap more than the token are left alone
        ("{title} ({year?} cut).{ext}", {"title": "X", "year": "", "ext": "mkv"}, "X ( cut).mkv"),
        # whitespace left at segment edges is trimmed once something was dropped
        ("{title}  ({year?})/x", {"title": "X", "year": ""}, "X/x"),
        ("({year?}) {title}", {"title": "X", "year": ""}, "X"),
        ("{title} ({year?}) /x", {"title": "X", "year": ""}, "X/x"),
        # values are never parsed as syntax
        ("{title} ({year?})", {"title": "What? {year?}", "year": ""}, "What? {year?}"),
    ],
)
def test_expand_template_optional_tokens(template: str, ctx: dict[str, str], expected: str) -> None:
    assert expand_template(template, ctx) == expected


def test_expand_template_all_empty_after_drop_raises() -> None:
    with pytest.raises(TemplateValidationError, match="empty"):
        expand_template("({year?})", {"year": ""})


def test_expand_template_unknown_optional_token_raises() -> None:
    with pytest.raises(TemplateValidationError, match="unknown token"):
        expand_template("{nope?}", {})


def test_token_sets() -> None:
    t = "{title} ({year?})/{year} {track?}"
    assert referenced_tokens(t) == {"title", "year", "track"}
    assert optional_tokens(t) == {"year", "track"}
    assert required_tokens(t) == {"title", "year"}


@pytest.mark.parametrize("token", ["ext", "transcode_slug"])
def test_validate_rejects_optional_on_always_filled_tokens(token: str) -> None:
    with pytest.raises(TemplateValidationError, match=r"can't be optional"):
        validate_template(f"{{title}} - {{{token}?}}", MediaType.MOVIE, has_transcode_preset=True)


def test_validate_rejects_template_empty_without_optionals() -> None:
    with pytest.raises(TemplateValidationError, match="empty"):
        validate_template("({year?})", MediaType.MOVIE, has_transcode_preset=True)


def test_validate_accepts_optional_year() -> None:
    out = validate_template("{title} ({year?})/{title}.{ext}", MediaType.MOVIE, has_transcode_preset=True)
    assert out == "Iron Man (2008)/Iron Man.mkv"


def test_expand_without_optional() -> None:
    assert expand_without_optional("{title} ({year?}).{ext}", MediaType.MOVIE) == "Iron Man.mkv"
    assert expand_without_optional("{title}.{ext}", MediaType.MOVIE) is None


def test_year_description_mentions_optional_marker() -> None:
    year = next(t for t in tokens_for_media(MediaType.MOVIE) if t["token"] == "year")
    assert "{year?}" in year["description"]


def test_expand_template_without_drop_is_byte_identical() -> None:
    # No optional token dropped: no collapse, no trimming.
    assert expand_template(" /{title}  /x/", {"title": "X", "year": "2008"}) == " /X  /x/"
    assert expand_template("{title} ({year?}) /", {"title": "X", "year": "2008"}) == "X (2008) /"


def test_expand_template_malformed_braces_raise() -> None:
    # An unterminated `{` is a str.format error, not an unknown token — it is
    # wrapped as a validation error so callers get one exception type.
    with pytest.raises(TemplateValidationError, match="malformed template"):
        expand_template("{title", {"title": "x"})


@pytest.mark.parametrize(
    "template",
    [
        "/{title}.{ext}",
        "/etc/{title}.{ext}",
        "/{title} ({year?})/{title}.{ext}",
        "../{title}.{ext}",
        "{title}/../../{title}.{ext}",
        "{title}/..",
        "..",
    ],
)
def test_validate_rejects_template_escaping_the_media_root(template: str) -> None:
    with pytest.raises(TemplateValidationError, match="media root"):
        validate_template(template, MediaType.MOVIE, has_transcode_preset=True)


def test_leading_slash_is_rejected_even_when_an_optional_token_drops() -> None:
    # Without the guard the empty-year collapse turned this relative, so where
    # the output landed depended on the disc's data.
    with pytest.raises(TemplateValidationError, match="media root"):
        expand_template("/{title} ({year?})/{title}.mkv", {"title": "Iron Man", "year": ""})


@pytest.mark.parametrize(
    "value",
    ["../../etc/passwd", "a/../../b", "/etc/passwd", "..", "x\x00y"],
)
def test_expand_rejects_a_value_that_escapes_the_media_root(value: str) -> None:
    with pytest.raises(TemplateValidationError):
        expand_template("{title}/{title}.mkv", {"title": value})


def test_expand_allows_dots_inside_a_name() -> None:
    assert expand_template("{title}/x..y.mkv", {"title": "Mr. Robot"}) == "Mr. Robot/x..y.mkv"
