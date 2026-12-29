import asyncio
from collections.abc import Callable, Collection, Mapping
from pathlib import Path

from arm_common import DiscType
from arm_common.enums import TrackKind
from arm_common.rip_route import RipRoute, effective_disc_type, rip_route
from arm_common.schemas import TrackView

from arm_ripper.makemkv_minlength import DEFAULT_MIN_TITLE_LENGTH_SECONDS
from arm_ripper.rip.abcde_output import expected_wav_bytes
from arm_ripper.rip.abcde_rip import rip_cd
from arm_ripper.rip.data_rip import rip_data
from arm_ripper.rip.makemkv_backup import rip_backup
from arm_ripper.rip.optical_rip import rip_optical
from arm_ripper.rip.options import RipOptions
from arm_ripper.rip.result import RipResult
from arm_ripper.rip.title_cancel import TitleCancels
from arm_ripper.rip.track_callbacks import (
    OnTrackDone,
    OnTrackProgress,
    OnTrackStart,
    cd_byte_progress,
    track_byte_progress,
)


# What `rip_tool` returns for a disc `rip_all` cannot rip.
NO_RIP_TOOL = "none"

# The tool each route runs; `rip_all` and `rip_tool` both read the route from `_route_of`.
_TOOL_BY_ROUTE: dict[RipRoute, str] = {
    RipRoute.BACKUP: "makemkv",
    RipRoute.OPTICAL: "makemkv",
    RipRoute.CD: "abcde",
    RipRoute.DATA: "dd",
    RipRoute.NONE: NO_RIP_TOOL,
}


def _kinds(tracks: list[TrackView]) -> list[TrackKind]:
    return [t.kind for t in tracks]


def _route_of(disc_type: DiscType, tracks: list[TrackView]) -> RipRoute:
    return rip_route(disc_type, _kinds(tracks))


async def rip_all(
    disc_type: DiscType,
    device_path: str,
    tracks: list[TrackView],
    output_dir: Path,
    on_track_start: OnTrackStart,
    on_track_done: OnTrackDone,
    title_numbers: Mapping[str, int],
    on_track_progress: OnTrackProgress | None = None,
    min_length_seconds: int = DEFAULT_MIN_TITLE_LENGTH_SECONDS,
    stop: asyncio.Event | None = None,
    skip_track_ids: Collection[str] = (),
    drive_lost: Callable[[], bool] | None = None,
    options: RipOptions = RipOptions(),
    cancels: TitleCancels | None = None,
) -> None:
    """Rip every track in `tracks` and invoke the lifecycle callbacks.

    `title_numbers` is the backend's `source_ref` -> MakeMKV title number answer (rip-start's).

    DVD / BD only: `stop` kills makemkvcon when set (the drive dropped off the
    bus), and `skip_track_ids` names tracks an earlier pass already settled.
    `drive_lost` is asked as each title finishes: makemkvcon moves on from a
    title the drive dropped under before anything else may notice, and that
    title's file is cut short, so it is reported unfinished and `stop` is set.
    A resume passes every track so the `mkv all` output positions still line
    up, and the skipped tracks get no callbacks (their new files are deleted).
    `options.per_title` (the job's rip invocation is per_title) rips only the ticked (not SKIPPED), unsettled
    titles instead, one invocation each. `options.end_on_completion` ends each makemkvcon run once it is complete
    and its files are closed, rather than at its exit. `cancels` holds the titles the operator drops mid-rip; only a
    per-title rip acts on it (see `rip_optical`).

    Per disc_type:
    - DVD / BD: one `makemkvcon mkv ... all` invocation for the whole
      disc; per-title outcomes attributed from the robot stream and
      the produced files. Drive stays open the whole time — no gaps
      where USB autosuspend can drop the device. Selected titles get
      DONE/FAILED based on whether MakeMKV produced their file. Titles
      below `min_length_seconds` are skipped by MakeMKV; if the user
      requested one of those, we report FAILED with a clear reason
      rather than silently ignoring it.
    - Any disc whose tracks are all DISC_BACKUP: one `makemkvcon backup --decrypt` (`rip_backup`) for the first track.
    - CD: mark all tracks IN_PROGRESS and run abcde once for the whole
      disc; each track goes DONE as abcde moves it into place, the WAV
      bytes written are reported as the progress of the track being read, and
      FAILED goes to every track abcde did not produce.
    - DATA: a single dd dump assigned to the first (only) track.
    """
    route = _route_of(disc_type, tracks)
    if route is RipRoute.BACKUP:
        await _rip_disc_backup(device_path, tracks[0], output_dir, on_track_start, on_track_done, on_track_progress)
        return

    if route is RipRoute.OPTICAL:
        await rip_optical(
            device_path=device_path,
            tracks=tracks,
            output_dir=output_dir,
            on_track_start=on_track_start,
            on_track_done=on_track_done,
            on_track_progress=on_track_progress,
            min_length_seconds=min_length_seconds,
            title_numbers=title_numbers,
            stop=stop,
            skip_track_ids=skip_track_ids,
            drive_lost=drive_lost,
            options=options,
            cancels=cancels,
        )
        return

    if route is RipRoute.CD:
        await _rip_audio_cd(device_path, tracks, output_dir, on_track_start, on_track_done, on_track_progress)
        return

    if route is RipRoute.DATA:
        await _rip_data_dump(device_path, tracks, output_dir, on_track_start, on_track_done, on_track_progress)
        return

    await _fail_unsupported(effective_disc_type(disc_type, _kinds(tracks)), tracks, on_track_done)


def rip_tool(disc_type: DiscType, tracks: list[TrackView]) -> str:
    """The tool `rip_all` runs for this disc: `makemkv`, `abcde`, `dd`, or `NO_RIP_TOOL` for a disc it cannot rip."""
    return _TOOL_BY_ROUTE[_route_of(disc_type, tracks)]


async def _rip_disc_backup(
    device_path: str,
    backup: TrackView,
    output_dir: Path,
    on_track_start: OnTrackStart,
    on_track_done: OnTrackDone,
    on_track_progress: OnTrackProgress | None,
) -> None:
    """Back up the whole disc with one decrypting `makemkvcon backup`, reported as the single `backup` track."""
    await on_track_start(backup)

    async def _on_backup_progress(fraction: float) -> None:
        if on_track_progress is not None:
            await on_track_progress(backup, fraction)

    result = await rip_backup(device_path=device_path, output_dir=output_dir, on_progress=_on_backup_progress)
    await on_track_done(backup, result)


async def _rip_audio_cd(
    device_path: str,
    tracks: list[TrackView],
    output_dir: Path,
    on_track_start: OnTrackStart,
    on_track_done: OnTrackDone,
    on_track_progress: OnTrackProgress | None,
) -> None:
    """Rip an audio CD with one abcde run: start every track, then report each one as abcde finishes it, with the WAV
    bytes written so far as the progress of the track being read."""
    for track in tracks:
        await on_track_start(track)
    track_by_index = {t.index: t for t in tracks}
    indexes = [t.index for t in tracks]

    async def _cd_on_track_done(idx: int, result: RipResult) -> None:
        track = track_by_index.get(idx)
        if track is None:
            return
        await on_track_done(track, result)

    results = await rip_cd(
        device_path=device_path,
        output_dir=output_dir,
        track_indexes=indexes,
        on_track_done=_cd_on_track_done,
        on_progress=cd_byte_progress(track_by_index, on_track_progress),
        expected_bytes=expected_wav_bytes([t.expected_duration_seconds for t in tracks]),
    )
    # Defensive: rip_cd's contract is to fire on_track_done for every
    # track index it's given, so this loop is a no-op on the happy
    # path. It only catches a track that fell through (e.g. a code
    # path inside rip_cd that returned without firing the callback)
    # so the row doesn't stay IN_PROGRESS forever.
    for track in tracks:
        if track.index not in results:
            await on_track_done(
                track,
                RipResult(ok=False, error=f"abcde produced no entry for track {track.index}"),
            )


async def _rip_data_dump(
    device_path: str,
    tracks: list[TrackView],
    output_dir: Path,
    on_track_start: OnTrackStart,
    on_track_done: OnTrackDone,
    on_track_progress: OnTrackProgress | None,
) -> None:
    """Copy the whole disc or image with one dd run, reported as the first track with byte-level progress."""
    if not tracks:
        return
    first = tracks[0]
    await on_track_start(first)
    result = await rip_data(
        device_path=device_path,
        output_dir=output_dir,
        on_progress=track_byte_progress(lambda: first, on_track_progress),
    )
    await on_track_done(first, result)


async def _fail_unsupported(rip_as: DiscType, tracks: list[TrackView], on_track_done: OnTrackDone) -> None:
    """Fail every track of a disc type no ripper handles."""
    for track in tracks:
        await on_track_done(
            track,
            RipResult(ok=False, error=f"no rip path for disc_type={rip_as.value}"),
        )
