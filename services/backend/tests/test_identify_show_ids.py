"""The show ids an operator's choice leaves on a job."""

from __future__ import annotations


from arm_backend.identify.resolve.show_ids import (
    accepted_ids,
    cleared_keys,
    edited_ids,
    names_another_show,
    picked_ids,
    same_show,
)

STORED = {"imdb": "tt0071003", "tvdb": "77170", "tvmaze": "1", "musicbrainz_release": "mb1"}


def test_same_show_needs_an_agreeing_id_and_no_disagreeing_one() -> None:
    assert same_show(STORED, {"imdb": "tt0071003", "tmdb": "55"})
    assert not same_show(STORED, {"tmdb": "55"})  # nothing to compare
    assert not same_show(STORED, {"imdb": "tt0071003", "tvmaze": "2"})


def test_names_another_show_only_when_a_stored_show_id_goes() -> None:
    assert not names_another_show(STORED, {"imdb": "tt0071003"})
    assert names_another_show(STORED, {"imdb": "tt9999999"})
    assert not names_another_show({}, {"imdb": "tt9999999"})


def test_picking_the_same_show_fills_in_and_another_show_replaces_wholesale() -> None:
    same, changed = picked_ids(STORED, {"imdb": "tt0071003", "tmdb": "55", "tmdb_kind": "tv"})
    assert not changed
    assert (same.get("tmdb"), same.get("tvdb"), same.get("tvmaze"), same.get("musicbrainz_release")) == (
        "55",
        "77170",
        "1",
        "mb1",
    )
    other, changed = picked_ids(STORED, {"imdb": "tt1111111", "tvdb": "5"})
    assert changed
    assert (other.get("imdb"), other.get("tvdb"), other.get("tvmaze"), other.get("musicbrainz_release")) == (
        "tt1111111",
        "5",
        None,
        "mb1",
    )


def test_an_id_edit_overlays_what_it_sends_and_drops_the_old_shows_ids_on_a_show_change() -> None:
    kept, changed = edited_ids(STORED, {"tmdb": "7"})
    assert not changed
    assert (kept.get("imdb"), kept.get("tmdb"), kept.get("tmdb_kind"), kept.get("tvmaze")) == (
        "tt0071003",
        "7",
        None,
        "1",
    )
    moved, changed = edited_ids(STORED, {"imdb": "tt2222222"})
    assert changed
    assert (moved.get("imdb"), moved.get("tvdb"), moved.get("tvmaze"), moved.get("musicbrainz_release")) == (
        "tt2222222",
        None,
        None,
        "mb1",
    )
    cleared, changed = edited_ids(STORED, {"tvdb": None, "tmdb_kind": "tv"})
    assert not changed
    assert (cleared.get("tvdb"), cleared.get("tmdb_kind"), cleared.get("imdb")) == (None, "tv", "tt0071003")


def test_an_accept_keeps_the_stored_ids_fills_the_blanks_and_replaces_another_shows() -> None:
    kept, changed = accepted_ids(STORED, {"imdb": "tt0071003", "tmdb": "55"})
    assert not changed
    assert (kept.get("imdb"), kept.get("tmdb"), kept.get("tvdb"), kept.get("tvmaze")) == (
        "tt0071003",
        "55",
        "77170",
        "1",
    )
    other, changed = accepted_ids(STORED, {"imdb": "tt1111111"})
    assert changed
    assert (other.get("imdb"), other.get("tvdb"), other.get("tvmaze"), other.get("musicbrainz_release")) == (
        "tt1111111",
        None,
        None,
        "mb1",
    )


def test_an_accept_from_another_provider_with_no_id_in_common_is_the_same_show() -> None:
    stored = {"tmdb": "1399", "tmdb_kind": "tv", "musicbrainz_release": "x"}
    ids, changed = accepted_ids(stored, {"tvdb": "121361"})
    assert not changed
    assert (ids.get("tmdb"), ids.get("tmdb_kind"), ids.get("tvdb"), ids.get("musicbrainz_release")) == (
        "1399",
        "tv",
        "121361",
        "x",
    )


def test_an_accept_contradicting_a_same_provider_id_replaces_the_show_ids() -> None:
    ids, changed = accepted_ids({"tmdb": "1399", "imdb": "tt1"}, {"tmdb": "999"})
    assert changed
    assert (ids.get("tmdb"), ids.get("imdb")) == ("999", None)


def test_an_edit_clears_only_the_keys_it_may_set() -> None:
    # tvmaze answers no detail call (no edit sets it), and a kind tag is no id: a null for either clears nothing.
    sent = {"tvdb": None, "imdb": "tt1", "tvmaze": None, "tmdb_kind": None}
    assert cleared_keys(sent) == {"tvdb"}
