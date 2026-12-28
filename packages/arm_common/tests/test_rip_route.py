"""Which rip a disc gets, and which routes keep the titles an earlier pass finished."""

import pytest

from arm_common.enums import DiscType, TrackKind
from arm_common.rip_route import RipRoute, effective_disc_type, keeps_settled_titles, rip_route

_TITLE, _AUDIO, _DUMP, _BACKUP = (
    TrackKind.VIDEO_TITLE,
    TrackKind.AUDIO_TRACK,
    TrackKind.DATA_DUMP,
    TrackKind.DISC_BACKUP,
)


def test_effective_disc_type_is_data_when_every_track_is_a_full_disc_dump() -> None:
    assert effective_disc_type(DiscType.BLURAY, [_DUMP]) == DiscType.DATA


def test_effective_disc_type_keeps_the_scan_type_for_mixed_kinds() -> None:
    assert effective_disc_type(DiscType.BLURAY, [_DUMP, _TITLE]) == DiscType.BLURAY


def test_effective_disc_type_keeps_the_scan_type_without_tracks() -> None:
    assert effective_disc_type(DiscType.DVD, []) == DiscType.DVD


@pytest.mark.parametrize(
    ("disc_type", "kinds", "route"),
    [
        (DiscType.DVD, [_TITLE, _TITLE], RipRoute.OPTICAL),
        (DiscType.BLURAY, [_TITLE], RipRoute.OPTICAL),
        (DiscType.BLURAY, [], RipRoute.OPTICAL),
        (DiscType.CD, [_AUDIO, _AUDIO], RipRoute.CD),
        (DiscType.DATA, [_DUMP], RipRoute.DATA),
        (DiscType.BLURAY, [_DUMP], RipRoute.DATA),
        (DiscType.DVD, [_BACKUP], RipRoute.BACKUP),
        (DiscType.BLURAY, [_BACKUP, _TITLE], RipRoute.OPTICAL),
        (DiscType.UNKNOWN, [_TITLE], RipRoute.NONE),
    ],
)
def test_rip_route(disc_type: DiscType, kinds: list[TrackKind], route: RipRoute) -> None:
    assert rip_route(disc_type, kinds) is route


@pytest.mark.parametrize(
    ("disc_type", "kinds", "keeps"),
    [
        (DiscType.DVD, [_TITLE], True),
        (DiscType.BLURAY, [_TITLE, _TITLE], True),
        (DiscType.CD, [_AUDIO], False),
        (DiscType.DATA, [_DUMP], False),
        (DiscType.BLURAY, [_DUMP], False),
        (DiscType.BLURAY, [_BACKUP], False),
        (DiscType.UNKNOWN, [_TITLE], False),
    ],
)
def test_only_the_dvd_and_bluray_title_rip_keeps_settled_titles(
    disc_type: DiscType, kinds: list[TrackKind], keeps: bool
) -> None:
    assert keeps_settled_titles(disc_type, kinds) is keeps
