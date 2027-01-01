import pytest

from arm_common.enums import DeinterlaceBehaviour, DiscType, HwDecodeBehaviour
from arm_common.transcode_behaviours import (
    IMPORT_START_BEHAVIOURS,
    PresetBehaviours,
    ResolvedBehaviours,
    resolve_behaviours,
)


def _r(
    d=DeinterlaceBehaviour.AUTO,
    h=HwDecodeBehaviour.AUTO,
    profile=None,
    disc=DiscType.DVD,
):
    return resolve_behaviours(global_deinterlace=d, global_hw_decode=h, profile=profile, disc_type=disc)


def test_auto_deinterlaces_dvds_only():
    assert _r(disc=DiscType.DVD).deinterlace is True
    assert _r(disc=DiscType.BLURAY).deinterlace is False


@pytest.mark.parametrize("disc", [DiscType.UNKNOWN, DiscType.DATA, DiscType.CD])
def test_auto_deinterlaces_every_disc_but_bluray(disc):
    assert _r(disc=disc).deinterlace is True


def test_off_leaves_the_profile_filters_and_always_forces_on():
    assert _r(d=DeinterlaceBehaviour.OFF).deinterlace is None
    assert _r(d=DeinterlaceBehaviour.ALWAYS, disc=DiscType.BLURAY).deinterlace is True


def test_profile_override_beats_global():
    assert _r(profile=IMPORT_START_BEHAVIOURS) == ResolvedBehaviours(deinterlace=None, hw_decode=False)


def test_hw_decode_follows_the_global_when_profile_is_silent():
    assert _r(h=HwDecodeBehaviour.AUTO).hw_decode is True
    assert _r(h=HwDecodeBehaviour.OFF).hw_decode is False


def test_a_profile_that_sets_one_behaviour_takes_the_other_from_the_global():
    only_deinterlace = PresetBehaviours(deinterlace=DeinterlaceBehaviour.ALWAYS)
    assert _r(h=HwDecodeBehaviour.OFF, profile=only_deinterlace) == ResolvedBehaviours(
        deinterlace=True, hw_decode=False
    )
    only_hw_decode = PresetBehaviours(hw_decode=HwDecodeBehaviour.OFF)
    assert _r(d=DeinterlaceBehaviour.OFF, profile=only_hw_decode) == ResolvedBehaviours(
        deinterlace=None, hw_decode=False
    )
