"""Which rip a disc gets.

The ripper picks its tool by the route; the backend's crash recovery asks it
which finished titles a restarted rip keeps, so the two agree on what a
resume reads again.
"""

from collections.abc import Collection
from enum import StrEnum

from arm_common.enums import DiscType, TrackKind


class RipRoute(StrEnum):
    BACKUP = "backup"  # `makemkvcon backup` of the whole disc
    OPTICAL = "optical"  # the DVD / Blu-ray title rip
    CD = "cd"  # abcde
    DATA = "data"  # a dd dump
    NONE = "none"  # nothing can rip it


_ROUTE_BY_DISC_TYPE: dict[DiscType, RipRoute] = {
    DiscType.DVD: RipRoute.OPTICAL,
    DiscType.BLURAY: RipRoute.OPTICAL,
    DiscType.CD: RipRoute.CD,
    DiscType.DATA: RipRoute.DATA,
}


def effective_disc_type(disc_type: DiscType, kinds: Collection[TrackKind]) -> DiscType:
    """The disc type to rip as: DATA when every track is a full-disc dump, else the type the scan gave.

    An operator can pick the full-disc dump session for a Blu-ray or DVD ISO, and makemkvcon must not be asked
    to rip it."""
    if kinds and all(kind == TrackKind.DATA_DUMP for kind in kinds):
        return DiscType.DATA
    return disc_type


def rip_route(disc_type: DiscType, kinds: Collection[TrackKind]) -> RipRoute:
    """A backup when every track is a disc backup, else the route of the effective disc type."""
    if kinds and all(kind == TrackKind.DISC_BACKUP for kind in kinds):
        return RipRoute.BACKUP
    return _ROUTE_BY_DISC_TYPE.get(effective_disc_type(disc_type, kinds), RipRoute.NONE)


def keeps_settled_titles(disc_type: DiscType, kinds: Collection[TrackKind]) -> bool:
    """Whether a restarted rip skips the titles an earlier pass finished: only the DVD / Blu-ray title rip does.
    The CD, data and backup rips read the whole disc again."""
    return rip_route(disc_type, kinds) is RipRoute.OPTICAL
