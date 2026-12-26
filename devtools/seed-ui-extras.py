"""The part of the dev fixture that needs the app's own models: TV discs, transcodes,
parked sessions, notifications, drive states, a GPU and sample media files.

Run by devtools/seed-test-data.sh inside arm-backend, after its SQL has inserted the
base jobs (found here by title). Not meant to be run on its own.

The live backend works on these tables, so the rows are shaped to stay as seeded:
  - an in_progress transcode task has no heartbeat, so the stale-claim sweep never matches it
  - a queued transcode task waits on a `copying` stage, so no transcoder is spawned for it
  - events carry `notified_at`, so no notification is sent for them
  - the seed GPU is disabled, so no real transcode is placed on it
A backend restart runs its recovery sweeps over them; re-run the seed script afterwards.
In-progress seed tasks count against the Settings concurrency limits while they exist.
"""

from __future__ import annotations

import asyncio
import json
import os
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sqlmodel import col, select

from arm_backend.config import settings
from arm_backend.db import SessionLocal
from arm_backend.notification_format import format_event
from arm_common import Drive, Event, Gpu, Job, Session, SessionApplication, Track, TrackStage, TranscodeTask
from arm_common.enums import (
    DiscType,
    DriveIdentityKind,
    DriveKind,
    DriveLifecycle,
    DriveMediaStatus,
    DriveMode,
    DriveSourceKind,
    DriveStatus,
    GpuVendor,
    JobStatus,
    MediaType,
    ParkedReason,
    SessionApplicationStatus,
    StageStatus,
    TitleClass,
    TrackKind,
    TrackRole,
    TrackStatus,
    TranscodePool,
    TranscodeTaskStatus,
)
from arm_common.models import NotificationChannel, NotificationDispatchLog, NotificationInbox

NOW = datetime.now(UTC)
SEED = {"seed": True}
EPISODE_SOURCE = "placement:episode_runtime:tvmaze"
FIREFLY_IDS = {"imdb": "tt0303461"}
# (episode, name, seconds) of the first two Firefly discs, in aired order.
DISC_1 = [(1, "The Train Job", 2520), (2, "Bushwhacked", 2530), (3, "Shindig", 2515), (4, "Safe", 2525)]
DISC_2 = [(5, "Our Mrs. Reynolds", 2520), (6, "Jaynestown", 2535), (7, "Out of Gas", 2510), (8, "Ariel", 2530)]
DISC_3 = [(9, "War Stories", 2520), (10, "Trash", 2525), (11, "The Message", 2530)]
Episodes = list[tuple[int, str, int]]


def ago(minutes: float) -> datetime:
    return NOW - timedelta(minutes=minutes)


# --- drives -------------------------------------------------------------------


def seed_drives() -> list[Drive]:
    """One drive per lifecycle, status and media state the base drives do not show."""

    def drive(number: int, **fields: Any) -> Drive:
        base: dict[str, Any] = {
            "hostname": f"seed-host-{number}",
            "device_path": f"/dev/sr-seed{number}",
            "display_name": f"Test Drive {number} (seed)",
            "status": DriveStatus.ONLINE,
            "last_seen_at": NOW,
            "media_status_at": NOW,
            "identity_kind": DriveIdentityKind.BY_ID,
            "by_id_name": f"usb-SEED_DRIVE_{number}-0:0",
            "serial": f"SEED000{number}",
            "vendor": "HL-DT-ST",
            "model": "BD-RE BU40N",
        }
        return Drive(**(base | fields))

    return [
        drive(
            4, status=DriveStatus.OFFLINE, present=False, media_status=DriveMediaStatus.DETACHED, last_seen_at=ago(600)
        ),
        drive(
            5,
            status=DriveStatus.ERROR,
            media_status=DriveMediaStatus.UNAVAILABLE,
            last_error="cannot open /dev/sr-seed5: permission denied",
        ),
        drive(6, drive_mode=DriveMode.MANUAL, media_status=DriveMediaStatus.TRAY_OPEN, by_id_name="ata-SEED_DRIVE_6"),
        drive(7, lifecycle=DriveLifecycle.DETECTED, media_status=None),
        drive(
            8,
            lifecycle=DriveLifecycle.IGNORED,
            media_status=None,
            identity_kind=DriveIdentityKind.PORT,
            by_id_name=None,
            serial=None,
            sysfs_port="seed/port/8",
        ),
        drive(
            9,
            kind=DriveKind.VIRTUAL,
            lifecycle=DriveLifecycle.RETIRED,
            source_kind=DriveSourceKind.ISO,
            source_path="/ingress/The_Glass_Orchard_(2011)_[1080p].iso",
            media_status=None,
            identity_kind=None,
            by_id_name=None,
            serial=None,
            vendor=None,
            model=None,
        ),
    ]


# --- jobs ---------------------------------------------------------------------


def job(
    title: str | None, status: JobStatus, disc: DiscType, media: MediaType | None, age: float, **fields: Any
) -> Job:
    """A seed job created `age` minutes ago, its rip times set when its status is past the rip."""
    metadata = SEED | fields.pop("metadata", {})
    if status in (JobStatus.RIPPED, JobStatus.RIPPED_PARTIAL):
        fields = {"started_at": ago(age), "ripped_at": ago(age / 2)} | fields
    return Job(
        title=title,
        status=status,
        disc_type=disc,
        media_type=media,
        metadata_json=metadata,
        created_at=ago(age),
        **fields,
    )


def video_track(owner: Job, index: int, label: str, seconds: int, **fields: Any) -> Track:
    size = seconds * 700_000
    if fields.get("status") == TrackStatus.DONE:
        fields = {"attempts": 1, "duration_seconds": seconds, "size_bytes": size} | fields
    return Track(
        job_id=owner.id,
        kind=fields.pop("kind", TrackKind.VIDEO_TITLE),
        index=index,
        source_ref=str(index),
        label=label,
        expected_duration_seconds=seconds,
        expected_size_bytes=size,
        **fields,
    )


def episode_claims(episodes: Episodes, disc: int, *, held: bool) -> dict[str, Any]:
    """The stored claims of an episode-runtime match, held as a guess when `held`."""
    source: dict[str, Any] = {
        "status": "ok",
        "round": "scan",
        "run_at": NOW.isoformat(),
        "suggestion": held,
        "margin": 0.04 if held else 0.42,
        "inputs": {"show_id": "180", "season": 1, "disc_number": disc},
        "tracks": {
            str(i): {
                "role": "episode",
                "season": 1,
                "episode": number,
                "episode_name": name,
                "confidence": 0.61 if held else 0.97,
            }
            for i, (number, name, _) in enumerate(episodes)
        },
        "extra": {"coverage": 1.0, "hold_reasons": ["ambiguous", "nominal_runtimes"] if held else []},
    }
    if held:
        source["alternatives"] = [{"season": 0, "matches": 2, "coverage": 0.5}]
    return {"sources": {EPISODE_SOURCE: source}, "unsure": held}


def firefly_metadata(claims: dict[str, Any] | None) -> dict[str, Any]:
    metadata: dict[str, Any] = {
        "identity": {
            "provider": "tvmaze",
            "external_ids": FIREFLY_IDS,
            "overview": "Five hundred years in the future, a renegade crew aboard a small spacecraft tries to survive.",
            "facts": {"genres": ["Science-Fiction", "Western"], "creators": ["Joss Whedon"], "episode_count": 14},
        }
    }
    return metadata | ({"identity_claims": claims} if claims else {})


def firefly_disc(disc: int, status: JobStatus, age: float, claims: dict[str, Any] | None, **fields: Any) -> Job:
    return job(
        "Firefly",
        status,
        DiscType.DVD,
        MediaType.TV,
        age,
        year=2002,
        season=1,
        disc_number=disc,
        disc_total=4,
        metadata=firefly_metadata(claims),
        **fields,
    )


def episode_tracks(owner: Job, episodes: Episodes, status: TrackStatus) -> list[Track]:
    placed = {
        "episode_number": EPISODE_SOURCE,
        "season": EPISODE_SOURCE,
        "episode_name": EPISODE_SOURCE,
        "role": EPISODE_SOURCE,
    }
    return [
        video_track(
            owner,
            i,
            f"Title {i + 1}",
            seconds,
            status=status,
            role=TrackRole.EPISODE,
            season=1,
            episode_number=number,
            episode_name=name,
            identity_provenance=placed,
        )
        for i, (number, name, seconds) in enumerate(episodes)
    ]


def tv_jobs() -> tuple[list[Job], list[Track]]:
    """A Firefly set across the Match Episodes states, plus a TV disc whose show is unknown."""
    ripped = firefly_disc(1, JobStatus.RIPPED, 180, episode_claims(DISC_1, 1, held=False))
    matched = firefly_disc(
        2, JobStatus.AWAITING_REVIEW, 6, episode_claims(DISC_2, 2, held=False), wait_start_time=NOW, manual_pause=True
    )
    guess = firefly_disc(
        3, JobStatus.AWAITING_REVIEW, 5, episode_claims(DISC_3, 3, held=True), wait_start_time=NOW, manual_pause=True
    )
    no_match_claims = {
        "sources": {
            EPISODE_SOURCE: {"status": "miss", "detail": "no season fits these runtimes", "inputs": {"show_id": "180"}}
        }
    }
    no_match = firefly_disc(4, JobStatus.AWAITING_REVIEW, 4, no_match_claims, wait_start_time=NOW, manual_pause=True)
    unknown = job(
        "SEASON_2_DISC_1",
        JobStatus.AWAITING_REVIEW,
        DiscType.DVD,
        MediaType.TV,
        3,
        wait_start_time=NOW,
        manual_pause=True,
    )
    tracks = (
        episode_tracks(ripped, DISC_1, TrackStatus.DONE)
        + episode_tracks(matched, DISC_2, TrackStatus.QUEUED)
        + episode_tracks(guess, DISC_3, TrackStatus.QUEUED)
        + [video_track(no_match, i, f"Title {i + 1}", 2520 + i) for i in range(3)]
        + [video_track(unknown, i, f"Title {i + 1}", 1320 + i) for i in range(4)]
    )
    return [ripped, matched, guess, no_match, unknown], tracks


def other_jobs(matrix: Job) -> tuple[list[Job], list[Track]]:
    """The job statuses, disc types, track kinds, title classes and roles the base jobs do not show."""
    created = job(None, JobStatus.CREATED, DiscType.UNKNOWN, None, 0.5)
    abandoned = job("Abandoned Disc", JobStatus.ABANDONED, DiscType.DVD, MediaType.MOVIE, 2880)
    data = job("PHOTOS_2009", JobStatus.RIPPED, DiscType.DATA, MediaType.DATA, 700)
    backup = job("Backup Feature", JobStatus.RIPPED, DiscType.BLURAY, MediaType.ISO, 800, year=2015)
    again = job(
        "The Matrix",
        JobStatus.AWAITING_REVIEW,
        DiscType.DVD,
        MediaType.MOVIE,
        7,
        year=1999,
        poster_url=matrix.poster_url,
        wait_start_time=NOW,
        metadata={"previously_ripped": {"job_id": matrix.id}},
    )
    extras = job("Loops and Extras", JobStatus.RIPPED, DiscType.BLURAY, MediaType.MOVIE, 900, year=2018)
    done = {"status": TrackStatus.DONE}
    tracks = [
        video_track(data, 0, "Disc contents", 0, kind=TrackKind.DATA_DUMP, **done),
        video_track(backup, 0, "Disc backup", 7000, kind=TrackKind.DISC_BACKUP, **done),
        video_track(again, 0, "Main Feature", 8160, role=TrackRole.MAIN),
        video_track(extras, 0, "Main Feature", 6600, role=TrackRole.MAIN, title_class=TitleClass.PRIMARY, **done),
        video_track(
            extras, 1, "Menu loop", 600, title_class=TitleClass.LOOP, excluded=True, status=TrackStatus.SKIPPED
        ),
        video_track(
            extras,
            2,
            "Repeated clip",
            6600,
            title_class=TitleClass.REPEAT,
            title_class_ref="0",
            excluded=True,
            status=TrackStatus.SKIPPED,
        ),
        video_track(extras, 3, "Short film", 720, role=TrackRole.SHORT, title_class=TitleClass.PRIMARY, **done),
        video_track(extras, 4, "Gallery", 240, role=TrackRole.EXTRA, title_class=TitleClass.PRIMARY, **done),
        video_track(extras, 5, "Commentary cut", 6600, title_class=TitleClass.PRIMARY, status=TrackStatus.CANCELLED),
    ]
    return [created, abandoned, data, backup, again, extras], tracks


# --- transcodes ---------------------------------------------------------------


def application(
    owner: Job, session: Session, status: SessionApplicationStatus, age: float, **fields: Any
) -> SessionApplication:
    finished = status not in (SessionApplicationStatus.RUNNING, SessionApplicationStatus.WAITING_IDENTIFY)
    return SessionApplication(
        session_id=session.id,
        job_id=owner.id,
        status=status,
        created_at=ago(age),
        completed_at=ago(age / 4) if finished else None,
        **fields,
    )


def task(
    app: SessionApplication, source: Track, status: TranscodeTaskStatus, folder: str, **fields: Any
) -> TranscodeTask:
    finished = {"progress_pct": 100, "avg_fps": 142.6} if status == TranscodeTaskStatus.DONE else {}
    started = (
        {}
        if status == TranscodeTaskStatus.QUEUED
        else {"attempts": 1, "started_at": ago(12), "claimed_by": "seed-transcoder"}
    )
    suffix = "flac" if source.kind == TrackKind.AUDIO_TRACK else "mkv"
    name = source.episode_name or source.title or source.label
    return TranscodeTask(
        session_application_id=app.id,
        source_track_id=source.id,
        status=status,
        output_path=f"{folder}/{source.index:02d} {name}.{suffix}",
        created_at=ago(30),
        **(started | finished | fields),
    )


def copying_stage(owner: Job, source: Track) -> TrackStage:
    """A copy still running, which keeps the track's queued transcode waiting."""
    size = source.size_bytes or source.expected_size_bytes or 0
    return TrackStage(
        track_id=source.id,
        job_id=owner.id,
        status=StageStatus.COPYING,
        source_path=f"/raw/seed/{source.id}.mkv",
        source_size=size,
        dest_path=f"/staging/seed/{source.id}.mkv",
        bytes_durable=size // 3,
        attempts=1,
        heartbeat_at=NOW,
    )


def transcodes(
    jobs: dict[str, Job], tracks: dict[str, list[Track]], sessions: dict[MediaType, Session], gpu: Gpu
) -> list[list[Any]]:
    """Transcode work in every task status and job rollup: rows in insert order, parents first."""
    done, running, failed = TranscodeTaskStatus.DONE, TranscodeTaskStatus.IN_PROGRESS, TranscodeTaskStatus.FAILED
    movie, tv, music = (sessions[m] for m in (MediaType.MOVIE, MediaType.TV, MediaType.MUSIC))
    app_status = SessionApplicationStatus
    apps = {
        "The Matrix": application(jobs["The Matrix"], movie, app_status.DONE, 80),
        "Abbey Road": application(jobs["Abbey Road"], music, app_status.DONE, 290),
        "Firefly": application(jobs["Firefly"], tv, app_status.RUNNING, 60),
        "Oppenheimer": application(jobs["Oppenheimer"], movie, app_status.RUNNING, 50),
        "Cult Double Feature": application(jobs["Cult Double Feature"], movie, app_status.DONE_PARTIAL, 170),
        "Loops and Extras": application(jobs["Loops and Extras"], movie, app_status.CANCELLED, 300),
        "Backup Feature": application(jobs["Backup Feature"], movie, app_status.FAILED, 300),
    }
    cpu: dict[str, Any] = {"pool": TranscodePool.CPU, "encoder": "x265"}
    on_gpu: dict[str, Any] = {
        "pool": TranscodePool.GPU,
        "gpu_id": gpu.id,
        "encoder": "qsv_h265",
        "encoder_device": gpu.device_path,
    }
    matrix, abbey, firefly = tracks["The Matrix"], tracks["Abbey Road"], tracks["Firefly"]
    oppenheimer, cult = tracks["Oppenheimer"], tracks["Cult Double Feature"]
    tasks = [
        task(apps["The Matrix"], matrix[0], done, "Movies/The Matrix (1999)", **on_gpu),
        *(task(apps["Abbey Road"], t, done, "Music/The Beatles/Abbey Road", pool=TranscodePool.AUDIO) for t in abbey),
        task(apps["Firefly"], firefly[0], done, "TV/Firefly/Season 01", **on_gpu),
        task(apps["Firefly"], firefly[1], running, "TV/Firefly/Season 01", **on_gpu, progress_pct=62, fps=211.4, avg_fps=198.0, eta_seconds=310),
        task(apps["Firefly"], firefly[2], TranscodeTaskStatus.QUEUED, "TV/Firefly/Season 01"),
        task(
            apps["Firefly"], firefly[3], TranscodeTaskStatus.QUEUED, "TV/Firefly/Season 01",
            attempts=1, last_error="its transcoder stopped responding and its container was gone",
        ),
        task(
            apps["Oppenheimer"], oppenheimer[0], running, "Movies/Oppenheimer (2023)",
            **cpu, progress_pct=18, fps=24.7, avg_fps=23.9, eta_seconds=8640, cpu_fallback_reason="no enabled GPU has verified this encoder",
        ),
        task(apps["Cult Double Feature"], cult[0], done, "Movies/Cult Double Feature", **cpu),
        task(
            apps["Cult Double Feature"], cult[1], failed, "Movies/Cult Double Feature",
            **(cpu | {"attempts": 3}), last_error="HandBrakeCLI exited 3: source read error at 00:42:13",
        ),
        task(
            apps["Loops and Extras"], tracks["Loops and Extras"][0], TranscodeTaskStatus.CANCELLED, "Movies/Loops and Extras (2018)",
            **cpu, progress_pct=35, last_error="stopped by admin",
        ),
        task(
            apps["Backup Feature"], tracks["Backup Feature"][0], failed, "Movies/Backup Feature (2015)",
            **cpu, last_error="HandBrakeCLI exited 2: no valid source or titles found",
        ),
    ]  # fmt: skip
    stages = [copying_stage(jobs["Firefly"], t) for t in firefly[2:4]]
    return [list(apps.values()), stages, tasks]


def parked_applications(owner: Job, session: Session) -> list[SessionApplication]:
    """One parked session per reason the UI words differently, all on one ripped job."""
    collision = {
        "output_path": "Movies/The Glass Orchard (2011)/The Glass Orchard.mkv",
        "existing_task_id": None,
        "on_filesystem": True,
        "reason": "on_disk",
    }
    details: dict[ParkedReason, dict[str, Any]] = {
        ParkedReason.ENCODER_UNAVAILABLE: {"encoder": "nvenc_av1"},
        ParkedReason.COLLISIONS: {"collisions": [collision]},
        ParkedReason.TEMPLATE: {"template_error": "unknown token {studio}"},
        ParkedReason.MEDIA_MISMATCH: {"job_media_type": "movie", "session_media_type": "tv"},
    }
    return [
        application(
            owner, session, SessionApplicationStatus.WAITING_IDENTIFY, 10, parked_reason=reason, parked_detail=detail
        )
        for reason, detail in details.items()
    ]


# --- notifications ------------------------------------------------------------


def channels() -> list[NotificationChannel]:
    """A healthy channel, a failing one and a disabled one. Their addresses reach nothing outside the container."""
    subscribed = ["rip.completed", "rip.failed", "session.completed", "session.failed"]

    def channel(name: str, port: int, **fields: Any) -> NotificationChannel:
        config = {"type": "apprise", "url": f"json://localhost:{port}/seed"}
        return NotificationChannel(
            type="apprise", name=f"{name} (seed)", config=config, subscribed_events=subscribed, **fields
        )

    return [
        channel("Living room webhook", 9, last_fired_at=ago(20), last_success_at=ago(20)),
        channel("Phone push", 10, last_fired_at=ago(20), last_success_at=ago(4000), last_error="connection refused"),
        channel("Old email", 11, enabled=False),
    ]


def notifications(jobs: dict[str, Job], sinks: Sequence[NotificationChannel]) -> list[list[Any]]:
    """Delivered events with their inbox rows (unseen, seen and cleared) and delivery log: parents first."""
    counts = {"tracks_done": 3, "tracks_failed": 0, "tracks_total": 3}
    specs: list[tuple[str, str, dict[str, Any], float]] = [
        ("rip.needs_user_input", "The Wall", {}, 4),
        ("session.failed", "Backup Feature", {"status": "failed"}, 15),
        ("session.completed", "The Matrix", {"status": "done"}, 20),
        ("rip.partial", "Oppenheimer", counts | {"tracks_done": 1, "tracks_failed": 1, "tracks_total": 2}, 120),
        ("rip.failed", "Scratched Disc", counts | {"tracks_done": 0, "tracks_failed": 3}, 1440),
        ("rip.completed", "Abbey Road", counts | {"tracks_done": 17, "tracks_total": 17}, 1500),
        ("rip.duplicate_rejected", "The Matrix", {}, 2900),
    ]
    events, inbox, log = [], [], []
    for i, (event_type, title, payload, age) in enumerate(specs):
        owner = jobs[title]
        event = Event(
            event_type=event_type, job_id=owner.id, payload_json=payload, emitted_at=ago(age), notified_at=ago(age)
        )
        heading, body = format_event(event, owner)
        seen, cleared = i >= 3, i >= 6
        events.append(event)
        inbox.append(
            NotificationInbox(
                event_id=event.id, event_type=event_type, title=heading, message=body, job_id=owner.id, created_at=ago(age),
                seen=seen, seen_at=ago(age / 2) if seen else None, cleared=cleared, cleared_at=ago(age / 2) if cleared else None,
            )
        )  # fmt: skip
        for sink, error in ((sinks[0], None), (sinks[1], "connection refused")):
            log.append(
                NotificationDispatchLog(
                    channel_id=sink.id, event_id=event.id, event_type=event_type, title=heading, body=body,
                    success=error is None, error=error, created_at=ago(age),
                )
            )  # fmt: skip
    return [events, inbox, log]


# --- files --------------------------------------------------------------------


def write_media_files(tasks: Sequence[TranscodeTask]) -> int:
    """A sparse file (no disk blocks) per finished task, so the Files page has a tree to browse. Each path written
    is listed in the manifest the shell script's cleanup deletes from; a file already there is left alone."""
    root = Path(settings.MEDIA_ROOT)
    written = []
    for path in (root / t.output_path for t in tasks if t.status == TranscodeTaskStatus.DONE and t.output_path):
        if path.exists():
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("xb") as fh:
            fh.truncate(1_500_000_000)
        written.append(str(path))
    Path(os.environ["SEED_MEDIA_MANIFEST"]).write_text(json.dumps(written), encoding="utf-8")
    return len(written)


# --- main ---------------------------------------------------------------------


def by_title(jobs: Sequence[Job]) -> dict[str, Job]:
    """Jobs by title; the first of a repeated title wins, so pass the wanted one first."""
    found: dict[str, Job] = {}
    for j in jobs:
        if j.title:
            found.setdefault(j.title, j)
    return found


async def main() -> None:
    async with SessionLocal() as db:

        async def save(*groups: Sequence[Any]) -> None:
            for group in groups:
                db.add_all(group)
                await db.flush()

        base = list((await db.execute(select(Job).where(col(Job.metadata_json).contains(SEED)))).scalars().all())
        for j in base:
            j.media_type = MediaType.MUSIC if j.disc_type == DiscType.CD else MediaType.MOVIE
        matrix = by_title(base)["The Matrix"]
        builtin = select(Session).where(col(Session.is_builtin)).order_by(col(Session.created_at), col(Session.id))
        sessions: dict[MediaType, Session] = {}
        for s in (await db.execute(builtin)).scalars().all():
            sessions.setdefault(s.media_type, s)

        gpu = Gpu(
            vendor=GpuVendor.QSV, device_path="/dev/dri/renderD-seed", encoder_kinds=["qsv_h264", "qsv_h265"], enabled=False,
            last_seen_at=NOW, probed_at=NOW, probe_encoder_errors={"qsv_av1": "encoder not supported by this device"},
        )  # fmt: skip
        tv, tv_tracks = tv_jobs()
        other, other_tracks = other_jobs(matrix)
        await save(seed_drives(), [gpu], tv + other, tv_tracks + other_tracks)

        jobs = by_title([*base, *tv, *other])
        rows = (await db.execute(select(Track).order_by(col(Track.index)))).scalars().all()
        tracks = {title: [t for t in rows if t.job_id == j.id] for title, j in jobs.items()}
        work = transcodes(jobs, tracks, sessions, gpu)
        await save(*work, parked_applications(jobs["The Glass Orchard"], sessions[MediaType.MOVIE]))
        sinks = channels()
        await save(sinks, *notifications(jobs, sinks))
        await db.commit()
        files = write_media_files(work[2])
        print(
            f"  added {len(tv + other)} jobs, 6 drives, 1 GPU, {len(work[2])} transcodes, 4 parked sessions, notifications, {files} media files"
        )


asyncio.run(main())
