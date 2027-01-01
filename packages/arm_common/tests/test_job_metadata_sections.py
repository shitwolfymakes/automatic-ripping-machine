"""JobMetadata sections: the old identification sections are gone, and a work held for confirmation (read off the
identify report) waits with no review countdown."""

from typing import Any

import pytest

from arm_common.schemas.identify import ReportTocCandidate
from arm_common.schemas.job_metadata import (
    CONFIRM_HOLD_REASONS,
    JobMetadata,
    awaits_confirmation,
    no_countdown_reason,
)


def _report(*reasons: str) -> dict[str, Any]:
    return {"decision": "accept", "hold_reasons": list(reasons), "identified_at": "2026-12-10T10:00:00Z"}


def test_old_sections_gone() -> None:
    assert {"identify_match", "identify_attempts", "identity_suggestion"}.isdisjoint(JobMetadata.model_fields)


def test_confirm_hold_reasons() -> None:
    assert CONFIRM_HOLD_REASONS == {"auto_apply_off", "ambiguous_toc"}


@pytest.mark.parametrize(
    ("metadata_json", "expected"),
    [
        ({"identify_report": _report("auto_apply_off")}, True),
        ({"identify_report": _report("ambiguous_toc", "episode_hold")}, True),
        # A close shortlist is routed as a miss: its countdown (or block) is decided elsewhere.
        ({"identify_report": _report("close")}, False),
        ({"identify_report": _report("episode_hold")}, False),
        ({"identify_report": _report()}, False),
        ({"identify_report": {"hold_reasons": "auto_apply_off"}}, False),
        ({"identify_report": "corrupt"}, False),
        ({}, False),
        (None, False),
    ],
)
def test_awaits_confirmation_reads_the_reports_work_holds(metadata_json: dict[str, Any] | None, expected: bool) -> None:
    assert awaits_confirmation(metadata_json) is expected


@pytest.mark.parametrize(
    ("metadata_json", "expected"),
    [
        ({"previously_ripped": {"job_id": "job_0"}, "identify_report": _report("auto_apply_off")}, "ripped before"),
        ({"identify_report": _report("auto_apply_off")}, "confirm its identity"),
        ({"flags": {"blocked_miss": True}}, "waiting for you to start it"),
    ],
)
def test_no_countdown_reason_names_the_hold(metadata_json: dict[str, Any], expected: str) -> None:
    reason = no_countdown_reason(metadata_json)
    assert reason is not None and expected in reason


def test_no_countdown_reason_is_none_for_a_counting_hold() -> None:
    assert no_countdown_reason({"identify_report": _report("close")}) is None
    assert no_countdown_reason(None) is None


def test_report_toc_candidate_keeps_extras_and_defaults_empty_fields() -> None:
    held = ReportTocCandidate.model_validate({"id": "a", "title": "Album", "label": "X"})
    assert held == ReportTocCandidate(id="a", title="Album", label="X")
    assert held.date is None and held.artist is None
    assert held.model_dump(mode="json", exclude_none=True) == {"id": "a", "title": "Album", "label": "X"}
