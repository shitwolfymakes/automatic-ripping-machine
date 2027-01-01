"""Which of a track's genres go into its genre tag: Picard's Minimal genre usage, then Max genres."""

import pytest

from arm_backend.genre_choice import EVERY_GENRE, GenreChoice, chosen_genres
from arm_common.schemas import GenreVote

# Acid Jazz 10, Funk 9, Electronic 7, Pop 3: most votes first, as stored.
_VOTES = [
    GenreVote(name="Acid Jazz", votes=10),
    GenreVote(name="Funk", votes=9),
    GenreVote(name="Electronic", votes=7),
    GenreVote(name="Pop", votes=3),
]


@pytest.mark.parametrize(
    ("min_usage", "kept"),
    [
        (100, ["Acid Jazz"]),
        (91, ["Acid Jazz"]),
        (90, ["Acid Jazz", "Funk"]),  # 9 is 90% of 10
        (70, ["Acid Jazz", "Funk", "Electronic"]),
        (31, ["Acid Jazz", "Funk", "Electronic"]),
        (30, ["Acid Jazz", "Funk", "Electronic", "Pop"]),
        (0, ["Acid Jazz", "Funk", "Electronic", "Pop"]),
    ],
)
def test_a_genre_needs_min_usage_percent_of_the_top_genre(min_usage: int, kept: list[str]) -> None:
    assert chosen_genres(_VOTES, GenreChoice(min_usage=min_usage, limit=None)) == kept


def test_the_percent_rounds_down_as_picard_rounds_it() -> None:
    # 899 of 1000 is 89.9%: below 90.
    votes = [GenreVote(name="Acid Jazz", votes=1000), GenreVote(name="Funk", votes=899)]
    assert chosen_genres(votes, GenreChoice(min_usage=90, limit=None)) == ["Acid Jazz"]


def test_the_limit_applies_to_the_genres_used_enough() -> None:
    assert chosen_genres(_VOTES, GenreChoice(min_usage=50, limit=2)) == ["Acid Jazz", "Funk"]
    assert chosen_genres(_VOTES, GenreChoice(min_usage=90, limit=5)) == ["Acid Jazz", "Funk"]


def test_every_genre_keeps_them_all_in_order() -> None:
    assert chosen_genres(_VOTES, EVERY_GENRE) == ["Acid Jazz", "Funk", "Electronic", "Pop"]


def test_genres_without_known_votes_are_kept() -> None:
    # Genres stored before their votes were: only the limit applies.
    bare = [GenreVote(name="Dub"), GenreVote(name="Reggae"), GenreVote(name="Ska")]
    assert chosen_genres(bare, GenreChoice(min_usage=90, limit=2)) == ["Dub", "Reggae"]


def test_a_genre_without_known_votes_beside_counted_ones_is_kept() -> None:
    votes = [GenreVote(name="Acid Jazz", votes=10), GenreVote(name="Dub"), GenreVote(name="Pop", votes=1)]
    assert chosen_genres(votes, GenreChoice(min_usage=90, limit=None)) == ["Acid Jazz", "Dub"]


def test_a_top_genre_with_no_votes_keeps_everything() -> None:
    votes = [GenreVote(name="Acid Jazz", votes=0), GenreVote(name="Funk", votes=0)]
    assert chosen_genres(votes, GenreChoice(min_usage=90, limit=None)) == ["Acid Jazz", "Funk"]


def test_no_genres_is_none_chosen() -> None:
    assert chosen_genres([], GenreChoice(min_usage=90, limit=5)) == []
