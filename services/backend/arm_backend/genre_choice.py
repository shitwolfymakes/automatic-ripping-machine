"""Which of a track's genres go into its genre tag, chosen the way Picard chooses them.

A genre is kept when its votes are at least `min_usage` percent of the
most-voted genre's (Picard's "Minimal genre usage"); then at most `limit` of
those are kept, most votes first (Picard's "Maximum number of genres").
"""

from collections.abc import Sequence
from typing import NamedTuple

from arm_common.schemas import GenreVote


class GenreChoice(NamedTuple):
    """How a music session picks a track's genres."""

    # Percent of the top genre's votes a genre needs to be kept, 0 to 100.
    min_usage: int
    # Most genres kept; None for no limit.
    limit: int | None


# Every genre, in the order given.
EVERY_GENRE = GenreChoice(min_usage=0, limit=None)


def _used_enough(genre: GenreVote, top_votes: int | None, min_usage: int) -> bool:
    """Whether `genre` has `min_usage` percent of `top_votes`, rounded down as Picard
    rounds it. A genre whose votes, or whose list's top votes, are unknown is kept."""
    if genre.votes is None or not top_votes:
        return True
    return 100 * genre.votes // top_votes >= min_usage


def chosen_genres(genres: Sequence[GenreVote], choice: GenreChoice) -> list[str]:
    """The names of the `genres` (most votes first) that `choice` keeps, in their order."""
    top_votes = max((g.votes for g in genres if g.votes is not None), default=None)
    kept = [g.name for g in genres if _used_enough(g, top_votes, choice.min_usage)]
    return kept if choice.limit is None else kept[: choice.limit]
