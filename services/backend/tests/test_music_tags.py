"""`music_tags_for`: the tags a music track's encoded file carries, from the job's stored identity."""

from typing import Any

from arm_backend.genre_choice import GenreChoice
from arm_backend.transcode_apply import music_tags_for
from arm_common import DiscType, Job, JobStatus, MediaType, Track, TrackKind
from arm_common.schemas import MusicTags

_RELEASE = "b84ee12a-09ef-421b-82de-0441a926375b"


def _cd_job(metadata: dict[str, Any] | None = None, **kw: Any) -> Job:
    return Job(
        id="job_01JZXR7K3M5Q8N4VWA00000002",
        drive_id="drv_x",
        disc_type=DiscType.CD,
        status=JobStatus.RIPPED,
        metadata_json=metadata if metadata is not None else {},
        **kw,
    )


def _audio_track(index: int) -> Track:
    return Track(
        id=f"trk_{index}",
        job_id="job_01JZXR7K3M5Q8N4VWA00000002",
        kind=TrackKind.AUDIO_TRACK,
        index=index,
        source_ref=str(index),
    )


def _identified_metadata() -> dict[str, Any]:
    return {
        "identity": {"provider": "musicbrainz", "external_ids": {"musicbrainz_release": _RELEASE}},
        "music": {
            "artist": "Radiohead",
            "album": "OK Computer",
            "tracks": [
                {"title": "Airbag", "position": 1, "disc_number": 1},
                {"title": "Paranoid Android", "position": 2, "disc_number": 1},
                {"title": "Subterranean Homesick Alien", "position": 3, "disc_number": 1},
            ],
        },
    }


def test_identified_cd_track_gets_every_tag() -> None:
    job = _cd_job(_identified_metadata(), title="OK Computer", year=1997, disc_number=1, media_type=MediaType.MUSIC)

    tags = music_tags_for(job, _audio_track(2))

    # A plain dict, so a field the model would silently drop fails the comparison.
    assert tags is not None
    assert tags.model_dump() == {
        "artist": "Radiohead",
        "album_artist": "Radiohead",
        "album": "OK Computer",
        "title": "Paranoid Android",
        "year": 1997,
        "genre": None,
        "disc_number": 1,
        "track_number": 2,
        "track_total": 3,
        "musicbrainz_release_id": _RELEASE,
    }


def test_unidentified_cd_track_gets_only_its_track_number() -> None:
    # An audio CD is music whether or not MusicBrainz knew it; nothing else is known.
    assert music_tags_for(_cd_job(), _audio_track(4)) == MusicTags(track_number=4)


def test_track_past_the_listing_has_no_title() -> None:
    tags = music_tags_for(_cd_job(_identified_metadata()), _audio_track(9))

    assert tags is not None
    assert tags.title is None
    assert tags.track_number == 9
    assert tags.track_total == 3


def test_top_level_tracks_without_music_section_give_no_title_or_total() -> None:
    md = {"artist": "Björk", "album": "Homogenic", "tracks": [{"title": "Hunter"}]}

    tags = music_tags_for(_cd_job(md), _audio_track(1))

    assert tags is not None
    assert tags.title is None
    assert tags.track_total is None


def test_disc_number_falls_back_to_the_track_listing() -> None:
    md = _identified_metadata()
    md["music"]["tracks"][0]["disc_number"] = 2

    tags = music_tags_for(_cd_job(md), _audio_track(1))

    assert tags is not None
    assert tags.disc_number == 2


def test_job_disc_number_wins_over_the_track_listing() -> None:
    md = _identified_metadata()
    md["music"]["tracks"][0]["disc_number"] = 2

    tags = music_tags_for(_cd_job(md, disc_number=3), _audio_track(1))

    assert tags is not None
    assert tags.disc_number == 3


def test_top_level_artist_album_are_ignored() -> None:
    md = {"artist": "Björk", "album": "Homogenic", "music": {"tracks": [{"title": "Hunter"}]}}

    tags = music_tags_for(_cd_job(md), _audio_track(1))

    assert tags == MusicTags(artist=None, album=None, title="Hunter", track_number=1, track_total=1)


def test_malformed_identity_section_drops_only_the_release_id() -> None:
    md = _identified_metadata()
    md["identity"] = "not a dict"

    tags = music_tags_for(_cd_job(md), _audio_track(1))

    assert tags is not None
    assert tags.musicbrainz_release_id is None
    assert tags.artist == "Radiohead"


def test_video_job_gets_no_tags() -> None:
    job = Job(
        id="job_01JZXR7K3M5Q8N4VWA00000001",
        drive_id="drv_x",
        disc_type=DiscType.DVD,
        title="Iron Man",
        year=2008,
        status=JobStatus.RIPPED,
        metadata_json={},
    )

    assert music_tags_for(job, _audio_track(1)) is None


def test_job_identified_as_music_on_a_non_cd_disc_gets_tags() -> None:
    job = Job(
        id="job_01JZXR7K3M5Q8N4VWA00000003",
        drive_id="drv_x",
        disc_type=DiscType.DATA,
        media_type=MediaType.MUSIC,
        status=JobStatus.RIPPED,
        metadata_json=_identified_metadata(),
    )

    tags = music_tags_for(job, _audio_track(1))

    assert tags is not None
    assert tags.title == "Airbag"


def _with_genres(release: object, track_genres: dict[int, object] | None = None) -> dict[str, Any]:
    """The identified metadata with the release's genres and, per 1-based track, its recording's."""
    metadata = _identified_metadata()
    metadata["music"]["genres"] = release
    for index, genres in (track_genres or {}).items():
        metadata["music"]["tracks"][index - 1]["genres"] = genres
    return metadata


def _named(*names: str) -> list[dict[str, Any]]:
    return [{"name": name} for name in names]


def _genre_of(metadata: dict[str, Any], index: int) -> list[str] | None:
    tags = music_tags_for(_cd_job(metadata), _audio_track(index))
    assert tags is not None
    return tags.genre


def test_each_track_gets_its_own_genres() -> None:
    metadata = _with_genres(
        _named("Alternative Rock"), {1: _named("Art Rock", "Electronic"), 2: _named("Progressive Rock")}
    )

    assert _genre_of(metadata, 1) == ["Art Rock", "Electronic"]
    assert _genre_of(metadata, 2) == ["Progressive Rock"]


def test_a_track_entry_without_genres_gets_the_release_genres() -> None:
    metadata = _with_genres(_named("Alternative Rock", "Art Rock"), {1: _named("Electronic"), 2: []})

    assert _genre_of(metadata, 2) == ["Alternative Rock", "Art Rock"]
    assert _genre_of(metadata, 3) == ["Alternative Rock", "Art Rock"]  # an entry stored without genres


def test_no_genres_anywhere_is_no_genre_tag() -> None:
    assert _genre_of(_with_genres([], {1: []}), 1) is None


def test_a_track_past_the_listing_gets_the_release_genres() -> None:
    assert _genre_of(_with_genres(_named("Trip Hop")), 9) == ["Trip Hop"]


def test_odd_genre_entries_are_skipped() -> None:
    odd: list[object] = [{"name": ""}, None, 3, "Dub", {"votes": 2}]
    assert _genre_of(_with_genres([*_named("Trip Hop"), *odd], {1: odd}), 1) == ["Trip Hop"]
    assert _genre_of(_with_genres([], {1: [*_named("Dub"), None]}), 1) == ["Dub"]


def test_a_genres_value_that_is_not_a_list_is_no_genre_tag() -> None:
    assert _genre_of(_with_genres("Trip Hop", {1: "Dub"}), 1) is None


def _votes(*pairs: tuple[str, int]) -> list[dict[str, Any]]:
    return [{"name": name, "votes": votes} for name, votes in pairs]


def test_the_session_choice_picks_the_track_genres_by_their_votes() -> None:
    metadata = _with_genres(_votes(("Funk", 4)), {1: _votes(("Acid Jazz", 10), ("Funk", 6), ("Electronic", 5))})
    job = _cd_job(metadata)

    picard = music_tags_for(job, _audio_track(1), GenreChoice(min_usage=90, limit=5))
    wider = music_tags_for(job, _audio_track(1), GenreChoice(min_usage=50, limit=2))

    assert picard is not None and picard.genre == ["Acid Jazz"]
    assert wider is not None and wider.genre == ["Acid Jazz", "Funk"]


def test_the_release_genres_fallback_is_chosen_the_same_way() -> None:
    metadata = _with_genres(_votes(("Funk", 10), ("Soul", 2)), {1: []})
    tags = music_tags_for(_cd_job(metadata), _audio_track(1), GenreChoice(min_usage=90, limit=None))
    assert tags is not None and tags.genre == ["Funk"]


def test_entries_that_are_not_genres_are_skipped() -> None:
    metadata = _with_genres(
        [], {1: [{"votes": 3}, {"name": ""}, {"name": "Dub", "votes": "x"}, {"name": "Ska", "votes": 2}]}
    )
    assert _genre_of(metadata, 1) == ["Ska"]
