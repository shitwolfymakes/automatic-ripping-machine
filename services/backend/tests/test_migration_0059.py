"""0059_task_side_gpu_claims: the GPU claim moves from the gpus row onto the
transcode task, each spawned task records its pool, each GPU gets a
concurrency limit and the config gets two pool settings."""

from __future__ import annotations

from arm_common import Config, Gpu, GpuVendor, TranscodePool, TranscodeTask
from tests.test_migration_chain import _render_sql

_PARENT = "0052_config_min_title_length"
_REV = "0059_task_side_gpu_claims"


def test_0059_adds_task_columns_before_carrying_claims() -> None:
    sql = _render_sql(_PARENT, _REV)
    gpu_id = sql.index("ALTER TABLE transcode_tasks ADD COLUMN gpu_id")
    pool = sql.index("ALTER TABLE transcode_tasks ADD COLUMN pool")
    index = sql.index("CREATE INDEX ix_transcode_tasks_gpu_id")
    update = sql.index("UPDATE transcode_tasks")
    assert max(gpu_id, pool, index) < update
    carry = sql[update : sql.index("ALTER TABLE gpus ADD COLUMN max_concurrent_tasks")]
    assert "FROM gpus" in carry
    assert "claimed_by_task_id" in carry
    assert "pool = 'gpu'" in carry
    assert "status IN ('queued', 'in_progress')" in carry


def test_0059_carries_claims_before_dropping_gpu_columns() -> None:
    sql = _render_sql(_PARENT, _REV)
    update = sql.index("UPDATE transcode_tasks")
    drop_claim = sql.index("DROP COLUMN claimed_by_task_id")
    drop_status = sql.index("ALTER TABLE gpus DROP COLUMN status")
    assert update < drop_claim < drop_status


def _pool_carry(sql: str) -> int:
    """Where the statement that files running CPU and audio work into its pool starts."""
    return sql.index("UPDATE transcode_tasks t SET pool = CASE")


def test_0059_carries_running_cpu_and_audio_work_into_its_pool() -> None:
    sql = _render_sql(_PARENT, _REV)
    start = _pool_carry(sql)
    statement = sql[start : sql.index(";", start)]
    # abcde presets run in the audio pool, everything else (a missing preset included) in the CPU pool.
    assert "JOIN sessions s ON s.id = a.session_id" in statement
    assert "JOIN transcode_presets p ON p.id = s.transcode_preset_id" in statement
    assert "a.id = t.session_application_id AND p.tool = 'abcde'" in statement
    assert "THEN 'audio' ELSE 'cpu' END" in statement
    # Only running transcoder work the GPU carry did not already file; passthrough moves hold no pool.
    assert "t.status = 'in_progress'" in statement
    assert "t.pool IS NULL" in statement
    assert "t.claimed_by IS DISTINCT FROM 'backend-inprocess'" in statement


def test_0059_carries_pools_after_the_gpu_claims_and_before_dropping_them() -> None:
    sql = _render_sql(_PARENT, _REV)
    start = _pool_carry(sql)
    assert sql.index("ALTER TABLE transcode_tasks ADD COLUMN pool") < sql.index("UPDATE transcode_tasks") < start
    assert start < sql.index("DROP COLUMN claimed_by_task_id")


def test_0059_adds_limit_with_default_and_check() -> None:
    sql = _render_sql(_PARENT, _REV)
    add = sql.index("ALTER TABLE gpus ADD COLUMN max_concurrent_tasks INTEGER")
    statement = sql[add : sql.index(";", add)]
    assert "DEFAULT '1'" in statement
    assert "NOT NULL" in statement
    assert "CONSTRAINT ck_gpus_max_concurrent_tasks_positive CHECK (max_concurrent_tasks >= 1)" in sql


def test_0059_adds_pool_settings() -> None:
    sql = _render_sql(_PARENT, _REV)
    for name, default in (("max_parallel_cpu_transcodes", "1"), ("max_parallel_audio_transcodes", "8")):
        add = sql.index(f"ALTER TABLE config ADD COLUMN {name} INTEGER")
        statement = sql[add : sql.index(";", add)]
        assert f"DEFAULT '{default}'" in statement
        assert "NOT NULL" in statement


def test_0059_matches_the_models() -> None:
    gpu = Gpu.__table__.columns  # type: ignore[attr-defined]
    assert "status" not in gpu
    assert "claimed_by_task_id" not in gpu
    limit = gpu["max_concurrent_tasks"]
    assert not limit.nullable
    assert limit.server_default.arg == "1"
    checks = {c.name: str(c.sqltext) for c in Gpu.__table__.constraints if c.name}  # type: ignore[attr-defined]
    assert checks["ck_gpus_max_concurrent_tasks_positive"] == "max_concurrent_tasks >= 1"
    assert Gpu(vendor=GpuVendor.NVENC, device_path="/dev/dri/renderD128").max_concurrent_tasks == 1

    task = TranscodeTask.__table__.columns  # type: ignore[attr-defined]
    assert task["gpu_id"].nullable
    assert task["gpu_id"].index
    foreign_key = next(iter(task["gpu_id"].foreign_keys))
    assert foreign_key.column.table.name == "gpus"
    assert foreign_key.ondelete == "SET NULL"
    assert task["pool"].nullable
    assert task["pool"].type.enum_cls is TranscodePool

    config = Config.__table__.columns  # type: ignore[attr-defined]
    for name, default in (("max_parallel_cpu_transcodes", "1"), ("max_parallel_audio_transcodes", "8")):
        assert not config[name].nullable
        assert config[name].server_default.arg == default
    assert Config.model_fields["max_parallel_cpu_transcodes"].default == 1
    assert Config.model_fields["max_parallel_audio_transcodes"].default == 8


def test_0059_pool_values() -> None:
    assert [p.value for p in TranscodePool] == ["gpu", "cpu", "audio"]


def test_0059_downgrade_derives_status_from_live_claims() -> None:
    sql = _render_sql(_REV, _PARENT, downgrade=True)
    add_status = sql.index("ALTER TABLE gpus ADD COLUMN status")
    assert "DEFAULT 'available'" in sql[add_status : sql.index(";", add_status)]
    add_claim = sql.index("ALTER TABLE gpus ADD COLUMN claimed_by_task_id")
    update = sql.index("UPDATE gpus")
    derive = sql[update : sql.index("ALTER TABLE transcode_tasks DROP", update)]
    assert "status = 'busy'" in derive
    assert "claimed_by_task_id = live.task_id" in derive
    assert "MIN(t.id)" in derive
    assert max(add_status, add_claim) < update
    assert update < sql.index("ALTER TABLE transcode_tasks DROP COLUMN gpu_id")
    assert update < sql.index("ALTER TABLE transcode_tasks DROP COLUMN pool")
    assert "DROP COLUMN max_parallel_cpu_transcodes" in sql
    assert "DROP COLUMN max_parallel_audio_transcodes" in sql
