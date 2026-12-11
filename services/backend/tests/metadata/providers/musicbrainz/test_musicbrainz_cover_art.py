"""Cover Art Archive URLs: sized front covers and the release-group fallback."""

from arm_common.enums import MusicCoverSize

from arm_backend.metadata.providers.musicbrainz.cover_art import group_cover_url, sized_covers


def test_group_cover_keeps_the_release_covers_size() -> None:
    release = "https://coverartarchive.org/release/rel-1/front-500"
    assert group_cover_url(release, "grp") == "https://coverartarchive.org/release-group/grp/front-500"
    assert group_cover_url("https://coverartarchive.org/release/rel-1/x", "grp") == (
        "https://coverartarchive.org/release-group/grp/front-250"
    )


def test_only_cover_art_archive_urls_are_sized_or_fall_back() -> None:
    other = "https://image.tmdb.org/t/p/w500/x.jpg"
    assert group_cover_url(other, "grp") is None
    assert sized_covers(other, MusicCoverSize.PX_500) is None
