from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Any
from unittest.mock import MagicMock


import docker.errors
import pytest

from arm_backend.config import Settings
import arm_backend.ripper_manager as ripper_manager_mod
from arm_backend.ripper_container_spec import (
    DOCKER_LABEL_KEY,
    SPEC_HASH_LABEL_KEY,
    MAKEMKV_VOLUME,
    container_name,
    _spec_hash,
    container_spec,
)
from arm_backend.ripper_manager import (
    ReconcileSummary,
    RipperManager,
    RipperManagerError,
    container_started_at,
)
from arm_common import Drive, DriveKind, DriveLifecycle, DriveSourceKind, DriveStatus


def _settings(**overrides: Any) -> Settings:
    base: dict[str, Any] = {
        "DATABASE_URL": "postgresql://x:x@localhost/x",
        "ARM_SERVICE_TOKEN": "tok-service",
        "ARM_HOST_RAW_PATH": "/host/raw",
        "ARM_HOST_LOGS_PATH": "/host/logs",
        "ARM_HOST_CERTS_PATH": "/host/certs",
        "ARM_HOST_MEDIA_PATH": "/host/media",
        "ARM_DOCKER_NETWORK": "armv3_default",
        "ARM_RIPPER_IMAGE": "arm-ripper:test",
        "ARM_LOG_LEVEL": "debug",
    }
    base.update(overrides)
    return Settings(**base)


def _manager(**overrides: Any) -> tuple[RipperManager, MagicMock]:
    client = MagicMock()
    client.containers.list.return_value = []
    client.images.get.return_value.id = "sha256:same"
    return RipperManager(_settings(**overrides), client), client


def _drive(
    drive_id: str = "drv_01JABCDEFGHJKMNPQ",
    serial: str | None = "AAAABBBB000E",
    by_id_name: str | None = "usb-PIONEER_BD-RW_BDR-S12JX_AAAABBBB000E-0:0",
    device_path: str = "/dev/sr0",
    kind: DriveKind = DriveKind.OPTICAL,
    source_kind: DriveSourceKind | None = None,
    source_path: str | None = None,
    rip_params_json: dict[str, Any] | None = None,
) -> Drive:
    return Drive(
        id=drive_id,
        hostname=f"scan-{drive_id}",
        device_path=device_path,
        status=DriveStatus.ONLINE,
        lifecycle=DriveLifecycle.ENROLLED,
        serial=serial,
        by_id_name=by_id_name,
        kind=kind,
        source_kind=source_kind,
        source_path=source_path,
        rip_params_json=rip_params_json or {},
    )


# docker's RFC 3339 form: nanoseconds, UTC "Z".
_STARTED_AT_RAW = "2026-11-27T08:00:00.123456789Z"
_STARTED_AT = datetime(2026, 11, 27, 8, 0, 0, 123456, tzinfo=UTC)


def _container(drive_id: str, status: str = "running", name: str = "arm-ripper-x") -> MagicMock:
    c = MagicMock()
    c.status = status
    c.name = name
    c.labels = {DOCKER_LABEL_KEY: drive_id}
    c.image.id = "sha256:same"
    c.attrs = {"State": {"StartedAt": _STARTED_AT_RAW}}
    return c


def _current(m: RipperManager, c: MagicMock, drive: Drive) -> MagicMock:
    """Label `c` with the spec hash `m` would create `drive`'s container with now."""
    c.labels[SPEC_HASH_LABEL_KEY] = container_spec(m._settings, drive)["labels"][SPEC_HASH_LABEL_KEY]
    return c


# --- naming --------------------------------------------------------------


def test_container_name_uses_the_serial_slug() -> None:
    assert container_name(_drive()) == "arm-ripper-aaaabbbb000e-jkmnpq"


def test_container_name_falls_back_to_the_drive_id_suffix() -> None:
    assert container_name(_drive(serial=None)) == "arm-ripper-" + "drv_01JABCDEFGHJKMNPQ"[-12:].lower()


def test_container_name_falls_back_to_the_drive_id_suffix_for_an_empty_serial() -> None:
    """An empty-string serial sanitises to "" (not None), so the `or`
    fallback in `container_name` must trigger on the sanitised-empty case
    too, not just serial is None."""
    assert container_name(_drive(serial="")) == "arm-ripper-" + "drv_01JABCDEFGHJKMNPQ"[-12:].lower()


def test_container_name_sanitises_hostname_unsafe_characters() -> None:
    assert container_name(_drive(serial="S/N 12_3.")) == "arm-ripper-s-n-12-3-jkmnpq"


# --- spec ------------------------------------------------------------------


def test_container_names_differ_for_two_drives_sharing_a_serial() -> None:
    """A USB bridge and a SATA drive can report the same short serial;
    their containers (and hostnames) must not collide."""
    a = _drive(serial="0123456789")
    b = _drive(serial="0123456789")
    b.id = "drv_01JZYXWVUTSRQPNMK"
    assert container_name(a) != container_name(b)
    assert container_name(a).startswith("arm-ripper-0123456789-")


def test_container_spec_matches_spec_section_3() -> None:
    spec = container_spec(_settings(PUID="1001", PGID="1000", CDROM_GID="24"), _drive())
    assert spec["image"] == "arm-ripper:test"
    assert spec["name"] == spec["hostname"] == "arm-ripper-aaaabbbb000e-jkmnpq"
    assert spec["labels"] == {
        DOCKER_LABEL_KEY: "drv_01JABCDEFGHJKMNPQ",
        SPEC_HASH_LABEL_KEY: spec["labels"][SPEC_HASH_LABEL_KEY],
    }
    assert len(spec["labels"][SPEC_HASH_LABEL_KEY]) == 64
    assert spec["device_cgroup_rules"] == ["b 11:* rmw", "c 21:* rmw"]
    assert spec["restart_policy"] == {"Name": "unless-stopped"}
    assert spec["log_config"] == {"type": "json-file", "config": {"max-size": "10m", "max-file": "3"}}
    assert spec["network"] == "armv3_default"
    assert spec["detach"] is True
    assert "auto_remove" not in spec and "devices" not in spec and "privileged" not in spec
    env = spec["environment"]
    assert env["ARM_DRIVE_ID"] == "drv_01JABCDEFGHJKMNPQ"
    assert env["ARM_DRIVE_BY_ID"] == "usb-PIONEER_BD-RW_BDR-S12JX_AAAABBBB000E-0:0"
    assert env["ARM_DRIVE_DEV"] == "/dev/sr0"
    assert env["ARM_BACKEND_URL"] == "https://arm-backend:8443"
    assert env["ARM_SERVICE_TOKEN"] == "tok-service"
    assert env["ARM_LOG_LEVEL"] == "debug"
    assert env["ARM_HOST_DISK_ROOT"] == "/host-disk"
    assert (env["PUID"], env["PGID"], env["CDROM_GID"]) == ("1001", "1000", "24")
    assert spec["volumes"] == {
        "/host/raw": {"bind": "/raw", "mode": "rw"},
        "/host/logs": {"bind": "/logs", "mode": "rw"},
        "/host/certs/arm-ca.crt": {"bind": "/etc/ssl/arm/arm-ca.crt", "mode": "ro"},
        "/dev/disk": {"bind": "/host-disk", "mode": "ro"},
        "armv3_arm-makemkv": {"bind": "/home/arm/.MakeMKV", "mode": "rw"},
    }


def test_container_spec_omits_by_id_and_ids_when_unset() -> None:
    env = container_spec(_settings(), _drive(by_id_name=None))["environment"]
    assert "ARM_DRIVE_BY_ID" not in env
    assert "PUID" not in env and "PGID" not in env and "CDROM_GID" not in env


def test_container_spec_forwards_ripper_tunables_under_their_ripper_names() -> None:
    settings = _settings(
        ARM_RIPPER_POLL_INTERVAL_SECONDS="1.5",
        ARM_RIPPER_MIN_LENGTH_SECONDS="300",
        ARM_RIPPER_MAKEMKV_KEYCHECK_INTERVAL_SECONDS="3600",
        ARM_RIPPER_NOT_READY_REARM_POLLS="5",
        ARM_RIPPER_PROBE_TIMEOUT_SECONDS="900",
        ARM_RIPPER_OPTICAL_SR_MAX="15",
        ARM_RIPPER_OPTICAL_SG_MAX="31",
    )
    env = container_spec(settings, _drive())["environment"]
    assert env["POLL_INTERVAL_SECONDS"] == "1.5"
    assert env["ARM_MIN_LENGTH_SECONDS"] == "300"
    assert env["MAKEMKV_KEYCHECK_INTERVAL_SECONDS"] == "3600"
    assert env["ARM_NOT_READY_REARM_POLLS"] == "5"
    assert env["ARM_PROBE_TIMEOUT_SECONDS"] == "900"
    assert env["ARM_OPTICAL_SR_MAX"] == "15"
    assert env["ARM_OPTICAL_SG_MAX"] == "31"


def test_container_spec_omits_unset_tunables() -> None:
    env = container_spec(_settings(), _drive())["environment"]
    assert "POLL_INTERVAL_SECONDS" not in env and "ARM_OPTICAL_SR_MAX" not in env


def test_container_spec_prefers_the_local_ripper_certs_path() -> None:
    volumes = container_spec(_settings(ARM_RIPPER_CERTS_PATH="/local/certs"), _drive())["volumes"]
    assert "/local/certs/arm-ca.crt" in volumes and "/host/certs/arm-ca.crt" not in volumes


# --- virtual (ISO) spec ------------------------------------------------------


def _iso_drive(**overrides: Any) -> Drive:
    base: dict[str, Any] = {
        "kind": DriveKind.VIRTUAL,
        "source_kind": DriveSourceKind.ISO,
        "source_path": "Movies/Blade Runner.iso",
        "device_path": "/source/Blade Runner.iso",
        "serial": None,
        "by_id_name": None,
    }
    base.update(overrides)
    return _drive(**base)


def test_virtual_container_spec_mounts_an_iso_whose_name_has_a_colon() -> None:
    """A colon in the file name must not reach a `host:container:mode`
    volume string; the ISO is a Mount with separate source and target."""
    d = _iso_drive(source_path="A: B.iso", device_path="/source/A: B.iso")
    spec = container_spec(_settings(ARM_HOST_ISO_LIBRARY_PATH="/lib"), d)
    assert not any(":" in host for host in spec["volumes"])
    assert [(mt["Source"], mt["Target"]) for mt in spec["mounts"]] == [("/lib/A: B.iso", "/source/A: B.iso")]


def test_virtual_container_name_uses_the_iso_prefix() -> None:
    assert container_name(_iso_drive()) == "arm-ripper-iso-" + "drv_01JABCDEFGHJKMNPQ"[-12:].lower()


def test_virtual_container_spec_mounts_only_the_iso() -> None:
    settings = _settings(ARM_HOST_ISO_LIBRARY_PATH="/mnt/nas/iso", PUID="1001", PGID="1000", CDROM_GID="24")
    d = _iso_drive(by_id_name="should-not-leak")
    spec = container_spec(settings, d)
    assert spec["mounts"] == [
        {
            "Target": "/source/Blade Runner.iso",
            "Source": "/mnt/nas/iso/Movies/Blade Runner.iso",
            "Type": "bind",
            "ReadOnly": True,
        }
    ]
    assert "/dev/disk" not in spec["volumes"]
    assert spec["volumes"]["/host/raw"] == {"bind": "/raw", "mode": "rw"}
    assert spec["volumes"]["/host/logs"] == {"bind": "/logs", "mode": "rw"}
    assert spec["volumes"]["/host/certs/arm-ca.crt"] == {"bind": "/etc/ssl/arm/arm-ca.crt", "mode": "ro"}
    assert spec["volumes"][MAKEMKV_VOLUME] == {"bind": "/home/arm/.MakeMKV", "mode": "rw"}
    assert "device_cgroup_rules" not in spec
    assert spec["restart_policy"] == {"Name": "no"}
    assert spec["log_config"]["type"] == "json-file"  # inherited from the optical spec
    env = spec["environment"]
    assert env["ARM_SOURCE_PATH"] == "/source/Blade Runner.iso" and "ARM_SOURCE_KIND" not in env
    assert "ARM_DRIVE_DEV" not in env and "ARM_DRIVE_BY_ID" not in env and "CDROM_GID" not in env
    assert "ARM_HOST_DISK_ROOT" not in env and "ARM_SOURCE_SESSION_ID" not in env
    assert env["ARM_DRIVE_ID"] == d.id and env["ARM_SERVICE_TOKEN"] == "tok-service"
    assert (env["PUID"], env["PGID"]) == ("1001", "1000")
    assert spec["labels"] == {
        "arm.drive_id": d.id,
        "arm.virtual": "1",
        SPEC_HASH_LABEL_KEY: spec["labels"][SPEC_HASH_LABEL_KEY],
    }
    assert spec["name"].startswith("arm-ripper-iso-") and spec["hostname"] == spec["name"]
    assert spec["image"] == "arm-ripper:test" and spec["network"] == "armv3_default" and spec["detach"] is True


def test_virtual_container_spec_carries_session() -> None:
    settings = _settings(ARM_HOST_ISO_LIBRARY_PATH="/mnt/nas/iso")
    env = container_spec(settings, _iso_drive(rip_params_json={"session_id": "ses_01ABC"}))["environment"]
    assert env["ARM_SOURCE_SESSION_ID"] == "ses_01ABC"


def test_host_paths_set_accepts_a_ripper_certs_path_alone() -> None:
    assert _manager(ARM_HOST_CERTS_PATH="", ARM_RIPPER_CERTS_PATH="/local/certs")[0].host_paths_set() is True


def test_host_paths_set_needs_raw_logs_and_certs_only() -> None:
    assert _manager()[0].host_paths_set() is True
    assert _manager(ARM_HOST_MEDIA_PATH="")[0].host_paths_set() is True
    assert _manager(ARM_HOST_RAW_PATH="")[0].host_paths_set() is False


# --- ensure_running ----------------------------------------------------------


def test_ensure_running_creates_when_no_container_carries_the_label() -> None:
    m, client = _manager()
    client.containers.run.return_value = _container("drv_01JABCDEFGHJKMNPQ", name="arm-ripper-aaaabbbb000e-jkmnpq")
    assert m.ensure_running(_drive()) == "arm-ripper-aaaabbbb000e-jkmnpq"
    client.containers.list.assert_called_once_with(
        all=True, filters={"label": f"{DOCKER_LABEL_KEY}=drv_01JABCDEFGHJKMNPQ"}
    )
    kwargs = client.containers.run.call_args.kwargs
    assert kwargs["name"] == "arm-ripper-aaaabbbb000e-jkmnpq" and kwargs["restart_policy"] == {"Name": "unless-stopped"}


def test_ensure_running_adopts_a_running_container_without_creating() -> None:
    m, client = _manager()
    client.containers.list.return_value = [_container("drv_01JABCDEFGHJKMNPQ", name="arm-ripper-old")]
    assert m.ensure_running(_drive()) == "arm-ripper-old"
    client.containers.run.assert_not_called()


def test_ensure_running_starts_an_exited_container() -> None:
    m, client = _manager()
    exited = _container("drv_01JABCDEFGHJKMNPQ", status="exited")
    client.containers.list.return_value = [exited]
    m.ensure_running(_drive())
    exited.start.assert_called_once()
    client.containers.run.assert_not_called()


def test_ensure_running_wraps_docker_errors() -> None:
    m, client = _manager()
    client.containers.run.side_effect = docker.errors.ImageNotFound("no such image: arm-ripper:test")
    with pytest.raises(RipperManagerError) as ei:
        m.ensure_running(_drive())
    assert "ImageNotFound" in str(ei.value) and "arm-ripper:test" in str(ei.value)


def test_ensure_running_wraps_transport_errors_too() -> None:
    m, client = _manager()
    client.containers.list.side_effect = ConnectionError("socket gone")
    with pytest.raises(RipperManagerError, match="socket gone"):
        m.ensure_running(_drive())


def test_ensure_running_adopts_on_a_409_name_conflict_from_a_concurrent_creator() -> None:
    """A concurrent creator can win the create race between our
    `_labelled` lookup and `containers.run` — docker answers 409 for the
    name collision. Re-list and adopt the winner's container instead of
    failing the whole call."""
    m, client = _manager()
    winner = _container("drv_01JABCDEFGHJKMNPQ", status="running", name="arm-ripper-aaaabbbb000e-jkmnpq")
    conflict = docker.errors.APIError("Conflict", response=MagicMock(status_code=409))
    client.containers.run.side_effect = conflict
    client.containers.list.side_effect = [[], [winner]]
    assert m.ensure_running(_drive()) == "arm-ripper-aaaabbbb000e-jkmnpq"
    assert client.containers.list.call_count == 2


def test_ensure_running_reraises_a_409_when_no_container_shows_up() -> None:
    """If the re-list after a 409 finds nothing, it wasn't a name-conflict
    adopt after all — the original error must propagate."""
    m, client = _manager()
    conflict = docker.errors.APIError("Conflict", response=MagicMock(status_code=409))
    client.containers.run.side_effect = conflict
    client.containers.list.side_effect = [[], []]
    with pytest.raises(RipperManagerError, match="409"):
        m.ensure_running(_drive())


def test_ensure_running_does_not_treat_a_non_409_api_error_as_adopt() -> None:
    m, client = _manager()
    client.containers.run.side_effect = docker.errors.APIError("busy", response=MagicMock(status_code=500))
    with pytest.raises(RipperManagerError, match="500"):
        m.ensure_running(_drive())
    assert client.containers.list.call_count == 1  # no re-list attempted


# --- remove ----------------------------------------------------------------


def test_remove_stops_and_removes_every_labelled_container() -> None:
    m, client = _manager()
    a, b = _container("drv_x"), _container("drv_x", status="exited")
    client.containers.list.return_value = [a, b]
    assert m.remove("drv_x") == 2
    client.containers.list.assert_called_once_with(all=True, filters={"label": f"{DOCKER_LABEL_KEY}=drv_x"})
    a.stop.assert_called_once()
    a.remove.assert_called_once()
    b.remove.assert_called_once()


def test_remove_returns_zero_when_nothing_matches() -> None:
    m, _ = _manager()
    assert m.remove("drv_none") == 0


def test_remove_wraps_docker_errors() -> None:
    m, client = _manager()
    c = _container("drv_x")
    c.remove.side_effect = docker.errors.APIError("in use")
    client.containers.list.return_value = [c]
    with pytest.raises(RipperManagerError, match="in use"):
        m.remove("drv_x")


# --- reconcile ---------------------------------------------------------------


def test_reconcile_creates_adopts_restarts_and_removes_orphans() -> None:
    m, client = _manager()
    drives = [_drive("drv_running"), _drive("drv_exited"), _drive("drv_new", serial="NEW1")]
    running = _current(m, _container("drv_running"), drives[0])
    exited = _current(m, _container("drv_exited", status="exited"), drives[1])
    orphan = _container("drv_orphan")
    client.containers.list.return_value = [running, exited, orphan]
    client.containers.run.return_value = _container("drv_new", name="arm-ripper-new")
    summary = m.reconcile(drives)
    assert summary == ReconcileSummary(
        created=["drv_new"],
        adopted={"drv_running": _STARTED_AT},
        restarted=["drv_exited"],
        orphans_removed=["drv_orphan"],
        failed={},
    )
    client.containers.list.assert_called_once_with(all=True, filters={"label": DOCKER_LABEL_KEY})
    exited.start.assert_called_once()
    orphan.stop.assert_called_once()
    orphan.remove.assert_called_once()
    running.start.assert_not_called()


def test_reconcile_records_per_drive_failures_and_continues() -> None:
    m, client = _manager()
    orphan = _container("drv_orphan")
    orphan.remove.side_effect = docker.errors.APIError("busy")
    client.containers.list.return_value = [orphan]
    client.containers.run.side_effect = [docker.errors.ImageNotFound("nope"), _container("drv_b", name="b")]
    summary = m.reconcile([_drive("drv_a", serial="A"), _drive("drv_b", serial="B")])
    assert summary.created == ["drv_b"]
    assert set(summary.failed) == {"drv_orphan", "drv_a"}
    assert "nope" in summary.failed["drv_a"] and "busy" in summary.failed["drv_orphan"]


def test_reconcile_raises_when_the_daemon_cannot_be_listed() -> None:
    m, client = _manager()
    client.containers.list.side_effect = docker.errors.DockerException("no socket")
    with pytest.raises(RipperManagerError, match="no socket"):
        m.reconcile([])


def _with_image(c: MagicMock, image_id: str) -> MagicMock:
    c.image.id = image_id
    return c


def test_reconcile_recreates_an_idle_container_on_a_stale_image() -> None:
    m, client = _manager()
    client.images.get.return_value.id = "sha256:new"
    stale = _with_image(_container("drv_a"), "sha256:old")
    client.containers.list.return_value = [stale]
    client.containers.run.return_value = _container("drv_a", name="arm-ripper-a")
    summary = m.reconcile([_drive("drv_a", serial="A")])
    assert summary.recreated == ["drv_a"] and summary.adopted == {} and summary.failed == {}
    stale.stop.assert_called_once()
    stale.remove.assert_called_once()
    client.containers.run.assert_called_once()


def test_reconcile_records_a_failure_when_recreating_a_stale_container_fails() -> None:
    m, client = _manager()
    client.images.get.return_value.id = "sha256:new"
    stale = _with_image(_container("drv_a"), "sha256:old")
    client.containers.list.return_value = [stale]
    client.containers.run.side_effect = docker.errors.ImageNotFound("nope")
    summary = m.reconcile([_drive("drv_a", serial="A")])
    assert summary.recreated == [] and summary.adopted == {}
    assert "nope" in summary.failed["drv_a"]
    stale.stop.assert_called_once()
    stale.remove.assert_called_once()


def test_reconcile_adopts_the_winner_of_a_name_race_with_no_known_start_time() -> None:
    """A drive with no container at list time whose create loses a 409 race
    is adopted from the re-list; its start time is unknown (None)."""
    m, client = _manager()
    winner = _container("drv_a")
    conflict = docker.errors.APIError("Conflict", response=MagicMock(status_code=409))
    client.containers.list.side_effect = [[], [winner]]
    client.containers.run.side_effect = conflict
    summary = m.reconcile([_drive("drv_a", serial="A")])
    assert summary.adopted == {"drv_a": None}


def test_container_started_at_parses_dockers_nanosecond_utc_timestamp() -> None:
    assert container_started_at(_container("drv_a")) == _STARTED_AT


def test_container_started_at_is_none_without_a_container() -> None:
    assert container_started_at(None) is None


@pytest.mark.parametrize("attrs", [{}, {"State": None}, {"State": {}}, {"State": {"StartedAt": "not a time"}}])
def test_container_started_at_is_none_when_docker_does_not_say(attrs: dict[str, Any]) -> None:
    c = _container("drv_a")
    c.attrs = attrs
    assert container_started_at(c) is None


def test_reconcile_adopts_a_stale_image_while_the_drive_is_ripping(caplog) -> None:
    m, client = _manager()
    client.images.get.return_value.id = "sha256:new"
    stale = _with_image(_container("drv_a"), "sha256:old")
    client.containers.list.return_value = [stale]
    with caplog.at_level(logging.INFO, logger="arm_backend.ripper_manager"):
        summary = m.reconcile([_drive("drv_a", serial="A")], busy=frozenset({"drv_a"}))
    assert summary.adopted == {"drv_a": _STARTED_AT} and summary.recreated == []
    stale.remove.assert_not_called()
    assert "stale image" in caplog.text and "drv_a" in caplog.text


def test_reconcile_keeps_a_current_image() -> None:
    m, client = _manager()
    client.images.get.return_value.id = "sha256:same"
    running = _current(m, _with_image(_container("drv_a"), "sha256:same"), _drive("drv_a", serial="A"))
    client.containers.list.return_value = [running]
    summary = m.reconcile([_drive("drv_a", serial="A")])
    assert summary.adopted == {"drv_a": _STARTED_AT} and summary.recreated == []
    client.containers.run.assert_not_called()


def test_reconcile_does_not_recreate_when_the_image_lookup_fails(caplog) -> None:
    m, client = _manager()
    client.images.get.side_effect = docker.errors.ImageNotFound("gone")
    running = _current(m, _with_image(_container("drv_a"), "sha256:old"), _drive("drv_a", serial="A"))
    client.containers.list.return_value = [running]
    with caplog.at_level(logging.WARNING, logger="arm_backend.ripper_manager"):
        summary = m.reconcile([_drive("drv_a", serial="A")])
    assert summary.adopted == {"drv_a": _STARTED_AT}
    assert "cannot compare image" in caplog.text


def test_spec_hash_is_stable_and_tracks_settings() -> None:
    d = _drive()
    first = container_spec(_settings(), d)["labels"][SPEC_HASH_LABEL_KEY]
    assert container_spec(_settings(), d)["labels"][SPEC_HASH_LABEL_KEY] == first
    assert container_spec(_settings(ARM_RIPPER_OPTICAL_SG_MAX="31"), d)["labels"][SPEC_HASH_LABEL_KEY] != first


def test_reconcile_recreates_an_idle_container_whose_spec_drifted(caplog) -> None:
    """A changed ARM_RIPPER_* tunable reaches an existing idle ripper."""
    old, _ = _manager()
    m, client = _manager(ARM_RIPPER_OPTICAL_SG_MAX="31")
    d = _drive("drv_a", serial="A")
    drifted = _current(old, _container("drv_a"), d)
    client.containers.list.return_value = [drifted]
    client.containers.run.return_value = _container("drv_a", name="arm-ripper-a")
    with caplog.at_level(logging.INFO, logger="arm_backend.ripper_manager"):
        summary = m.reconcile([d])
    assert summary.recreated == ["drv_a"] and summary.adopted == {}
    drifted.remove.assert_called_once()
    assert client.containers.run.call_args.kwargs["environment"]["ARM_OPTICAL_SG_MAX"] == "31"
    assert "differs from the current settings" in caplog.text


def test_reconcile_recreates_an_idle_container_without_a_spec_hash_label() -> None:
    """A ripper created before the label existed is recreated once, when idle."""
    m, client = _manager()
    unlabelled = _container("drv_a")
    client.containers.list.return_value = [unlabelled]
    client.containers.run.return_value = _container("drv_a", name="arm-ripper-a")
    summary = m.reconcile([_drive("drv_a", serial="A")])
    assert summary.recreated == ["drv_a"]
    unlabelled.remove.assert_called_once()


def test_reconcile_adopts_a_drifted_spec_while_the_drive_is_ripping(caplog) -> None:
    m, client = _manager()
    drifted = _container("drv_a")
    client.containers.list.return_value = [drifted]
    with caplog.at_level(logging.INFO, logger="arm_backend.ripper_manager"):
        summary = m.reconcile([_drive("drv_a", serial="A")], busy=frozenset({"drv_a"}))
    assert summary.adopted == {"drv_a": _STARTED_AT} and summary.recreated == []
    drifted.remove.assert_not_called()
    assert "differs from the current settings" in caplog.text and "ripping" in caplog.text


# --- probe -----------------------------------------------------------------


def test_probe_checks_the_ripper_image() -> None:
    m, client = _manager()
    client.images.get.side_effect = docker.errors.ImageNotFound("x")
    assert m.probe() == (False, "image arm-ripper:test not present on docker host")


# --- container_statuses -----------------------------------------------------


def test_container_statuses_unreachable_probe_returns_all_unknown_without_listing() -> None:
    """probe() saying docker is unreachable must short-circuit before any
    container listing — _labelled is never called."""
    m, client = _manager()
    client.images.get.side_effect = docker.errors.ImageNotFound("x")  # probe() -> (False, ...)
    assert m.container_statuses(["drv_a", "drv_b"]) == {
        "drv_a": ("unknown", None),
        "drv_b": ("unknown", None),
    }
    client.containers.list.assert_not_called()


def test_container_statuses_listing_raises_returns_all_unknown() -> None:
    m, client = _manager()
    client.containers.list.side_effect = docker.errors.DockerException("socket gone")
    assert m.container_statuses(["drv_a", "drv_b"]) == {
        "drv_a": ("unknown", None),
        "drv_b": ("unknown", None),
    }


def test_container_statuses_maps_by_label_from_one_listing() -> None:
    m, client = _manager()
    client.images.get.return_value.id = "sha256:same"
    client.containers.list.return_value = [
        _container("drv_a"),
        _container("drv_b", status="exited"),
        _with_image(_container("drv_c"), "sha256:old"),
    ]
    assert m.container_statuses(["drv_a", "drv_b", "drv_c", "drv_missing"]) == {
        "drv_a": ("running", True),
        "drv_b": ("exited", True),
        "drv_c": ("running", False),
        "drv_missing": ("missing", None),
    }
    client.containers.list.assert_called_once_with(all=True, filters={"label": DOCKER_LABEL_KEY})


def test_container_statuses_missing_when_no_container_carries_the_label() -> None:
    m, client = _manager()
    client.containers.list.return_value = []
    assert m.container_statuses(["drv_none"]) == {"drv_none": ("missing", None)}


def test_reconcile_records_a_drift_check_failure_per_drive(monkeypatch) -> None:
    """A container_spec that raises for one drive lands in summary.failed;
    the other drives are still reconciled."""
    m, client = _manager()
    bad, good = _drive("drv_bad", serial="B"), _drive("drv_good", serial="G")
    client.containers.list.return_value = [_container("drv_bad"), _container("drv_good")]
    client.containers.run.return_value = _container("drv_good", name="arm-ripper-g")
    real_spec = container_spec

    def spec(settings, drive):
        if drive.id == "drv_bad":
            raise RuntimeError("no host path for drive")
        return real_spec(settings, drive)

    monkeypatch.setattr(ripper_manager_mod, "container_spec", spec)
    summary = m.reconcile([bad, good])
    assert "no host path" in summary.failed["drv_bad"]
    assert summary.recreated == ["drv_good"]


def test_spec_hash_covers_the_makemkv_volume() -> None:
    spec = container_spec(_settings(), _drive())
    without = {**spec, "volumes": {k: v for k, v in spec["volumes"].items() if k != MAKEMKV_VOLUME}}
    assert _spec_hash(without) != spec["labels"][SPEC_HASH_LABEL_KEY]
