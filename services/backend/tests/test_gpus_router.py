"""GPU inventory router (/api/gpus): list, enable/disable, the per-device
task limit, delete, and the in-use delete guard. The table is DB-authoritative (seed-once is covered
in test_main_unit); this drives the management surface the Settings > Transcoding > Transcode GPUs
card calls."""

from __future__ import annotations


import asyncio
import secrets
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from arm_backend.db import get_session
from arm_backend.jwt_utils import issue_access_token
from arm_backend.routers import gpus as gpus_router
from arm_common import Gpu, SessionApplicationStatus, TranscodePool, TranscodeTask, TranscodeTaskStatus, User
from arm_common.enums import GpuVendor

from tests._fakes import FakeSession


def _app(gpus: list[Gpu], tasks: list[TranscodeTask] | None = None) -> tuple[FastAPI, str, FakeSession]:
    db = FakeSession()
    db.rows["gpus"] = gpus
    db.rows["transcode_tasks"] = tasks or []
    app, token = _app_on(db)
    return app, token, db


def _app_on(db: FakeSession) -> tuple[FastAPI, str]:
    key = secrets.token_bytes(32)
    db.rows["users"] = [User(id="usr_admin", username="admin", password_hash="x", password_must_change=False)]

    app = FastAPI()
    app.state.signing_key = key
    app.include_router(gpus_router.router)

    async def _override_session() -> FakeSession:
        return db

    app.dependency_overrides[get_session] = _override_session
    token, _ = issue_access_token("usr_admin", "admin", key)
    return app, token


def _auth(t: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {t}"}


def _gpu(gpu_id: str = "gpu_1", vendor: GpuVendor = GpuVendor.QSV, **kw: object) -> Gpu:
    defaults: dict = {
        "id": gpu_id,
        "vendor": vendor,
        "device_path": "/dev/dri/renderD128",
        "encoder_kinds": ["h264", "h265"],
        "enabled": True,
    }
    defaults.update(kw)
    return Gpu(**defaults)


def _live_task(
    task_id: str, gpu_id: str = "gpu_1", status: TranscodeTaskStatus = TranscodeTaskStatus.IN_PROGRESS
) -> TranscodeTask:
    """A spawned task holding a slot on `gpu_id`."""
    return TranscodeTask(
        id=task_id,
        session_application_id="sap_1",
        source_track_id=f"trk_{task_id}",
        status=status,
        progress_pct=0,
        attempts=1,
        gpu_id=gpu_id,
        pool=TranscodePool.GPU,
    )


def test_list_returns_inventory() -> None:
    app, token, _db = _app([_gpu(), _gpu("gpu_2", GpuVendor.VAAPI, device_path="/dev/dri/renderD129")])
    with TestClient(app) as c:
        r = c.get("/api/gpus", headers=_auth(token))
    assert r.status_code == 200, r.text
    body = r.json()
    assert len(body) == 2
    assert {g["vendor"] for g in body} == {"qsv", "vaapi"}
    assert all(g["enabled"] is True for g in body)


def test_list_surfaces_probe_state() -> None:
    probed = datetime(2026, 9, 26, 12, 0, tzinfo=UTC)
    app, token, _db = _app(
        [
            _gpu(probed_at=probed),
            _gpu("gpu_2", GpuVendor.VAAPI, device_path="/dev/dri/renderD129", probe_error="vaapi init failed"),
        ]
    )
    with TestClient(app) as c:
        r = c.get("/api/gpus", headers=_auth(token))
    assert r.status_code == 200, r.text
    by_id = {g["id"]: g for g in r.json()}
    assert by_id["gpu_1"]["probed_at"].startswith("2026-09-26T12:00:00")
    assert by_id["gpu_1"]["probe_error"] is None
    assert by_id["gpu_2"]["probed_at"] is None
    assert by_id["gpu_2"]["probe_error"] == "vaapi init failed"


def test_gpu_view_carries_probe_encoder_errors() -> None:
    app, token, _db = _app([_gpu(probe_encoder_errors={"nvenc_h265_10bit": "no 10-bit"})])
    with TestClient(app) as c:
        r = c.get("/api/gpus", headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()[0]["probe_encoder_errors"] == {"nvenc_h265_10bit": "no 10-bit"}


def test_patch_toggles_enabled() -> None:
    app, token, db = _app([_gpu()])
    with TestClient(app) as c:
        r = c.patch("/api/gpus/gpu_1", json={"enabled": False}, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["enabled"] is False
    assert db.rows["gpus"][0].enabled is False


def test_patch_rejects_unknown_fields() -> None:
    # extra="forbid": only the operator switch is editable — hardware facts
    # (vendor, path, encoder kinds) are re-seeded, never patched.
    app, token, _db = _app([_gpu()])
    with TestClient(app) as c:
        r = c.patch("/api/gpus/gpu_1", json={"enabled": False, "vendor": "nvenc"}, headers=_auth(token))
    assert r.status_code == 422


def test_patch_unknown_gpu_404() -> None:
    app, token, _db = _app([])
    with TestClient(app) as c:
        r = c.patch("/api/gpus/gpu_missing", json={"enabled": False}, headers=_auth(token))
    assert r.status_code == 404


def test_delete_removes_row() -> None:
    app, token, db = _app([_gpu()])
    with TestClient(app) as c:
        r = c.delete("/api/gpus/gpu_1", headers=_auth(token))
    assert r.status_code == 204
    assert db.rows["gpus"] == []


def test_delete_claimed_gpu_409() -> None:
    app, token, db = _app([_gpu()], [_live_task("tt_running")])
    with TestClient(app) as c:
        r = c.delete("/api/gpus/gpu_1", headers=_auth(token))
    assert r.status_code == 409
    assert len(db.rows["gpus"]) == 1  # row survives


# --- re-probe endpoints ------------------------------------------------------


class _Runner:
    """Stands in for GpuProbeRunner: records what the endpoints schedule."""

    def __init__(self, *, capable: bool = True, probing: set[str] | None = None) -> None:
        self._capable = capable
        self.probing = probing or set()
        self.started: list[str] = []

    def capable(self) -> bool:
        return self._capable

    def gpu_in_use(self, gpu: Gpu, live_claims: dict[str, int]) -> bool:
        return live_claims.get(gpu.id, 0) > 0

    def start_probe(self, gpu_id: str) -> bool:
        if gpu_id in self.probing:
            return False
        self.probing.add(gpu_id)
        self.started.append(gpu_id)
        return True


def _real_runner(claimed: set[str]) -> object:
    """A real GpuProbeRunner over a real dispatcher whose in-process claim
    counter holds `claimed` (a claim not yet committed: no task row shows it
    to any other session)."""
    from unittest.mock import MagicMock

    from arm_backend.config import Settings
    from arm_backend.gpu_probe_runner import GpuProbeRunner
    from arm_backend.transcode_dispatcher import TranscodeDispatcher

    settings = Settings.model_construct(
        ARM_TRANSCODE_CAPABLE=True, ARM_TRANSCODE_DOCKER_HOST="", ARM_TRANSCODE_DISPATCH_INTERVAL_SECONDS=5
    )
    dispatcher = TranscodeDispatcher(settings, MagicMock(), MagicMock(), MagicMock())
    dispatcher.pending_gpu_claims.update(claimed)
    return GpuProbeRunner(settings, MagicMock(), dispatcher, MagicMock())


def test_probe_one_uncommitted_claim_409() -> None:
    app, token, _db = _app([_gpu()])  # no live task holds it, as far as this session can see
    app.state.gpu_probe_runner = _real_runner({"gpu_1"})
    with TestClient(app) as c:
        r = c.post("/api/gpus/gpu_1/probe", headers=_auth(token))
    assert r.status_code == 409
    assert r.json()["detail"] == "gpu is in use by a running transcode"


def test_probe_all_skips_uncommitted_claim() -> None:
    app, token, _db = _app([_gpu()])
    runner = _real_runner({"gpu_1"})
    app.state.gpu_probe_runner = runner
    with TestClient(app) as c:
        r = c.post("/api/gpus/probe", headers=_auth(token))
    assert r.status_code == 202, r.text
    assert r.json() == {"scheduled": []}


def test_probe_one_schedules_202() -> None:
    app, token, _db = _app([_gpu()])
    runner = _Runner()
    app.state.gpu_probe_runner = runner
    with TestClient(app) as c:
        r = c.post("/api/gpus/gpu_1/probe", headers=_auth(token))
    assert r.status_code == 202, r.text
    assert r.json() == {"scheduled": True}
    assert runner.started == ["gpu_1"]


def test_probe_one_unknown_404() -> None:
    app, token, _db = _app([])
    app.state.gpu_probe_runner = _Runner()
    with TestClient(app) as c:
        r = c.post("/api/gpus/gpu_missing/probe", headers=_auth(token))
    assert r.status_code == 404


def test_probe_one_busy_409() -> None:
    app, token, _db = _app([_gpu()], [_live_task("tt_running")])
    runner = _Runner()
    app.state.gpu_probe_runner = runner
    with TestClient(app) as c:
        r = c.post("/api/gpus/gpu_1/probe", headers=_auth(token))
    assert r.status_code == 409
    assert r.json()["detail"] == "gpu is in use by a running transcode"
    assert runner.started == []


def test_probe_one_not_capable_409() -> None:
    app, token, _db = _app([_gpu()])
    app.state.gpu_probe_runner = _Runner(capable=False)
    with TestClient(app) as c:
        r = c.post("/api/gpus/gpu_1/probe", headers=_auth(token))
    assert r.status_code == 409
    assert r.json()["detail"] == "no docker client (ripper-only deployment or docker unavailable)"


def test_probe_one_without_a_runner_is_not_capable_409() -> None:
    app, token, _db = _app([_gpu()])
    with TestClient(app) as c:
        r = c.post("/api/gpus/gpu_1/probe", headers=_auth(token))
    assert r.status_code == 409
    assert r.json()["detail"] == "no docker client (ripper-only deployment or docker unavailable)"


def test_probe_one_already_probing_409() -> None:
    app, token, _db = _app([_gpu()])
    app.state.gpu_probe_runner = _Runner(probing={"gpu_1"})
    with TestClient(app) as c:
        r = c.post("/api/gpus/gpu_1/probe", headers=_auth(token))
    assert r.status_code == 409
    assert r.json()["detail"] == "gpu probe already running"


def test_probe_all_skips_busy_disabled_and_already_probing() -> None:
    app, token, _db = _app(
        [
            _gpu("gpu_free"),
            _gpu("gpu_busy"),
            _gpu("gpu_off", enabled=False),
            _gpu("gpu_probing"),
            _gpu("gpu_free2", GpuVendor.NVENC, device_path="nvidia://0"),
        ],
        [_live_task("tt_running", "gpu_busy")],
    )
    runner = _Runner(probing={"gpu_probing"})
    app.state.gpu_probe_runner = runner
    with TestClient(app) as c:
        r = c.post("/api/gpus/probe", headers=_auth(token))
    assert r.status_code == 202, r.text
    # The router orders by (vendor, device_path): "nvenc" sorts before "qsv".
    assert r.json() == {"scheduled": ["gpu_free2", "gpu_free"]}
    assert runner.started == ["gpu_free2", "gpu_free"]


def test_probe_all_not_capable_409() -> None:
    app, token, _db = _app([_gpu()])
    app.state.gpu_probe_runner = _Runner(capable=False)
    with TestClient(app) as c:
        r = c.post("/api/gpus/probe", headers=_auth(token))
    assert r.status_code == 409
    assert r.json()["detail"] == "no docker client (ripper-only deployment or docker unavailable)"


# --- probe on enable ------------------------------------------------------------


def test_enabling_a_never_probed_row_schedules_its_probe() -> None:
    app, token, db = _app([_gpu(enabled=False, probed_at=None)])
    runner = _Runner()
    app.state.gpu_probe_runner = runner
    with TestClient(app) as c:
        r = c.patch("/api/gpus/gpu_1", json={"enabled": True}, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert db.rows["gpus"][0].enabled is True
    assert runner.started == ["gpu_1"]


def test_enabling_an_already_probed_row_does_not_probe() -> None:
    app, token, _db = _app([_gpu(enabled=False, probed_at=datetime(2026, 9, 26, tzinfo=UTC))])
    runner = _Runner()
    app.state.gpu_probe_runner = runner
    with TestClient(app) as c:
        r = c.patch("/api/gpus/gpu_1", json={"enabled": True}, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert runner.started == []


def test_patching_an_enabled_row_enabled_again_does_not_probe() -> None:
    app, token, _db = _app([_gpu(probed_at=None)])
    runner = _Runner()
    app.state.gpu_probe_runner = runner
    with TestClient(app) as c:
        r = c.patch("/api/gpus/gpu_1", json={"enabled": True}, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert runner.started == []


def test_disabling_a_never_probed_row_does_not_probe() -> None:
    app, token, _db = _app([_gpu(probed_at=None)])
    runner = _Runner()
    app.state.gpu_probe_runner = runner
    with TestClient(app) as c:
        r = c.patch("/api/gpus/gpu_1", json={"enabled": False}, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert runner.started == []


def test_enabling_succeeds_when_the_probe_cannot_start() -> None:
    rows = [
        _gpu("gpu_busy", enabled=False),
        _gpu("gpu_probing", enabled=False),
    ]
    app, token, db = _app(rows, [_live_task("tt_running", "gpu_busy")])
    runner = _Runner(probing={"gpu_probing"})
    app.state.gpu_probe_runner = runner
    with TestClient(app) as c:
        busy = c.patch("/api/gpus/gpu_busy", json={"enabled": True}, headers=_auth(token))
        probing = c.patch("/api/gpus/gpu_probing", json={"enabled": True}, headers=_auth(token))
    assert (busy.status_code, probing.status_code) == (200, 200)
    assert all(g.enabled for g in db.rows["gpus"])
    assert runner.started == []


def test_enabling_on_a_host_that_cannot_probe_still_succeeds() -> None:
    for runner in (_Runner(capable=False), None):
        app, token, db = _app([_gpu(enabled=False)])
        if runner is not None:
            app.state.gpu_probe_runner = runner
        with TestClient(app) as c:
            r = c.patch("/api/gpus/gpu_1", json={"enabled": True}, headers=_auth(token))
        assert r.status_code == 200, r.text
        assert db.rows["gpus"][0].enabled is True
        assert runner is None or runner.started == []


def test_delete_unknown_gpu_404() -> None:
    app, token, _db = _app([])
    with TestClient(app) as c:
        r = c.delete("/api/gpus/gpu_missing", headers=_auth(token))
    assert r.status_code == 404
    assert r.json()["detail"] == "gpu not found"


# --- per-device limit and live claims -------------------------------------------


def test_list_shows_each_device_limit_and_live_tasks() -> None:
    app, token, _db = _app(
        [_gpu(max_concurrent_tasks=2), _gpu("gpu_2", GpuVendor.VAAPI, device_path="/dev/dri/renderD129")],
        [
            _live_task("txt_run"),
            _live_task("txt_spawned", status=TranscodeTaskStatus.QUEUED),
            _live_task("txt_done", "gpu_2", status=TranscodeTaskStatus.DONE),
        ],
    )
    with TestClient(app) as c:
        r = c.get("/api/gpus", headers=_auth(token))
    assert r.status_code == 200, r.text
    by_id = {g["id"]: g for g in r.json()}
    assert by_id["gpu_1"]["max_concurrent_tasks"] == 2
    assert by_id["gpu_1"]["active_task_ids"] == ["txt_run", "txt_spawned"]
    assert by_id["gpu_2"]["max_concurrent_tasks"] == 1
    assert by_id["gpu_2"]["active_task_ids"] == []
    assert "status" not in by_id["gpu_1"] and "claimed_by_task_id" not in by_id["gpu_1"]


def test_delete_refused_while_any_claim_is_live() -> None:
    # A spawned task holds its slot from the spawn on, before its transcoder claims it.
    app, token, db = _app(
        [_gpu(max_concurrent_tasks=2)], [_live_task("txt_spawned", status=TranscodeTaskStatus.QUEUED)]
    )
    with TestClient(app) as c:
        r = c.delete("/api/gpus/gpu_1", headers=_auth(token))
    assert r.status_code == 409
    assert r.json()["detail"] == gpus_router._IN_USE_DETAIL
    assert len(db.rows["gpus"]) == 1


def test_delete_allowed_once_its_tasks_finished() -> None:
    app, token, db = _app([_gpu()], [_live_task("txt_done", status=TranscodeTaskStatus.DONE)])
    with TestClient(app) as c:
        r = c.delete("/api/gpus/gpu_1", headers=_auth(token))
    assert r.status_code == 204
    assert db.rows["gpus"] == []


def test_delete_refused_while_a_claim_is_pending() -> None:
    # The dispatcher has claimed the device for a spawn still in flight; the
    # task's claim is not committed, so no live task shows it to this session.
    app, token, db = _app([_gpu()])
    app.state.gpu_probe_runner = _real_runner({"gpu_1"})
    with TestClient(app) as c:
        r = c.delete("/api/gpus/gpu_1", headers=_auth(token))
    assert r.status_code == 409
    assert r.json()["detail"] == gpus_router._IN_USE_DETAIL
    assert len(db.rows["gpus"]) == 1


def test_delete_allowed_with_a_runner_and_no_claim() -> None:
    app, token, db = _app([_gpu()])
    app.state.gpu_probe_runner = _real_runner(set())
    with TestClient(app) as c:
        r = c.delete("/api/gpus/gpu_1", headers=_auth(token))
    assert r.status_code == 204
    assert db.rows["gpus"] == []


async def test_disabled_device_keeps_running_tasks_and_takes_no_new_claim() -> None:
    from tests.test_transcode_dispatcher_gpu import _build_db, _claim

    db = _build_db(encoder="any_h265", gpus=[(GpuVendor.VAAPI, ["h265"], "txt_running")])
    db.rows["gpus"][0].max_concurrent_tasks = 2  # room for the queued txt_1 while enabled
    app, token = _app_on(db)

    with TestClient(app) as c:
        r = c.patch("/api/gpus/gpu_0", json={"enabled": False}, headers=_auth(token))

    assert r.status_code == 200, r.text
    assert r.json()["active_task_ids"] == ["txt_running"]
    running = next(t for t in db.rows["transcode_tasks"] if t.id == "txt_running")
    assert (running.gpu_id, running.pool) == ("gpu_0", TranscodePool.GPU)
    assignment = await _claim(db)
    assert assignment.gpu is None  # falls back to the CPU: the disabled device takes no new claim


def test_patch_sets_max_concurrent_tasks() -> None:
    app, token, db = _app([_gpu()])
    with TestClient(app) as c:
        r = c.patch("/api/gpus/gpu_1", json={"max_concurrent_tasks": 3}, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["max_concurrent_tasks"] == 3
    gpu = db.rows["gpus"][0]
    assert (gpu.max_concurrent_tasks, gpu.enabled) == (3, True)


def test_patch_rejects_zero_and_negative() -> None:
    app, token, db = _app([_gpu()])
    with TestClient(app) as c:
        zero = c.patch("/api/gpus/gpu_1", json={"max_concurrent_tasks": 0}, headers=_auth(token))
        negative = c.patch("/api/gpus/gpu_1", json={"max_concurrent_tasks": -1}, headers=_auth(token))
    assert (zero.status_code, negative.status_code) == (422, 422)
    assert db.rows["gpus"][0].max_concurrent_tasks == 1


def test_patch_rejects_empty_body() -> None:
    app, token, _db = _app([_gpu()])
    with TestClient(app) as c:
        r = c.patch("/api/gpus/gpu_1", json={}, headers=_auth(token))
    assert r.status_code == 422


def test_disable_then_enable_keeps_the_limit() -> None:
    app, token, db = _app([_gpu(max_concurrent_tasks=4)])
    with TestClient(app) as c:
        off = c.patch("/api/gpus/gpu_1", json={"enabled": False}, headers=_auth(token))
        on = c.patch("/api/gpus/gpu_1", json={"enabled": True}, headers=_auth(token))
    assert (off.status_code, on.status_code) == (200, 200)
    assert on.json()["max_concurrent_tasks"] == 4
    assert db.rows["gpus"][0].max_concurrent_tasks == 4


def test_patch_sets_both_fields_at_once() -> None:
    app, token, db = _app([_gpu(enabled=False, probed_at=datetime(2026, 9, 26, tzinfo=UTC))])
    with TestClient(app) as c:
        r = c.patch("/api/gpus/gpu_1", json={"enabled": True, "max_concurrent_tasks": 2}, headers=_auth(token))
    assert r.status_code == 200, r.text
    gpu = db.rows["gpus"][0]
    assert (gpu.enabled, gpu.max_concurrent_tasks) == (True, 2)


# --- redrain when a row is enabled (#673) ------------------------------------


def test_enabling_a_gpu_redrains_a_rip_parked_for_its_pinned_encoder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A rip routed to a qsv_h265 session while the only QSV device was
    disabled parks; enabling the device queues its tasks."""
    from arm_backend import config as bcfg
    from arm_backend.auto_session import apply_session_internal
    from tests.test_auto_session import CapturingHub, _add_vendor_pinned_session
    from tests.test_auto_session import _seed as seed_job

    monkeypatch.setattr(bcfg.settings, "MEDIA_ROOT", str(tmp_path))
    app, token, db = _app([_gpu(enabled=False, probed_at=datetime(2026, 9, 26, tzinfo=UTC))])
    app.state.ws_hub = CapturingHub()
    job = seed_job(db)
    _add_vendor_pinned_session(db, encoder="qsv_h265")
    asyncio.run(
        apply_session_internal(
            db,  # type: ignore[arg-type]
            job=job,
            session_id="ses_vendor",
            overwrite=False,
            created_by_user_id=None,
            source="auto",
            hub=CapturingHub(),  # type: ignore[arg-type]
        )
    )
    assert db.rows["transcode_tasks"] == []
    assert db.rows["session_applications"][0].status == SessionApplicationStatus.WAITING_IDENTIFY

    with TestClient(app) as c:
        r = c.patch("/api/gpus/gpu_1", json={"enabled": True}, headers=_auth(token))

    assert r.status_code == 200, r.text
    assert r.json()["enabled"] is True
    assert db.rows["session_applications"][0].status == SessionApplicationStatus.QUEUED
    assert db.rows["transcode_tasks"], "the rip stayed in /raw with nothing queued"


def _record_redrains(monkeypatch: pytest.MonkeyPatch, events: list[object]) -> None:
    async def _redrain(_db: object, hub: object, *, trigger: str) -> int:
        events.append(("redrain", trigger))
        return 0

    monkeypatch.setattr(gpus_router, "redrain_parked_applications", _redrain)


def test_enabling_a_row_redrains_after_scheduling_its_probe(monkeypatch: pytest.MonkeyPatch) -> None:
    """The redrain runs once the probe is reserved, so a pinned encoder whose
    only device is awaiting that probe queues rather than staying parked."""
    events: list[object] = []
    _record_redrains(monkeypatch, events)
    app, token, _db = _app([_gpu(enabled=False, probed_at=None)])

    class _OrderedRunner(_Runner):
        def start_probe(self, gpu_id: str) -> bool:
            events.append(("probe", gpu_id))
            return super().start_probe(gpu_id)

    app.state.gpu_probe_runner = _OrderedRunner()
    with TestClient(app) as c:
        r = c.patch("/api/gpus/gpu_1", json={"enabled": True}, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert events == [("probe", "gpu_1"), ("redrain", "gpu enabled")]


@pytest.mark.parametrize(
    ("row", "body"),
    [
        ({"enabled": True}, {"enabled": False}),
        ({"enabled": True}, {"enabled": True}),
        ({"enabled": True}, {"max_concurrent_tasks": 3}),
        ({"enabled": False}, {"max_concurrent_tasks": 3}),
    ],
)
def test_a_patch_that_enables_nothing_does_not_redrain(
    monkeypatch: pytest.MonkeyPatch, row: dict[str, object], body: dict[str, object]
) -> None:
    """Only enabling a disabled row can make an encoder usable: the task limit
    is at least 1, so changing it never does."""
    events: list[object] = []
    _record_redrains(monkeypatch, events)
    app, token, _db = _app([_gpu(**row)])
    with TestClient(app) as c:
        r = c.patch("/api/gpus/gpu_1", json=body, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert events == []
