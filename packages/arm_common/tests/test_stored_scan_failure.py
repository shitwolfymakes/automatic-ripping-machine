"""The title-read failure a job stores, read back typed: `stored_scan_failure` and the metadata field it backs."""

from arm_common.enums import ScanFailureReason
from arm_common.schemas import ScanFailure
from arm_common.schemas.job_metadata import JobMetadata
from arm_common.schemas.ripper import stored_scan_failure


def test_nothing_stored_is_no_failure() -> None:
    assert stored_scan_failure(None) is None


def test_a_typed_failure_reads_back_as_stored() -> None:
    stored = {"reason": "timed_out", "detail": "makemkvcon timed out", "output_tail": ["x"]}
    assert stored_scan_failure(stored) == ScanFailure(
        reason=ScanFailureReason.TIMED_OUT, detail="makemkvcon timed out", output_tail=["x"]
    )
    already = ScanFailure(reason=ScanFailureReason.NO_DISC, detail="gone")
    assert stored_scan_failure(already) is already


def test_a_failure_stored_as_text_alone_is_a_makemkv_error_with_that_text() -> None:
    """Backends before the failure was typed stored the reason's text; their jobs still read."""
    assert stored_scan_failure("makemkvcon timed out after 300.0s") == ScanFailure(
        reason=ScanFailureReason.MAKEMKV_ERROR, detail="makemkvcon timed out after 300.0s"
    )


def test_the_metadata_field_reads_the_text_form_too() -> None:
    meta = JobMetadata.model_validate({"makemkv_failure": "no key"})
    assert meta.makemkv_failure == ScanFailure(reason=ScanFailureReason.MAKEMKV_ERROR, detail="no key")
    assert JobMetadata.model_validate({}).makemkv_failure is None
