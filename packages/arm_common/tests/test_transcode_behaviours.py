import pytest

from arm_common.enums import (
    DeinterlaceBehaviour,
    DiscType,
    HwDecodeBehaviour,
    LanguageListsBehaviour,
    TenBitBehaviour,
)
from arm_common.transcode_behaviours import (
    IMPORT_START_BEHAVIOURS,
    GlobalBehaviours,
    PresetBehaviours,
    ResolvedBehaviours,
    effective,
    effective_ten_bit,
    resolve_behaviours,
)


def _r(
    d=DeinterlaceBehaviour.AUTO,
    h=HwDecodeBehaviour.AUTO,
    profile=None,
    disc=DiscType.DVD,
    global_ten_bit=TenBitBehaviour.ALLOW_8BIT,
    global_language_lists=LanguageListsBehaviour.FILL,
    audio_languages=(),
    subtitle_languages=(),
    device_lacks_ten_bit=False,
):
    return resolve_behaviours(
        global_deinterlace=d,
        global_hw_decode=h,
        profile=profile,
        disc_type=disc,
        global_ten_bit=global_ten_bit,
        global_language_lists=global_language_lists,
        audio_languages=audio_languages,
        subtitle_languages=subtitle_languages,
        device_lacks_ten_bit=device_lacks_ten_bit,
    )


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


def test_allow_8bit_caps_only_on_a_device_without_ten_bit():
    assert _r(device_lacks_ten_bit=True).eight_bit_only is True
    assert _r(device_lacks_ten_bit=False).eight_bit_only is False


def test_require_never_caps():
    p = PresetBehaviours(ten_bit=TenBitBehaviour.REQUIRE_10BIT)
    assert _r(profile=p, device_lacks_ten_bit=True).eight_bit_only is False


def test_global_require_never_caps():
    assert _r(global_ten_bit=TenBitBehaviour.REQUIRE_10BIT, device_lacks_ten_bit=True).eight_bit_only is False


def test_profile_allow_overrides_global_require():
    p = PresetBehaviours(ten_bit=TenBitBehaviour.ALLOW_8BIT)
    r = _r(profile=p, global_ten_bit=TenBitBehaviour.REQUIRE_10BIT, device_lacks_ten_bit=True)
    assert r.eight_bit_only is True


def test_effective_takes_the_profile_value_when_it_sets_one():
    assert effective(DeinterlaceBehaviour.AUTO, None) is DeinterlaceBehaviour.AUTO
    assert effective(DeinterlaceBehaviour.AUTO, DeinterlaceBehaviour.OFF) is DeinterlaceBehaviour.OFF


def test_effective_ten_bit_prefers_the_profile():
    g = TenBitBehaviour.ALLOW_8BIT
    assert effective_ten_bit(g, None) is g
    assert effective_ten_bit(g, PresetBehaviours()) is g
    assert (
        effective_ten_bit(g, PresetBehaviours(ten_bit=TenBitBehaviour.REQUIRE_10BIT)) is TenBitBehaviour.REQUIRE_10BIT
    )


def test_fill_sends_only_non_empty_global_lists():
    r = _r(audio_languages=["eng", "fra"])
    assert (r.audio_languages, r.subtitle_languages) == (["eng", "fra"], None)


def test_leave_sends_no_lists():
    r = _r(global_language_lists=LanguageListsBehaviour.LEAVE, audio_languages=["eng"], subtitle_languages=["eng"])
    assert (r.audio_languages, r.subtitle_languages) == (None, None)


def test_profile_fill_overrides_global_leave():
    p = PresetBehaviours(language_lists=LanguageListsBehaviour.FILL)
    r = _r(profile=p, global_language_lists=LanguageListsBehaviour.LEAVE, subtitle_languages=["eng"])
    assert r.subtitle_languages == ["eng"]


def test_imports_leave_language_lists():
    r = _r(audio_languages=["eng"], profile=IMPORT_START_BEHAVIOURS, device_lacks_ten_bit=True)
    assert r.audio_languages is None and r.eight_bit_only is True  # ten_bit inherits Allow 8-bit


def test_global_behaviours_defaults_are_the_config_defaults():
    g = GlobalBehaviours()
    assert g.deinterlace is DeinterlaceBehaviour.AUTO and g.hw_decode is HwDecodeBehaviour.AUTO
    assert g.ten_bit is TenBitBehaviour.ALLOW_8BIT and g.language_lists is LanguageListsBehaviour.FILL
    assert g.audio_languages == [] and g.subtitle_languages == []


def test_a_profile_that_sets_one_behaviour_takes_the_other_from_the_global():
    only_deinterlace = PresetBehaviours(deinterlace=DeinterlaceBehaviour.ALWAYS)
    assert _r(h=HwDecodeBehaviour.OFF, profile=only_deinterlace) == ResolvedBehaviours(
        deinterlace=True, hw_decode=False
    )
    only_hw_decode = PresetBehaviours(hw_decode=HwDecodeBehaviour.OFF)
    assert _r(d=DeinterlaceBehaviour.OFF, profile=only_hw_decode) == ResolvedBehaviours(
        deinterlace=None, hw_decode=False
    )
