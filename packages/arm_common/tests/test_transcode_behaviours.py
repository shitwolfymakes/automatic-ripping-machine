from arm_common.enums import DeinterlaceBehaviour, DiscType, HwDecodeBehaviour
from arm_common.transcode_behaviours import (
    IMPORT_START_BEHAVIOURS,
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


def test_auto_leaves_unknown_disc_to_the_profile():
    assert _r(disc=DiscType.UNKNOWN).deinterlace is None


def test_off_leaves_the_profile_filters_and_always_forces_on():
    assert _r(d=DeinterlaceBehaviour.OFF).deinterlace is None
    assert _r(d=DeinterlaceBehaviour.ALWAYS, disc=DiscType.BLURAY).deinterlace is True


def test_profile_override_beats_global():
    assert _r(profile=IMPORT_START_BEHAVIOURS) == ResolvedBehaviours(deinterlace=None, hw_decode=False)


def test_hw_decode_follows_the_global_when_profile_is_silent():
    assert _r(h=HwDecodeBehaviour.AUTO).hw_decode is True
    assert _r(h=HwDecodeBehaviour.OFF).hw_decode is False
