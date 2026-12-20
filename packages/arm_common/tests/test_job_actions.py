import pytest
from arm_common.enums import JobStatus, TranscodeTaskStatus, transcode_task_blocks_job_delete
from arm_common.schemas.jobs import JobView, TranscodeProgressSummary, job_actions_for

# (can_resolve, can_apply, can_abandon, can_delete) per status. Written out in
# full so a membership change in enums.py shows up as a reviewed test diff.
EXPECTED = {
    JobStatus.CREATED: (False, False, True, False),
    JobStatus.AWAITING_USER_ID: (True, True, True, False),
    JobStatus.IDENTIFIED: (True, True, True, False),
    JobStatus.AWAITING_REVIEW: (True, True, True, False),
    JobStatus.RIPPING: (False, False, True, False),
    JobStatus.RIPPED: (True, True, False, True),
    JobStatus.RIPPED_PARTIAL: (True, True, False, True),
    JobStatus.RIPPED_AWAITING_IDENTIFY: (True, True, False, True),
    JobStatus.ABANDONED: (False, False, False, True),
    JobStatus.FAILED: (False, False, False, True),
}


def test_expected_covers_every_status() -> None:
    assert set(EXPECTED) == set(JobStatus)


@pytest.mark.parametrize("status", list(JobStatus))
def test_job_actions_for(status: JobStatus) -> None:
    a = job_actions_for(status)
    assert (a.can_resolve, a.can_apply, a.can_abandon, a.can_delete) == EXPECTED[status]


def test_job_view_serializes_actions() -> None:
    view = JobView(
        id="job_1",
        drive_id=None,
        disc_type="dvd",
        status=JobStatus.RIPPED,
        title="X",
        year=None,
        metadata_json={},
        resumed_from_crash=False,
    )
    dumped = view.model_dump(mode="json")
    assert dumped["actions"] == {
        "can_resolve": True,
        "can_apply": True,
        "can_abandon": False,
        "can_cancel_transcode": False,
        "can_delete": True,
    }


def _ripped_view(transcode_progress: TranscodeProgressSummary | None) -> JobView:
    return JobView(
        id="job_1",
        drive_id=None,
        disc_type="dvd",
        status=JobStatus.RIPPED,
        title="X",
        year=None,
        metadata_json={},
        resumed_from_crash=False,
        transcode_progress=transcode_progress,
    )


def _progress(tasks_cancellable: int) -> TranscodeProgressSummary:
    state = "transcoding" if tasks_cancellable else "done"
    return TranscodeProgressSummary(
        state=state,
        tasks_total=2,
        tasks_done=2 - tasks_cancellable,
        tasks_failed=0,
        percent=50.0,
        tasks_cancellable=tasks_cancellable,
    )


def test_job_with_a_queued_or_running_transcode_cancels_instead_of_deleting() -> None:
    """The backend refuses a delete while a task runs, so the UI offers the
    cancel instead of a Delete it would reject."""
    actions = _ripped_view(_progress(tasks_cancellable=1)).actions
    assert actions.can_delete is False
    assert actions.can_cancel_transcode is True


def test_job_whose_transcodes_finished_can_be_deleted() -> None:
    for view in (_ripped_view(_progress(tasks_cancellable=0)), _ripped_view(None)):
        assert view.actions.can_delete is True
        assert view.actions.can_cancel_transcode is False


@pytest.mark.parametrize(
    ("status", "holds_gpu", "blocks"),
    [
        (TranscodeTaskStatus.IN_PROGRESS, False, True),
        (TranscodeTaskStatus.IN_PROGRESS, True, True),
        (TranscodeTaskStatus.QUEUED, True, True),
        (TranscodeTaskStatus.QUEUED, False, False),
        (TranscodeTaskStatus.DONE, True, False),
        (TranscodeTaskStatus.FAILED, False, False),
    ],
)
def test_transcode_task_blocks_job_delete(status: TranscodeTaskStatus, holds_gpu: bool, blocks: bool) -> None:
    """A queued task blocks only once a GPU is claimed for it (spawned); one
    the dispatcher holds has nothing running."""
    assert transcode_task_blocks_job_delete(status, holds_gpu=holds_gpu) is blocks
