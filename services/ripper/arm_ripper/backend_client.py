import logging
from typing import Any

import httpx
from pydantic import BaseModel

from arm_common import Drive, DriveMediaStatus, IsoPreparePhase, Job, KeydbState, MakemkvKeyState, MakemkvSdfState
from arm_common.schemas import (
    HeldJobView,
    IdentifyRequest,
    JobCompleteRequest,
    JobView,
    KeydbStatusReport,
    MakemkvKeyStatusReport,
    RegisterRequest,
    RipperConfigView,
    IsoPrepareReport,
    RipperHeartbeatRequest,
    RipStartResponse,
    ScanResult,
    SdfStatusReport,
    TitlesReport,
    TrackUpdateRequest,
    TrackView,
)

logger = logging.getLogger("arm_ripper.backend_client")


class RegisterRefused(RuntimeError):
    """The backend answered register with a non-retriable refusal (404 unknown
    drive, 409 not enrolled / identity mismatch). Carries the backend's detail."""


def _refusal_detail(response: httpx.Response) -> str:
    """The backend's `detail` from a refusal body, or the raw body text when it has none or isn't JSON."""
    try:
        detail = response.json().get("detail", response.text)
    except ValueError:
        detail = response.text
    return str(detail)


class BackendClient:
    def __init__(
        self,
        base_url: str,
        service_token: str,
        hostname: str,
        *,
        drive_id: str,
        timeout: float = 30.0,
    ) -> None:
        self._drive_id = drive_id
        self._client = httpx.AsyncClient(
            base_url=base_url,
            headers={
                "Authorization": f"Bearer {service_token}",
                "X-ARM-Hostname": hostname,
            },
            timeout=timeout,
            verify="/etc/ssl/certs/ca-certificates.crt",
        )

    async def close(self) -> None:
        await self._client.aclose()

    async def register(
        self, *, drive_id: str, hostname: str, device_path: str, ripper_version: str, by_id_name: str | None
    ) -> Drive:
        req = RegisterRequest(
            drive_id=drive_id,
            hostname=hostname,
            device_path=device_path,
            ripper_version=ripper_version,
            by_id_name=by_id_name,
        )
        r = await self._client.post("/api/ripper/register", json=req.model_dump())
        if r.status_code in (404, 409):
            raise RegisterRefused(_refusal_detail(r))
        r.raise_for_status()
        return Drive.model_validate(r.json())

    async def heartbeat(self, *, drive_id: str, media_status: DriveMediaStatus, scanning: bool) -> None:
        req = RipperHeartbeatRequest(drive_id=drive_id, media_status=media_status, scanning=scanning)
        r = await self._client.post("/api/ripper/heartbeat", json=req.model_dump(mode="json"))
        r.raise_for_status()

    async def report_iso_prepare(
        self, *, drive_id: str, phase: IsoPreparePhase, progress_pct: int | None, current_file: str | None
    ) -> None:
        """An ISO ripper's phase before its job exists (`arm_ripper.prepare`)."""
        req = IsoPrepareReport(drive_id=drive_id, phase=phase, progress_pct=progress_pct, current_file=current_file)
        r = await self._client.post("/api/ripper/iso-prepare", json=req.model_dump(mode="json"))
        r.raise_for_status()

    async def update_device_path(self, *, drive_id: str, device_path: str) -> None:
        """Tell the backend which node this drive currently occupies. Called
        by the poll loop when resolution moves (replug under a new srN) so
        the UI never shows a stale node. 404 is tolerated: the endpoint
        ships with the backend half of this feature."""
        r = await self._client.patch(f"/api/ripper/drives/{drive_id}/device-path", json={"device_path": device_path})
        if r.status_code == 404:
            logger.info("device-path endpoint absent (404); node %s not reported", device_path)
            return
        r.raise_for_status()

    async def _get_or_none[M: BaseModel](self, path: str, model: type[M]) -> M | None:
        """GET `path` and parse the body as `model`; None on 404, raising on any other error status."""
        r = await self._client.get(path)
        if r.status_code == 404:
            return None
        r.raise_for_status()
        return model.model_validate(r.json())

    async def get_drive(self, drive_id: str) -> Drive | None:
        """This ripper's Drive row, or None on 404. Used by port-identity
        drives to pick up a refreshed device_path while absent."""
        drive = await self._get_or_none(f"/api/ripper/drives/{drive_id}", Drive)
        if drive is None:
            logger.debug("drive %s not found (404); keeping the configured hint", drive_id)
        return drive

    async def identify(
        self,
        *,
        drive_id: str,
        scan_result: ScanResult,
        pending_session_id: str | None = None,
    ) -> Job:
        req = IdentifyRequest(
            drive_id=drive_id,
            scan_result=scan_result,
            pending_session_id=pending_session_id,
        )
        r = await self._client.post("/api/ripper/identify", json=req.model_dump(mode="json"))
        r.raise_for_status()
        return Job.model_validate(r.json())

    async def get_job(self, job_id: str) -> JobView:
        r = await self._client.get(f"/api/ripper/jobs/{job_id}")
        r.raise_for_status()
        return JobView.model_validate(r.json())

    async def rip_start(self, job_id: str) -> RipStartResponse:
        r = await self._client.post(f"/api/ripper/jobs/{job_id}/rip-start")
        r.raise_for_status()
        return RipStartResponse.model_validate(r.json())

    async def post_titles(self, job_id: str, report: TitlesReport) -> None:
        """MakeMKV's titles (or why it could not read the disc) for a job whose card was posted from the playlist
        structure."""
        r = await self._client.post(f"/api/ripper/jobs/{job_id}/titles", json=report.model_dump(mode="json"))
        r.raise_for_status()

    async def update_track(self, track_id: str, **fields: Any) -> TrackView:
        req = TrackUpdateRequest(**fields)
        r = await self._client.patch(
            f"/api/ripper/tracks/{track_id}",
            json=req.model_dump(mode="json", exclude_none=True),
        )
        r.raise_for_status()
        return TrackView.model_validate(r.json())

    async def rip_complete(self, job_id: str) -> JobView:
        req = JobCompleteRequest()
        r = await self._client.post(
            f"/api/ripper/jobs/{job_id}/rip-complete",
            json=req.model_dump(mode="json"),
        )
        r.raise_for_status()
        return JobView.model_validate(r.json())

    async def get_in_flight_job(self, drive_id: str) -> JobView | None:
        """Boot-probe lookup. Returns None on 404."""
        return await self._get_or_none(f"/api/ripper/drives/{drive_id}/in-flight-job", JobView)

    async def get_current_job(self, drive_id: str) -> JobView | None:
        """The drive's current non-terminal job (idle re-probe). None on 404."""
        return await self._get_or_none(f"/api/ripper/drives/{drive_id}/current-job", JobView)

    async def get_held_job(self, drive_id: str) -> HeldJobView | None:
        """Boot-probe lookup for a disc held in AWAITING_REVIEW (timed review
        gate). Returns the held job + its paused flag, or None on 404."""
        return await self._get_or_none(f"/api/ripper/drives/{drive_id}/held-job", HeldJobView)

    async def recovery_abandon(self, job_id: str) -> JobView:
        """Abandon a counting-down held job on reboot recovery."""
        r = await self._client.post(f"/api/ripper/jobs/{job_id}/recovery-abandon")
        r.raise_for_status()
        return JobView.model_validate(r.json())

    async def disc_removed(self, job_id: str) -> JobView:
        """Report that the disc left the drive while this job waited to rip."""
        r = await self._client.post(f"/api/ripper/jobs/{job_id}/disc-removed")
        r.raise_for_status()
        return JobView.model_validate(r.json())

    async def get_ripper_config(self) -> RipperConfigView:
        """Tiny config snapshot polled before each disc-insert pipeline.

        On any HTTP error, callers should fail-open (treat as `auto_rip=True`)
        — a flapping backend should not silently disable ripping.
        """
        # drive_id lets the backend apply this drive's own auto-rip override
        # (Drive.drive_mode) over the global default.
        r = await self._client.get("/api/ripper/config", params={"drive_id": self._drive_id})
        r.raise_for_status()
        return RipperConfigView.model_validate(r.json())

    async def resume(self, job_id: str) -> RipStartResponse:
        """Per-job crash-recovery reset. Same response shape as
        rip-start so the ripper's existing flow continues unchanged.
        """
        r = await self._client.post(f"/api/ripper/jobs/{job_id}/resume")
        r.raise_for_status()
        return RipStartResponse.model_validate(r.json())

    async def report_makemkv_key_status(self, *, state: MakemkvKeyState, detail: str | None = None) -> None:
        req = MakemkvKeyStatusReport(state=state, detail=detail, drive_id=self._drive_id)
        r = await self._client.post("/api/ripper/makemkv-key-status", json=req.model_dump(mode="json"))
        r.raise_for_status()

    async def report_keydb_status(
        self, *, state: KeydbState, vuk_count: int | None = None, age_days: int | None = None
    ) -> None:
        req = KeydbStatusReport(state=state, vuk_count=vuk_count, age_days=age_days)
        r = await self._client.post("/api/ripper/keydb-status", json=req.model_dump(mode="json"))
        r.raise_for_status()

    async def report_sdf_status(self, *, state: MakemkvSdfState, age_days: int | None = None) -> None:
        req = SdfStatusReport(state=state, age_days=age_days)
        r = await self._client.post("/api/ripper/sdf-status", json=req.model_dump(mode="json"))
        r.raise_for_status()
